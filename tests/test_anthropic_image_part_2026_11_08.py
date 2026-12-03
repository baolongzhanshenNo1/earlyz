"""Anthropic 兼容上游的图片块转换（2026-11-08 线上 422 事故防回归）。

实测报错：
    LLM 请求失败: HTTP 422: {"error":{"message":"Failed to deserialize the JSON body
    into the target type: messages[4].content: unknown variant `image_url`,
    expected one of `text`, `image`, `document`, `thinking`, `ser...`"}}

原因：`api/agent_loop.py` 按 OpenAI 形态构造图片（`{"type":"image_url",...}`），
`llm_client._build_payload` 只把 text 归一，其余 part 原样透传给 Anthropic 上游。
Anthropic 只认 `{"type":"image","source":{"type":"base64"|"url",...}}`。
"""
from __future__ import annotations

import base64

from api.llm_client import AnthropicMessagesClient

DATA_URL = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()


def test_data_url_becomes_base64_image_block():
    part = {"type": "image_url", "image_url": {"url": DATA_URL}}
    out = AnthropicMessagesClient._to_anthropic_part(part)
    assert out["type"] == "image"
    assert out["source"]["type"] == "base64"
    assert out["source"]["media_type"] == "image/png"
    assert out["source"]["data"] == DATA_URL.split(",", 1)[1]


def test_http_url_becomes_url_image_block():
    part = {"type": "image_url", "image_url": {"url": "https://example.com/a.jpg"}}
    out = AnthropicMessagesClient._to_anthropic_part(part)
    assert out == {"type": "image",
                   "source": {"type": "url", "url": "https://example.com/a.jpg"}}


def test_already_anthropic_image_passes_through():
    part = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                       "data": "AAA"}}
    assert AnthropicMessagesClient._to_anthropic_part(part) == part


def test_text_and_unknown_parts():
    assert AnthropicMessagesClient._to_anthropic_part(
        {"type": "text", "text": "你好"}) == {"type": "text", "text": "你好"}
    assert AnthropicMessagesClient._to_anthropic_part(
        {"type": "input_text", "text": "x"}) == {"type": "text", "text": "x"}
    # document / 未知类型不得原样透传（上游会 422）
    doc = AnthropicMessagesClient._to_anthropic_part({"type": "document"})
    assert doc["type"] == "text"
    unknown = AnthropicMessagesClient._to_anthropic_part({"type": "weird", "text": "t"})
    assert unknown == {"type": "text", "text": "t"}


def test_broken_data_url_degrades_to_text():
    bad = {"type": "image_url", "image_url": {"url": "data:image/png;base64"}}
    out = AnthropicMessagesClient._to_anthropic_part(bad)
    assert out["type"] == "text" and out["text"]
