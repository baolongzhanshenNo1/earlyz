"""跟随 cc-switch（M7）——实时读取 cc-switch 里「当前供应商」，供早睡直接使用。

用户价值：在 cc-switch 里配一次 Key，早睡跟着用；Key 不复制进早睡、不上传。

设计边界（隐私）：
- **只读**：cc-switch 库以 ``mode=ro&immutable=1`` 打开，从不写入、不加锁占用；
- **不留存**：解析出的 Key 只在内存中使用——不写早睡配置、不进日志、不进导出；
- **不出网**：本模块只做本机文件读取与解析，没有任何网络调用；
- **失败也不打扰**：任何异常都归一成面向用户的中文说明（供 UI 直接展示）。

槽位支持：
- ``claude`` → Anthropic Messages 协议（``env.ANTHROPIC_BASE_URL`` / ``ANTHROPIC_AUTH_TOKEN``）；
- ``codex``  → OpenAI 兼容协议（``auth.OPENAI_API_KEY`` + ``config`` TOML 的 ``[model_providers.*]``）；
- ``gemini`` → 不支持（Gemini 原生协议，早睡引擎未实现）；
- ``hermes`` → 暂不支持（其库中 Key 以环境变量名引用，需走「导入」一次性搬家）。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from model_marker import split_model_marker

SLOTS: tuple[str, ...] = ("claude", "codex")
SLOT_LABELS = {"claude": "Claude 槽", "codex": "Codex 槽"}
SLOT_PROTOCOLS = {"claude": "anthropic_messages", "codex": "chat_completions"}
UNSUPPORTED_SLOTS = {"gemini": "Gemini 槽（原生协议，早睡引擎未支持）",
                     "hermes": "Hermes 槽（Key 以环境变量名引用，请用「导入既有配置」一次性搬家）"}

DB_REL = Path(".cc-switch") / "cc-switch.db"
_SUFFIX_RE = re.compile(r"\[[^\]]*\]\s*$")  # cc-switch 的模型名标记（如 deepseek-x[1m]）


def db_path(home: Path | None = None) -> Path:
    return (Path(home) if home else Path.home()) / DB_REL


def _clean_model(m: str) -> str:
    """剥掉 cc-switch 的显示标记（``[1m]`` 等）——直连供应商时不接受这种后缀。"""
    return _SUFFIX_RE.sub("", (m or "").strip()).strip()


def _model_window(m: str) -> int | None:
    """``deepseek-flash[1M]`` → 1000000（cc-switch 的 ``[1M]`` 是「上下文改成 1M」，不是另一个模型）。"""
    return split_model_marker(m)[1]


def _err(msg: str, hint: str = "") -> dict:
    return {"ok": False, "error": msg, "hint": hint}


def _open_ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro&immutable=1", uri=True)


def _rows(home: Path | None) -> tuple[bool, str, list[tuple[str, str, str]]]:
    """读 cc-switch 库。Returns: (可用, 说明, [(app_type, name, settings_config)])。"""
    p = db_path(home)
    if not p.is_file():
        return False, str(p), []
    try:
        con = _open_ro(p)
    except Exception as e:  # noqa: BLE001
        return False, str(p), [("__error__", str(e), "")]
    try:
        cur = con.execute("select app_type, name, settings_config from providers where is_current = 1")
        out = [(str(a or ""), str(n or ""), str(s or "")) for a, n, s in cur.fetchall()]
        return True, str(p), out
    except Exception as e:  # noqa: BLE001
        return False, str(p), [("__error__", str(e), "")]
    finally:
        con.close()


def _blob(raw: str) -> dict:
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


# ── 各槽位解析 ────────────────────────────────────────────────────


def _parse_claude(name: str, raw: str) -> dict:
    env = _blob(raw).get("env")
    env = env if isinstance(env, dict) else {}
    base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
    key = str(env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_KEY") or "").strip()
    model_raw = str(env.get("ANTHROPIC_MODEL") or env.get("ANTHROPIC_DEFAULT_SONNET_MODEL") or "")
    model = _clean_model(model_raw)
    extra_models = [_clean_model(str(env.get(k) or "")) for k in (
        "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL")]
    return {"name": name, "base_url": base_url, "key": key, "model": model,
            "models": [m for m in dict.fromkeys([model, *extra_models]) if m],
            "model_window": _model_window(model_raw),
            "protocol": "anthropic_messages"}


def _parse_codex(name: str, raw: str) -> dict:
    blob = _blob(raw)
    auth = blob.get("auth") if isinstance(blob.get("auth"), dict) else {}
    key = str(auth.get("OPENAI_API_KEY") or auth.get("api_key") or "").strip()
    cfg_text = str(blob.get("config") or "")
    base_url, model, wire = "", "", "chat"
    if cfg_text.strip():
        try:
            import tomllib
            doc = tomllib.loads(cfg_text)
            model = _clean_model(str(doc.get("model") or ""))
            cur = str(doc.get("model_provider") or "")
            provs = doc.get("model_providers") if isinstance(doc.get("model_providers"), dict) else {}
            spec = provs.get(cur) if cur else None
            if not isinstance(spec, dict) and provs:
                spec = next((v for v in provs.values() if isinstance(v, dict)), None)
            if isinstance(spec, dict):
                base_url = str(spec.get("base_url") or "").strip().rstrip("/")
                wire = str(spec.get("wire_api") or "chat").lower()
        except Exception:  # noqa: BLE001 — TOML 坏了不影响其它判定
            pass
    note = None
    if wire == "responses":
        note = "该供应商在 Codex 走 Responses API；早睡按 chat/completions 尝试"
    return {"name": name, "base_url": base_url, "key": key, "model": model,
            "models": [model] if model else [], "protocol": "chat_completions", "note": note}


_PARSERS = {"claude": _parse_claude, "codex": _parse_codex}


# ── 配置文件兜底（当库不可用/该槽位为空时，读 cc-switch 写出的工具配置）──


def _fallback_from_files(slot: str, home: Path | None) -> dict | None:
    """读工具侧配置做兜底（复用 import_cc 的扫描器）。Returns: dict|None。"""
    try:
        import import_cc
        h = Path(home) if home else Path.home()
        found, _path, items, _err = (import_cc._scan_claude(h) if slot == "claude"
                                     else import_cc._scan_codex(h))
        if not found or not items:
            return None
        cur = next((c for c in items if c.get("current")), items[0])
        return {"name": cur.get("name") or SLOT_LABELS.get(slot, slot),
                "base_url": cur.get("base_url", ""), "key": cur.get("_key", ""),
                "model": _clean_model((cur.get("models") or [""])[0]),
                "models": [_clean_model(m) for m in (cur.get("models") or []) if m],
                "protocol": cur.get("protocol") or SLOT_PROTOCOLS.get(slot, "chat_completions"),
                "note": cur.get("note")}
    except Exception:  # noqa: BLE001
        return None


# ── 对外接口 ──────────────────────────────────────────────────────


def resolve(slot: str, home: Path | None = None) -> dict:
    """解析某槽位的当前供应商。Returns: {ok, slot, slot_label, name, base_url, protocol, model, models, key, via, note} 或 {ok:False, error, hint}。

    ``key`` 仅存在于返回值的这一份内存副本里——调用方不得落盘/记日志。
    """
    slot = str(slot or "").strip().lower()
    if slot in UNSUPPORTED_SLOTS:
        return _err(f"暂不支持跟随「{UNSUPPORTED_SLOTS[slot]}」", "可以改用「导入既有配置」把该槽位的供应商搬进早睡")
    if slot not in SLOTS:
        return _err("请选择要跟随的槽位", "支持：Claude 槽 / Codex 槽")

    usable, path, rows = _rows(home)
    db_err = next((r[1] for r in rows if r[0] == "__error__"), "")
    rows = [r for r in rows if r[0] != "__error__"]

    row = next((r for r in rows if r[0] == slot), None)
    via = "db"
    parsed: dict | None = None
    if row is not None:
        parsed = _PARSERS[slot](row[1] or SLOT_LABELS[slot], row[2])
    if parsed is None or not parsed.get("base_url"):
        fb = _fallback_from_files(slot, home)
        if fb:
            parsed, via = fb, "config-file"

    if parsed is None:
        if not usable and db_err:
            return _err(f"读取 cc-switch 数据失败：{db_err}", "确认 cc-switch 已安装并至少添加过一个供应商")
        if usable:
            # 库没问题，只是这个槽位还没配「当前供应商」
            return _err(f"cc-switch 的「{SLOT_LABELS.get(slot, slot)}」还没有当前供应商",
                        "请在 cc-switch 里给这个槽位添加并选中一个供应商")
        return _err(
            f"没有找到 cc-switch 的数据（{path}）",
            "请先安装 cc-switch 并在「%s」里添加、选中一个供应商" % SLOT_LABELS.get(slot, slot))
    if not parsed.get("base_url"):
        return _err(f"cc-switch「{SLOT_LABELS.get(slot, slot)}」的当前供应商缺少接口地址",
                    "请在 cc-switch 里检查该条供应商的配置")
    if not parsed.get("key") and not _looks_local(parsed.get("base_url", "")):
        return _err(f"cc-switch「{SLOT_LABELS.get(slot, slot)}」的当前供应商没有可读取的 Key",
                    "请在 cc-switch 里补全该条供应商的 Key")

    out = {
        "ok": True,
        "slot": slot,
        "slot_label": SLOT_LABELS.get(slot, slot),
        "name": parsed.get("name") or SLOT_LABELS.get(slot, slot),
        "base_url": parsed["base_url"],
        "protocol": parsed.get("protocol") or SLOT_PROTOCOLS.get(slot, "chat_completions"),
        "model": parsed.get("model") or "",
        "models": [m for m in (parsed.get("models") or []) if m],
        "model_window": parsed.get("model_window"),
        "key": parsed.get("key") or "",
        "via": via,
        "note": parsed.get("note"),
    }
    return out


def _looks_local(url: str) -> bool:
    """本机/局域网地址（路由形态）允许无 Key。"""
    try:
        import config_store
        return config_store.is_local_base_url(url)
    except Exception:  # noqa: BLE001
        return bool(re.match(r"^https?://(127\.|localhost|192\.168\.|10\.|::1)", url or "", re.I))


def preview(slot: str, home: Path | None = None) -> dict:
    """同 resolve，但不含 Key（供 UI 展示）：key → has_key。"""
    r = resolve(slot, home)
    if not r.get("ok"):
        return {"ok": False, "slot": slot, "error": r.get("error", ""), "hint": r.get("hint", "")}
    return {k: v for k, v in r.items() if k != "key"} | {"has_key": bool(r.get("key"))}


def slot_state(home: Path | None = None) -> dict:
    """两个槽位的可用状态（供设置页展示）。不含任何 Key。"""
    p = db_path(home)
    state = {"installed": p.is_file(), "path": str(p),
             "slots": {s: preview(s, home) for s in SLOTS}}
    return state
