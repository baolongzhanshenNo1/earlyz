"""B 批宿主分层（§20）测试：路径单一真相源 / 审计迁址语义不变 / 引擎三态 / 快照 LRU。"""

import json
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def isolated_data_dir(tmp_path, monkeypatch):
    """把审计库指到临时目录，避免污染真实 zaoshu.db。

    注意双模块身份：agent_loop 运行时用 `host.audit`（sys.path=api/），
    测试进程还有 `api.host.audit` 身份——同一文件两个模块对象，双 patch。
    """
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
    import host.audit as runtime_audit  # noqa: E402
    import api.host.audit as api_audit  # noqa: E402

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    return tmp_path


# ── artifacts：单一真相源 ──

def test_artifacts_default_root_is_api_parent():
    import api.host.artifacts as artifacts
    expected = Path(__file__).resolve().parent.parent  # 仓库根
    # 无 env 覆盖时 DATA_DIR = artifacts.__file__.parent.parent = api 的父目录 = 仓库根
    assert artifacts.DATA_DIR == expected


def test_artifacts_env_override(monkeypatch):
    """env 覆盖经 reload 生效（模块级常量在 import 时求值）。"""
    import importlib
    import api.host.artifacts as artifacts

    monkeypatch.setenv("EARLYZ_DATA_DIR", "C:/fake/data")
    importlib.reload(artifacts)
    try:
        assert artifacts.DATA_DIR == Path("C:/fake/data")
        assert artifacts.OUTPUT == Path("C:/fake/data") / "output"
        assert artifacts.UPLOADS == Path("C:/fake/data") / "uploads"
    finally:
        monkeypatch.delenv("EARLYZ_DATA_DIR", raising=False)
        importlib.reload(artifacts)


def test_msys_path_regression_semantics():
    """MSYS 路径坑回归（2026-08-14 事故）：`/c/...` 在 Windows 下会被解析为
    当前盘 \\c\\...。artifacts 不自行清洗该问题（调用方必须传原生 Windows 路径），
    但必须保证解析语义可被测试锁定——DATA_DIR 不做任何隐式改写。"""
    import os
    os.environ["EARLYZ_DATA_DIR"] = "/c/Users/T/AppData/Roaming/EarlyZ_Rename_UI"
    try:
        import importlib
        import api.host.artifacts as artifacts
        importlib.reload(artifacts)
        # 不隐式改写：传给 Path 什么就是什么（调用方负责原生路径）
        assert artifacts.DATA_DIR == Path("/c/Users/T/AppData/Roaming/EarlyZ_Rename_UI")
    finally:
        del os.environ["EARLYZ_DATA_DIR"]
        import importlib
        import api.host.artifacts as artifacts
        importlib.reload(artifacts)


# ── runtime：引擎三态 ──

def test_engine_member_llm_plan():
    from api.host.runtime import resolve_engine_mode
    user = {"plan": "llm-monthly", "membership_expires_at": "2099-01-01T00:00:00"}
    assert resolve_engine_mode("auto", user) == "cloud"
    assert resolve_engine_mode("local", user) == "cloud"  # 会员态优先，无视请求头


def test_engine_byok_member():
    from api.host.runtime import resolve_engine_mode
    user = {"plan": "llm-monthly-byok", "membership_expires_at": "2099-01-01T00:00:00"}
    assert resolve_engine_mode("auto", user) == "local"


def test_engine_member_without_plan_never_clouds():
    """2026-10-12 事故回归：会员但 plan 未知（激活卡之前签发的旧令牌没有 plan
    claim）时绝不能默认云端——本地卡会员会被送去云端，撞 token_quota=0，
    用户看到「会员 Token 额度已用完」（实际自己买的是本地卡）。"""
    from api.host.runtime import resolve_engine_mode
    mem = {"membership_expires_at": "2099-01-01T00:00:00"}
    assert resolve_engine_mode("auto", dict(mem)) == "local"
    assert resolve_engine_mode("local", dict(mem)) == "local"
    assert resolve_engine_mode("", dict(mem)) == "local"
    # 明确要求云端时尊重（此时应是真云端会员）
    assert resolve_engine_mode("cloud", dict(mem)) == "cloud"
    # 已知 BYOK 档 → 本地
    assert resolve_engine_mode("auto", {"plan": "month-byok", **mem}) == "local"
    # 已知云端档 → 云端（不受请求头影响）
    assert resolve_engine_mode("local", {"plan": "month", **mem}) == "cloud"


def test_engine_non_member_by_request():
    from api.host.runtime import resolve_engine_mode
    assert resolve_engine_mode("cloud", None) == "cloud"
    assert resolve_engine_mode("local", None) == "local"
    assert resolve_engine_mode("auto", None) == "local"


