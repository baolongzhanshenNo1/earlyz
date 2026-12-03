"""模型名里的上下文标记（``deepseek-flash[1M]``）——解析、去重与全链路归一。

背景：cc-switch / Claude Code 的约定是「模型名后面加 ``[1M]`` = 把这个模型的上下文
窗口改成 1M」——**模型还是同一个模型**，不是两个模型，也不能把 ``[1M]`` 丢给供应商。

覆盖点：
- 解析：``[1M]`` / ``[1m]`` / ``[200K]`` / ``[128000]`` → (基础名, 窗口)；普通名与 ``[beta]`` 不动
- 去重：``a[1M]`` 与 ``a`` 是同一个模型（保序、窗口取最宽）
- 存储：config_store 读 / 写路径都剥标记，窗口落 ``model_windows``
- 导入：Claude Code 配置里多个键指向同一模型 → 候选只剩 1 个模型 + 1M 窗口
- 跟随：cc-switch 当前模型 ``deepseek-flash[1M]`` → 模型名干净 + ``model_window`` 供表单预填
- 请求兜底：LLMClient 遇到旧数据里的标记仍会剥掉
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
import follow_cc  # noqa: E402
import import_cc  # noqa: E402
from model_marker import normalize_models, split_model_marker, strip_any_marker  # noqa: E402

KEY = "sk-TES...ABCD"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "cfg" / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "cfg" / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    yield tmp_path


# ── 解析 ──────────────────────────────────────────────────────────


def test_split_common_markers():
    assert split_model_marker("deepseek-flash[1M]") == ("deepseek-flash", 1000000)
    assert split_model_marker("deepseek-flash[1m]") == ("deepseek-flash", 1000000)
    assert split_model_marker("qwen3-max[200k]") == ("qwen3-max", 200000)
    assert split_model_marker("glm-4.6[128000]") == ("glm-4.6", 128000)
    assert split_model_marker("  spaced[512K]  ") == ("spaced", 512000)


def test_split_leaves_plain_and_unknown_brackets():
    assert split_model_marker("deepseek-flash") == ("deepseek-flash", None)
    assert split_model_marker("gpt-4o[beta]") == ("gpt-4o[beta]", None)  # 非尺寸标记不当窗口
    assert split_model_marker("") == ("", None)
    assert split_model_marker("[1M]") == ("[1M]", None)  # 整名就是标记 → 不当模型名处理


def test_strip_any_marker_only_for_requests():
    assert strip_any_marker("deepseek-flash[1M]") == "deepseek-flash"
    assert strip_any_marker("gpt-4o[beta]") == "gpt-4o"  # 发请求前兜底：任何尾部方括号都剥
    assert strip_any_marker("plain") == "plain"


def test_normalize_models_dedupes_and_keeps_widest_window():
    models, windows = normalize_models([
        "deepseek-flash[1M]", "deepseek-flash", "deepseek-v4-pro", "deepseek-flash[128K]", "",
    ])
    assert models == ["deepseek-flash", "deepseek-v4-pro"]
    assert windows == {"deepseek-flash": 1000000}


# ── 存储归一（读 / 写两条路径） ────────────────────────────────────


def test_store_strips_marker_and_keeps_window(isolated):
    config_store.upsert_llm_provider({
        "id": "ds", "name": "DeepSeek", "source": "custom",
        "base_url": "https://api.deepseek.com/v1", "protocol": "chat_completions",
        "model": "deepseek-flash[1M]",
        "models": ["deepseek-flash[1M]", "deepseek-flash", "deepseek-v4-pro"],
    }, api_key=KEY)

    p = config_store.get_llm_provider("ds")
    assert p["model"] == "deepseek-flash"
    assert p["models"] == ["deepseek-flash", "deepseek-v4-pro"]  # 同一模型不重复出现
    assert p["model_windows"] == {"deepseek-flash": 1000000}


def test_store_normalizes_legacy_rows_on_read(isolated):
    """磁盘上手改/历史遗留的 ``[1M]`` 也要在读取时归一（下次保存落盘）。"""
    cfg = isolated / "cfg"
    (cfg / "settings.json").write_text(json.dumps({
        "revision": 1,
        "namespaces": {"llm": {"active": "ds", "providers": [{
            "id": "ds", "name": "DeepSeek", "source": "custom", "protocol": "chat_completions",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-flash[1M]", "models": ["deepseek-flash[1M]", "deepseek-flash"],
        }]}},
    }, ensure_ascii=False), encoding="utf-8")

    p = config_store.get_llm_provider("ds")
    assert p["model"] == "deepseek-flash"
    assert p["models"] == ["deepseek-flash"]
    assert p["model_windows"] == {"deepseek-flash": 1000000}
    assert "[1M]" not in json.dumps(config_store.list_llm_providers(), ensure_ascii=False)


# ── 导入（Claude Code 配置里 4 个键指向同一个模型） ──────────────


def test_import_dedupes_same_model_with_different_windows(isolated):
    home = isolated / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps({
        "env": {
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": KEY,
            "ANTHROPIC_MODEL": "deepseek-flash[1M]",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1M]",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1M]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
        },
    }, ensure_ascii=False), encoding="utf-8")

    cands = import_cc.scan(home)["candidates"]
    c = next(c for c in cands if c["source"] == "claude-code")
    assert c["models"] == ["deepseek-flash"]           # 一个模型，不是四个
    assert c["model_windows"] == {"deepseek-flash": 1000000}
    assert "[1M]" not in json.dumps(c, ensure_ascii=False)


def test_import_writes_window_into_profile(isolated):
    home = isolated / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps({
        "env": {
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": KEY,
            "ANTHROPIC_MODEL": "deepseek-flash[1M]",
        },
    }, ensure_ascii=False), encoding="utf-8")

    cid = next(c for c in import_cc.scan(home)["candidates"] if c["source"] == "claude-code")["id"]
    out = import_cc.apply([cid], home)
    assert out["ok"] is True and out["added"], out
    prof = config_store.list_llm_providers()[0]
    assert prof["model"] == "deepseek-flash"
    assert prof["model_windows"] == {"deepseek-flash": 1000000}


# ── 跟随（cc-switch 当前模型带标记） ─────────────────────────────


def test_follow_reports_window_for_prefill(isolated):
    db = isolated / ".cc-switch" / "cc-switch.db"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE providers (id TEXT, app_type TEXT, name TEXT, settings_config TEXT, is_current INTEGER)")
    con.execute("INSERT INTO providers VALUES (?,?,?,?,1)", ("p0", "claude", "DeepSeek", json.dumps({
        "env": {
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": KEY,
            "ANTHROPIC_MODEL": "deepseek-flash[1M]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
        },
    })))
    con.commit()
    con.close()

    r = follow_cc.resolve("claude", home=isolated)
    assert r["ok"] is True
    assert r["model"] == "deepseek-flash"          # 后缀剥掉：直连供应商不接受
    assert r["model_window"] == 1000000            # 但窗口信息要带上，表单可预填「1M」
    assert r["models"] == ["deepseek-flash"]       # 同一模型不重复
    prev = follow_cc.preview("claude", home=isolated)
    assert "[1M]" not in json.dumps(prev, ensure_ascii=False)
    assert KEY not in json.dumps(prev, ensure_ascii=False)


# ── 窗口真的生效（不是只存不改） ──────────────────────────────────


def test_active_config_carries_model_windows(isolated):
    config_store.upsert_llm_provider({
        "id": "ds", "name": "DeepSeek", "source": "custom",
        "base_url": "https://api.deepseek.com/v1", "protocol": "chat_completions",
        "model": "deepseek-flash[1M]", "models": ["deepseek-flash[1M]", "deepseek-flash"],
    }, api_key=KEY)
    config_store.activate_llm_provider("ds")

    ns = config_store.get_settings("llm")
    assert ns.get("model_windows") == {"deepseek-flash": 1000000}
    cfg = config_store.get_active_config()
    assert cfg["model"] == "deepseek-flash"
    assert cfg["model_windows"] == {"deepseek-flash": 1000000}


def test_history_budget_prefers_model_window():
    """对话历史预算按窗口缩放：该模型覆盖 > 供应商默认 > 128K 基准。"""
    from agent_loop import _history_budget_chars
    assert _history_budget_chars("deepseek-flash", {"model_windows": {"deepseek-flash": 1000000}}) == 1_875_000
    assert _history_budget_chars("x", {"context_window": 256000}) == 480_000
    assert _history_budget_chars("flash", {"context_window": 256000, "model_windows": {"flash": 1000000}}) == 1_875_000
    assert _history_budget_chars("deepseek-flash[1M]", {"model_windows": {"deepseek-flash": 1000000}}) == 1_875_000
    assert _history_budget_chars(None, {}) == 240_000


# ── 请求兜底（旧数据未保存时也不能把标记发给供应商） ──────────────


def test_llm_client_strips_marker():
    from llm_client import LLMClient
    c = LLMClient({"provider": "custom", "base_url": "https://api.deepseek.com/v1",
                   "model": "deepseek-flash[1M]", "api_key": KEY}, max_retries=1)
    assert c.model == "deepseek-flash"
