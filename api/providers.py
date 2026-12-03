"""早睡 (EarlyZ) LLM 厂商注册表 —— 预置 OpenAI 兼容厂商。

第一阶段只做 **OpenAI 兼容格式**（openai SDK 直连，base_url + api_key + model 三件套即可）。
Claude(Anthropic 原生 /v1/messages + x-api-key) 与 Google Gemini 原生格式 openai SDK 调不了，
本阶段用 **OpenRouter 中转** 覆盖（一个 key 通吃 Claude/Gemini/GPT，后端零适配）；
将来若要直连原生格式，见文件末尾 TODO 占位。

每条厂商记录：
  id                 内部标识（存入 llm_config.json 的 provider 字段）
  name               UI 显示名
  base_url           OpenAI 兼容端点（/chat/completions 的父路径，含 /v1）
  default_model      默认模型名
  openai_compatible  是否可用 openai SDK 直连
  region             'cn' 国内 / 'global' 海外 / 'aggregator' 聚合
  note               UI 提示
"""

from __future__ import annotations

PROVIDERS: list[dict] = [
    # ── 国内 ──
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-flash",
        "openai_compatible": True,
        "region": "cn",
        "note": "默认厂商。使用你自己的 API Key。",
    },
    {
        "id": "moonshot",
        "name": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "openai_compatible": True,
        "region": "cn",
        "note": "月之暗面 Kimi，长上下文。",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "openai_compatible": True,
        "region": "cn",
        "note": "智谱 AI，GLM-4 系列。",
    },
    {
        "id": "qwen",
        "name": "通义千问 (Qwen)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "openai_compatible": True,
        "region": "cn",
        "note": "阿里云百炼 DashScope 兼容模式。",
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "base_url": "https://api.minimax.chat/v1",
        "default_model": "abab6.5s-chat",
        "openai_compatible": True,
        "region": "cn",
        "note": "MiniMax abab 系列。",
    },
    # ── 海外 ──
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "openai_compatible": True,
        "region": "global",
        "note": "OpenAI 官方。",
    },
    {
        "id": "xai",
        "name": "xAI (Grok)",
        "base_url": "https://api.x.ai/v1",
        "default_model": "grok-2-latest",
        "openai_compatible": True,
        "region": "global",
        "note": "xAI Grok，OpenAI 兼容。",
    },
    {
        "id": "groq",
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "openai_compatible": True,
        "region": "global",
        "note": "Groq 极速推理，开源模型。",
    },
    # ── 聚合（推荐海外用户）──
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "anthropic/claude-3.5-sonnet",
        "openai_compatible": True,
        "region": "aggregator",
        "recommended_overseas": True,
        "note": "一个 key 通吃 Claude / Gemini / GPT 等，base_url 统一，后端零适配。海外用户推荐。",
    },
    # ── Claude (Anthropic 原生 /v1/messages) ──
    {
        "id": "anthropic",
        "name": "Claude (Anthropic)",
        "base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-5",
        "api_mode": "anthropic_messages",
        "openai_compatible": False,
        "region": "global",
        "recommended_overseas": True,
        "note": "Claude 原生 API（/v1/messages + x-api-key）。Claude 官方无模型列表端点，模型名需手动填写。",
    },
    # ── 自定义中转站（用户自建 OpenAI 兼容 / Anthropic 兼容端点）──
    {
        "id": "custom",
        "name": "自定义中转站",
        "base_url": "",
        "default_model": "",
        "openai_compatible": True,
        "region": "custom",
        "note": "自己填 base_url + api_key + 模型名。支持 OpenAI 兼容（chat/completions）或 Anthropic 兼容（/v1/messages）中转站。",
    },
    # ── 厂商注册表：其他预置开放式厂商（已启用，保持向后兼容）──
]

# 便捷索引：id -> 记录
PROVIDERS_BY_ID: dict[str, dict] = {p["id"]: p for p in PROVIDERS}

DEFAULT_PROVIDER_ID = "deepseek"


def get_provider(provider_id: str) -> dict | None:
    """按 id 取厂商记录，找不到返回 None。"""
    return PROVIDERS_BY_ID.get(provider_id)


def public_providers() -> list[dict]:
    """供前端下拉用的公开字段（只返回自动填 base_url/model 所需信息，不含 Key 相关内部细节）。"""
    return [
        {
            "id": p["id"],
            "name": p["name"],
            "base_url": p["base_url"],
            "default_model": p["default_model"],
            "api_mode": p.get("api_mode", "chat_completions"),
            "openai_compatible": p.get("openai_compatible", True),
            "region": p["region"],
            "recommended_overseas": p.get("recommended_overseas", False),
            "note": p.get("note", ""),
        }
        for p in PROVIDERS
    ]
