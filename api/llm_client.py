"""早睡 (EarlyZ) 统一 LLM 客户端 —— 唯一 LLM 入口。

收敛三处历史调用（agent_loop._llm_post / llm.chat / server._chat），全部改走这里：
- openai SDK 直连（OpenAI 兼容格式），配置来自 config_store（config/llm_config.json 唯一来源；不做 .env/环境变量回退——本地引擎的 Key 必须由用户自己填写）。
- 重试：openai SDK 内置 max_retries 对连接类异常（APIConnectionError）+ 429/5xx 指数退避，
  天然规避 DeepSeek 网关对大 payload 的间歇性 RemoteProtocolError（见 SKILL「DeepSeek 间歇性连接 reset」）。
- 非流式：chat() 返回归一化 message dict（{role, content, tool_calls?}），与旧 agent_loop 逻辑同形，churn 最小。
- 流式：chat_stream() 是 generator，逐块 yield 归一化事件：
    {"type": "content_delta", "text": "..."}                  # 增量文本（打字机）
    {"type": "message", "message": {role, content, tool_calls?}}  # 末尾一次性给出完整装配消息
  调用方（agent_loop.run_agent_stream）据此实现「工具轮转圈 / 回复轮打字机」的协调。

TODO(Claude/Gemini 原生格式)：本客户端只支持 OpenAI 兼容格式。Anthropic /v1/messages 与 Google
generateContent 结构不同，openai SDK 调不了；海外要 Claude/Gemini 当前走 OpenRouter 中转（providers.py）。
将来直连原生格式需在此加适配分支（按 provider.openai_compatible 路由）。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Iterator, Iterable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

# openai SDK 导入较重（~1s+）。**懒加载**——不在模块导入期付这个成本，
# 否则 server.py 顶部 `from llm_client import get_client` 会拖慢后端启动，
# 可能超过桌面 app 的健康检查窗口导致进程被杀。仅在首次构造 LLMClient 时导入。
from config_store import get_active_config, stored_key_for, is_local_base_url  # noqa: E402
from providers import get_provider  # noqa: E402
from model_marker import strip_any_marker  # noqa: E402


class LLMNotConfiguredError(RuntimeError):
    """配置文件与 .env 都没有可用 api_key。"""


def _normalize_usage(raw) -> dict:
    """归一化 usage（OpenAI / Anthropic 字段名 → 统一四桶 + 总量）。

    对齐 dsh token-meter 口径：input / output / cache-read / cache-write 分桶互不重叠，
    total = 四者之和（reasoning 不重复计——DeepSeek 系 reasoning 已含在 output 内）。
    """
    u = raw if isinstance(raw, dict) else {}
    if not isinstance(raw, dict) and raw is not None and hasattr(raw, "model_dump"):
        try:
            u = raw.model_dump()
        except Exception:  # noqa: BLE001
            u = {}

    def _g(*keys) -> int:
        for k in keys:
            v = u.get(k)
            if isinstance(v, int) and v > 0:
                return v
        return 0

    out = {
        "input_tokens": _g("input_tokens", "prompt_tokens"),
        "output_tokens": _g("output_tokens", "completion_tokens"),
        "cache_read_input_tokens": _g(
            "cache_read_input_tokens", "prompt_cache_hit_tokens", "cache_hit_tokens"
        ),
        "cache_creation_input_tokens": _g("cache_creation_input_tokens"),
    }
    out["total_tokens"] = (out["input_tokens"] + out["output_tokens"]
                           + out["cache_read_input_tokens"] + out["cache_creation_input_tokens"])
    return out


def _retry_delay_s(attempt: int, retry_after_s: float | None = None) -> float:
    """有界指数退避 + 对称抖动（对齐 dsh retry-policy.ts：上限 10s、jitter 10%）。

    Provider 给了 Retry-After 时取其较大者，仍受 10s 上限约束——dsh 的
    「accepted provider delay」同口径（上限内的服务端指定延迟才被接受）。
    """
    import random
    delay = min(1.0 * (2 ** max(0, attempt)), 10.0)
    if retry_after_s and retry_after_s > 0:
        delay = min(max(delay, float(retry_after_s)), 10.0)
    return delay * (1 + random.uniform(-0.1, 0.1))


def _retry_after_from(err: str) -> float | None:
    """从错误文案里取 [retry-after=N]（各通道在 429/限流时把该头带进文案）。"""
    m = re.search(r"retry-after[=:]\s*(\d+(?:\.\d+)?)", err or "", re.I)
    return float(m.group(1)) if m else None


def _retry_after_from_headers(headers) -> float | None:
    try:
        raw = headers.get("retry-after") if headers else None
        return float(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None


class LLMClient:
    def __init__(self, config: dict | None = None, *, max_retries: int = 3, timeout: float = 60.0):
        from openai import OpenAI  # 懒加载：仅首次构造时付 openai 导入成本
        cfg = config or get_active_config()
        self.provider: str = cfg.get("provider", "")
        # `deepseek-flash[1M]` 是「上下文标记」不是模型名——旧数据兜底剥掉（存储层也会归一）
        self.model: str = strip_any_marker(str(cfg.get("model", "")))
        self.base_url: str = cfg.get("base_url", "")
        self.api_key: str = cfg.get("api_key", "")
        self.key_source: str = cfg.get("source_key", "none")
        self.source: str = str(cfg.get("source") or "").strip()
        # M7 跟随 cc-switch：解析失败时带上可展示的原因（UI/日志给具体指引，而不是泛化「未配置」）
        self.follow_error: str = str(cfg.get("follow_error") or "").strip()
        self.follow_hint: str = str(cfg.get("follow_hint") or "").strip()
        # 无 Key 端点（local/route + 本机/局域网地址，M2 2026-10-11）：
        # Key 留空 = 走端点自身鉴权链。占位值满足 openai SDK 构造；
        # 是否「未配置」由 _ensure 分派（不再一刀切报错）。
        # 地址兜底（M3 端到端发现）：自定义来源 + http本机/局域网同样放行——
        # 与 validate_base_url / _profile_draft 同一口径。
        self.keyless: bool = (not self.api_key) and (
            self.source in ("local", "route") or is_local_base_url(self.base_url)
        )
        if self.keyless:
            self.api_key = "no-key-local"
        if (self.source in ("local", "route") or is_local_base_url(self.base_url)) and timeout == 60.0:
            timeout = 180.0  # 本地模型冷启动 / 长生成余量（默认 60s 不够）
        self._max_retries = max_retries
        self._timeout = timeout
        # 本机/局域网端点：httpx 关闭环境代理读取——用户设了 HTTP_PROXY/HTTPS_PROXY
        # 也不得把本机请求拐进代理（V2 实测补充，2026-10-11）
        http_client = None
        if is_local_base_url(self.base_url):
            try:
                import httpx
                http_client = httpx.Client(trust_env=False, timeout=timeout)
            except Exception:  # noqa: BLE001 —— httpx 不可用时退回 SDK 默认
                http_client = None
        # 即使 key 缺失也构造 client（延迟到调用时报错），避免 import 期崩溃
        self._client = OpenAI(
            api_key=self.api_key or "MISSING",
            base_url=self.base_url or None,
            max_retries=max_retries,
            timeout=timeout,
            http_client=http_client,
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key) or self.keyless

    def not_configured_message(self) -> str:
        """未配置时可展示的文案（跟随 cc-switch 失败时给出具体原因与指引）。"""
        if self.follow_error:
            msg = f"跟随 cc-switch 失败：{self.follow_error}"
            return msg + (f"（{self.follow_hint}）" if self.follow_hint else "")
        return "LLM 未配置：请在设置页填写 API key，或在 .env 设置对应厂商的 key。"

    def _ensure(self) -> None:
        if not self.api_key and not self.keyless:
            raise LLMNotConfiguredError(self.not_configured_message())

    def _build_kwargs(self, messages, tools, tool_choice, temperature, model,
                      reasoning_effort: str | None = None) -> dict:
        kwargs: dict = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice
        # 推理等级（仿 Claude Code Effort 滑块）：与 dsh 的 DeepSeek wire 约定一致——
        #   deepseek 系：thinking={"type":enabled|disabled"} + reasoning_effort(low|high|max)
        #   其它厂商：只发 OpenAI 兼容的 reasoning_effort（薄封装，不额外造字段）
        # off 在 deepseek 系从不作为 effort 发出，而是关 thinking。
        eff = (reasoning_effort or "").strip().lower()
        if eff == "medium":  # 旧档位，DeepSeek 已不支持 → 按 dsh 默认 high
            eff = "high"
        if eff:
            if self._uses_thinking_wire():
                if eff == "off":
                    kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
                else:
                    kwargs["extra_body"] = {
                        "thinking": {"type": "enabled"},
                        "reasoning_effort": eff,
                    }
            elif eff != "off":
                kwargs["extra_body"] = {"reasoning_effort": eff}
        return kwargs

    def _uses_thinking_wire(self) -> bool:
        """DeepSeek 系（直连或经代理）走 thinking + reasoning_effort 字段。"""
        blob = f"{self.provider} {self.base_url}".lower()
        return "deepseek" in blob

    # ── 非流式 ──
    def _call_with_retry(self, kwargs: dict) -> dict:
        """429 / 连接重置时带退避重试（最大 4 次）。"""
        from openai import APIStatusError, APIConnectionError
        last_err = None
        for attempt in range(4):
            try:
                resp = self._client.chat.completions.create(**kwargs)
                return _message_to_dict(resp.choices[0].message)
            except APIStatusError as e:
                last_err = e
                if e.status_code in (429, 502, 503, 504) and attempt < 3:
                    time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(getattr(e, "response", None) and e.response.headers)))
                    continue
                raise
            except APIConnectionError as e:
                last_err = e
                if attempt < 3:
                    time.sleep(_retry_delay_s(attempt))
                    continue
                raise
        raise last_err  # type: ignore[misc]

    def chat(self, messages: list[dict], *, tools: list[dict] | None = None,
             tool_choice: str = "auto", temperature: float = 0.2,
             model: str | None = None, reasoning: bool | None = None,
             reasoning_effort: str | None = None) -> dict:
        """一次性调用，返回归一化 assistant message dict。"""
        self._ensure()
        kwargs = self._build_kwargs(messages, tools, tool_choice, temperature, model, reasoning_effort)
        return self._call_with_retry(kwargs)

    # ── 流式 ──
    def _stream_with_retry(self, kwargs: dict) -> Iterator[dict]:
        """429 / 连接重置时带退避重试（最大 3 次），包装流。

        兼容降级：端点不认 ``stream_options``（400/422 且文案点名该参数）时，
        去掉它重试一次——该次不消耗重试次数（流式要求用量是可选优化，不能因它不可用）。
        """
        from openai import APIStatusError, APIConnectionError
        stripped = False
        attempt = 0
        while attempt < 3:
            try:
                stream = self._client.chat.completions.create(**kwargs)
                # 流已建立，yield 块
                return self._yield_stream(stream)
            except APIStatusError as e:
                _text = str(getattr(e, "body", None) or getattr(e, "message", "") or e).lower()
                if (not stripped and "stream_options" in kwargs and e.status_code in (400, 422)
                        and any(k in _text for k in ("stream_options", "unknown", "unrecognized", "unexpected"))):
                    stripped = True
                    kwargs = {k: v for k, v in kwargs.items() if k != "stream_options"}
                    continue  # 不消耗重试次数
                if e.status_code in (429, 502, 503, 504) and attempt < 2:
                    time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(getattr(e, "response", None) and e.response.headers)))
                    attempt += 1
                    continue
                raise
            except APIConnectionError:
                if attempt < 2:
                    time.sleep(_retry_delay_s(attempt))
                    attempt += 1
                    continue
                raise
        # 不应到达这里
        raise RuntimeError("unreachable")

    def chat_stream(self, messages: list[dict], *, tools: list[dict] | None = None,
                    tool_choice: str = "auto", temperature: float = 0.2,
                    model: str | None = None,
                    reasoning_effort: str | None = None) -> Iterator[dict]:
        """流式调用，逐块 yield 归一化事件；末尾 yield 完整装配 message。"""
        self._ensure()
        kwargs = self._build_kwargs(messages, tools, tool_choice, temperature, model, reasoning_effort)
        kwargs["stream"] = True
        # 让端点把用量带进流（OpenAI/DeepSeek/vLLM 等支持；不认的端点由
        # _stream_with_retry 自动去掉该参数重试，不影响可用性）
        kwargs["stream_options"] = {"include_usage": True}
        yield from self._stream_with_retry(kwargs)

    def _yield_stream(self, stream) -> Iterator[dict]:

        content_parts: list[str] = []
        # index -> {"id", "name", "arguments"}（tool_calls 分块到达，按 index 累积拼接）
        tc_acc: dict[int, dict] = {}
        finish_reason: str | None = None
        usage: dict = {}

        for chunk in stream:
            # usage 可能出现在 choices 为空的末尾包（OpenAI stream_options.include_usage /
            # 服务端自带用量包）——先于 choices 检查捕获，避免漏掉
            _chu = getattr(chunk, "usage", None)
            if _chu is not None:
                usage = (_chu.model_dump() if hasattr(_chu, "model_dump")
                         else (_chu if isinstance(_chu, dict) else {}))
            if not chunk.choices:
                continue
            _fr = getattr(chunk.choices[0], "finish_reason", None)
            if _fr:
                finish_reason = _fr
            delta = chunk.choices[0].delta
            if delta is None:
                continue
            if getattr(delta, "content", None):
                content_parts.append(delta.content)
                yield {"type": "content_delta", "text": delta.content}
            for tc in (getattr(delta, "tool_calls", None) or []):
                idx = tc.index if tc.index is not None else 0
                slot = tc_acc.setdefault(idx, {"id": None, "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                fn = getattr(tc, "function", None)
                if fn is not None:
                    # name 是身份不是增量：只在为空时赋值（dsh acceptIdentity——续包重复同名
                    # 不得拼成 "GlobGlob"；只有 arguments 是拼接语义）
                    if fn.name and not slot["name"]:
                        slot["name"] = fn.name
                    if fn.arguments:
                        slot["arguments"] += fn.arguments

        final: dict = {"role": "assistant", "content": "".join(content_parts)}
        if tc_acc:
            final["tool_calls"] = [
                {
                    "id": slot["id"] or f"call_{idx}",  # 真实场景 id 恒有；缺失才兜底
                    "type": "function",
                    "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"},
                }
                for idx, slot in sorted(tc_acc.items())
            ]
            if any(not str(t["function"]["name"] or "").strip() for t in final["tool_calls"]):
                raise RuntimeError("上游返回了无效的工具调用（工具名称为空，bad tool identity）")
        # 归一化终点：stop_reason（length=max_tokens 截断）+ usage（统计条数据源）
        _sr = {"length": "max_tokens", "tool_calls": "tool_use", "stop": "end_turn"}.get(
            finish_reason or "", finish_reason or ""
        )
        final["stop_reason"] = _sr or ("tool_use" if final.get("tool_calls") else "end_turn")
        final["usage"] = _normalize_usage(usage)
        yield {"type": "message", "message": final}


def _message_to_dict(msg) -> dict:
    """openai ChatCompletionMessage → 归一化 dict（与旧 agent_loop 处理同形）。"""
    out: dict = {"role": "assistant", "content": msg.content or ""}
    if getattr(msg, "tool_calls", None):
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in msg.tool_calls
        ]
    return out


# 便捷单例（配置在进程存活期内可能变化 → 提供 refresh）
class AnthropicMessagesClient:
    """Claude / Anthropic 兼容中转站客户端（POST /v1/messages + x-api-key）。

    与 LLMClient 同形（chat / chat_stream / configured），把 Anthropic 协议
    归一化成 OpenAI 风格的 message dict 与流式事件，调用方零改动。
    """

    def __init__(self, config: dict | None = None, *, max_retries: int = 3, timeout: float = 60.0):
        cfg = config or get_active_config()
        self.provider: str = cfg.get("provider", "")
        # `deepseek-flash[1M]` 是「上下文标记」不是模型名——旧数据兜底剥掉（存储层也会归一）
        self.model: str = strip_any_marker(str(cfg.get("model", "")))
        self.base_url: str = (cfg.get("base_url") or "").rstrip("/")
        self.api_key: str = cfg.get("api_key", "")
        self.key_source: str = cfg.get("source_key", "none")
        # M7 跟随 cc-switch：失败原因透传；本机路由地址允许无 Key
        self.follow_error: str = str(cfg.get("follow_error") or "").strip()
        self.follow_hint: str = str(cfg.get("follow_hint") or "").strip()
        self.keyless: bool = (not self.api_key) and is_local_base_url(cfg.get("base_url") or "")
        if self.keyless:
            self.api_key = "no-key-local"
        self._max_retries = max_retries
        # 本机/局域网端点：长生成余量（与 LLMClient 同口径——冷启动首 token 可超 60s）
        if is_local_base_url(cfg.get("base_url") or "") and timeout == 60.0:
            timeout = 180.0
        self._timeout = timeout
        # 非 /v1 结尾则补（Anthropic 原生 /v1/messages；openmodel 等中转站 /v1/messages）
        if not self.base_url.endswith("/v1"):
            self.base_url += "/v1"
        self._endpoint = f"{self.base_url}/messages"

    @property
    def configured(self) -> bool:
        return bool(self.api_key) or self.keyless

    def not_configured_message(self) -> str:
        """未配置时可展示的文案（跟随 cc-switch 失败时给出具体原因与指引）。"""
        if self.follow_error:
            msg = f"跟随 cc-switch 失败：{self.follow_error}"
            return msg + (f"（{self.follow_hint}）" if self.follow_hint else "")
        return "LLM 未配置：请在设置页填写 API key。"

    def _not_configured_error(self) -> LLMNotConfiguredError:
        return LLMNotConfiguredError(self.not_configured_message())

    def _headers(self) -> dict:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    @staticmethod
    def _prune_orphan_tool_blocks(messages: list) -> list:
        """清洗落单的 tool_use / tool_result（Anthropic 系上游对配对是硬校验，落单即 400）。

        2026-10-12 实测：本地卡直连 api.deepseek.com/anthropic 时，历史里 OpenAI 时代的
        孤儿 tool_result 直接引发 400 "must have a corresponding tool_use"。
        规则：①tool_result 引用的 id 必须出现在更早的 assistant tool_use 里，否则剥掉；
             ②没有任何 tool_result 应答的 assistant tool_use 也剥掉（纯工具调用的空消息整条丢）。
        """
        seen_use: set[str] = set()
        cleaned: list = []
        for msg in messages:
            content = msg.get("content")
            if msg.get("role") == "assistant" and isinstance(content, list):
                seen_use |= {
                    str(b.get("id", "")) for b in content
                    if isinstance(b, dict) and b.get("type") == "tool_use"
                }
                cleaned.append(msg)
            elif msg.get("role") == "user" and isinstance(content, list):
                kept = [
                    b for b in content
                    if not (isinstance(b, dict) and b.get("type") == "tool_result")
                    or str(b.get("tool_use_id", "")) in seen_use
                ]
                if kept:
                    cleaned.append({**msg, "content": kept})
            else:
                cleaned.append(msg)

        answered: set[str] = set()
        for msg in cleaned:
            content = msg.get("content")
            if msg.get("role") == "user" and isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        answered.add(str(b.get("tool_use_id", "")))

        out: list = []
        for msg in cleaned:
            content = msg.get("content")
            if (msg.get("role") == "assistant" and isinstance(content, list)
                    and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content)):
                kept = [
                    b for b in content
                    if not (isinstance(b, dict) and b.get("type") == "tool_use")
                    or str(b.get("id", "")) in answered
                ]
                if kept:
                    out.append({**msg, "content": kept})
                # 纯 tool_use、无文本、无应答 → 整条丢弃
            else:
                out.append(msg)
        return out

    @staticmethod
    def _to_anthropic_part(part) -> dict:
        """OpenAI 风格 content part → Anthropic 块。

        线上 422（2026-11-08 实测）：图片以 OpenAI 形态
        `{"type":"image_url","image_url":{"url":"data:image/jpeg;base64,..."}}` 发到
        Anthropic 兼容上游，被 serde 直接拒绝——
        `messages[4].content: unknown variant 'image_url', expected one of
        'text','image','document','thinking',...`。用户看到的是「图片识别失败」。
        Anthropic 的图片块是 `{"type":"image","source":{type:base64|url,...}}`。
        """
        if not isinstance(part, dict):
            return {"type": "text", "text": str(part)}
        ptype = part.get("type")
        if ptype in ("text", "input_text"):
            return {"type": "text", "text": part.get("text", "")}
        if ptype == "image":
            return part
        if ptype == "image_url":
            url = ""
            raw = part.get("image_url")
            if isinstance(raw, dict):
                url = str(raw.get("url") or "")
            elif isinstance(raw, str):
                url = raw
            if url.startswith("data:"):
                try:
                    head, b64 = url.split(",", 1)
                    media = head[5:].split(";")[0] or "image/jpeg"
                    return {"type": "image", "source": {
                        "type": "base64", "media_type": media, "data": b64}}
                except ValueError:
                    return {"type": "text", "text": "[图片解析失败]"}
            if url:
                return {"type": "image", "source": {"type": "url", "url": url}}
            return {"type": "text", "text": "[图片缺失]"}
        if ptype == "document":
            return {"type": "text", "text": "[文档附件已忽略]"}
        if part.get("text"):
            return {"type": "text", "text": str(part["text"])}
        return {"type": "text", "text": ""}

    def _build_payload(self, messages, tools, tool_choice, temperature, model) -> dict:
        system_parts, api_messages = [], []
        for m in messages:
            if m.get("role") == "system":
                system_parts.append(m.get("content", ""))
            elif m.get("role") == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": m.get("tool_call_id", ""),
                    "content": str(m.get("content", "")),
                }
                # 连续 tool 结果并入同一条 user 消息：Anthropic 期望一个 assistant 回合的
                # 全部 tool_result 出现在紧随其后的 user 消息里，而不是拆成多条。
                if (api_messages and api_messages[-1].get("role") == "user"
                        and isinstance(api_messages[-1].get("content"), list)
                        and all(isinstance(b, dict) and b.get("type") == "tool_result"
                                for b in api_messages[-1]["content"])):
                    api_messages[-1]["content"].append(block)
                else:
                    api_messages.append({"role": "user", "content": [block]})
            elif m.get("role") == "assistant" and m.get("tool_calls"):
                # Anthropic 硬校验：每个 tool_result 都必须有对应的 tool_use（同一条 assistant
                # 消息内）。历史是 OpenAI 风格（assistant.tool_calls + role=tool），必须转成
                # tool_use 块，否则上游直接 400：
                #   "tool_use_id found in tool_result blocks ... must have a corresponding tool_use"
                # （2026-10-12 本地卡直连 api.deepseek.com/anthropic 实测踩中；云端代理路径同理）
                content = m.get("content", "")
                blocks: list = []
                if isinstance(content, str) and content.strip():
                    blocks.append({"type": "text", "text": content})
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args) if args.strip() else {}
                        except json.JSONDecodeError:
                            args = {}
                    elif not isinstance(args, dict):
                        args = {}
                    blocks.append({
                        "type": "tool_use",
                        "id": tc.get("id", ""),
                        "name": fn.get("name", tc.get("name", "")),
                        "input": args,
                    })
                api_messages.append({"role": "assistant", "content": blocks})
            else:
                content = m.get("content", "")
                if isinstance(content, list):
                    content = [
                        AnthropicMessagesClient._to_anthropic_part(part) for part in content
                    ]
                api_messages.append({"role": m.get("role", "user"), "content": content})
        # —— 孤儿配对清洗（历史里可能残留落单的 tool_use / tool_result，上游硬校验即 400）——
        api_messages = AnthropicMessagesClient._prune_orphan_tool_blocks(api_messages)
        payload = {
            "model": model or self.model,
            "max_tokens": 32_000,
            "messages": api_messages,
            "temperature": temperature,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = []
            for t in tools:
                fn = t.get("function", t)
                payload["tools"].append({
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
                })
            payload["tool_choice"] = {"type": "auto"} if tool_choice == "auto" else {"type": "auto"}
        return payload

    def _open_stream(self, payload: dict):
        """打开流式请求，返回 (client, stream)。调用方 with stream 后必须 client.close()。"""
        import httpx
        body = dict(payload)
        body["stream"] = True
        last_err = None
        for attempt in range(self._max_retries + 1):
            client = httpx.Client(timeout=self._timeout)
            try:
                stream = client.stream("POST", self._endpoint, headers=self._headers(), json=body)
                return client, stream
            except (httpx.TimeoutException, httpx.TransportError) as e:
                client.close()
                last_err = e
                if attempt < self._max_retries:
                    time.sleep(_retry_delay_s(attempt))
                    continue
                raise
        raise last_err  # type: ignore[misc]

    def _request(self, payload: dict, stream: bool):
        import httpx
        body = dict(payload)
        if stream:
            body["stream"] = True
        last_err = None
        for attempt in range(self._max_retries + 1):
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    if stream:
                        return client.stream(
                            "POST", self._endpoint, headers=self._headers(), json=body,
                        )
                    resp = client.post(self._endpoint, headers=self._headers(), json=body)
                    if resp.status_code in (429, 502, 503, 504) and attempt < self._max_retries:
                        time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(resp.headers)))
                        continue
                    if resp.status_code >= 400:
                        # 带上响应体：上游 4xx 的 detail（max_tokens 超限 / 模型名错 / 字段不认）
                        # 是定位唯一依据。裸 httpx 文案（"...For more info"）对用户与排查都无用。
                        _detail = (resp.text or "")[:300].replace("\n", " ")
                        _ra = _retry_after_from_headers(resp.headers)
                        if _ra:
                            _detail += f" [retry-after={_ra:g}]"
                        raise RuntimeError(f"HTTP {resp.status_code}: {_detail}")
                    return resp.json()
            except (httpx.HTTPStatusError, httpx.TimeoutException, httpx.TransportError) as e:
                last_err = e
                if e.__class__.__name__ == "HTTPStatusError":
                    code = e.response.status_code
                    if code in (429, 502, 503, 504) and attempt < self._max_retries:
                        time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(e.response.headers)))
                        continue
                elif attempt < self._max_retries:
                    time.sleep(_retry_delay_s(attempt))
                    continue
                raise RuntimeError(_http_error_text(e)) from e
        raise last_err  # type: ignore[misc]

    @staticmethod
    def _extract_text(content: list) -> str:
        return "".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )

    @staticmethod
    def _extract_tool_calls(content: list) -> list:
        calls = []
        for _i, b in enumerate(content):
            if isinstance(b, dict) and b.get("type") == "tool_use":
                calls.append({
                    "id": b.get("id") or f"call_{_i}",   # 缺 id 兜底（dsh assembler 同款）
                    "type": "function",
                    "function": {
                        "name": b.get("name", ""),
                        "arguments": json.dumps(b.get("input", {}), ensure_ascii=False),
                    },
                })
        return calls

    def chat(self, messages, *, tools=None, tool_choice="auto", temperature=0.2,
             model=None, reasoning=None, reasoning_effort=None) -> dict:
        if not self.api_key:
            raise self._not_configured_error()
        payload = self._build_payload(messages, tools, tool_choice, temperature, model)
        data = self._request(payload, stream=False)
        content = data.get("content", [])
        return {
            "role": "assistant",
            "content": self._extract_text(content),
            "tool_calls": self._extract_tool_calls(content) or None,
            "stop_reason": data.get("stop_reason", ""),
            "usage": _normalize_usage(data.get("usage")),
        }

    def chat_stream(self, messages, *, tools=None, tool_choice="auto", temperature=0.2,
                    model=None, reasoning_effort=None) -> Iterator[dict]:
        if not self.api_key:
            raise self._not_configured_error()
        payload = self._build_payload(messages, tools, tool_choice, temperature, model)
        client, stream = self._open_stream(payload)
        try:
            with stream as resp:
                if resp.status_code >= 400:
                    # 与 _request 同口径：把上游 4xx 响应体带出来（裸 httpx 文案对用户/排查无用）
                    _detail = (resp.read() or b"").decode("utf-8", "ignore")[:300].replace("\n", " ")
                    _ra = _retry_after_from_headers(resp.headers)
                    if _ra:
                        _detail += f" [retry-after={_ra:g}]"
                    raise RuntimeError(f"HTTP {resp.status_code}: {_detail}")
                acc_content: list = []
                # tool_use 的 input 以 JSON 分片流式到达：按事件的 content_block index 攒原始字符串，
                # content_block_stop 时再整体解析（历史 bug：拿事件 index 直接索引 acc_content +
                # 把半截 JSON 当完整解析 → 文本分片一多 index 即错位，工具参数整段丢失，args_json={}）
                tool_acc: dict[int, dict] = {}
                usage: dict = {}     # message_start / message_delta 累加（dsh token-meter 同口径）
                saw_stop = False     # 必须见到 message_stop（或 [DONE]）才算正常结束
                stop_reason = ""     # end_turn / tool_use / max_tokens
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    raw = line[len("data:"):].strip()
                    if raw == "[DONE]":
                        saw_stop = True
                        break
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    etype = ev.get("type", "")
                    if etype == "error":
                        # Anthropic 流中途错误（overloaded / rate_limit…）——绝不静默吞掉：
                        # 否则半截输出被当完整回复、也不会触发重试（dsh sse.ts 同口径：throw）
                        _e = ev.get("error") or {}
                        _et = str(_e.get("type") or "error")
                        _code = {"overloaded_error": 529, "rate_limit_error": 429,
                                 "api_error": 500}.get(_et, 400)
                        raise RuntimeError(
                            f"HTTP {_code}: 上游流式错误 {_et}: {str(_e.get('message') or '')[:200]}"
                        )
                    if etype == "message_start":
                        # usage 首包（input / cache 桶；output 在 message_delta 里累计）
                        for _k, _v in ((ev.get("message") or {}).get("usage") or {}).items():
                            if isinstance(_v, int) and _v >= 0:
                                usage[_k] = _v
                    elif etype == "content_block_start":
                        blk = ev.get("content_block", {}) or {}
                        if blk.get("type") == "tool_use":
                            _start_input = blk.get("input")
                            tool_acc[ev.get("index", 0)] = {
                                "block": {
                                    "type": "tool_use",
                                    # 缺 id 兜底（dsh assembler：call-{index}）——空 id 的 tool_result
                                    # 下一轮无法配对，必须在这里给身份
                                    "id": blk.get("id") or f"call_{ev.get('index', 0)}",
                                    "name": blk.get("name", ""),
                                    # 有的兼容端点直接在 start 里给完整 input（不再发分片），要认
                                    "input": _start_input if isinstance(_start_input, dict) else {},
                                },
                                "json": "",
                            }
                        elif blk.get("type") == "text" and blk.get("text"):
                            # 有的端点把首个文本片放在 start 里（dsh translate 同款兼容）
                            acc_content.append({"type": "text", "text": str(blk["text"])})
                            yield {"type": "content_delta", "text": str(blk["text"])}
                    elif etype == "message_delta":
                        # stop_reason 与累计 usage（output 桶）都在这里
                        _d = ev.get("delta", {}) or {}
                        if _d.get("stop_reason"):
                            stop_reason = str(_d["stop_reason"])
                        for _k, _v in (ev.get("usage") or {}).items():
                            if isinstance(_v, int) and _v >= 0:
                                usage[_k] = _v
                    elif etype == "content_block_delta":
                        delta = ev.get("delta", {})
                        if delta.get("type") == "text_delta":
                            acc_content.append({"type": "text", "text": delta.get("text", "")})
                            yield {"type": "content_delta", "text": delta.get("text", "")}
                        elif delta.get("type") == "input_json_delta":
                            slot = tool_acc.get(ev.get("index", 0))
                            if slot is not None:
                                slot["json"] += delta.get("partial_json", "")
                    elif etype == "content_block_stop":
                        _slot = tool_acc.pop(ev.get("index", 0), None)
                        if _slot is not None:
                            _raw = _slot["json"].strip()
                            if _raw:
                                try:
                                    _parsed = json.loads(_raw)
                                    if isinstance(_parsed, dict):
                                        _slot["block"]["input"] = _parsed
                                except json.JSONDecodeError:
                                    pass  # 分片不完整：保留 start 的 input，绝不吞掉整轮
                            acc_content.append(_slot["block"])
                    elif etype == "message_stop":
                        saw_stop = True
                        break
                # 收尾：未收到 content_block_stop 的 tool_use 一并解析并入（按 index 排序）
                for _idx in sorted(tool_acc):
                    _slot = tool_acc[_idx]
                    _raw = _slot["json"].strip()
                    if _raw:
                        try:
                            _parsed = json.loads(_raw)
                            if isinstance(_parsed, dict):
                                _slot["block"]["input"] = _parsed
                        except json.JSONDecodeError:
                            pass
                    acc_content.append(_slot["block"])
                # dsh 口径（translate.ts）：流没走到 message_stop = 半截输出，绝不能当完整回复
                if not saw_stop:
                    raise RuntimeError(
                        "上游连接中断：响应流提前结束（stream closed before message_stop）"
                    )
                _tool_calls = self._extract_tool_calls(acc_content) or None
                if _tool_calls and any(
                    not str(t.get("function", {}).get("name") or "").strip() for t in _tool_calls
                ):
                    # 空工具名无法派发（dsh translate：bad tool identity → malformed response，
                    # 而不是喂给工具注册表报 unknown tool ""）
                    raise RuntimeError("上游返回了无效的工具调用（工具名称为空，bad tool identity）")
                final = {
                    "role": "assistant",
                    "content": self._extract_text(acc_content),
                    "tool_calls": _tool_calls,
                    # 归一化终点：stop_reason（max_tokens 截断 → 调用方丢弃工具调用）
                    # + usage（统计条数据源）
                    "stop_reason": stop_reason or ("tool_use" if _tool_calls else "end_turn"),
                    "usage": _normalize_usage(usage),
                }
                yield {"type": "message", "message": final}
        finally:
            client.close()


_default: LLMClient | None = None


def get_client(refresh: bool = False) -> LLMClient:
    """取默认客户端。配置保存后调用 get_client(refresh=True) 重建以生效。"""
    global _default
    if _default is None or refresh:
        active = get_active_config()
        if active.get("api_mode") == "anthropic_messages":
            _default = AnthropicMessagesClient()  # type: ignore[assignment]
        else:
            _default = LLMClient()
    return _default


def _is_cloud_retryable(e: Exception) -> bool:
    """CloudLLMClient 可自动重试的网络类错误（与 agent_loop._is_retryable_llm_error 对齐）。"""
    s = str(e).lower()
    return any(k in s for k in (
        "timed out", "timeout", "remote end closed", "connection reset",
        "10054", "connectionerror", "remotedisconnected", "eof",
        "connection aborted", "connection refused",
        "429", "502", "503", "504", "too many requests", "bad gateway",
        "service unavailable",
        # 2026-10-12 新增（对齐 dsh 分类）：Anthropic 流式错误事件（overloaded/529/500）
        # 与「流提前结束（stream closed）」——半截输出必须重试而不是当完成
        "529", "overloaded", "http 500", "stream closed",
    ))


# 不可重试类错误文案标记（服务器 429 detail 精确关键词，2026-10-10）：额度不足 / 轮数上限 /
# 限流阻断——重试无意义，应立即以语义化错误上抛（分类器需精确分派文案）。
# 与 llm_runtime._TERMINAL_MARKERS 保持同步。
_TERMINAL_429_MARKERS = ("额度不足", "额度已用完", "最多运行", "临时阻断", "异常高频",
                         "本地引擎会员",
                         # 英文配额文案（dsh QUOTA 码同口径：账号配额耗尽 = 终止，重试无意义）
                         "insufficient balance", "insufficient quota", "insufficient credits",
                         "quota exceeded", "credit balance", "out of credits")


def _http_error_text(e: Exception) -> str:
    """HTTP 错误归一化：提取服务器响应 detail（429 区分轮数/额度/RPS/阻断的关键）。

    - httpx.HTTPStatusError（chat_stream 路径）→ "HTTP {code}: {detail}"
    - urllib.error.HTTPError（chat 路径）→ 同上；无 detail 时附 reason
    - 其他异常 → str(e) 原样
    """
    try:
        if e.__class__.__name__ == "HTTPStatusError":
            resp = e.response  # type: ignore[attr-defined]
            code = resp.status_code
            detail = ""
            try:
                detail = resp.json().get("detail", "") or ""
            except Exception:  # noqa: BLE001
                pass
            return f"HTTP {code}: {detail}" if detail else f"HTTP {code}"
        code = getattr(e, "code", None)
        if code is not None:
            detail = ""
            try:
                body = e.read().decode("utf-8", "ignore")  # type: ignore[attr-defined]
                detail = json.loads(body).get("detail", "") or ""
            except Exception:  # noqa: BLE001
                pass
            if detail:
                return f"HTTP {code}: {detail}"
            reason = getattr(e, "reason", "") or ""
            return f"HTTP {code}: {reason}"
    except Exception:  # noqa: BLE001
        pass
    return str(e)


class CloudLLMClient:
    """云端引擎客户端：通过 早睡 (EarlyZ) Auth Server 代理 LLM 调用。
    接口签名与 LLMClient 保持一致（chat / chat_stream / configured），
    调用方无需感知差异。"""

    def __init__(self, auth_token: str, auth_base: str | None = None,
                 task_id: str = "", device_fp: str = ""):
        self.auth_token = auth_token
        self.task_id = task_id
        self.device_fp = device_fp
        self.auth_base = (
            auth_base
            or os.environ.get("EARLYZ_AUTH_BASE")
            or "https://baolongzhanshen.cn"  # earlyz.cn 未迁移禁指向(2026-08-29)
        ).rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.auth_token)

    def not_configured_message(self) -> str:
        """未配置时可展示的文案（云端客户端：登录后即有令牌）。"""
        return "云端引擎需要先登录早睡账号，请在设置页登录后重试。"

    def get_task_stats(self, task_id: str) -> dict | None:
        """P1 底部统计条：auth-server 任务级 LLM 统计（tokens/缓存/首 token/耗时）。"""
        try:
            import httpx
            url = f"{self.auth_base}/api/llm-tasks/{task_id}/stats"
            headers = {"Authorization": f"Bearer {self.auth_token}"}
            resp = httpx.get(url, headers=headers, timeout=5.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception:  # noqa: BLE001 — 统计失败不阻断交付
            return None
        return None

    @staticmethod
    def _prune_orphan_tool_messages(messages: list) -> list:
        """OpenAI 风格历史的孤儿配对清洗。

        与 Anthropic 侧同理：role=tool 的 tool_call_id 必须来自更早的 assistant.tool_calls，
        assistant.tool_calls 里没有结果应答的条目也剥掉——上游（含代理转发到 DeepSeek）对
        tool 配对是硬校验，历史里跨协议时代留下的落单消息会直接 400。
        """
        seen_ids: set[str] = set()
        cleaned: list = []
        for m in messages:
            role = m.get("role")
            if role == "assistant":
                tcs = m.get("tool_calls") or []
                if tcs:
                    seen_ids |= {str(t.get("id", "")) for t in tcs}
                cleaned.append(m)
            elif role == "tool":
                if str(m.get("tool_call_id", "")) in seen_ids:
                    cleaned.append(m)
            else:
                cleaned.append(m)

        answered = {
            str(m.get("tool_call_id", "")) for m in cleaned if m.get("role") == "tool"
        }
        out: list = []
        for m in cleaned:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                kept = [t for t in m["tool_calls"] if str(t.get("id", "")) in answered]
                if kept:
                    out.append({**m, "tool_calls": kept})
                elif str(m.get("content") or "").strip():
                    out.append({k: v for k, v in m.items() if k != "tool_calls"})
                # 纯 tool_calls、无文本、无应答 → 整条丢弃
            else:
                out.append(m)
        return out

    def _build_payload(self, messages, tools, tool_choice, temperature, model,
                       reasoning: bool | None = None, reasoning_effort=None):
        messages = self._prune_orphan_tool_messages(list(messages))
        payload: dict = {
            "model": model or "deepseek-flash",
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if reasoning is False:
            payload["reasoning"] = False
        # 推理等级：off 也要发出去（代理按 dsh 约定转 thinking.disabled），
        # 旧档位 medium 服务端已不支持 → 回落 high。
        _eff = (reasoning_effort or "").strip().lower()
        if _eff == "medium":
            _eff = "high"
        if _eff:
            payload["reasoning_effort"] = _eff
        return payload

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.auth_token}",
            "Content-Type": "application/json",
            "X-Task-ID": self.task_id,
            "X-Request-ID": uuid.uuid4().hex,
            "X-Device-FP": self.device_fp,
        }

    def chat(self, messages, *, tools=None, tool_choice="auto", temperature=0.2,
             model=None, reasoning: bool | None = None, reasoning_effort=None):
        """非流式：POST 到 auth server /api/llm-proxy。网络类错误自动重试 3 次（退避）。"""
        import urllib.request
        import urllib.error
        import time as _time
        from secure_http import urlopen_verified as _urlopen_verified
        payload = self._build_payload(
            messages, tools, tool_choice, temperature, model, reasoning,
            reasoning_effort=reasoning_effort,
        )
        payload["stream"] = False
        last_err = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    f"{self.auth_base}/api/llm-proxy",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=self._headers(),
                )
                with _urlopen_verified(req, timeout=120) as resp:
                    data = json.loads(resp.read())
                break
            except Exception as e:
                last_err = e
                norm = _http_error_text(e)
                # 额度 / 轮数 / 阻断类：重试无意义 → 立即语义化上抛（分类器分派准确文案）
                if (attempt < 2 and _is_cloud_retryable(e)
                        and not any(k in norm.lower() for k in _TERMINAL_429_MARKERS)):
                    _time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(getattr(e, "headers", None))))
                    continue
                raise RuntimeError(norm) from e
        # 归一化为与 LLMClient.chat() 相同的返回格式
        choice = data["choices"][0]
        msg = choice["message"]
        out = {"role": "assistant", "content": msg.get("content", "") or ""}
        if msg.get("tool_calls"):
            out["tool_calls"] = msg["tool_calls"]
        return out

    def chat_stream(self, messages, *, tools=None, tool_choice="auto", temperature=0.2, model=None,
                    reasoning_effort=None):
        """流式：POST stream=True，逐块 yield。网络类错误自动重试；HTTP 错误归一化（429 语义化）。

        2026-10-10 修复：此前建立流时裸调 urlopen，429 原始异常丢服务器 detail →
        分类器认不出「任务或会员 Token 额度不足」，错报「服务器繁忙（请求过于频繁）」。
        """
        import urllib.request
        import time as _time
        from secure_http import urlopen_verified as _urlopen_verified
        payload = self._build_payload(messages, tools, tool_choice, temperature, model,
                                      reasoning_effort=reasoning_effort)
        payload["stream"] = True
        req = urllib.request.Request(
            f"{self.auth_base}/api/llm-proxy",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
        )
        # 建立流：可重试错误退避重试（2、3 秒）；额度 / 轮数 / 阻断类不重试，立即归一化上抛
        last_err: Exception | None = None
        resp = None
        for attempt in range(3):
            try:
                resp = _urlopen_verified(req, timeout=120)
                break
            except Exception as e:
                last_err = e
                norm = _http_error_text(e)
                if (attempt < 2 and _is_cloud_retryable(e)
                        and not any(k in norm.lower() for k in _TERMINAL_429_MARKERS)):
                    _time.sleep(_retry_delay_s(attempt, _retry_after_from_headers(getattr(e, "headers", None))))
                    continue
                raise RuntimeError(norm) from e
        if resp is None:  # 保险：循环未建立流也未抛出（不应到达）
            raise RuntimeError(_http_error_text(last_err) if last_err else "LLM 请求失败")
        # 手动解析 SSE 流，yield 归一化事件（与 LLMClient.chat_stream 同形）
        with resp:
            content_parts = []
            tc_acc = {}
            finish_reason: str | None = None
            usage: dict = {}
            buffer = b""
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                buffer += chunk
                while b"\n\n" in buffer:
                    line, buffer = buffer.split(b"\n\n", 1)
                    for raw_line in line.split(b"\n"):
                        if raw_line.startswith(b"data: "):
                            try:
                                evt = json.loads(raw_line[6:])
                                choices = evt.get("choices", [])
                                if not choices:
                                    continue
                                _fr = choices[0].get("finish_reason")
                                if _fr:
                                    finish_reason = _fr
                                if evt.get("usage"):
                                    usage = evt["usage"]
                                delta = choices[0].get("delta", {})
                                if delta.get("content"):
                                    content_parts.append(delta["content"])
                                    yield {"type": "content_delta", "text": delta["content"]}
                                for tc in delta.get("tool_calls", []) or []:
                                    idx = tc.get("index", 0)
                                    slot = tc_acc.setdefault(idx, {"id": None, "name": "", "arguments": ""})
                                    if tc.get("id"):
                                        slot["id"] = tc["id"]
                                    fn = tc.get("function", {})
                                    if fn.get("name") and not slot["name"]:
                                        slot["name"] = fn["name"]  # 身份不拼接（dsh acceptIdentity）
                                    if fn.get("arguments"):
                                        slot["arguments"] += fn["arguments"]
                            except json.JSONDecodeError:
                                pass
            # 末尾 yield 完整 message
            final = {"role": "assistant", "content": "".join(content_parts)}
            if tc_acc:
                final["tool_calls"] = [
                    {"id": slot["id"] or f"call_{idx}", "type": "function",
                     "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"}}
                    for idx, slot in sorted(tc_acc.items())
                ]
                if any(not str(t["function"]["name"] or "").strip() for t in final["tool_calls"]):
                    raise RuntimeError("上游返回了无效的工具调用（工具名称为空，bad tool identity）")
            _sr = {"length": "max_tokens", "tool_calls": "tool_use", "stop": "end_turn"}.get(
                finish_reason or "", finish_reason or ""
            )
            final["stop_reason"] = _sr or ("tool_use" if final.get("tool_calls") else "end_turn")
            final["usage"] = _normalize_usage(usage)
            yield {"type": "message", "message": final}


def get_client_for_mode(engine_mode: str = "local", auth_token: str = "", refresh: bool = False,
                        task_id: str = "", device_fp: str = "") -> LLMClient | CloudLLMClient:
    """根据引擎模式返回对应的 LLM 客户端。
    - local: 返回 LLMClient（本地 API Key）
    - cloud: 返回 CloudLLMClient（服务器代理）
    """
    if engine_mode == "cloud" and auth_token:
        return CloudLLMClient(auth_token, task_id=task_id, device_fp=device_fp)
    return get_client(refresh=refresh)


def _models_url_candidates(base_url: str) -> list[str]:
    """模型列表候选地址（OpenAI 兼容 ``/models``），按推导顺序返回。

    不少供应商给 Anthropic 协议单独开一个端点（如 ``https://api.deepseek.com/anthropic``），
    该端点自身没有模型列表接口，但**同一把 Key 的 OpenAI 兼容端点是有的**。
    因此按「去掉 ``/anthropic``、``/v1`` 等后缀再补 ``/v1/models``」推导若干候选，逐个试。
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return []
    roots = [base]
    for suffix in ("/anthropic/v1", "/anthropic", "/claude/v1", "/claude"):
        if base.endswith(suffix):
            roots.append(base[: -len(suffix)])
    cands: list[str] = []
    for root in roots:
        root = root.rstrip("/")
        if root.endswith("/v1"):
            cands += [f"{root}/models", f"{root[:-3].rstrip('/')}/models"]
        else:
            cands += [f"{root}/v1/models", f"{root}/models"]
    out: list[str] = []
    seen: set[str] = set()
    for u in cands:
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _fetch_models_once(url: str, api_key: str) -> dict:
    """单个地址拉一次模型列表。Returns {ok, models, count} 或 {ok:False, error, auth_failed?}。"""
    import urllib.request

    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = []
        for m in data.get("data", []) or []:
            mid = m.get("id") or m.get("name") or ""
            if mid:
                items.append({"id": mid, "name": mid})
        if not items:
            return {"ok": False, "error": f"{url} 返回了空的模型列表"}
        return {"ok": True, "models": items, "count": len(items), "via_url": url}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"ok": False, "auth_failed": True,
                    "error": f"鉴权失败（HTTP {e.code}）：API KEY 无效或无权访问模型列表，请改用「测试连接」或手动填写"}
        return {"ok": False, "error": f"{url} 返回 HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{url} 连接失败：{e}"}


