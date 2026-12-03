"""tool_calls 审计日志（P1：模型可见即日志可重建）。

把 LLM 传给工具的参数 + 执行终态落 zaoshu.db 的 tool_calls 表——
排查"LLM 传了什么参数"不再靠产物 journal 反推（compile_format 案例痛点）。

验证：
1. start 先落 running（工具未执行就有记录）→ end 更新 ok/error
2. run_agent 真实循环：成功/异常两条路径都落终态；异常记 error 后原样抛出
3. 审计写失败（库不可用/路径不存在）绝不干扰主流程
"""

import json
import sqlite3
from pathlib import Path

import pytest

from api import agent_loop


@pytest.fixture
def audit_db(tmp_path, monkeypatch):
    """审计库指向临时目录（隔离审计真相源，不碰真实 %APPDATA%）。

    agent_loop 运行时身份是 `host.audit`（sys.path=api/），测试进程里还有
    `api.host.audit` 身份——同一文件两个模块对象，须双 patch 防漏写真实库。
    """
    import sys
    from pathlib import Path as _P

    sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "api"))
    import host.audit as runtime_audit  # noqa: E402
    import api.host.audit as api_audit  # noqa: E402

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_loop, "_DATA_DIR", tmp_path)
    return tmp_path / "zaoshu.db"


def _tc(name: str, args: dict, call_id: str = "call_1") -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class _FakeClient:
    """最小 LLM 客户端：按序吐出预设响应。"""

    configured = True

    def __init__(self, responses):
        self._responses = responses
        self.i = 0

    def chat(self, *args, **kwargs):
        resp = self._responses[min(self.i, len(self._responses) - 1)]
        self.i += 1
        return resp


def _rows(db: Path) -> list[tuple]:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(
            "SELECT id, conv_id, task_id, tool_name, args_json, status, result_summary, error"
            " FROM tool_calls ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


# ── 单元：start/end 两阶段 ──────────────────────────────

def test_record_start_then_ok(audit_db):
    ctx = agent_loop._AgentCtx(None, None, conv_id=7, task_id="task-abc")
    row = agent_loop._record_tool_call(ctx, "inspect_document", {"paragraph": 1}, phase="start")
    assert row is not None
    rows = _rows(audit_db)
    assert len(rows) == 1
    _, conv_id, task_id, tool, args_json, status, summary, error = rows[0]
    assert (conv_id, task_id, tool, status) == (7, "task-abc", "inspect_document", "running")
    assert json.loads(args_json) == {"paragraph": 1}
    assert summary is None and error is None

    agent_loop._record_tool_call(ctx, "inspect_document", {"paragraph": 1},
                                 phase="ok", row_id=row, result="changed=2")
    rows = _rows(audit_db)
    assert rows[0][5] == "ok" and rows[0][6] == "changed=2" and rows[0][7] is None


def test_record_error_phase(audit_db):
    ctx = agent_loop._AgentCtx(None, None)
    row = agent_loop._record_tool_call(ctx, "apply_operations", {"operations": []}, phase="start")
    agent_loop._record_tool_call(ctx, "apply_operations", {"operations": []},
                                 phase="error", row_id=row, error="RuntimeError('boom')")
    rows = _rows(audit_db)
    assert rows[0][5] == "error" and "boom" in rows[0][7]


def test_result_summary_compact():
    assert agent_loop._tool_result_summary({"changed": 3, "remaining": 0}) == "changed=3; remaining=0"
    assert agent_loop._tool_result_summary({"error": "x"}) is None
    assert agent_loop._tool_result_summary("text") is None


def test_args_truncated_when_huge(audit_db):
    ctx = agent_loop._AgentCtx(None, None)
    big = {"operations": [{"action": "x", "payload": "y" * 200_000}]}
    agent_loop._record_tool_call(ctx, "apply_operations", big, phase="start")
    args_json = _rows(audit_db)[0][4]
    assert len(args_json) <= 100_100 and args_json.endswith("(截断)")


# ── 集成：run_agent 真实循环 ────────────────────────────

def test_run_agent_records_ok(audit_db, monkeypatch):
    monkeypatch.setattr(agent_loop, "create_client",
                        lambda *a, **k: _FakeClient([
                            {"content": "", "tool_calls": [
                                _tc("apply_operations",
                                    {"operations": [{"action": "format_paragraph", "para_index": 3}]})]},
                            {"content": "排好了", "tool_calls": []},
                        ]))
    monkeypatch.setattr(agent_loop, "_dispatch_tool",
                        lambda fn, args, ctx, client=None: {"changed": 2, "logs": ["[OK] x"]})

    res = agent_loop.run_agent("帮我排版", None, engine_mode="local", task_id="t1", conv_id=3)
    assert res["reply"] == "排好了"
    rows = _rows(audit_db)
    assert len(rows) == 1
    _, conv_id, task_id, tool, args_json, status, summary, error = rows[0]
    assert (conv_id, task_id, tool, status) == (3, "t1", "apply_operations", "ok")
    assert json.loads(args_json)["operations"][0]["action"] == "format_paragraph"
    assert "changed=2" in summary


def test_run_agent_records_error_then_terminates(audit_db, monkeypatch):
    """invariant 异常（C4 错误三分）：审计落 error 终态 + 任务终止如实告知（不再 reraise 吞任务）。"""
    def boom(fn, args, ctx, client=None):
        raise RuntimeError("tool exploded")

    monkeypatch.setattr(agent_loop, "create_client",
                        lambda *a, **k: _FakeClient([
                            {"content": "", "tool_calls": [_tc("inspect_document", {})]},
                        ]))
    monkeypatch.setattr(agent_loop, "_dispatch_tool", boom)

    res = agent_loop.run_agent("x", None, engine_mode="local", task_id="t2")
    assert res["success"] is False
    assert "无法恢复" in res["reply"] and "tool exploded" in res["reply"]
    rows = _rows(audit_db)
    assert rows[0][5] == "error" and "tool exploded" in rows[0][7]


def test_audit_failure_never_breaks_main_flow(audit_db, monkeypatch):
    monkeypatch.setattr(agent_loop, "_tool_calls_db", lambda: Path("Z:/nonexistent/zaoshu.db"))
    monkeypatch.setattr(agent_loop, "create_client",
                        lambda *a, **k: _FakeClient([
                            {"content": "", "tool_calls": [_tc("inspect_document", {})]},
                            {"content": "完成", "tool_calls": []},
                        ]))
    monkeypatch.setattr(agent_loop, "_dispatch_tool",
                        lambda fn, args, ctx, client=None: {"ok": 1})

    res = agent_loop.run_agent("x", None, engine_mode="local", task_id="t3")
    assert res["reply"] == "完成"
