# -*- coding: utf-8 -*-
"""LLM 流式健壮性 + 统计条数据源回归（对照 dsh 口径，2026-10-12）。

覆盖：
- SSE error 事件不得被吞（→ 分类化错误，且可重试判定命中）
- 流未走到 message_stop → stream closed 错误（半截输出绝不当完整回复）
- usage 采集（message_start 首包 + message_delta 累计 → 四桶 + 总量）
- stop_reason 捕获（max_tokens 截断交由调用方丢弃工具调用）
- 工具身份：缺 id 兜底、空工具名判坏响应、name 是身份不是增量（不得拼接）
- 「模型表现/用量」数据源：本地引擎走 _build_round_stats 自采回填
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from llm_client import (  # noqa: E402
    AnthropicMessagesClient, CloudLLMClient, LLMClient, _normalize_usage,
)
from llm_runtime import is_retryable_llm_error  # noqa: E402


# ─────────────────────── 通用假件 ───────────────────────

class _DummyClient:
    def close(self):
        return None


class _FakeStream:
    def __init__(self, lines):
        self._lines = lines
        self.status_code = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        yield from self._lines


def _anthropic(lines):
    c = AnthropicMessagesClient(config={
        "provider": "custom", "base_url": "https://api.deepseek.com/anthropic",
        "model": "deepseek-flash", "api_key": "test-key", "api_mode": "anthropic_messages",
    })
    c._open_stream = lambda payload: (_DummyClient(), _FakeStream(lines))  # type: ignore[assignment]
    return c


def _collect(c):
    events = list(c.chat_stream([{"role": "user", "content": "x"}]))
    final = [e for e in events if e.get("type") == "message"][-1]["message"]
    return final, events


def _sse(*evs):
    return ["data: " + json.dumps(e, ensure_ascii=False) for e in evs] + ["data: [DONE]"]


# ─────────────────────── Anthropic 流式 ───────────────────────

def test_sse_error_event_raises_and_is_retryable():
    lines = _sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
    try:
        _collect(_anthropic(lines))
        raise AssertionError("error 事件被吞掉了")
    except RuntimeError as e:
        assert "overloaded" in str(e)
        assert is_retryable_llm_error(str(e)), f"overloaded 应可重试: {e}"


def test_stream_without_message_stop_raises():
    # 注意：不带 [DONE]——[DONE] 是显式合法终止符，真断流是连接直接结束
    lines = [
        "data: " + json.dumps({"type": "content_block_start", "index": 0,
                               "content_block": {"type": "text", "text": ""}}),
        "data: " + json.dumps({"type": "content_block_delta", "index": 0,
                               "delta": {"type": "text_delta", "text": "半截"}}),
        # 没有 message_stop / [DONE]：连接中断
    ]
    try:
        _collect(_anthropic(lines))
        raise AssertionError("半截流被当成完整回复")
    except RuntimeError as e:
        assert "stream closed" in str(e)
        assert is_retryable_llm_error(str(e))


def test_usage_accumulated_four_buckets():
    lines = _sse(
        {"type": "message_start", "message": {"usage": {
            "input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 50,
        }}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "好"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 42}},
        {"type": "message_stop"},
    )
    final, _ = _collect(_anthropic(lines))
    assert final["usage"] == {
        "input_tokens": 100, "output_tokens": 42,
        "cache_read_input_tokens": 900, "cache_creation_input_tokens": 50,
        "total_tokens": 1092,
    }
    assert final["stop_reason"] == "end_turn"


def test_stop_reason_max_tokens_reported():
    lines = _sse(
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "被截断"}},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
        {"type": "message_stop"},
    )
    final, _ = _collect(_anthropic(lines))
    assert final["stop_reason"] == "max_tokens"


def test_tool_id_fallback_when_missing():
    lines = _sse(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "name": "apply_suggested_fixes"}},  # 无 id
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_stop"},
    )
    final, _ = _collect(_anthropic(lines))
    assert final["tool_calls"][0]["id"].startswith("call_")
    assert final["stop_reason"] == "tool_use"


def test_empty_tool_name_is_rejected():
    lines = _sse(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "t1", "name": ""}},  # 空名
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_stop"},
    )
    try:
        _collect(_anthropic(lines))
        raise AssertionError("空工具名没有被拦截")
    except RuntimeError as e:
        assert "bad tool identity" in str(e)


# ─────────────────────── OpenAI 通道 ───────────────────────

class _Fn:
    def __init__(self, name=None, arguments=None):
        self.name, self.arguments = name, arguments


class _TC:
    def __init__(self, index, id=None, fn=None):
        self.index, self.id, self.function = index, id, fn


class _Delta:
    def __init__(self, content=None, tool_calls=None):
        self.content, self.tool_calls = content, tool_calls


class _Choice:
    def __init__(self, delta=None, finish_reason=None):
        self.delta, self.finish_reason = delta, finish_reason


class _Chunk:
    def __init__(self, choices, usage=None):
        self.choices, self.usage = choices, usage


def _openai_client():
    return LLMClient(config={"provider": "openai", "base_url": "https://api.example.com/v1",
                             "model": "m", "api_key": "test-key", "api_mode": "openai"})


def test_openai_name_is_identity_not_accumulated():
    chunks = [
        _Chunk([_Choice(delta=_Delta(content="嗨"))]),
        _Chunk([_Choice(delta=_Delta(tool_calls=[_TC(0, id="c1", fn=_Fn("read"))]))]),
        # 续包重复非空 name（网关行为）——不得拼成 "readread"
        _Chunk([_Choice(delta=_Delta(tool_calls=[_TC(0, fn=_Fn("read"))]))]),
        _Chunk([_Choice(delta=_Delta(tool_calls=[_TC(0, fn=_Fn(arguments='{"a":1}'))]))]),
        _Chunk([_Choice(delta=_Delta(), finish_reason="tool_calls")],
               usage={"prompt_tokens": 10, "completion_tokens": 5}),
    ]
    final = list(_openai_client()._yield_stream(iter(chunks)))[-1]["message"]
    assert final["content"] == "嗨"
    assert final["tool_calls"][0]["function"]["name"] == "read"
    assert json.loads(final["tool_calls"][0]["function"]["arguments"]) == {"a": 1}
    assert final["stop_reason"] == "tool_use"
    assert final["usage"]["input_tokens"] == 10 and final["usage"]["output_tokens"] == 5


def test_openai_length_finish_maps_to_max_tokens():
    chunks = [
        _Chunk([_Choice(delta=_Delta(content="x"), finish_reason="length")]),
    ]
    final = list(_openai_client()._yield_stream(iter(chunks)))[-1]["message"]
    assert final["stop_reason"] == "max_tokens"


# ─────────────────────── 云端代理通道 ───────────────────────

class _FakeHttpResp:
    """read(4096) 逐片吐 SSE 字节，末尾空片结束。"""

    def __init__(self, payload: bytes):
        self._buf = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=None):
        out, self._buf = self._buf[:n or len(self._buf)], self._buf[n or len(self._buf):]
        return out


def test_cloud_stream_finish_and_identity():
    import secure_http

    def _ev(choices, usage=None):
        d = {"choices": choices}
        if usage:
            d["usage"] = usage
        return d

    evs = [
        _ev([{"delta": {"content": "嗯"}}]),
        _ev([{"delta": {"tool_calls": [
            {"index": 0, "id": "c9", "function": {"name": "write", "arguments": "{}"}},
        ]}}]),
        _ev([{"delta": {"tool_calls": [{"index": 0, "function": {"name": "write"}}]}}],
            usage={"prompt_tokens": 7, "completion_tokens": 3}),
        _ev([{"delta": {}, "finish_reason": "tool_calls"}]),
    ]
    body = ("\n\n".join("data: " + json.dumps(e, ensure_ascii=False) for e in evs) + "\n\n").encode("utf-8")

    orig = secure_http.urlopen_verified
    secure_http.urlopen_verified = lambda req, timeout=None: _FakeHttpResp(body)  # type: ignore[assignment]
    try:
        c = CloudLLMClient(auth_token="test-token", auth_base="https://example.invalid")
        final = list(c.chat_stream([{"role": "user", "content": "x"}]))[-1]["message"]
    finally:
        secure_http.urlopen_verified = orig  # type: ignore[assignment]
    assert final["content"] == "嗯"
    assert final["tool_calls"][0]["function"]["name"] == "write"  # 不拼成 writewrite
    assert final["stop_reason"] == "tool_use"
    assert final["usage"]["input_tokens"] == 7


# ─────────────────────── 统计条（本地引擎回填） ───────────────────────

def test_build_round_stats_local_fallback():
    from agent_loop import _AgentCtx, _build_round_stats
    ctx = _AgentCtx(None, None)
    ctx.llm_calls = [
        {"duration_ms": 4000, "first_token_ms": 800, "prompt_tokens": 100,
         "completion_tokens": 40, "cache_hit_tokens": 60},
        {"duration_ms": 6000, "first_token_ms": 1200, "prompt_tokens": 300,
         "completion_tokens": 60, "cache_hit_tokens": 240},
    ]
    stats = _build_round_stats(0.0, ctx, 5, client=None, task_id=None)
    llm = stats["llm"]
    assert llm["requests"] == 2
    assert llm["duration_ms"] == 10000
    assert llm["first_token_avg_ms"] == 1000
    assert llm["prompt_tokens"] == 400
    assert llm["completion_tokens"] == 100
    assert llm["cache_hit_tokens"] == 300


def test_normalize_usage_variants():
    assert _normalize_usage({"prompt_tokens": 5, "completion_tokens": 2})["total_tokens"] == 7
    assert _normalize_usage({"input_tokens": 1, "cache_read_input_tokens": 2,
                             "cache_creation_input_tokens": 3, "output_tokens": 4})["total_tokens"] == 10
    assert _normalize_usage(None)["total_tokens"] == 0


# ─────────────────────── 退避 / Retry-After / 配额文案（对齐 dsh retry-policy + QUOTA 码） ───────────────────────

def test_retry_delay_bounded_and_jittered():
    from llm_client import _retry_delay_s
    assert 0.9 <= _retry_delay_s(0) <= 1.1          # 首档 1s ±10%
    assert 7.2 <= _retry_delay_s(3) <= 8.8          # 8s 档
    assert 8.9 <= _retry_delay_s(10) <= 11.0        # 封顶 10s ±10%
    # Retry-After：取较大者、仍受 10s 上限
    assert 7.2 <= _retry_delay_s(0, 8) <= 8.8
    assert 8.9 <= _retry_delay_s(0, 30) <= 11.0


def test_retry_after_parsing():
    from llm_client import _retry_after_from
    assert _retry_after_from("HTTP 429: busy [retry-after=12]") == 12.0
    assert _retry_after_from("HTTP 429: busy [Retry-After: 3.5]") == 3.5
    assert _retry_after_from("普通错误") is None


def test_english_quota_is_terminal_with_chinese_reply():
    from llm_runtime import busy_reply, is_terminal_llm_error
    err = "HTTP 400: {'error': {'message': 'Insufficient Balance'}}"
    assert is_terminal_llm_error(err), "英文配额文案必须判为终止（不得空转重试）"
    assert "余额" in busy_reply(err), "英文配额必须给人话中文文案"


def test_openai_stream_options_stripped_on_reject():
    """端点不认 stream_options（400）→ 自动去掉该参数重试；不消耗重试次数、不影响可用性。"""
    import httpx
    import openai
    import types as _types

    calls = []

    def _fake_create(**kwargs):
        calls.append(kwargs)
        if "stream_options" in kwargs:
            _resp = httpx.Response(
                400, request=httpx.Request("POST", "https://api.example.com/v1/chat/completions")
            )
            raise openai.APIStatusError("Unknown parameter: stream_options", response=_resp, body=None)
        return iter([_Chunk([_Choice(delta=_Delta(content="ok"))])])

    c = _openai_client()
    c._client = _types.SimpleNamespace(
        chat=_types.SimpleNamespace(completions=_types.SimpleNamespace(create=_fake_create))
    )
    final = list(c.chat_stream([{"role": "user", "content": "hi"}]))[-1]["message"]
    assert final["content"] == "ok"
    assert len(calls) == 2, f"应恰好两次调用（带参→去参），实际 {len(calls)}"
    assert "stream_options" in calls[0] and "stream_options" not in calls[1]
