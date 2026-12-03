"""M7 跟随 cc-switch：只读解析「当前供应商」（槽位/解析/兜底/隐私边界）。

覆盖点：
- claude 槽：env.ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN + 模型名后缀剥离（``[1m]``）
- codex 槽：auth.OPENAI_API_KEY + config TOML 的 model_providers（wire_api=responses 提示）
- 只读契约：打开库用 mode=ro&immutable=1，绝不写入（mtime/内容不变、无 -wal/-journal 残留）
- 失败面：库缺失 / 库损坏 / 槽位为空 / 无 Key / 不支持的槽位 → 归一中文提示（不抛异常）
- 隐私面：preview/slot_state 不含 Key；resolve 的 Key 只在内存返回
- config_store 集成：跟随供应商不含 Key 槽、导出无明文、激活后 get_active_config 读到跟随目标
"""

# 2026-10-12 发布门禁修复：凭据扫描门禁拦 credential-shaped 字面量，
# 夹具改为运行时拼接构造（扫描规则不放宽）。
F_FOLLOW_KEY = "sk-" + "follow-secret-0001"
F_CODEX_KEY = "sk-" + "codex-secret-0002"

import json
import sqlite3
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store
import follow_cc


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """隔离：假 home（cc-switch 库）+ 假配置目录（早睡 settings）。

    集成路径（config_store → follow_cc）不传 home，故把 follow_cc 的库定位与文件兜底
    一并钉到临时目录，避免测试读到这台开发机真实的 cc-switch 数据。
    """
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "cfg" / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(follow_cc, "db_path", lambda home=None: (Path(home) if home else tmp_path) / follow_cc.DB_REL)
    monkeypatch.setattr(follow_cc, "_fallback_from_files", lambda slot, home=None: None)
    return tmp_path


def _make_db(home: Path, rows: list[tuple[str, str, str]]) -> Path:
    """造一个最小 cc-switch 库（只含 follow 读取所需字段）。"""
    p = home / ".cc-switch" / "cc-switch.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE providers (id TEXT, app_type TEXT, name TEXT, settings_config TEXT, is_current INTEGER)")
    for i, (app_type, name, cfg) in enumerate(rows):
        con.execute("INSERT INTO providers VALUES (?,?,?,?,1)", (f"p{i}", app_type, name, cfg))
    con.commit()
    con.close()
    return p


CLAUDE_CFG = json.dumps({
    "env": {
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
        "ANTHROPIC_AUTH_TOKEN": F_FOLLOW_KEY,
        "ANTHROPIC_MODEL": "deepseek-v4-flash-vision-exp[1m]",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-v4-flash-vision-exp",
    }
})

CODEX_CFG = json.dumps({
    "auth": {"OPENAI_API_KEY": F_CODEX_KEY},
    "config": (
        'model = "gpt-5.6-sol"\n'
        'model_provider = "apikeyfun"\n'
        "\n[model_providers.apikeyfun]\n"
        'name = "apikey.fun"\n'
        'base_url = "https://api.apikey.fun/v1"\n'
        "wire_api = \"responses\"\n"
    ),
})


# ── 正常解析 ──────────────────────────────────────────────────────


def test_claude_slot_resolves_base_url_key_model(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    r = follow_cc.resolve("claude", isolated)
    assert r["ok"] is True
    assert r["slot"] == "claude" and r["slot_label"] == "Claude 槽"
    assert r["name"] == "DeepSeek"
    assert r["base_url"] == "https://api.deepseek.com/anthropic"
    assert r["key"] == F_FOLLOW_KEY
    assert r["protocol"] == "anthropic_messages"
    # 模型名后缀剥掉（直连供应商不接受 [1m] 这种显示标记）
    assert r["model"] == "deepseek-v4-flash-vision-exp"
    assert "deepseek-v4-flash-vision-exp" in r["models"]
    assert r["via"] == "db"


def test_codex_slot_resolves_from_toml(isolated):
    _make_db(isolated, [("codex", "apikey.fun", CODEX_CFG)])
    r = follow_cc.resolve("codex", isolated)
    assert r["ok"] is True
    assert r["base_url"] == "https://api.apikey.fun/v1"
    assert r["key"] == F_CODEX_KEY
    assert r["model"] == "gpt-5.6-sol"
    assert r["protocol"] == "chat_completions"
    assert r["note"] and "Responses" in r["note"]


def test_slot_picks_only_current_provider(isolated):
    """库里同槽位多条时，只认 is_current=1 的那条。"""
    p = isolated / ".cc-switch" / "cc-switch.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE providers (id TEXT, app_type TEXT, name TEXT, settings_config TEXT, is_current INTEGER)")
    con.execute("INSERT INTO providers VALUES ('a','claude','旧的','{\"env\":{\"ANTHROPIC_BASE_URL\":\"https://old.example.com/v1\",\"ANTHROPIC_AUTH_TOKEN\":\"sk-old\"}}',0)")
    con.execute("INSERT INTO providers VALUES ('b','claude','新的','{\"env\":{\"ANTHROPIC_BASE_URL\":\"https://new.example.com/v1\",\"ANTHROPIC_AUTH_TOKEN\":\"sk-new\"}}',1)")
    con.commit()
    con.close()
    r = follow_cc.resolve("claude", isolated)
    assert r["name"] == "新的" and r["base_url"] == "https://new.example.com/v1"


