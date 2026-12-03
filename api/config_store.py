"""早睡 (EarlyZ) 受管配置（架构文档 §20 P2——namespace schema + 三层解析 + revision + leaf diff）。

配置文件：<DATA_DIR>/config/settings.json（唯一真相源，namespace 分组）：
    {
      "revision": 3,                    # 并发写冲突检测（每次保存递增）
      "namespaces": {
        "llm":        {"provider": "deepseek"},  # api_key 单独保存为 DPAPI 密文
        "capability": {"render_provider": "word_preferred", "ocr_provider": "ppocr_v6"}
      }
    }

- register_namespace(name, schema)：声明字段（schema: {key: {"default": ...}}，default=None 表示无静态默认）
- get_settings(namespace)：三层解析（schema 默认 → 厂商/基础默认 → settings.json user 层）
- describe_settings(namespace)：每字段 layer 标注（UI 标"哪些字段被用户覆盖"）
- save_settings(namespace, patch, revision=None)：leaf diff（只改 patch 字段，不丢同组/异组其他字段）
  + 原子写 + revision 递增；revision 显式传入且不匹配 → SettingsConflictError（并发写拒绝）
- 热重载 last-good：读盘解析失败返回上次成功视图（不因半写文件丢配置）

DPAPI 加密（2026-10 安全加固）：
- api_key 一律存 <DATA_DIR>/config/.secure/llm_api_key.dat（DPAPI 密文），settings.json 不落明文
- 旧明文（settings.json / llm_config.json）首次读取时自动迁移；成功后擦除两处明文副本
  并保留非秘密字段；直接 save_settings 同样受加密约束
- 密文损坏 → 显式抛 SecureStorageError（fail closed：不删除密文、不回退明文、不返回空值）

兼容层（行为不变）：
- llm 旧文件 config/llm_config.json 迁移兼容——get_settings("llm") 在 settings.json 无
  llm 数据且旧文件存在时读旧文件；save_config 首写 settings.json 后以 settings.json 为准
- load_raw / save_config / get_active_config / public_config 语义与旧版一致
  （load_raw 的 api_key 为 DPAPI 解密后的可用值）
"""
from __future__ import annotations

import json
import logging
import re
import sys
import urllib.parse
from functools import wraps
from pathlib import Path
from threading import RLock

# 保证同目录 providers 可被 import（无论本模块以何种方式加载）
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from providers import get_provider, DEFAULT_PROVIDER_ID  # noqa: E402
from model_marker import normalize_models, split_model_marker, strip_any_marker  # noqa: E402

# DPAPI 加密存储：兼容两种加载方式——包内（from . import）与脚本/单测顶层（import）。
# 旧实现只用相对导入：server.py / 单测顶层加载时 ImportError，加密与迁移从未生效。
try:
    from . import secure_storage  # type: ignore  # noqa: E402
except ImportError:
    import secure_storage  # type: ignore  # noqa: E402

logger = logging.getLogger(__name__)

# 2026-09-14 移除 .env 加载：本地引擎的 API Key 必须由用户在设置页自己填写。
# 原实现 load_dotenv(_HERE.parent.parent / "server" / ".env") 会解析到仓库**外**的遗留
# server/.env（含 DEEPSEEK_API_KEY），导致 Key 留空时静默消费系统侧配置。

# 数据目录唯一真相源在 api.host.artifacts（§20 混合点 #1），此模块不再自行解析 env。
try:
    from host.artifacts import DATA_DIR as _DATA_DIR
except ImportError:  # host 包不可用（如独立单测）时的保守回退
    _DATA_DIR = _HERE.parent
CONFIG_DIR = _DATA_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "settings.json"
LEGACY_LLM_PATH = CONFIG_DIR / "llm_config.json"  # 旧文件：只读兼容


class SettingsConflictError(RuntimeError):
    """并发写冲突（revision 不匹配）——调用方应重新读取后重试。"""


# name → {"schema": {key: {"default": ...}}}
_NAMESPACES: dict[str, dict] = {}

# 热重载 last-good：读盘失败时返回上次成功视图（半写/损坏文件不丢配置）
_LAST_GOOD_DISK: dict | None = None
_CONFIG_LOCK = RLock()


