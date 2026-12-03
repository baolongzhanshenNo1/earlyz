"""任务状态表回归（2026-11-06）。

钉死三件事：
1. 词表与迁移边（非法迁移必须被拒，不许静默改写）；
2. 子状态白名单（只用于文案，不能乱塞）；
3. 启动清扫（崩溃重启后不许留 running 幽灵）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    """把审计库指到临时目录（host.* 与 api.* 双身份都要 patch）。"""
    import host.audit as runtime_audit
    import api.host.audit as api_audit
    import host.tasks as tasks

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    yield tasks


def test_state_vocabulary_is_five_plus_cancelled():
    import host.tasks as t

    assert t.STATES == ("working", "waiting_person", "blocked", "failed", "done",
                        "cancelled")
    assert set(t.TERMINAL) == {"done", "cancelled"}


def test_legal_edges():
    import host.tasks as t

    assert t.legal_transition(None, "working")
    assert not t.legal_transition(None, "done")          # 必须先 working
    assert t.legal_transition("working", "done")
    assert t.legal_transition("waiting_person", "working")
    assert not t.legal_transition("waiting_person", "done")
    assert not t.legal_transition("done", "working")     # done 是终态
    assert not t.legal_transition("cancelled", "working")
    assert t.legal_transition("failed", "working")       # 重试
    assert not t.legal_transition("working", "bogus")


def test_first_transition_creates_row(state_db):
    t = state_db
    assert t.get("tk1") is None
    r = t.transition("tk1", "working", conv_id=7)
    assert r["ok"] and r["from"] is None
    row = t.get("tk1")
    assert row["state"] == "working" and row["conv_id"] == 7
    assert row["ended_at"] is None


def test_illegal_transition_is_rejected_and_leaves_trace(state_db):
    t = state_db
    t.transition("tk2", "working")
    t.transition("tk2", "done")
    r = t.transition("tk2", "working")
    assert r["ok"] is False and "非法迁移" in r["error"]
    assert t.get("tk2")["state"] == "done"

    import sqlite3
    import host.audit as a
    conn = sqlite3.connect(a.tool_calls_db())
    rows = conn.execute(
        "SELECT event_type, detail_json FROM task_events WHERE task_id='tk2'"
        " AND event_type='error'").fetchall()
    conn.close()
    assert rows and "illegal_transition" in rows[0][1]


def test_substate_whitelist(state_db):
    t = state_db
    t.transition("tk3", "working")
    bad = t.transition("tk3", "failed", substate="nonsense")
    assert bad["ok"] is False and "子状态" in bad["error"]
    good = t.transition("tk3", "failed", substate="timeout")
    assert good["ok"] and t.get("tk3")["substate"] == "timeout"


def test_terminal_sets_ended_at_and_retry_clears_it(state_db):
    t = state_db
    t.transition("tk4", "working")
    t.transition("tk4", "failed", substate="engine_error", reason="boom")
    assert t.get("tk4")["ended_at"]
    t.transition("tk4", "working")
    assert t.get("tk4")["ended_at"] is None


def test_sweep_stale_marks_interrupted(state_db):
    t = state_db
    t.transition("tk5", "working")
    t.transition("tk6", "working")
    t.transition("tk6", "waiting_person", substate="answer")
    t.transition("tk7", "working")
    t.transition("tk7", "done")

    n = t.sweep_stale(grace_seconds=0)
    assert n == 2
    for tk in ("tk5", "tk6"):
        row = t.get(tk)
        assert row["state"] == "failed" and row["substate"] == "interrupted"
    assert t.get("tk7")["state"] == "done"   # 已结束的不动


def test_open_tasks_filters_by_conv(state_db):
    t = state_db
    t.transition("tk8", "working", conv_id=1)
    t.transition("tk9", "working", conv_id=2)
    assert [x["task_id"] for x in t.open_tasks(1)] == ["tk8"]
    assert len(t.open_tasks()) == 2


def test_state_transition_writes_stage_event(state_db):
    import sqlite3
    import host.audit as a
    t = state_db
    t.transition("tk10", "working")
    t.transition("tk10", "done")
    conn = sqlite3.connect(a.tool_calls_db())
    phases = [r[0] for r in conn.execute(
        "SELECT phase FROM task_events WHERE task_id='tk10'"
        " AND event_type='stage' ORDER BY id").fetchall()]
    conn.close()
    assert any("state new→working" in p for p in phases)
    assert any("state working→done" in p for p in phases)