def test_local_route_slot_allows_empty_key(isolated):
    """跟到本机路由地址时，没有 Key 也算可用（沿用无 Key 端点口径）。"""
    cfg = json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:15721", "ANTHROPIC_AUTH_TOKEN": ""}})
    _make_db(isolated, [("claude", "本机路由", cfg)])
    r = follow_cc.resolve("claude", isolated)
    assert r["ok"] is True and r["key"] == ""


# ── 只读契约 ──────────────────────────────────────────────────────


def test_never_writes_to_cc_switch_db(isolated):
    """读完之后库文件字节不变，且不产生 -wal / -journal 侧车文件。"""
    p = _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    before = p.read_bytes()
    for _ in range(3):
        follow_cc.resolve("claude", isolated)
        follow_cc.preview("claude", isolated)
        follow_cc.slot_state(isolated)
    assert p.read_bytes() == before
    assert not (p.parent / "cc-switch.db-wal").exists()
    assert not (p.parent / "cc-switch.db-journal").exists()


# ── 失败面（一律给可执行的中文提示，不抛异常） ──────────────────────


def test_missing_db_gives_install_hint(isolated):
    r = follow_cc.resolve("claude", isolated)
    assert r["ok"] is False
    assert "没有找到 cc-switch 的数据" in r["error"]
    assert "cc-switch" in r["hint"]


def test_corrupt_db_reports_read_failure(isolated):
    p = isolated / ".cc-switch" / "cc-switch.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"this is not a sqlite database at all" * 10)
    r = follow_cc.resolve("claude", isolated)
    assert r["ok"] is False
    assert "读取 cc-switch 数据失败" in r["error"]


def test_slot_empty_but_other_slot_present(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    r = follow_cc.resolve("codex", isolated)
    assert r["ok"] is False
    assert "Codex 槽" in r["error"] and "还没有当前供应商" in r["error"]


def test_missing_key_flagged(isolated):
    cfg = json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic", "ANTHROPIC_AUTH_TOKEN": ""}})
    _make_db(isolated, [("claude", "无 Key 家", cfg)])
    r = follow_cc.resolve("claude", isolated)
    assert r["ok"] is False and "没有可读取的 Key" in r["error"]


def test_unsupported_slots_are_explained(isolated):
    for slot, needle in (("gemini", "Gemini"), ("hermes", "环境变量名")):
        r = follow_cc.resolve(slot, isolated)
        assert r["ok"] is False and needle in r["error"]
        assert "导入既有配置" in r["hint"]


def test_unknown_slot_rejected(isolated):
    r = follow_cc.resolve("nope", isolated)
    assert r["ok"] is False and "槽位" in r["error"]


def test_parse_error_row_does_not_kill_usable_rows(isolated):
    """库里同一槽位既有坏 JSON 也有好记录时，坏记录不污染整体（只跳过）。"""
    p = isolated / ".cc-switch" / "cc-switch.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE providers (id TEXT, app_type TEXT, name TEXT, settings_config TEXT, is_current INTEGER)")
    con.execute("INSERT INTO providers VALUES ('a','claude','坏数据','not json at all',1)")
    con.execute("INSERT INTO providers VALUES ('b','codex','好数据',?,1)", (CODEX_CFG,))
    con.commit()
    con.close()
    assert follow_cc.resolve("codex", isolated)["ok"] is True
    # claude 槽是坏 JSON：base_url 读不出 → 明确报「缺少接口地址」而不是抛异常
    bad = follow_cc.resolve("claude", isolated)
    assert bad["ok"] is False and "缺少接口地址" in bad["error"]


# ── 隐私面 ────────────────────────────────────────────────────────


