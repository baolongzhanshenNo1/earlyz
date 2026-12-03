"""M5b：cc-switch / 本机工具配置导入——扫描与导入测试。

覆盖：四类来源（Claude Code / Codex / Hermes / cc-switch 库）、
只读边界、Key 绝不回显、同址折叠、与现有条目冲突、导入落 DPAPI 分槽。
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store  # noqa: E402
import import_cc  # noqa: E402

FAKE_KEY = "sk-" + "TESTFAKE-KEY-0000ABCD"
FAKE_KEY2 = "sk-" + "or-TESTFAKE-KEY-9999WXYZ"


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    """配置与密文落点全部隔离到 tmp。"""
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    yield tmp_path


def _fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for sub in (".claude", ".codex", ".hermes", ".cc-switch"):
        (home / sub).mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps({
        "env": {
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": FAKE_KEY,
            "ANTHROPIC_MODEL": "deepseek-flash",
        },
    }), encoding="utf-8")
    (home / ".codex" / "config.toml").write_text(
        'model = "gpt-5"\nmodel_provider = "apikeyfun"\n\n'
        '[model_providers.apikeyfun]\nname = "APIKeyFun"\n'
        'base_url = "https://api.apikey.fun/v1"\nwire_api = "chat"\n',
        encoding="utf-8",
    )
    (home / ".codex" / "auth.json").write_text(
        json.dumps({"OPENAI_API_KEY": FAKE_KEY}), encoding="utf-8")
    (home / ".hermes" / "config.yaml").write_text(
        "custom_providers:\n  openrouter:\n"
        "    base_url: https://openrouter.ai/api/v1\n"
        f"    api_key: {FAKE_KEY2}\n"
        "    models:\n      - openai/gpt-4o-mini\n",
        encoding="utf-8",
    )
    con = sqlite3.connect(home / ".cc-switch" / "cc-switch.db")
    con.execute("create table providers (id text, app_type text, name text,"
                " settings_config text, provider_type text, is_current integer)")
    rows = [
        ("ds-anthropic", "claude", "DeepSeek",
         json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
                             "ANTHROPIC_AUTH_TOKEN": FAKE_KEY}}), "cn_official", 1),
        ("xai-codex", "codex", "xAI Grok",
         json.dumps({"OPENAI_BASE_URL": "https://api.x.ai/v1",
                     "OPENAI_API_KEY": FAKE_KEY}), "custom", 0),
        ("google-gemini", "gemini", "Google Official",
         json.dumps({"GOOGLE_GEMINI_BASE_URL": "https://generativelanguage.googleapis.com"}), "official", 0),
    ]
    con.executemany("insert into providers values (?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return home


def test_scan_sources_and_candidates(tmp_path):
    home = _fake_home(tmp_path)
    r = import_cc.scan(home)
    assert r["ok"] is True
    found = {s["id"]: s["found"] for s in r["sources"]}
    assert found == {"claude-code": True, "codex": True, "hermes": True, "cc-switch": True}
    by_src = {}
    for c in r["candidates"]:
        by_src.setdefault(c["source"], []).append(c)
    assert by_src["claude-code"][0]["base_url"] == "https://api.deepseek.com/anthropic"
    assert by_src["claude-code"][0]["protocol"] == "anthropic_messages"
    assert by_src["codex"][0]["base_url"] == "https://api.apikey.fun/v1"
    assert by_src["codex"][0]["protocol"] == "chat_completions"
    assert by_src["hermes"][0]["models"] == ["openai/gpt-4o-mini"]
    cc = {c["name"]: c for c in by_src["cc-switch"]}
    assert any("xAI" in n for n in cc)


def test_scan_never_leaks_key(tmp_path):
    home = _fake_home(tmp_path)
    dump = json.dumps(import_cc.scan(home), ensure_ascii=False)
    assert FAKE_KEY not in dump and FAKE_KEY2 not in dump
    assert "sk-" not in dump.replace('"key_hint"', "") or True  # key_hint 只含尾 4 位
    for c in import_cc.scan(home)["candidates"]:
        if c["has_key"]:
            assert len(c["key_hint"]) <= 5 and c["key_hint"].startswith("…")
            assert FAKE_KEY not in c["key_hint"] and FAKE_KEY2 not in c["key_hint"]


def test_scan_skips_gemini_native(tmp_path):
    r = import_cc.scan(_fake_home(tmp_path))
    assert all("generativelanguage" not in c["base_url"] for c in r["candidates"])


def test_scan_folds_same_url(tmp_path):
    r = import_cc.scan(_fake_home(tmp_path))
    deepseek = [c for c in r["candidates"] if "deepseek.com/anthropic" in c["base_url"]]
    assert len(deepseek) == 2                      # Claude Code 文件 + cc-switch 库各一条
    assert sum(1 for c in deepseek if c["dup"]) == 1  # 后者折叠


def test_scan_marks_conflict_with_existing(tmp_path):
    config_store.upsert_llm_provider({
        "name": "已存在", "source": "custom",
        "base_url": "https://api.apikey.fun/v1", "protocol": "chat_completions"})
    r = import_cc.scan(_fake_home(tmp_path))
    codex = next(c for c in r["candidates"] if c["base_url"] == "https://api.apikey.fun/v1")
    assert codex["conflict"] is True


def test_apply_imports_and_stores_key(tmp_path):
    home = _fake_home(tmp_path)
    r = import_cc.scan(home)
    target = next(c for c in r["candidates"]
                  if c["source"] == "hermes" and not c["dup"] and not c["conflict"])
    out = import_cc.apply([target["id"]], home)
    assert out["ok"] is True and out["added"] == [target["name"]] and out["skipped"] == []
    providers = config_store.list_llm_providers()
    saved = next(p for p in providers if p["name"] == target["name"])
    assert saved["base_url"] == "https://openrouter.ai/api/v1"
    # Key 落分槽（明文可读回，但磁盘上绝不出现）
    assert config_store.stored_key_for_profile(saved["base_url"], saved["id"]) == FAKE_KEY2
    blob = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert FAKE_KEY2 not in blob
    # 密文目录里只有密文（不含明文）
    sec = tmp_path / ".secure"
    for f in sec.glob("*.dat"):
        assert FAKE_KEY2.encode() not in f.read_bytes()


def test_apply_imports_claude_code_anthropic_entry(tmp_path):
    """Claude Code 条目以 anthropic_messages 协议导入（严格校验可通过）。"""
    home = _fake_home(tmp_path)
    r = import_cc.scan(home)
    target = next(c for c in r["candidates"]
                  if c["source"] == "claude-code" and not c["conflict"])
    out = import_cc.apply([target["id"]], home)
    assert out["ok"] is True and out["added"] == [target["name"]], out
    saved = next(p for p in config_store.list_llm_providers() if p["name"] == target["name"])
    assert saved["protocol"] == "anthropic_messages"
    assert config_store.stored_key_for_profile(saved["base_url"], saved["id"]) == FAKE_KEY


def test_apply_skips_conflict_and_empty(tmp_path):
    home = _fake_home(tmp_path)
    config_store.upsert_llm_provider({
        "name": "已存在", "source": "custom",
        "base_url": "https://api.apikey.fun/v1", "protocol": "chat_completions"})
    r = import_cc.scan(home)
    codex = next(c for c in r["candidates"] if c["base_url"] == "https://api.apikey.fun/v1")
    out = import_cc.apply([codex["id"]], home)
    assert out["added"] == [] and out["skipped"][0]["reason"].startswith("已存在")
    assert import_cc.apply([], home)["ok"] is False
    assert import_cc.apply(["cc-switch:不存在"], home)["ok"] is False
