"""run_agent_stream LLM 路径变量初始化 smoke（2026-08-26 UnboundLocalError 系列）。

time/_t0/_ctx_trace 曾只在 compile 分支定义——LLM 循环（无工具最终轮）
引用未定义 → 500/「处理请求时出错」。本测试保护该路径走到 done。
"""

import pytest


class _FakeStreamClient:
    def __init__(self):
        self.calls = 0
        self.configured = True

    def chat_stream(self, **kwargs):
        self.calls += 1
        yield {"type": "delta", "text": "已处理"}
        yield {"type": "done", "content": "已处理", "tool_calls": []}

    def get_task_stats(self, task_id):
        return None


def test_run_agent_stream_llm_path_reaches_done(monkeypatch):
    import api.agent_loop as ag
    fake = _FakeStreamClient()
    monkeypatch.setattr(ag, "create_client", lambda *a, **k: fake)
    monkeypatch.setattr(ag, "_record_task_event", lambda *a, **k: None)
    monkeypatch.setattr(ag, "_record_tool_call", lambda *a, **k: None)
    events = list(ag.run_agent_stream("你好", None, engine_mode="cloud", task_id="t-smoke-1"))
    assert events[-1]["type"] == "done"
    assert events[-1]["success"] in (True, None) or "success" in events[-1]
    print("events:", [e["type"] for e in events][:6])

class _EmptyThenReplyClient:
    """首轮返回空内容、重试轮返回正常回复（复现 2026-10-07 真机空回复事故）。"""

    def __init__(self):
        self.calls = 0
        self.configured = True

    def chat_stream(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            yield {"type": "message", "message": {"role": "assistant", "content": ""}}
            return
        yield {"type": "content_delta", "text": "好的，已处理。"}
        yield {"type": "message",
               "message": {"role": "assistant", "content": "好的，已处理。"}}

    def get_task_stats(self, task_id):
        return None


class _AlwaysEmptyClient:
    def __init__(self):
        self.calls = 0
        self.configured = True

    def chat_stream(self, *args, **kwargs):
        self.calls += 1
        yield {"type": "message", "message": {"role": "assistant", "content": ""}}

    def get_task_stats(self, task_id):
        return None


def test_empty_reply_retries_once_then_delivers(monkeypatch):
    """空回复必须自动重试一次（带系统提醒），重试成功则正常交付。"""
    import api.agent_loop as ag
    fake = _EmptyThenReplyClient()
    monkeypatch.setattr(ag, "create_client", lambda *a, **k: fake)
    monkeypatch.setattr(ag, "_record_task_event", lambda *a, **k: None)
    monkeypatch.setattr(ag, "_record_tool_call", lambda *a, **k: None)
    events = list(ag.run_agent_stream("公式转对象", None, engine_mode="cloud",
                                      task_id="t-empty-retry"))
    done = events[-1]
    assert done["type"] == "done"
    assert done["reply"] == "好的，已处理。", events
    assert done.get("success") is True
    assert fake.calls == 2, "空回复应触发恰一次重试"
    assert any(e.get("type") == "status" and "重试" in str(e.get("text", ""))
               for e in events), "重试前应给用户状态反馈"


def test_persistent_empty_reports_honestly_not_silent_success(monkeypatch):
    """持续空回复：不得静默 done{reply:'', success:true}（2026-10-07 真机曾致
    前端显示误导文案「未收到模型回复，请检查 LLM 配置与网络」）；须如实报错。"""
    import api.agent_loop as ag
    fake = _AlwaysEmptyClient()
    monkeypatch.setattr(ag, "create_client", lambda *a, **k: fake)
    monkeypatch.setattr(ag, "_record_task_event", lambda *a, **k: None)
    monkeypatch.setattr(ag, "_record_tool_call", lambda *a, **k: None)
    events = list(ag.run_agent_stream("公式转对象", None, engine_mode="cloud",
                                      task_id="t-empty-honest"))
    done = events[-1]
    assert done["type"] == "done"
    assert done.get("success") is False, done
    assert "没有返回内容" in str(done.get("reply", "")), done
    assert fake.calls == 2