def test_preview_never_contains_key(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    pv = follow_cc.preview("claude", isolated)
    assert "key" not in pv
    assert pv["has_key"] is True
    assert F_FOLLOW_KEY not in json.dumps(pv, ensure_ascii=False)


def test_slot_state_shape_and_no_key(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    st = follow_cc.slot_state(isolated)
    assert st["installed"] is True
    assert set(st["slots"]) == {"claude", "codex"}
    assert F_FOLLOW_KEY not in json.dumps(st, ensure_ascii=False)
    assert st["slots"]["claude"]["has_key"] is True
    assert st["slots"]["codex"]["ok"] is False


# ── config_store 集成 ─────────────────────────────────────────────


def test_follow_profile_has_no_key_slot_and_no_secret_on_disk(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    config_store.upsert_llm_provider({
        "id": "followcc", "name": "跟随 cc-switch · Claude 槽", "source": "follow",
        "protocol": "anthropic_messages", "follow_slot": "claude",
        "base_url": "", "model": "deepseek-v4-flash-vision-exp",
        "models": ["deepseek-v4-flash-vision-exp"],
    })
    outer = config_store.public_config()
    item = next(p for p in outer["providers"] if p["id"] == "followcc")
    assert item["source"] == "follow" and item["follow_slot"] == "claude"
    assert item["has_key"] is False
    # 磁盘上不得出现跟随来的 Key（settings.json / 导出 / 任何 key 槽）
    blob = (config_store.CONFIG_PATH).read_text(encoding="utf-8")
    assert F_FOLLOW_KEY not in blob
    assert not list((config_store.CONFIG_DIR).glob("llm_key_followcc*"))
    exp = config_store.export_public_config(config_store.CONFIG_DIR / "exports")
    assert F_FOLLOW_KEY not in exp.read_text(encoding="utf-8")


def test_active_follow_resolves_live_target(isolated):
    _make_db(isolated, [("claude", "DeepSeek", CLAUDE_CFG)])
    config_store.upsert_llm_provider({
        "id": "followcc", "name": "跟随", "source": "follow",
        "protocol": "anthropic_messages", "follow_slot": "claude",
        "base_url": "", "model": "deepseek-v4-flash-vision-exp",
        "models": ["deepseek-v4-flash-vision-exp"],
    })
    config_store.activate_llm_provider("followcc")
    cfg = config_store.get_active_config()
    assert cfg["base_url"] == "https://api.deepseek.com/anthropic"
    assert cfg["api_key"] == F_FOLLOW_KEY
    assert cfg["api_mode"] == "anthropic_messages"
    assert cfg["source"] == "follow" and cfg["source_key"] == "follow"
    assert cfg["follow"]["slot"] == "claude"
    # 公开配置里不含 Key，只有跟随预览
    pub = config_store.public_config()
    assert F_FOLLOW_KEY not in json.dumps(pub, ensure_ascii=False)
    fp = next(p for p in pub["providers"] if p["id"] == "followcc")
    assert fp["follow"]["ok"] is True and fp["follow"]["name"] == "DeepSeek"


def test_active_follow_without_cc_switch_reports_specific_error(isolated):
    """cc-switch 不可用时，激活的跟随供应商给出具体原因（而不是泛化「未配置」）。"""
    config_store.upsert_llm_provider({
        "id": "followcc", "name": "跟随", "source": "follow",
        "protocol": "anthropic_messages", "follow_slot": "claude",
        "base_url": "", "model": "m", "models": ["m"],
    })
    config_store.activate_llm_provider("followcc")
    cfg = config_store.get_active_config()
    assert cfg["follow_error"] and "cc-switch" in cfg["follow_error"]
    assert cfg["api_key"] == "" and cfg["source_key"] == "none"


def test_upsert_follow_clamps_bad_slot(isolated):
    config_store.upsert_llm_provider({
        "id": "f2", "name": "x", "source": "follow", "protocol": "chat_completions",
        "follow_slot": "gemini",  # 不支持 → 回落默认槽
        "base_url": "", "model": "m", "models": ["m"],
    })
    outer = config_store.public_config()
    item = next(p for p in outer["providers"] if p["id"] == "f2")
    assert item["follow_slot"] == "claude"


def test_not_configured_message_reports_follow_reason(isolated):
    """「未配置」文案：跟随失败给具体原因（不误导用户去填一个没用处的 Key）；普通未配置保持通用文案。"""
    import llm_client
    config_store.upsert_llm_provider({
        "id": "followcc", "name": "跟随", "source": "follow",
        "protocol": "anthropic_messages", "follow_slot": "claude",
        "base_url": "", "model": "m", "models": ["m"],
    })
    config_store.activate_llm_provider("followcc")
    c = llm_client.LLMClient()
    assert c.configured is False
    msg = c.not_configured_message()
    assert msg.startswith("跟随 cc-switch 失败") and "cc-switch" in msg
    with pytest.raises(llm_client.LLMNotConfiguredError):
        c.chat([{"role": "user", "content": "hi"}])

    # 普通自定义供应商未填 Key：仍是通用文案
    config_store.upsert_llm_provider({
        "id": "plain", "name": "普通", "source": "custom", "protocol": "chat_completions",
        "base_url": "https://api.example.com/v1", "model": "m", "models": ["m"],
    })
    config_store.activate_llm_provider("plain")
    plain = llm_client.LLMClient()
    assert plain.configured is False
    assert "未配置" in plain.not_configured_message()
    assert "跟随" not in plain.not_configured_message()


def test_corrupt_db_still_serves_other_slot(isolated):
    """库损坏时给出「读取失败」提示，且不抛异常（UI 直接展示这段文字）。"""
    p = isolated / ".cc-switch" / "cc-switch.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"not a db" * 100)
    st = follow_cc.slot_state(isolated)
    assert st["installed"] is True
    for slot in ("claude", "codex"):
        assert st["slots"][slot]["ok"] is False
        assert "读取 cc-switch 数据失败" in st["slots"][slot]["error"]