def _locked(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with _CONFIG_LOCK:
            return fn(*args, **kwargs)
    return wrapped


# ── namespace 注册（§20 P2：settings/tools/skills 同构注册表的第一步）──

def register_namespace(name: str, schema: dict | None = None) -> None:
    """声明配置 namespace。schema: {key: {"default": ...}}；未注册字段直通（不拦截）。"""
    _NAMESPACES[name] = {"schema": schema or {}}


def list_namespaces() -> list[str]:
    return list(_NAMESPACES)


# ── 磁盘读写（settings.json，原子写 + last-good）────────────────────

def _read_disk_direct() -> dict:
    """直接读盘（含损坏容错）。返回 {"revision": int, "namespaces": {...}} 或 {}。"""
    if not CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("namespaces", {})
            data.setdefault("revision", 0)
            return data
        return {}
    except (json.JSONDecodeError, OSError):
        return {}


def _read_disk() -> dict:
    """读盘 + last-good：解析失败返回上次成功视图（配置不丢）。"""
    global _LAST_GOOD_DISK
    data = _read_disk_direct()
    if data:
        _LAST_GOOD_DISK = data
    elif _LAST_GOOD_DISK is not None:
        return _LAST_GOOD_DISK
    return data


def _write_disk(data: dict) -> None:
    """原子写（临时文件 + 替换）。"""
    global _LAST_GOOD_DISK
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    _LAST_GOOD_DISK = data


# ── llm 兼容层（旧 llm_config.json 只读兼容）──────────────────────

def _legacy_llm_layer() -> dict:
    """旧 llm_config.json 的 user 层（不存在/损坏 → {}）。"""
    if not LEGACY_LLM_PATH.exists():
        return {}
    try:
        data = json.loads(LEGACY_LLM_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _user_layer(namespace: str) -> dict:
    """user 层：settings.json 优先；llm 无数据时回退旧文件（只读兼容）。"""
    disk = _read_disk()
    ns = disk.get("namespaces", {}).get(namespace)
    if isinstance(ns, dict) and ns:
        return ns
    if namespace == "llm":
        legacy = _legacy_llm_layer()
        if legacy and not any(k in (ns or {}) for k in legacy):
            return legacy
    return ns if isinstance(ns, dict) else {}


# ── 读取（三层解析）─────────────────────────────────────────────

def get_settings(namespace: str) -> dict:
    """三层解析：schema 默认（defaults）→ settings.json user 层。

    厂商级默认（base_url/model/api_mode）由 get_active_config 经 providers.py 叠加——
    本函数只负责"注册默认 + 用户覆盖"两层；有注册 schema 的字段全量返回，
    未注册字段原样透传。
    """
    ns = load_raw() if namespace == "llm" else _user_layer(namespace)
    spec = _NAMESPACES.get(namespace, {}).get("schema", {})
    out: dict = {}
    for key, meta in spec.items():
        out[key] = ns.get(key, meta.get("default"))
    for key, val in ns.items():
        if key not in out:
            out[key] = val  # 未注册字段直通（插件/前瞻兼容）
    return out


def describe_settings(namespace: str) -> dict:
    """每字段 layer 标注：{key: {"value": ..., "layer": "default"|"user"}}。"""
    ns = load_raw() if namespace == "llm" else _user_layer(namespace)
    spec = _NAMESPACES.get(namespace, {}).get("schema", {})
    out: dict = {}
    for key, meta in spec.items():
        if key in ns:
            out[key] = {"value": ns[key], "layer": "user"}
        else:
            out[key] = {"value": meta.get("default"), "layer": "default"}
    for key, val in ns.items():
        if key not in out:
            out[key] = {"value": val, "layer": "user"}
    if namespace == "llm" and "api_key" in out:
        key = str(ns.get("api_key") or "")
        out["api_key"]["value"] = ("****" + key[-4:]) if key else ""
    return out


# ── 写入（leaf diff + revision 冲突检测）────────────────────────

def get_revision() -> int:
    return int(_read_disk().get("revision", 0))


@_locked
def save_settings(namespace: str, patch: dict,
                  revision: int | None = None) -> int:
    """leaf diff 保存：只改 patch 字段（同组/异组其他字段保留），原子写 + revision 递增。

    revision 显式传入且与磁盘不符 → SettingsConflictError（并发写拒绝）；
    revision=None 为乐观写（兼容旧调用方，先读后写）。
    Returns: 新 revision。
    """
    disk = _read_disk()
    cur = int(disk.get("revision", 0))
    if revision is not None and revision != cur:
        raise SettingsConflictError(
            f"settings revision mismatch: expected {revision}, current {cur}"
        )
    spec = _NAMESPACES.get(namespace, {}).get("schema", {})
    if spec:
        clean = {k: v for k, v in patch.items() if k in spec}  # 注册过 schema → 白名单
    else:
        clean = dict(patch)  # 未注册 namespace → 全字段接受（插件/前瞻兼容）
    # 不修改 last-good 的旧引用；DPAPI 失败时配置与 revision 均保持不变。
    disk = json.loads(json.dumps(disk))
    ns = disk.setdefault("namespaces", {}).setdefault(namespace, {})
    if namespace == "llm":
        store = _secure_store()
        if "api_key" in clean:
            value = clean.pop("api_key") or ""
            if not isinstance(value, str):
                raise TypeError("api_key must be a string")
            store.set_secure("llm", "api_key", value)
        elif ns.get("api_key") and not store.get_secure("llm", "api_key"):
            store.set_secure("llm", "api_key", ns["api_key"])
        ns.pop("api_key", None)
    ns.update(clean)
    disk["revision"] = cur + 1
    _write_disk(disk)
    if namespace == "llm":
        # 清理 legacy 文件中的副本；clear 后旧 key 不得复活。
        if "api_key" in patch or _secure_store().get_secure("llm", "api_key"):
            _erase_plaintext_api_key()
    return get_revision()


# ── llm v2：多供应商模型配置（2026-10-11 模型配置重构 P1/M1——方案 §3 D1/D2）──
#
# settings.json namespaces.llm 升级为：
#   { "active_id": "<provider id>",
#     "providers": [ {id, name, source, protocol, provider, base_url, model,
#                     models, context_window, model_windows, key_ref}, ... ] }
# - Key 按 key_ref 分文件存 DPAPI：.secure/llm_key_<key_ref>.dat（Key 永不入 settings.json）；
# - 旧单槽（provider/base_url/model + .secure/llm_api_key.dat）读时合成 providers[0]（id=default），
#   首次 v2 写入时把 Key 迁到新槽并落盘（一次性迁移，旧槽清除）；
# - get_active_config / public_config 返回旧形状的超集——旧调用方（llm_client、旧 UI）零改动。

LLM_SOURCES = ("builtin", "preset", "custom", "local", "route", "follow")
LLM_PROTOCOLS = ("chat_completions", "anthropic_messages")
_KEYLESS_SOURCES = ("local", "route", "follow")  # 允许无 Key（本机模型 / cc-switch 路由 / 跟随 cc-switch）
FOLLOW_SLOTS = ("claude", "codex")  # 跟随 cc-switch 支持的槽位（M7）
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SYNTH_ID = "default"  # 旧单槽合成供应商的固定 id（迁移目标）


class LLMConfigError(ValueError):
    """供应商配置操作的可预期错误（message 面向 UI 直接展示）。"""


def _slugify_provider_id(name: str) -> str:
    """名称 → id 候选（小写字母/数字/_/-）。"""
    s = re.sub(r"[^a-z0-9_-]+", "-", (name or "").strip().lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:64].strip("-")
    return s or "provider"


def is_local_base_url(url: str) -> bool:
    """本机/局域网端点判定（loopback / 192.168 / 10. / 172.16-31）——供代理豁免等使用。"""
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    return (host in ("localhost", "127.0.0.1", "::1")
            or host.startswith("192.168.") or host.startswith("10.")
            or bool(re.match(r"^172\.(1[6-9]|2\d|3[01])\.", host)))


def validate_base_url(url: str) -> None:
    """接口地址校验（方案 §5.6）：https 放行任意主机；http 仅本机/局域网；空值=草稿放行。"""
    u = (url or "").strip()
    if not u:
        return
    parsed = urllib.parse.urlsplit(u)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https":
        if not host:
            raise LLMConfigError("接口地址缺少主机名")
        return
    if scheme != "http":
        raise LLMConfigError("接口地址必须以 http:// 或 https:// 开头")
    if not host:
        raise LLMConfigError("接口地址缺少主机名")
    if is_local_base_url(u):
        return
    raise LLMConfigError("公网地址请使用 https://；http:// 仅支持本机或局域网地址")


def _coerce_profile(raw: dict, *, strict: bool) -> dict:
    """单条供应商归一化（白名单字段）。

    strict=True（写路径）：校验并抛 LLMConfigError；
    strict=False（读路径）：类型兜底、永不抛（磁盘手改/未来字段不拖垮整个列表）。
    """
    if not isinstance(raw, dict):
        if strict:
            raise LLMConfigError("供应商数据格式不正确")
        raw = {}
    name = str(raw.get("name") or "").strip()
    pid = str(raw.get("id") or "").strip().lower()
    if not _ID_RE.match(pid):
        pid = _slugify_provider_id(name)
    source = str(raw.get("source") or "custom").strip().lower()
    if source not in LLM_SOURCES:
        if strict:
            raise LLMConfigError(f"未知的供应商来源: {source}")
        source = "custom"
    protocol = str(raw.get("protocol") or raw.get("api_mode") or "chat_completions").strip()
    if protocol not in LLM_PROTOCOLS:
        if strict:
            raise LLMConfigError(f"未知的协议: {protocol}")
        protocol = "chat_completions"
    base_url = str(raw.get("base_url") or "").strip().rstrip("/")
    if strict:
        validate_base_url(base_url)
    # 模型名归一：`deepseek-flash[1M]` = 同一个模型 + 1M 上下文
    # → 标记不入库（会被供应商拒绝），窗口落 model_windows（见 model_marker）
    raw_models: list[str] = []
    if isinstance(raw.get("models"), list):
        raw_models = [str(m).strip() for m in raw["models"] if str(m).strip()]
    model = str(raw.get("model") or "").strip()
    if model:
        raw_models.insert(0, model)
    models, marker_windows = normalize_models(raw_models)
    model = split_model_marker(model)[0] if model else ""
    try:
        cw = int(raw["context_window"]) if raw.get("context_window") not in (None, "") else None
    except (TypeError, ValueError):
        cw = None
    if cw is not None and cw <= 0:
        cw = None
    model_windows: dict[str, int] = {}
    if isinstance(raw.get("model_windows"), dict):
        for k, v in raw["model_windows"].items():
            try:
                iv = int(v)
            except (TypeError, ValueError):
                continue
            if iv > 0 and str(k).strip():
                model_windows[split_model_marker(str(k))[0]] = iv
    for k, v in marker_windows.items():  # 模型名里的标记当兜底；显式窗口配置优先
        model_windows.setdefault(k, v)
    key_ref = str(raw.get("key_ref") or "").strip().lower()
    if not _ID_RE.match(key_ref):
        key_ref = pid
    follow_slot = str(raw.get("follow_slot") or "claude").strip().lower()
    if source != "follow" or follow_slot not in FOLLOW_SLOTS:
        follow_slot = "claude" if source == "follow" else ""
    return {
        "id": pid,
        "name": name or pid,
        "source": source,
        "protocol": protocol,
        "provider": str(raw.get("provider") or "").strip(),
        "base_url": base_url,
        "model": model,
        "models": models,
        "context_window": cw,
        "model_windows": model_windows,
        "key_ref": key_ref,
        "follow_slot": follow_slot,
    }


def _synth_from_legacy(ns: dict, raw: dict) -> dict | None:
    """旧单槽 → 合成供应商（纯内存，不落盘）。无任何供应商数据时返回 None。"""
    if not ("provider" in ns or "base_url" in ns or "model" in ns):
        return None
    provider_id = str(ns.get("provider") or raw.get("provider") or "").strip()
    prov = get_provider(provider_id) or {}
    protocol = "anthropic_messages" if (
        ns.get("api_mode") == "anthropic_messages" or prov.get("api_mode") == "anthropic_messages"
    ) else "chat_completions"
    base_url = str(ns.get("base_url") or prov.get("base_url", "")).strip().rstrip("/")
    model = str(ns.get("model") or prov.get("default_model", "")).strip()
    cw = ns.get("context_window")
    try:
        cw = int(cw) if cw not in (None, "") else None
    except (TypeError, ValueError):
        cw = None
    return {
        "id": _SYNTH_ID,
        "name": str(prov.get("name") or "默认供应商"),
        "source": "preset" if prov else "custom",
        "protocol": protocol,
        "provider": provider_id,
        "base_url": base_url,
        "model": model,
        "models": [model] if model else [],
        "context_window": cw,
        "model_windows": {},
        "key_ref": _SYNTH_ID,
    }


def _resolve_providers(ns: dict, raw: dict) -> tuple[list[dict], str]:
    """解析生效（providers, active_id）。

    - 磁盘一旦出现 providers 键（哪怕空列表）→ 只认 v2，不再回合成（防止删除后复活）；
    - 未出现 providers 键 → 旧单槽合成（读路径）。
    """
    if isinstance(ns.get("providers"), list):
        providers = [_coerce_profile(item, strict=False) for item in ns["providers"]]
        active = str(ns.get("active_id") or "").strip().lower()
    else:
        synth = _synth_from_legacy(ns, raw)
        providers = [synth] if synth else []
        active = _SYNTH_ID if synth else ""
    if providers and not any(p["id"] == active for p in providers):
        active = providers[0]["id"]
    return providers, active


def effective_providers() -> tuple[list[dict], str]:
    """当前生效的（供应商列表, active_id）——读路径纯函数，不落盘。"""
    raw = load_raw()  # 同时完成旧明文 → 密文迁移（既有语义）
    return _resolve_providers(_user_layer("llm"), raw)


def _profile_key(profile: dict) -> str:
    """供应商 Key：新槽 llm_key_<key_ref>；default 合成档兼容旧单槽（只读桥，不写）。"""
    ref = str(profile.get("key_ref") or profile.get("id") or "").strip().lower()
    if not ref:
        return ""
    store = _secure_store()
    key = store.get_secure("llm_key", ref).strip()
    if key:
        return key
    if ref == _SYNTH_ID or profile.get("id") == _SYNTH_ID:
        return store.get_secure("llm", "api_key").strip()
    return ""


def _public_profile(p: dict, active_id: str) -> dict:
    """单条供应商的公开形状（无 Key 引用 / 无明文）。"""
    key = _profile_key(p)
    out = {
        "id": p["id"],
        "name": p["name"],
        "source": p["source"],
        "protocol": p["protocol"],
        "provider": p.get("provider", ""),
        "base_url": p.get("base_url", ""),
        "model": p.get("model", ""),
        "models": p.get("models", []),
        "context_window": p.get("context_window"),
        "model_windows": p.get("model_windows", {}),
        "has_key": bool(key),
        "key_hint": ("****" + key[-4:]) if len(key) >= 4 else ("****" if key else ""),
        "is_active": p["id"] == active_id,
    }
    if p.get("source") == "follow":
        # 跟随 cc-switch：附「当前跟随目标」预览（无 Key；读不到也不报错，由 UI 展示原因）
        out["follow_slot"] = p.get("follow_slot") or "claude"
        try:
            import follow_cc
            out["follow"] = follow_cc.preview(out["follow_slot"])
        except Exception as e:  # noqa: BLE001 — 预览失败不影响列表
            out["follow"] = {"ok": False, "slot": out["follow_slot"], "error": str(e), "hint": ""}
    return out


def list_llm_providers() -> list[dict]:
    """全部供应商（公开形状），active 标注。"""
    providers, active_id = effective_providers()
    return [_public_profile(p, active_id) for p in providers]


def get_llm_provider(provider_id: str) -> dict | None:
    """按 id 取供应商（公开形状）；不存在返回 None。"""
    pid = str(provider_id or "").strip().lower()
    providers, active_id = effective_providers()
    for p in providers:
        if p["id"] == pid:
            return _public_profile(p, active_id)
    return None


def _migrate_synth_key() -> None:
    """旧单槽 Key → 新槽 llm_key_default.dat（一次性；仅在 v2 写路径调用）。

    读旧槽（损坏 fail closed 上抛）→ 写新槽 → 读回验证 → 清旧槽。
    新槽已有值或旧槽为空 = 无事发生。
    """
    store = _secure_store()
    legacy = store.get_secure("llm", "api_key").strip()
    if not legacy:
        return
    if store.get_secure("llm_key", _SYNTH_ID).strip():
        return
    store.set_secure("llm_key", _SYNTH_ID, legacy)
    if store.get_secure("llm_key", _SYNTH_ID).strip() != legacy:
        store.set_secure("llm_key", _SYNTH_ID, "")
        raise secure_storage.SecureStorageError("Key 迁移验证失败，已保留原密文")
    store.set_secure("llm", "api_key", "")


def _maybe_migrate_synth(providers: list[dict]) -> None:
    """providers[0] 是旧单槽合成档时，顺手完成 Key 迁移。"""
    if providers and providers[0]["id"] == _SYNTH_ID and providers[0]["key_ref"] == _SYNTH_ID:
        _migrate_synth_key()


def _mirror_active(ns: dict, providers: list[dict], active_id: str) -> None:
    """生效供应商关键字段 → 旧顶层键（兼容旧读取方；非真相源）。"""
    prof = next((p for p in providers if p.get("id") == active_id), None)
    if prof is None:
        for k in ("provider", "base_url", "model", "context_window", "model_windows", "api_mode"):
            ns.pop(k, None)
        return
    ns["provider"] = prof.get("provider") or prof.get("id") or ""
    ns["base_url"] = prof.get("base_url") or ""
    ns["model"] = prof.get("model") or ((prof.get("models") or [""])[0])
    ns["api_mode"] = prof.get("protocol") or "chat_completions"
    if prof.get("context_window") is not None:
        ns["context_window"] = prof["context_window"]
    else:
        ns.pop("context_window", None)
    # 按模型的窗口覆盖（`deepseek-flash[1M]` 落在这里）——消费方：agent_loop 历史预算
    if prof.get("model_windows"):
        ns["model_windows"] = dict(prof["model_windows"])
    else:
        ns.pop("model_windows", None)


def _persist_providers(disk: dict, ns: dict, providers: list[dict], active_id: str) -> None:
    """providers/active_id 落盘（revision 递增 + 顶层镜像）。调用方持锁、先完成 Key 写入。"""
    ns["providers"] = providers
    ns["active_id"] = active_id
    _mirror_active(ns, providers, active_id)
    disk["revision"] = int(disk.get("revision", 0)) + 1
    _write_disk(disk)


def _unique_provider_id(base: str, existing: list[str]) -> str:
    if base not in existing:
        return base
    n = 2
    while f"{base}-{n}" in existing:
        n += 1
    return f"{base}-{n}"


@_locked
def upsert_llm_provider(profile: dict, api_key: str | None = None) -> dict:
    """新增/更新一条供应商并持久化（首次调用顺带完成旧单槽迁移）。

    api_key：None=不动已存 Key；""=清除；非空=写入该供应商新槽。
    Returns: 公开形状（无明文）。
    """
    if api_key is not None and not isinstance(api_key, str):
        raise LLMConfigError("API Key 必须是字符串")
    disk = _read_disk()
    ns = disk.setdefault("namespaces", {}).setdefault("llm", {})
    providers, active_id = _resolve_providers(ns, load_raw())
    _maybe_migrate_synth(providers)
    incoming = dict(profile or {})
    pid = str(incoming.get("id") or "").strip().lower()
    existing = [p["id"] for p in providers]
    updating = pid if pid in existing else ""
    clean = _coerce_profile(incoming, strict=True)
    if updating:
        old = next(p for p in providers if p["id"] == updating)
        clean["id"] = updating
        clean["key_ref"] = old["key_ref"]  # Key 引用随条目恒定
    else:
        clean["id"] = _unique_provider_id(clean["id"], existing)
        clean["key_ref"] = clean["id"]  # 新条目 Key 引用 = id
    replaced = False
    for i, p in enumerate(providers):
        if p["id"] == clean["id"]:
            providers[i] = clean
            replaced = True
            break
    if not replaced:
        providers.append(clean)
    if not active_id:
        active_id = clean["id"]
    if api_key is not None:
        _secure_store().set_secure("llm_key", clean["key_ref"], api_key)
    _persist_providers(disk, ns, providers, active_id)
    if api_key is not None:
        _erase_plaintext_api_key()
    return _public_profile(clean, active_id)


@_locked
def activate_llm_provider(provider_id: str) -> str:
    """激活指定供应商。Returns: active_id。"""
    pid = str(provider_id or "").strip().lower()
    disk = _read_disk()
    ns = disk.setdefault("namespaces", {}).setdefault("llm", {})
    providers, _ = _resolve_providers(ns, load_raw())
    if not any(p["id"] == pid for p in providers):
        raise LLMConfigError("供应商不存在")
    _maybe_migrate_synth(providers)
    _persist_providers(disk, ns, providers, pid)
    return pid


@_locked
def delete_llm_provider(provider_id: str) -> str:
    """删除一条供应商（含 Key 槽清理；残留容忍）。Returns: 新的 active_id。"""
    pid = str(provider_id or "").strip().lower()
    disk = _read_disk()
    ns = disk.setdefault("namespaces", {}).setdefault("llm", {})
    providers, active_id = _resolve_providers(ns, load_raw())
    target = next((p for p in providers if p["id"] == pid), None)
    if target is None:
        raise LLMConfigError("供应商不存在")
    providers = [p for p in providers if p["id"] != pid]
    if active_id == pid:
        active_id = providers[0]["id"] if providers else ""
    _persist_providers(disk, ns, providers, active_id)
    if target.get("key_ref"):
        try:
            _secure_store().set_secure("llm_key", target["key_ref"], "")
        except Exception:  # noqa: BLE001 —— 槽清理失败不回滚删除（孤儿密文无害）
            logger.warning("删除供应商后清理 Key 槽失败（已忽略）: %s", target["key_ref"])
    return active_id


def stored_key_for_profile(base_url: str, provider_id: str) -> str:
    """指定供应商的已存 KEY，仅在 base_url 与该供应商接口一致时返回，否则空串（C1 防带走）。"""
    pid = str(provider_id or "").strip().lower()
    providers, _ = effective_providers()
    prof = next((p for p in providers if p["id"] == pid), None)
    if prof is None:
        return ""
    if _norm_url(base_url) != _norm_url(prof.get("base_url", "")):
        return ""
    return _profile_key(prof)


# ── 兼容层（旧 API，语义不变）───────────────────────────────────

def _secure_store() -> secure_storage.SecureConfigStore:
    """DPAPI 存储实例——目录绑定 config_store 权威数据目录（CONFIG_DIR）。

    运行期读取 CONFIG_DIR：测试 monkeypatch / EARLYZ_DATA_DIR 变更即时生效。
    """
    return secure_storage.get_store(CONFIG_DIR)


@_locked
def _erase_plaintext_api_key() -> bool:
    """密文已成功保存/验证后，移除两种旧配置的明文副本并保留其它字段。"""
    disk = _read_disk_direct()
    ns = disk.get("namespaces", {}).get("llm")
    legacy = _legacy_llm_layer()
    changed = isinstance(ns, dict) and "api_key" in ns
    if changed:
        ns.pop("api_key", None)
    # 只有旧文件时，先将非秘密配置迁入权威 settings，再擦除旧 key。
    if "api_key" in legacy and not ns:
        metadata = {k: v for k, v in legacy.items() if k != "api_key"}
        if metadata:
            disk.setdefault("namespaces", {})["llm"] = metadata
            changed = True
    if changed:
        disk["revision"] = int(disk.get("revision", 0)) + 1
        _write_disk(disk)
    if "api_key" in legacy:
        legacy.pop("api_key")
        tmp = LEGACY_LLM_PATH.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(LEGACY_LLM_PATH)
        finally:
            tmp.unlink(missing_ok=True)
        changed = True
    return bool(changed)


@_locked
def load_raw() -> dict:
    """读原始 llm user 层（兼容旧调用方；仅配置文件中出现的字段）。

    DPAPI 已接管的 api_key 以解密值叠加（与 get_active_config 一致）：
    旧调用方仍能拿到可用 api_key；密文损坏时显式抛 SecureStorageError（fail closed）。
    """
    raw = dict(_user_layer("llm"))
    store = _secure_store()
    key = store.get_secure("llm", "api_key").strip()
    if key:
        raw["api_key"] = key
        _erase_plaintext_api_key()
    elif raw.get("api_key"):
        # 仅迁移加密失败可保留旧配置；损坏密文在上面的 get_secure 中直接拒绝。
        try:
            store.set_secure("llm", "api_key", str(raw["api_key"]))
        except secure_storage.SecureStorageError:
            logger.warning("api_key 加密迁移失败，保留原配置待下次重试")
        else:
            _erase_plaintext_api_key()
    return raw


def save_config(cfg: dict) -> dict:
    """写 LLM 配置（白名单字段，leaf diff——不丢同文件其他 namespace）。

    v2 生效后：字段写入**当前激活供应商**（旧 UI / 聊天页切换模型无需改动），
    未出现 providers 键时保持旧单槽语义。api_key 一律 DPAPI 密文（settings.json 不落明文）；
    加密写成功后再擦除历史明文副本。加密失败 → 显式抛错，明文/旧密文均未动。
    """
    allowed = {"provider", "base_url", "api_key", "model", "api_mode", "expert_mode", "context_window"}
    clean = {k: v for k, v in cfg.items() if k in allowed}

    disk = _read_disk()
    ns = disk.setdefault("namespaces", {}).setdefault("llm", {})
    if isinstance(ns.get("providers"), list):
        providers, active_id = _resolve_providers(ns, load_raw())
        prof = next((p for p in providers if p["id"] == active_id), None)
        if prof is None and providers:
            active_id = providers[0]["id"]
            prof = providers[0]
        if prof is not None:
            patch: dict = {}
            if "provider" in clean:
                patch["provider"] = clean["provider"]
            if "base_url" in clean:
                validate_base_url(str(clean["base_url"] or ""))
                patch["base_url"] = clean["base_url"]
            if "model" in clean:
                patch["model"] = clean["model"]
            if "api_mode" in clean:
                patch["protocol"] = clean["api_mode"]
            if "context_window" in clean:
                patch["context_window"] = clean["context_window"]
            if patch:
                merged = {**prof, **patch}
                updated = _coerce_profile(merged, strict=False)
                updated["id"] = prof["id"]
                updated["key_ref"] = prof["key_ref"]
                providers = [updated if p["id"] == prof["id"] else p for p in providers]
            if "api_key" in clean:
                value = clean["api_key"] or ""
                if not isinstance(value, str):
                    raise TypeError("api_key must be a string")
                _secure_store().set_secure("llm_key", prof["key_ref"], value)
            if "expert_mode" in clean:
                ns["expert_mode"] = bool(clean["expert_mode"])
            _persist_providers(disk, ns, providers, active_id)
            if "api_key" in clean:
                _erase_plaintext_api_key()
            return clean

    # 旧单槽路径（未迁移用户）：唯一写入口统一处理敏感字段；直接 save_settings 也不能绕过加密。
    save_settings("llm", clean)
    return clean


def get_active_config() -> dict:
    """解析出**生效**配置（v2 生效供应商 > 旧单槽合成 > 内置默认）。

    返回形状与旧版一致（超集）——llm_client / server 无需感知 v2。
    api_key：DPAPI 密文优先（v2 新槽 → default 档回退旧单槽）；密文损坏 →
    SecureStorageError 向上抛（fail closed：绝不静默当作未配置）。
    Returns:
        {provider, base_url, api_key, model, api_mode, source_key}
        source_key: 'config' | 'none' —— api_key 只可能来自用户自己保存的配置。
    """
    raw = load_raw()
    providers, active_id = effective_providers()
    prof = next((p for p in providers if p["id"] == active_id), None) or (
        providers[0] if providers else None
    )
    if prof is None:
        # 完全未配置：保持旧默认语义（预设默认值 + 无 Key）
        prov = get_provider(DEFAULT_PROVIDER_ID) or {}
        key = (raw.get("api_key") or "").strip()
        return {
            "provider": DEFAULT_PROVIDER_ID,
            "base_url": prov.get("base_url", ""),
            "api_key": key,
            "model": prov.get("default_model", ""),
            "api_mode": prov.get("api_mode", "chat_completions"),
            "source_key": "config" if key else "none",
            "source": "",
            "context_window": None,
            "model_windows": {},
        }
    if prof.get("source") == "follow":
        # M7 跟随 cc-switch：Key 不落早睡，每次解析时从 cc-switch 读取（仅内存）
        slot = prof.get("follow_slot") or "claude"
        try:
            import follow_cc
            res = follow_cc.resolve(slot)
        except Exception as e:  # noqa: BLE001 — 解析异常归一成可展示的失败
            res = {"ok": False, "error": f"读取 cc-switch 配置失败：{e}", "hint": ""}
        base = {
            "provider": prof.get("provider") or prof["id"],
            "model": prof.get("model") or ((prof.get("models") or [""])[0] if prof.get("models") else ""),
            "api_mode": prof.get("protocol", "chat_completions"),
            "source": "follow",
            "context_window": prof.get("context_window"),
            "model_windows": dict(prof.get("model_windows") or {}),
        }
        if res.get("ok"):
            # cc-switch 当前模型自带的窗口标记（如 `[1M]`）也认
            _mw = dict(base["model_windows"])
            _mid = strip_any_marker(res.get("model") or base["model"])
            if res.get("model_window") and _mid:
                _mw.setdefault(_mid, int(res["model_window"]))
            return {**base,
                    "base_url": res["base_url"],
                    "api_key": res.get("key") or "",
                    "model": base["model"] or res.get("model") or "",
                    "api_mode": res.get("protocol") or base["api_mode"],
                    "source_key": "follow",
                    "model_windows": _mw,
                    "follow": {"slot": slot, "slot_label": res.get("slot_label", ""),
                               "name": res.get("name", ""), "via": res.get("via", "")}}
        return {**base, "base_url": "", "api_key": "", "source_key": "none",
                "follow_error": res.get("error") or "cc-switch 不可用",
                "follow_hint": res.get("hint") or ""}
    api_key = _profile_key(prof) or (raw.get("api_key") or "").strip()
    model = prof.get("model") or ((prof.get("models") or [""])[0] if prof.get("models") else "")
    if not model:
        prov = get_provider(prof.get("provider") or "") or {}
        model = prov.get("default_model", "")
    return {
        "provider": prof.get("provider") or prof["id"],
        "base_url": prof.get("base_url", ""),
        "api_key": api_key,
        "model": model,
        "api_mode": prof.get("protocol", "chat_completions"),
        "source_key": "config" if api_key else "none",
        "source": prof.get("source", ""),
        "context_window": prof.get("context_window"),
        "model_windows": dict(prof.get("model_windows") or {}),
    }


def _norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/").lower()


def stored_key_for(base_url: str) -> str:
    """已存 API KEY，仅当 base_url 与当前生效配置的接口地址一致时返回，否则空串。

    「测试连接 / 拉模型列表」允许留空 KEY 复用已存值，但已存 KEY 只能发往它所属的接口地址——
    否则任何调用方都能指定一个地址把用户的 KEY 带走（安全审查 C1）。
    v2：按 active profile 解析（语义与旧版一致）。
    """
    providers, active_id = effective_providers()
    prof = next((p for p in providers if p["id"] == active_id), None) or (
        providers[0] if providers else None
    )
    if prof is not None:
        return stored_key_for_profile(base_url, prof["id"])
    # 无供应商档（未配置状态）：与旧版一致——地址匹配才有可返回的 Key
    active = get_active_config()
    key = active.get("api_key", "")
    if key and _norm_url(base_url) and _norm_url(base_url) == _norm_url(active.get("base_url", "")):
        return key
    return ""


def public_config() -> dict:
    """供前端回显的配置：旧字段保持（api_key 脱敏）+ v2 扩展（active_id / providers）。"""
    raw = load_raw()
    active = get_active_config()
    providers, active_id = effective_providers()
    key = active.get("api_key", "")
    return {
        "provider": active["provider"],
        "base_url": active["base_url"],
        "model": active["model"],
        "api_mode": active.get("api_mode", "chat_completions"),
        "has_key": bool(key),
        "key_hint": ("****" + key[-4:]) if len(key) >= 4 else ("****" if key else ""),
        "key_source": active["source_key"],       # config / none（只可能来自用户自己保存的配置）
        "configured": bool(providers) or bool(raw.get("provider") or raw.get("base_url")
                                             or raw.get("model") or raw.get("api_key")),  # 是否有可用配置
        "expert_mode": bool(raw.get("expert_mode", False)),  # ADR-012 专家模式开关
        "context_window": raw.get("context_window") or None,  # 声明上下文窗口（tokens）；None=默认 128K
        "active_id": active_id,                   # v2：生效供应商 id（"" = 未启用多供应商）
        "providers": [_public_profile(p, active_id) for p in providers],  # v2：公开形状，无明文
    }


def export_public_config(dest_dir: Path) -> Path:
    """写一份「不含任何 Key」的配置快照（用户自查 / 备份用；M6）。

    只写公开形状（public_config：Key 仅有 has_key / 尾 4 位提示），
    DPAPI 密文与明文一律不随行。Returns: 导出文件路径。
    """
    import datetime as _dt
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"earlyz-llm-config-{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    payload = {
        "exported_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "note": "此文件不含任何 API Key：Key 以系统加密（DPAPI）保存在本机 .secure 目录，不随配置导出。",
        "config": public_config(),
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ── 默认 namespace 注册（§20 P2）────────────────────────────────

register_namespace("llm", {
    "provider":     {"default": DEFAULT_PROVIDER_ID},
    "base_url":     {"default": None},
    "api_key":      {"default": ""},
    "model":        {"default": None},
    "api_mode":     {"default": None},
    "expert_mode":  {"default": False},
    "context_window": {"default": None},   # 声明模型上下文窗口（tokens）；None=默认 128K
    "active_id":    {"default": ""},       # v2：生效供应商 id（"" = 未启用多供应商）
    "providers":    {"default": None},     # v2：多供应商列表（由 v2 API 维护；读路径见 effective_providers）
})

register_namespace("capability", {
    "render_provider": {"default": None},   # None → provider 默认链（word_preferred）
    "ocr_provider":    {"default": None},   # None → provider 默认链（ppocr_v6）
})
