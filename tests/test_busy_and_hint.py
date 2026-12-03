"""客户端 429 文案分派 + 错误归一化 + 建议层动作清单（2026-08-25 轮数上限实证）。"""

import httpx
import pytest


# ── _busy_reply：429 文案分派 ──────────────────────────────────

def test_busy_reply_round_limit():
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 单个任务最多运行 6 轮")
    assert "轮数上限" in r


def test_busy_reply_token_quota():
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 任务或会员 Token 额度不足")
    assert "Token 额度已用完" in r


def test_busy_reply_byok_cloud_refusal():
    """2026-10-12 事故：BYOK 会员被误判成云端会员，服务端明确拒绝时文案要说人话。"""
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 本地引擎会员不能使用云端模型：请在「设置」里选择本地引擎并配置自己的 API Key")
    assert "本地引擎会员不能使用云端模型" in r
    assert "会员 Token 额度已用完" not in r


def test_busy_reply_task_quota_not_confused_with_member_quota():
    """单任务上限 ≠ 会员额度：不能把两者混为一谈（服务端 detail 是「任务或会员…」）。"""
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 任务或会员 Token 额度不足")
    assert "单任务上限" in r


def test_busy_reply_abuse_block():
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 异常高频请求已临时阻断")
    assert "临时限流" in r


def test_busy_reply_rps_limit():
    from api.agent_loop import _busy_reply
    r = _busy_reply("HTTP 429: 每分钟请求次数已达上限")
    assert "请求过于频繁" in r


def test_busy_reply_generic_429():
    from api.agent_loop import _busy_reply
    assert "服务器繁忙" in _busy_reply("HTTP Error 429: Too Many Requests")


def test_busy_reply_network():
    from api.agent_loop import _busy_reply
    assert "网络连接异常" in _busy_reply("timed out after 120s")


# ── _http_error_text：detail 提取 ───────────────────────────────

def test_http_error_text_httpx_with_detail():
    from api.llm_client import _http_error_text
    req = httpx.Request("POST", "https://x/api/llm-proxy")
    resp = httpx.Response(429, json={"detail": "单个任务最多运行 16 轮"}, request=req)
    err = httpx.HTTPStatusError("429", request=req, response=resp)
    assert _http_error_text(err) == "HTTP 429: 单个任务最多运行 16 轮"


def test_http_error_text_httpx_no_detail():
    from api.llm_client import _http_error_text
    req = httpx.Request("POST", "https://x/api/llm-proxy")
    resp = httpx.Response(502, request=req)
    err = httpx.HTTPStatusError("502", request=req, response=resp)
    assert _http_error_text(err) == "HTTP 502"


# ── _suggest_action_hint：白名单动作清单 ─────────────────────────

def test_suggest_action_hint_contains_real_actions():
    from api.agent_loop import _suggest_action_hint
    hint = _suggest_action_hint()
    assert "bold_toc_page_numbers" in hint
    assert "clean_heading_text" in hint
    assert "set_paragraph_format" in hint
    # 参数要点（2026-08-26 真机：clean 空 params 假成功修复）
    assert "text_snippet" in hint
    # 幻想名不在清单（2026-08-25 真机 LLM 臆造 fix_spacing/replace_text/fix_double_space）
    assert "fix_spacing" not in hint
    assert "replace_text" not in hint
    assert "fix_double_space" not in hint


def test_suggest_action_hint_fits_budget():
    from api.agent_loop import _suggest_action_hint
    assert len(_suggest_action_hint()) < 4000  # system prompt 预算内
