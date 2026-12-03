"""C4 错误三分（§20 P1）：dispatch 异常按 operational/invariant 分流，prompt 含应对规则。"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))

import agent_loop  # noqa: E402


class _FakeClient:
    """一轮返回 tool_call，二轮返回纯文本结束。"""

    def __init__(self, tool_name: str, second_reply: str = "已处理完成"):
        self.configured = True
        self.tool_name = tool_name
        self.second_reply = second_reply
        self.chat_count = 0

    def chat(self, msgs, tools=None, tool_choice="auto", temperature=0.2, **kwargs):
        self.chat_count += 1
        if self.chat_count == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": f"call_{self.chat_count}",
                    "function": {"name": self.tool_name, "arguments": "{}"},
                }],
            }
        return {"content": self.second_reply}


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    """隔离审计库 + mock LLM client + 空输入文档。"""
    import api.host.audit as api_audit
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
    import host.audit as runtime_audit  # noqa: E402

    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_loop, "_DATA_DIR", tmp_path)
    return tmp_path


def test_classify_tool_error():
    assert agent_loop._classify_tool_error(OSError("file locked")) == "operational"
    # 系统化三分（§20 P1）：caller 传参/operational 环境/invariant 内核
    assert agent_loop._classify_tool_error(TimeoutError("t")) == "operational"
    assert agent_loop._classify_tool_error(TypeError("bad type")) == "caller"
    assert agent_loop._classify_tool_error(KeyError("k")) == "caller"
    assert agent_loop._classify_tool_error(RuntimeError("ooxml invariant broken")) == "invariant"
    assert agent_loop._classify_tool_error(TimeoutError()) == "operational"
    assert agent_loop._classify_tool_error(ConnectionError()) == "operational"
    assert agent_loop._classify_tool_error(ValueError("bad xml")) == "invariant"
    assert agent_loop._classify_tool_error(RuntimeError("invariant broken")) == "invariant"


def test_operational_error_fed_back_to_llm(fake_env, monkeypatch):
    """operational 异常 → 喂回 LLM（第二轮回复）→ 任务正常结束，不终止。"""
    client = _FakeClient("inspect_document", "好的，文档已检查。")
    monkeypatch.setattr(agent_loop, "create_client", lambda *a, **k: client)
    monkeypatch.setattr(
        agent_loop, "_dispatch_tool",
        lambda fn, args, ctx, cli: (_ for _ in ()).throw(OSError("file locked by Word")),
    )
    res = agent_loop.run_agent("检查文档", "dummy.docx", None, max_iters=4)
    assert res["reply"] == "好的，文档已检查。"
    assert client.chat_count == 2  # 第二轮 LLM 看到了错误并回复
    # 审计：单行两阶段（start 建 running 行 → ok 终态 update），error 字段记录 operational 提示
    import sqlite3
    conn = sqlite3.connect(str(fake_env / "zaoshu.db"))
    rows = conn.execute("SELECT status FROM tool_calls ORDER BY id").fetchall()
    errors = conn.execute("SELECT error FROM tool_calls ORDER BY id").fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["ok"]
    assert errors[0][0] and "临时性环境错误" in errors[0][0]


def test_invariant_error_terminates(fake_env, monkeypatch):
    """invariant 异常 → 立即终止，如实告知（不再静默吞任务）。"""
    client = _FakeClient("inspect_document")
    monkeypatch.setattr(agent_loop, "create_client", lambda *a, **k: client)
    monkeypatch.setattr(
        agent_loop, "_dispatch_tool",
        lambda fn, args, ctx, cli: (_ for _ in ()).throw(RuntimeError("ooxml invariant broken")),
    )
    res = agent_loop.run_agent("检查文档", "dummy.docx", None, max_iters=4)
    assert "无法恢复" in res["reply"]
    assert res["success"] is False
    assert client.chat_count == 1  # 不再进入第二轮


def test_prompts_contain_error_taxonomy_guidance():
    assert "错误应对（错误三分）" in agent_loop.SYSTEM_PROMPT
    assert "错误应对（错误三分）" in agent_loop.SYSTEM_PROMPT_EXPERT
    assert "error_class=operational" in agent_loop.SYSTEM_PROMPT


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
