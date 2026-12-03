"""LLM 运行时层（架构文档 §20.6 分层重构——P0）。

从 agent_loop 抽出的 LLM 客户端构造/重试/退避/用量聚合。
行为零变化：只移动代码，不改变语义；SSE 事件契约不变（前端无感知）。

- create_client：engine_mode → LLMClient（BYOK/Cloud）
- is_retryable_llm_error：429/10054/超时/连接瞬断
- chat_with_retry：非流式调用 + 自动重试（最多 3 次，3s 退避）
- aggregate_usage：调用统计聚合（P1 底部统计条的数据源辅助）
"""
from __future__ import annotations

import time

from llm_client import get_client_for_mode, LLMNotConfiguredError  # noqa: F401


def create_client(engine_mode: str = "local", auth_token: str = "",
                  task_id: str = "", device_fp: str = ""):
    """构造 LLM 客户端（本地厂商/BYOK/云端引擎——单一入口）。"""
    return get_client_for_mode(
        engine_mode, auth_token, task_id=task_id, device_fp=device_fp
    )


def is_retryable_llm_error(err: str) -> bool:
    """LLM 调用可自动重试的错误：服务繁忙（429/10054）或网络瞬断（超时/连接被关/重置）。"""
    low = err.lower()
    return any(k in low for k in (
        "429", "too many requests", "10054",
        "timed out", "timeout",
        "remote end closed", "connection reset", "badstatusline",
        "connectionerror", "remotedisconnected", "eof",
        "connection aborted", "connection refused",
        "502", "503", "504", "bad gateway", "service unavailable",
        # 2026-10-12 新增（对齐 dsh 分类）：Anthropic 流式错误事件与流提前结束
        "529", "overloaded", "http 500", "stream closed",
    ))


def retry_reason(err: str) -> str:
    """重试原因的中文文案（429 → 服务繁忙；其他 → 网络连接异常）。"""
    low = err.lower()
    return "服务繁忙" if ("429" in low or "too many requests" in low) else "网络连接异常"


# 不可自动重试类错误（2026-10-10）：Token 额度不足 / 轮数上限 / 限流阻断——重试无意义。
# （llm_client._TERMINAL_429_MARKERS 与其保持同步。）
_TERMINAL_MARKERS = ("额度不足", "额度已用完", "最多运行", "临时阻断", "异常高频",
                     "本地引擎会员",
                     # 英文配额文案（对齐 dsh QUOTA 码：账号配额耗尽 = 终止，重试无意义）
                     "insufficient balance", "insufficient quota", "insufficient credits",
                     "quota exceeded", "credit balance", "out of credits")


def is_terminal_llm_error(err: str) -> bool:
    """True = 重试无意义（额度/轮数/阻断类），调用方应直接给 busy_reply(err) 文案。"""
    return any(k in err.lower() for k in _TERMINAL_MARKERS)


def busy_reply(err: str) -> str:
    """429 文案分派（按服务器 detail 精确关键词）。agent_loop._busy_reply 委托本函数。"""
    low = err.lower()
    if any(k in low for k in ("insufficient balance", "insufficient quota", "insufficient credits",
                              "quota exceeded", "credit balance", "out of credits")):
        return ("模型服务商的账户余额或配额不足。请在「设置 → 模型」更换可用的 API Key，"
                "或到对应服务商平台充值后重试。")
    if "429" in err or "too many requests" in err:
        if "最多运行" in err:
            return "排版步骤较多，本轮已达到服务端轮数上限。请点击「继续」接着处理（新一轮重新计算）。"
        if "本地引擎会员" in err:
            # 服务端明确拒绝：BYOK 卡没有云端额度（2026-10-12）
            return "本地引擎会员不能使用云端模型：请在「设置」里选择本地引擎并配置自己的 API Key。"
        if "Token 额度不足" in err or "额度不足" in err or "额度已用完" in err:
            if "任务" in err:
                return "本轮任务的 Token 额度已用完（单任务上限）。点「继续」开新一轮即可接着处理。"
            return "会员 Token 额度已用完，请检查订阅或稍后再试。"
        if "异常高频" in err or "临时阻断" in err:
            return "检测到异常高频请求，已临时限流。请稍等 15 分钟后重试。"
        if "次数已达上限" in err or "频繁" in err:
            return "请求过于频繁，请稍等 1-2 分钟再试。"
        return "服务器繁忙（请求过于频繁），请稍等 1-2 分钟再试。"
    return "网络连接异常或服务繁忙，请稍后重试。"


def chat_with_retry(client, msgs, *, tools, tool_choice="auto", temperature=0.2,
                    model=None, reasoning_effort=None,
                    max_tries: int = 3, on_retry=None):
    """非流式 LLM 调用 + 自动重试。

    Returns:
        (msg, None) 成功；或 (None, 错误消息文案) 最终失败（已含重试耗尽/不可重试原因）。
    """
    tries = 0
    while True:
        try:
            msg = client.chat(msgs, tools=tools, tool_choice=tool_choice,
                              temperature=temperature, model=model,
                              reasoning_effort=reasoning_effort)
            return msg, None
        except LLMNotConfiguredError as e:
            return None, str(e)
        except Exception as e:
            err = str(e)
            if is_terminal_llm_error(err):
                # 额度 / 轮数 / 阻断类：重试无意义，直接给准确文案（2026-10-10）
                return None, busy_reply(err)
            if is_retryable_llm_error(err):
                tries += 1
                if tries >= max_tries:
                    return None, "网络连接异常或服务繁忙，请稍后重试。"
                if on_retry:
                    on_retry(retry_reason(err), tries)
                time.sleep(3)
                continue
            return None, f"LLM 请求失败: {e}"


def aggregate_usage(usage_rows: list[dict]) -> dict:
    """调用统计聚合（P1 底部统计条）——auth server 的 llm_requests 已提供任务级
    聚合；本函数用于本地侧（如 tool_calls 审计表）的轻量汇总。"""
    total = {
        "requests": len(usage_rows),
        "actual_tokens": sum(int(r.get("actual_tokens") or 0) for r in usage_rows),
        "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in usage_rows),
        "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in usage_rows),
        "cache_hit_tokens": sum(int(r.get("cache_hit_tokens") or 0) for r in usage_rows),
        "duration_ms": sum(int(r.get("duration_ms") or 0) for r in usage_rows),
    }
    return total
