"""cc-switch / 本机工具配置导入（M5b）——只读扫描 + 一键导入 v2 供应商。

来源（按稳定性排序）：
1. 工具配置文件（cc-switch 写入、格式公开稳定）：
   - Claude Code  ``~/.claude/settings.json``   env.ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN / ANTHROPIC_MODEL
   - Codex        ``~/.codex/config.toml`` + ``auth.json``   [model_providers.*]
   - Hermes       ``~/.hermes/config.yaml``     custom_providers.*
2. cc-switch 自有库 ``~/.cc-switch/cc-switch.db``（providers 表；版本耦合 → 标注实验性）

安全：全程只读（数据库以 mode=ro&immutable=1 打开）；
候选列表只回 has_key / 尾部提示，绝不回明文 Key；
Key 仅在 apply 时经 config_store 写入 DPAPI 分槽（llm_key_<id>.dat）。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterator

import config_store
from model_marker import normalize_models

SRC_LABELS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "hermes": "Hermes",
    "cc-switch": "cc-switch 库",
}
# 扫描顺序 = 稳定性顺序（工具文件优先，cc-switch 库其次）
SRC_ORDER = ["claude-code", "codex", "hermes", "cc-switch"]

_PUBLIC_FIELDS = ("id", "name", "source", "src_label", "origin", "base_url",
                  "protocol", "models", "model_windows", "has_key", "key_hint",
                  "note", "current", "dup", "conflict")

_URL_RE = re.compile(r"^https?://", re.I)
_ANTHROPIC_HINT_RE = re.compile(r"/anthropic|anthropic\.", re.I)


# ── 工具 ──────────────────────────────────────────────────────────

def _hint(key: str) -> str:
    key = (key or "").strip()
    if len(key) >= 8:
        return "…" + key[-4:]
    return "已填写" if key else ""


def _looks_url(v: str) -> bool:
    return bool(_URL_RE.match((v or "").strip()))


def _norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/").lower()


def _public(c: dict) -> dict:
    return {k: c.get(k) for k in _PUBLIC_FIELDS}


def _mk(*, source: str, raw_id: str, name: str, origin: Path | str,
        base_url: str, protocol: str, models: list[str], key: str,
        note: str | None = None, current: bool = False) -> dict:
    base_url = (base_url or "").strip().rstrip("/")
    # `deepseek-flash[1M]` = 同一个模型 + 1M 上下文 → 列表只留基础名，窗口另存（见 model_marker）
    norm_models, model_windows = normalize_models(models)
    return {
        "id": f"{source}:{raw_id}",
        "name": name.strip() or raw_id or base_url,
        "source": source,
        "src_label": SRC_LABELS.get(source, source),
        "origin": str(origin),
        "base_url": base_url,
        "protocol": protocol,
        "models": norm_models,
        "model_windows": model_windows,
        "has_key": bool((key or "").strip()),
        "key_hint": _hint(key),
        "note": note,
        "current": current,
        "dup": False,
        "conflict": False,
        "_key": (key or "").strip(),
    }


def _walk_strings(obj: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{prefix}[{i}]")
    elif isinstance(obj, str):
        yield prefix, obj


def _extract_from_blob(blob: Any) -> dict:
    """从任意嵌套结构中按字段名启发式抽取 base_url / key / models（跨 app_type 通用）。"""
    base_url, key, models = "", "", []
    for path, val in _walk_strings(blob):
        leaf = re.split(r"[.\[]", path)[-1].strip("[]").lower()
        if not val.strip():
            continue
        if not base_url and ("base_url" in leaf or leaf.endswith("baseurl")) and _looks_url(val):
            base_url = val.strip()
        elif not key and re.search(r"(auth_token|api_?key|_token$)", leaf) and not _looks_url(val) \
                and not re.match(r"^(max|min|none|true|false)$", val.strip(), re.I):
            key = val.strip()
        elif "model" in leaf and not _looks_url(val) and len(val) < 120:
            models.append(val.strip())
    return {"base_url": base_url, "key": key, "models": models}


# ── 各来源扫描 ────────────────────────────────────────────────────

def _scan_claude(home: Path) -> tuple[bool, Path, list[dict], str | None]:
    p = home / ".claude" / "settings.json"
    if not p.is_file():
        return False, p, [], None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 — 单源失败不拖垮整次扫描
        return True, p, [], f"解析失败: {e}"
    env = data.get("env") if isinstance(data.get("env"), dict) else {}
    base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
    if not base_url:
        return True, p, [], "未找到 ANTHROPIC_BASE_URL"
    key = str(env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_KEY") or "")
    models = [str(env.get(k) or "") for k in (
        "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
        "ANTHROPIC_DEFAULT_FABLE_MODEL",
    )]
    host = re.sub(r"^https?://", "", base_url).split("/")[0]
    return True, p, [_mk(
        source="claude-code", raw_id="settings", name=f"Claude Code · {host}",
        origin=p, base_url=base_url, protocol="anthropic_messages", models=models, key=key,
        note="来自 Claude Code 的 ANTHROPIC_* 环境配置",
    )], None


def _scan_codex(home: Path) -> tuple[bool, Path, list[dict], str | None]:
    cfg = home / ".codex" / "config.toml"
    auth = home / ".codex" / "auth.json"
    if not cfg.is_file():
        return False, cfg, [], None
    try:
        import tomllib
        data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return True, cfg, [], f"解析失败: {e}"
    key = ""
    if auth.is_file():
        try:
            ad = json.loads(auth.read_text(encoding="utf-8"))
            key = str(ad.get("OPENAI_API_KEY") or "")
        except Exception:  # noqa: BLE001
            key = ""
    items: list[dict] = []
    providers = data.get("model_providers") if isinstance(data.get("model_providers"), dict) else {}
    current_id = str(data.get("model_provider") or "")
    for pid, spec in providers.items():
        if not isinstance(spec, dict):
            continue
        base_url = str(spec.get("base_url") or "").strip()
        if not base_url:
            continue
        wire = str(spec.get("wire_api") or "chat").lower()
        note = None
        if wire == "responses":
            note = "该条在 Codex 走 Responses API；早睡按 chat/completions 尝试"
        items.append(_mk(
            source="codex", raw_id=str(pid), name=f"{spec.get('name') or pid}（Codex）",
            origin=cfg, base_url=base_url, protocol="chat_completions",
            models=[str(data.get("model") or "")] if data.get("model") else [],
            key=key, note=note, current=(pid == current_id),
        ))
    if not items:
        return True, cfg, [], "未找到 model_providers"
    return True, cfg, items, None


def _scan_hermes(home: Path) -> tuple[bool, Path, list[dict], str | None]:
    p = home / ".hermes" / "config.yaml"
    if not p.is_file():
        return False, p, [], None
    try:
        import yaml
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        return True, p, [], f"解析失败: {e}"
    items: list[dict] = []
    for sec in ("custom_providers", "providers"):
        group = data.get(sec) if isinstance(data.get(sec), dict) else {}
        entries: list[tuple[str, dict]] = []
        for pid, spec in list(group.items()):
            if isinstance(spec, list):  # 有的写法是列表
                entries.extend((f"{pid}.{i}", s) for i, s in enumerate(spec) if isinstance(s, dict))
            elif isinstance(spec, dict):
                entries.append((str(pid), spec))
        for pid, spec in entries:
            base_url = str(spec.get("base_url") or "").strip()
            if not base_url:
                continue
            key = str(spec.get("api_key") or spec.get("apiKey") or "")
            models = spec.get("models") if isinstance(spec.get("models"), list) else []
            if spec.get("model"):
                models = [str(spec["model"]), *[str(m) for m in models]]
            items.append(_mk(
                source="hermes", raw_id=f"{sec}.{pid}",
                name=f"{spec.get('name') or pid}（Hermes）", origin=p,
                base_url=base_url, protocol="chat_completions",
                models=[str(m) for m in models], key=key,
                note=f"来自 Hermes 配置的 {sec}.{pid}",
            ))
    if not items:
        return True, p, [], "未找到 custom_providers"
    return True, p, items, None


def _scan_ccswitch_db(home: Path) -> tuple[bool, Path, list[dict], str | None]:
    p = home / ".cc-switch" / "cc-switch.db"
    if not p.is_file():
        return False, p, [], None
    try:
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro&immutable=1", uri=True)
    except Exception as e:  # noqa: BLE001
        return True, p, [], f"打开失败: {e}"
    items: list[dict] = []
    try:
        rows = con.execute(
            "select id, app_type, name, settings_config, provider_type, is_current from providers"
        ).fetchall()
    except Exception as e:  # noqa: BLE001
        con.close()
        return True, p, [], f"读取失败: {e}"
    for rid, app_type, name, settings_config, provider_type, is_current in rows:
        app_type = str(app_type or "")
        if app_type == "gemini":
            continue  # Gemini 原生 API 暂不支持（非 chat/completions 面）
        try:
            blob = json.loads(settings_config) if isinstance(settings_config, str) else settings_config
        except Exception:  # noqa: BLE001
            blob = settings_config
        ex = _extract_from_blob(blob or {})
        base_url = ex["base_url"]
        if not base_url:
            continue
        protocol = "anthropic_messages" if (app_type == "claude" or _ANTHROPIC_HINT_RE.search(base_url)) \
            else "chat_completions"
        items.append(_mk(
            source="cc-switch", raw_id=f"{app_type}.{rid}",
            name=f"{name}（cc-switch）", origin=p, base_url=base_url,
            protocol=protocol, models=ex["models"], key=ex["key"],
            note=f"cc-switch 库 {app_type} · {provider_type or 'custom'}（实验性：随其版本可能变化）",
            current=bool(is_current),
        ))
    con.close()
    if not items:
        return True, p, [], "库中未找到可导入的供应商"
    return True, p, items, None


# ── 对外接口 ──────────────────────────────────────────────────────

def _scanners():
    """（source_id, 扫描函数）——顺序 = 稳定性顺序（工具文件优先，cc-switch 库其次）。"""
    return (
        ("claude-code", _scan_claude),
        ("codex", _scan_codex),
        ("hermes", _scan_hermes),
        ("cc-switch", _scan_ccswitch_db),
    )


def scan(home: Path | None = None) -> dict:
    """只读扫描全部来源。Returns: {ok, sources[], candidates[]}（候选不含明文 Key）。"""
    home = Path(home) if home else Path.home()
    sources: list[dict] = []
    cands: list[dict] = []
    for sid, fn in _scanners():
        try:
            found, path, items, err = fn(home)
        except Exception as e:  # noqa: BLE001 — 任何单源异常都降级为“该源不可用”
            sources.append({"id": sid, "label": SRC_LABELS.get(sid, sid), "found": False,
                            "path": "", "error": str(e)})
            continue
        sources.append({"id": sid, "label": SRC_LABELS.get(sid, sid), "found": found,
                        "path": str(path) if found else "", "error": err})
        cands.extend(items)

    # 去重（同一地址+协议只保留稳定来源的第一条）+ 与现有条目标记冲突
    seen: dict[tuple[str, str], str] = {}
    for c in cands:
        k = (_norm_url(c["base_url"]), c["protocol"])
        if k in seen:
            c["dup"] = True
            c["note"] = (c["note"] + "；" if c["note"] else "") + f"与「{seen[k]}」同地址，已折叠"
        else:
            seen[k] = c["name"]
    try:
        existing = {( _norm_url(p.get("base_url", "")), p.get("protocol", "")) for p in config_store.list_llm_providers()}
    except Exception:  # noqa: BLE001
        existing = set()
    for c in cands:
        if (_norm_url(c["base_url"]), c["protocol"]) in existing:
            c["conflict"] = True
            c["note"] = (c["note"] + "；" if c["note"] else "") + "已存在相同地址的供应商"
    cands.sort(key=lambda c: (SRC_ORDER.index(c["source"]) if c["source"] in SRC_ORDER else 9, c["name"]))
    return {"ok": True, "sources": sources, "candidates": [_public(c) for c in cands]}


def apply(ids: list[str], home: Path | None = None) -> dict:
    """把选中的候选导入为 v2 供应商（Key 落 DPAPI 分槽；冲突条目跳过）。"""
    want = {str(i).strip() for i in (ids or []) if str(i).strip()}
    if not want:
        return {"ok": False, "error": "未选择任何条目"}
    result = scan(home)
    picked = [c for c in result["candidates"] if c["id"] in want]
    if not picked:
        return {"ok": False, "error": "所选条目已失效，请重新扫描"}
    # 需要内部 _key：重扫一次取原始候选
    home = Path(home) if home else Path.home()
    raw: dict[str, dict] = {}
    for _sid, fn in _scanners():
        try:
            _, _, items, _ = fn(home)
        except Exception:  # noqa: BLE001
            continue
        for c in items:
            raw.setdefault(c["id"], c)
    added: list[str] = []
    skipped: list[dict] = []
    for c in picked:
        if c.get("conflict"):
            skipped.append({"id": c["id"], "name": c["name"], "reason": "已存在相同地址的供应商"})
            continue
        src = raw.get(c["id"])
        if not src:
            skipped.append({"id": c["id"], "name": c["name"], "reason": "来源已不可读"})
            continue
        profile = {
            "id": config_store._slugify_provider_id(c["name"]) or "imported",
            "name": c["name"],
            "source": "custom",
            "protocol": c["protocol"],
            "base_url": c["base_url"],
            # 当前模型 = 该工具配置里的主模型（提取顺序 ANTHROPIC_MODEL 在前）
            "model": (c["models"][0] if c["models"] else ""),
            "models": c["models"],
            "model_windows": c.get("model_windows") or {},
        }
        try:
            config_store.upsert_llm_provider(profile, api_key=(src.get("_key") or None))
        except Exception as e:  # noqa: BLE001 — 单条失败不影响其余
            skipped.append({"id": c["id"], "name": c["name"], "reason": str(e)})
            continue
        added.append(c["name"])
    return {"ok": True, "added": added, "skipped": skipped}
