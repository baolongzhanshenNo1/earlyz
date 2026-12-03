"""DEPRECATED —— 旧的 DeepSeek 直连客户端，已收敛到 api/llm_client.py。

历史：本模块曾是三处独立、各自硬编码 deepseek-chat 的 LLM 调用之一（无重试）。
2026-07-08 多厂商 + 流式重构后，所有 LLM 调用统一走 `llm_client.LLMClient`
（openai SDK + 配置 config/llm_config.json > .env + 内置重试 + 流式）。

本文件保留为薄兼容层：无人 import（已核验），仅防御性提供旧的 chat() 签名。
新代码请直接用：
    from llm_client import get_client
    msg = get_client().chat(messages, tools=..., temperature=...)
工具定义与 system prompt 现在在 agent_loop.py。
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from llm_client import get_client  # noqa: F401,E402


async def chat(messages: list[dict]) -> dict:
    """[DEPRECATED] 兼容旧签名的单轮对话。内部走统一 llm_client（同步）。

    Returns: { "reply": str, "tool_calls": None }
    """
    client = get_client()
    if not client.configured:
        return {"reply": client.not_configured_message(), "tool_calls": None}
    try:
        msg = client.chat(messages[-10:], temperature=0.3)
        return {"reply": msg.get("content", ""), "tool_calls": None}
    except Exception as e:  # noqa: BLE001
        return {"reply": f"LLM 调用失败: {e}", "tool_calls": None}