def test_membership_timezone_variants():
    from api.host.runtime import membership_is_active
    assert membership_is_active(None) is False
    assert membership_is_active("2099-01-01T00:00:00Z") is True
    assert membership_is_active("2099-01-01T00:00:00+00:00") is True
    assert membership_is_active("2099-01-01T00:00:00") is True
    assert membership_is_active("2020-01-01T00:00:00") is False
    assert membership_is_active("garbage") is False


# ── audit：迁址语义不变 + 快照 LRU ──

def test_audit_record_tool_call_lifecycle(isolated_data_dir):
    from api.host.audit import record_tool_call
    row = record_tool_call(26, "task-1", "inspect_document", {"path": "x.docx"}, phase="start")
    assert row is not None
    record_tool_call(26, "task-1", "inspect_document", {}, phase="ok",
                     row_id=row, result="success=True")
    db = sqlite3.connect(isolated_data_dir / "zaoshu.db")
    row = db.execute("SELECT status, result_summary FROM tool_calls WHERE id=?", (row,)).fetchone()
    db.close()
    assert row == ("ok", "success=True")


def test_audit_failure_is_silent(monkeypatch):
    """审计异常绝不抛出（铁律 3）：目录不存在 → 静默返回 None。"""
    import api.host.audit as audit_mod
    from api.host.audit import record_tool_call
    monkeypatch.setattr(audit_mod, "DATA_DIR", Path("Z:/nonexistent_earlyz_dir"))
    assert record_tool_call(None, None, "x", {}, phase="start") is None


def test_prompt_snapshot_and_prune_lru(isolated_data_dir):
    from api.host.audit import record_prompt_snapshot, prune_prompt_snapshots
    # 11 个任务各 2 轮快照
    for t in range(11):
        for seq in (1, 2):
            record_prompt_snapshot(1, f"task-{t}", seq,
                                   json.dumps([{"role": "system", "content": f"t{t}s{seq}"}]))
    db = sqlite3.connect(isolated_data_dir / "zaoshu.db")
    total = db.execute("SELECT COUNT(*) FROM prompt_snapshots").fetchone()[0]
    assert total == 22
    deleted = prune_prompt_snapshots(keep_tasks=10)
    assert deleted == 2  # 只删最老任务 task-0 的 2 条快照（任务粒度 LRU）
    tasks = {r[0] for r in db.execute("SELECT task_id FROM prompt_snapshots")}
    db.close()
    assert len(tasks) == 10
    assert "task-0" not in tasks and "task-10" in tasks


def test_run_agent_writes_prompt_snapshot(isolated_data_dir, monkeypatch):
    """B3 闭环：run_agent 每轮 LLM 请求前真实落快照（调用点验证）。"""
    import api.host.audit as audit_mod
    from api import agent_loop
    from api.agent_loop import run_agent

    monkeypatch.setattr(audit_mod, "DATA_DIR", isolated_data_dir)
    monkeypatch.setattr(agent_loop, "_DATA_DIR", isolated_data_dir)

    class _FakeClient:
        configured = True

        def __init__(self):
            self.calls = 0

        def chat(self, msgs, **kwargs):
            self.calls += 1
            return {"role": "assistant", "content": "好的，已完成。"}

    fake = _FakeClient()
    monkeypatch.setattr(agent_loop, "create_client", lambda *a, **k: fake)
    r = run_agent("帮我看看文档", None, max_iters=2, conv_id=9, task_id="snap-task")
    assert r["reply"] == "好的，已完成。"
    assert fake.calls == 1  # 无工具调用 → 一轮结束

    db = sqlite3.connect(isolated_data_dir / "zaoshu.db")
    rows = db.execute(
        "SELECT task_id, seq FROM prompt_snapshots ORDER BY id"
    ).fetchall()
    db.close()
    assert rows, "run_agent 未写入 prompt_snapshots"


def test_decision_log_records_plan_details(isolated_data_dir):
    """P1 决策依据链日志：plan_details（action/source/risk）落库。"""
    from api.host.audit import record_decision_log
    record_decision_log(1, "dec-task", [
        {"action": "set_paragraph_format", "source": "模板规则 R12", "risk": "low"},
        {"action": "apply_section_columns", "source": "模板规则 R7", "risk": "medium"},
    ])
    db = sqlite3.connect(isolated_data_dir / "zaoshu.db")
    rows = db.execute(
        "SELECT task_id, action, source, risk FROM decision_log ORDER BY id"
    ).fetchall()
    db.close()
    assert rows == [
        ("dec-task", "set_paragraph_format", "模板规则 R12", "low"),
        ("dec-task", "apply_section_columns", "模板规则 R7", "medium"),
    ]
