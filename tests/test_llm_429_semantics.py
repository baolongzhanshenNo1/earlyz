"""429 语义化与不可重试判定（2026-10-10 真机修复回归）。

真机场景：任务 Token 额度不足时，chat_stream 建立流阶段的 429 原始异常丢失服务器
detail → 引擎分类器认不出「额度不足」，重试 3 次后错报「服务器繁忙（请求过于频繁）」。
修复：chat_stream 归一化 HTTP 错误（保留 detail）+ 额度/轮数/阻断类不重试 + 分类器
终态分支直接给准确文案。
"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from llm_client import CloudLLMClient  # noqa: E402
import llm_runtime  # noqa: E402


def _http_error(code: int, detail: str) -> urllib.error.HTTPError:
    body = json.dumps({"detail": detail}).encode("utf-8")
    return urllib.error.HTTPError(
        "http://127.0.0.1:9/api/llm-proxy", code, "Too Many Requests", {}, io.BytesIO(body)
    )


def _client() -> CloudLLMClient:
    return CloudLLMClient("member-token", auth_base="http://127.0.0.1:9",
                          task_id="t1", device_fp="FP")


def test_is_terminal_llm_error_classification():
    assert llm_runtime.is_terminal_llm_error("HTTP 429: 任务或会员 Token 额度不足")
    assert llm_runtime.is_terminal_llm_error("HTTP 429: 单个任务最多运行 6 轮")
    assert llm_runtime.is_terminal_llm_error("HTTP 429: 异常高频请求已临时阻断")
    assert not llm_runtime.is_terminal_llm_error("HTTP 429: 每分钟请求次数已达上限")
    assert not llm_runtime.is_terminal_llm_error("timed out")


def test_agent_loop_busy_reply_delegates_to_runtime():
    from agent_loop import _busy_reply
    for err in ("HTTP 429: 任务或会员 Token 额度不足", "HTTP Error 429: Too Many Requests",
                "timed out after 120s"):
        assert _busy_reply(err) == llm_runtime.busy_reply(err)


def test_chat_stream_quota_429_normalized_without_retry(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=0, context=None):
        calls["n"] += 1
        raise _http_error(429, "任务或会员 Token 额度不足")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as ei:
        list(_client().chat_stream([{"role": "user", "content": "x"}]))
    assert "Token 额度不足" in str(ei.value)
    assert calls["n"] == 1  # 额度类不重试


def test_chat_stream_rate_429_retries_then_raises_normalized(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=0, context=None):
        calls["n"] += 1
        raise _http_error(429, "每分钟请求次数已达上限")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    with pytest.raises(RuntimeError) as ei:
        list(_client().chat_stream([{"role": "user", "content": "x"}]))
    assert "次数已达上限" in str(ei.value)
    assert calls["n"] == 3


def test_chat_quota_429_normalized_without_retry(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=0, context=None):
        calls["n"] += 1
        raise _http_error(429, "任务或会员 Token 额度不足")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as ei:
        _client().chat([{"role": "user", "content": "x"}])
    assert "Token 额度不足" in str(ei.value)
    assert calls["n"] == 1
