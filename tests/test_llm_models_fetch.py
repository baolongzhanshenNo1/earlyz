"""模型列表拉取：候选地址推导 + Anthropic 端点回退到同一 Key 的 OpenAI 兼容兄弟端点。

用户场景（2026-10-11 反馈）：跟随 cc-switch 的 Claude 槽时，供应商的 Anthropic 端点
（如 ``https://api.deepseek.com/anthropic``）没有 /models，导致「只能手动输模型名，
拿不到这把 Key 的全部模型」。实际同一把 Key 的 OpenAI 兼容端点是有列表的——
所以按「去掉 /anthropic、/v1 后缀再补 /v1/models」推导候选，逐个试。
"""

import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store  # noqa: E402
import llm_client  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    yield tmp_path


# ── 候选推导（纯函数） ─────────────────────────────────────────────


def test_candidates_for_anthropic_endpoint_try_sibling_first_then_root():
    c = llm_client._models_url_candidates("https://api.deepseek.com/anthropic")
    assert c[0] == "https://api.deepseek.com/anthropic/v1/models"   # 先按原地址试
    assert "https://api.deepseek.com/v1/models" in c               # 兄弟端点
    assert "https://api.deepseek.com/models" in c
    assert c.index("https://api.deepseek.com/v1/models") < c.index("https://api.deepseek.com/models")


def test_candidates_for_plain_v1_base():
    c = llm_client._models_url_candidates("https://api.example.com/v1")
    assert c[0] == "https://api.example.com/v1/models"
    assert "https://api.example.com/models" in c


def test_candidates_dedupe_and_empty():
    assert llm_client._models_url_candidates("") == []
    assert llm_client._models_url_candidates("https://api.example.com/") == [
        "https://api.example.com/v1/models", "https://api.example.com/models"]


# ── 回退行为 ───────────────────────────────────────────────────────


def _fake_once(ok_urls: set[str], calls: list[str]):
    def fake(url: str, api_key: str) -> dict:
        calls.append(url)
        if url in ok_urls:
            return {"ok": True, "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
                    "count": 1, "via_url": url}
        return {"ok": False, "error": f"{url} 返回 HTTP 404"}
    return fake


def test_anthropic_slot_gets_models_from_sibling_endpoint(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(llm_client, "_fetch_models_once",
                        _fake_once({"https://api.deepseek.com/v1/models"}, calls))
    r = llm_client.fetch_models_for({
        "base_url": "https://api.deepseek.com/anthropic",
        "api_mode": "anthropic_messages", "api_key": "test-key",
    })
    assert r["ok"] is True and r["models"][0]["id"] == "deepseek-flash"
    assert r["via_url"] == "https://api.deepseek.com/v1/models"
    assert "api.deepseek.com/v1/models" in (r.get("note") or "")   # 告诉用户列表来自哪
    assert calls[0] == "https://api.deepseek.com/anthropic/v1/models"  # 先试原地址


def test_anthropic_slot_all_candidates_fail_gives_manual_hint(monkeypatch):
    monkeypatch.setattr(llm_client, "_fetch_models_once", _fake_once(set(), []))
    r = llm_client.fetch_models_for({
        "base_url": "https://api.deepseek.com/anthropic",
        "api_mode": "anthropic_messages", "api_key": "test-key",
    })
    assert r["ok"] is False and r["manual"] is True
    assert "手动填写" in r["error"]
    assert "HTTP 404" in r["error"]        # 保留底层原因，便于排查


def test_auth_failure_stops_iteration(monkeypatch):
    """401/403 是 Key 的问题，换地址也无用——立刻停下，不再试兄弟端点。"""
    calls: list[str] = []

    def fake(url: str, api_key: str) -> dict:
        calls.append(url)
        return {"ok": False, "auth_failed": True, "error": "鉴权失败（HTTP 401）"}

    monkeypatch.setattr(llm_client, "_fetch_models_once", fake)
    r = llm_client.fetch_models_for({
        "base_url": "https://api.deepseek.com/anthropic",
        "api_mode": "anthropic_messages", "api_key": "test-key",
    })
    assert r["ok"] is False and len(calls) == 1 and "鉴权失败" in r["error"]


def test_claude_official_still_manual(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(llm_client, "_fetch_models_once", _fake_once(set(), calls))
    r = llm_client.fetch_models_for({
        "base_url": "https://api.anthropic.com", "api_mode": "anthropic_messages", "api_key": "test-key",
    })
    assert r["ok"] is False and r["manual"] is True
    assert not calls          # 官方没有列表接口，连试都不试


def test_openai_compatible_unchanged(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(llm_client, "_fetch_models_once",
                        _fake_once({"https://api.example.com/v1/models"}, calls))
    r = llm_client.fetch_models_for({
        "base_url": "https://api.example.com/v1", "api_mode": "chat_completions", "api_key": "test-key",
    })
    assert r["ok"] is True and r["via_url"] == "https://api.example.com/v1/models"
    assert "note" not in r or not r["note"]      # 走自己的端点，不需要额外说明