def fetch_models_for(cfg: dict) -> dict:
    """拉取厂商/中转站的模型列表（供设置页模型下拉）。

    - OpenAI 兼容：GET {base_url}/models（bearer）
    - Anthropic 兼容端点：先试自身，失败再试同一 Key 的 OpenAI 兼容兄弟端点
      （如 ``api.deepseek.com/anthropic`` → ``api.deepseek.com/v1/models``）；
      Claude 官方（api.anthropic.com）无模型列表端点 → ok=False + 提示手填
    Returns:
        {ok, models: [{id, name}], count?, via_url?, error?, manual?}
    """
    provider = cfg.get("provider") or ""
    prov = get_provider(provider) or {}
    api_mode = cfg.get("api_mode") or prov.get("api_mode", "chat_completions")
    base_url = (cfg.get("base_url") or prov.get("base_url", "")).rstrip("/")
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        # 回退已存 key——仅限同一接口地址（与 _test_llm 一致；安全审查 C1）
        api_key = stored_key_for(base_url)
    if not base_url:
        return {"ok": False, "error": "请先填写接口地址"}
    if not api_key:
        return {"ok": False, "error": "请先填写 API KEY"}
    if api_mode == "anthropic_messages" and "anthropic.com" in base_url:
        return {"ok": False, "error": "Claude 官方 API 不提供模型列表，请手动填写模型名称（如 claude-sonnet-4-5）",
                "manual": True}

    last_err = ""
    for url in _models_url_candidates(base_url):
        r = _fetch_models_once(url, api_key)
        if r.get("ok"):
            # 兄弟端点取到的列表里，Anthropic 协议仍用同一批模型名（第三方多为同名模型）
            if api_mode == "anthropic_messages" and not base_url.startswith(url):
                r["note"] = f"该供应商的 Anthropic 端点没有模型列表接口，列表取自 {url}"
            return r
        last_err = r.get("error") or last_err
        if r.get("auth_failed"):
            return r
    return {"ok": False, "manual": True,
            "error": (last_err or "无法获取模型列表") + "，请手动填写模型名称"}
