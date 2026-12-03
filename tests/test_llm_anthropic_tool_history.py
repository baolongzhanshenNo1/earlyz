# -*- coding: utf-8 -*-
"""Anthropic/云端协议转换：历史 tool_calls/tool 配对清洗。

2026-10-12 事故回归：本地卡（BYOK）直连 api.deepseek.com/anthropic 时，历史里
OpenAI 时代留下的孤儿 tool_result 直接 400：
  "tool_use_id found in tool_result blocks ... must have a corresponding tool_use"
根因 = 转换器丢掉了 assistant.tool_calls（只转了 tool_result），本文件钉住修复。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

from llm_client import AnthropicMessagesClient, CloudLLMClient  # noqa: E402


def _client() -> AnthropicMessagesClient:
    return AnthropicMessagesClient(config={
        "provider": "custom",
        "base_url": "https://api.deepseek.com/anthropic",
        "model": "deepseek-flash",
        "api_key": "test-key",
        "api_mode": "anthropic_messages",
    })


def test_assistant_tool_calls_become_tool_use_blocks():
    msgs = [
        {"role": "user", "content": "排版"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_00_x", "function": {"name": "inspect_doc", "arguments": "{\"a\": 1}"}},
        ]},
        {"role": "tool", "tool_call_id": "call_00_x", "content": "ok"},
    ]
    p = _client()._build_payload(msgs, None, "auto", 0.2, None)
    asst = [m for m in p["messages"] if m["role"] == "assistant"]
    assert asst, "assistant 消息必须还在"
    blocks = asst[0]["content"]
    assert blocks[0]["type"] == "tool_use"
    assert blocks[0]["id"] == "call_00_x"
    assert blocks[0]["name"] == "inspect_doc"
    assert blocks[0]["input"] == {"a": 1}
    res = [m for m in p["messages"] if m["role"] == "user"][-1]
    assert res["content"][0]["type"] == "tool_result"
    assert res["content"][0]["tool_use_id"] == "call_00_x"


def test_consecutive_tool_results_merge_into_one_user_message():
    msgs = [
        {"role": "assistant", "content": "x", "tool_calls": [
            {"id": "c1", "function": {"name": "a", "arguments": "{}"}},
            {"id": "c2", "function": {"name": "b", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "1"},
        {"role": "tool", "tool_call_id": "c2", "content": "2"},
    ]
    p = _client()._build_payload(msgs, None, "auto", 0.2, None)
    users = [m for m in p["messages"] if m["role"] == "user"]
    assert len(users) == 1 and len(users[0]["content"]) == 2


def test_orphan_tool_result_is_pruned():
    """事故原样复现：tool_result 引用 call_00_…，但没有对应的 assistant tool_use。"""
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "prev"},
        {"role": "tool", "tool_call_id": "call_00_xhLoja", "content": "stale"},
        {"role": "user", "content": "排版"},
    ]
    p = _client()._build_payload(msgs, None, "auto", 0.2, None)
    for m in p["messages"]:
        c = m.get("content")
        if isinstance(c, list):
            assert all(b.get("type") != "tool_result" for b in c)
    # 整条落单消息被剥掉：原 4 条 → 3 条
    assert len(p["messages"]) == 3


def test_unanswered_tool_use_is_stripped_but_text_kept():
    msgs = [
        {"role": "assistant", "content": "说明", "tool_calls": [
            {"id": "z9", "function": {"name": "nope", "arguments": "{}"}},
        ]},
    ]
    p = _client()._build_payload(msgs, None, "auto", 0.2, None)
    asst = p["messages"][0]
    assert all(b.get("type") != "tool_use" for b in asst["content"])
    assert any(b.get("type") == "text" and b["text"] == "说明" for b in asst["content"])


def test_cloud_payload_prunes_orphan_tool_messages():
    msgs = [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "function": {"name": "a", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
        {"role": "tool", "tool_call_id": "ghost", "content": "orphan"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c9", "function": {"name": "b", "arguments": "{}"}},
        ]},
    ]
    c = CloudLLMClient(auth_token="test-token", auth_base="https://example.com")
    p = c._build_payload(msgs, None, "auto", 0.2, None)
    kept = p["messages"]
    assert all(m.get("tool_call_id") != "ghost" for m in kept)
    assert all(
        t.get("id") != "c9"
        for m in kept if m.get("tool_calls") for t in m["tool_calls"]
    )
    assert any(m.get("role") == "tool" and m.get("tool_call_id") == "c1" for m in kept)
    # c1 的 assistant（有应答）保留；c9 的 assistant（无应答且无文本）整条剥掉
    assistants = [m for m in kept if m.get("role") == "assistant"]
    assert len(assistants) == 1
    assert assistants[0]["tool_calls"][0]["id"] == "c1"
