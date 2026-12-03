# -*- coding: utf-8 -*-
"""Anthropic 流式 tool_use 参数装配回归（2026-10-12 debug app「actions 为空」事故）。

事故：apply_suggested_fixes 连续 9 次收到 args_json={}。
根因：input_json_delta 用**事件里的 index 直接索引 acc_content**，而文本分片每片 push 一条 →
下标错位 → 参数分片全部落在错误槽位被丢弃；且旧代码把半截 JSON 当完整 JSON 解析。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from llm_client import AnthropicMessagesClient  # noqa: E402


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


def _client(lines):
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


def test_tool_args_survive_many_text_deltas():
    """旧 bug 精确复现：3 个文本分片之后，工具参数分片按事件 index=1 到达。"""
    lines = _sse(
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "好"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "的，"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "我来。"}},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "tool_use", "id": "toolu_1", "name": "apply_suggested_fixes"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"act'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": 'ions": [{"a"'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ': 1}]}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_stop"},
    )
    final, _ = _collect(_client(lines))
    assert "好" in final["content"]
    assert final["tool_calls"], "tool_calls 丢了"
    assert final["tool_calls"][0]["id"] == "toolu_1"
    assert final["tool_calls"][0]["function"]["name"] == "apply_suggested_fixes"
    args = json.loads(final["tool_calls"][0]["function"]["arguments"])
    assert args == {"actions": [{"a": 1}]}, f"参数丢了: {args!r}"


def test_start_block_full_input_is_honored():
    """兼容端点：在 content_block_start 里直接给完整 input（不发分片）。"""
    lines = _sse(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_2", "name": "x", "input": {"k": "v"}}},
        {"type": "message_stop"},
    )
    final, _ = _collect(_client(lines))
    args = json.loads(final["tool_calls"][0]["function"]["arguments"])
    assert args == {"k": "v"}


def test_broken_fragment_does_not_crash_and_keeps_call():
    """半截 JSON（无 stop 事件）不得抛异常，工具调用仍要带出来。"""
    lines = _sse(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "toolu_3", "name": "y"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"a":'}},
    )
    final, _ = _collect(_client(lines))
    assert final["tool_calls"], "工具调用被吞了"
    args = json.loads(final["tool_calls"][0]["function"]["arguments"])
    assert args == {}


def test_two_tool_calls_keep_order_and_args():
    lines = _sse(
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "t1", "name": "a"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"n": 1}'}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "tool_use", "id": "t2", "name": "b"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"n": 2}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_stop"},
    )
    final, _ = _collect(_client(lines))
    calls = final["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["a", "b"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"n": 1}
    assert json.loads(calls[1]["function"]["arguments"]) == {"n": 2}
