"""后台任务契约回归（2026-11-06）。

只用假 job（sleep），不碰 Word / LibreOffice —— CI 无 COM。
钉死：登记-结束、取消（含进程树调用）、看门狗超时、线程绑定登记 PID。
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))


@pytest.fixture(autouse=True)
def _clean_registry():
    import host.jobs as jobs
    jobs.reset_for_tests()
    yield
    jobs.reset_for_tests()


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    import host.audit as runtime_audit
    import api.host.audit as api_audit

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    return tmp_path


def test_start_finish_lifecycle():
    import host.jobs as jobs

    job = jobs.start("tk1", "compile")
    assert jobs.has_active("tk1")
    assert jobs.active_count() == 1
    jobs.finish(job, ok=True)
    assert not jobs.has_active("tk1")
    assert job.state == jobs.JobState.DONE


def test_finish_records_error():
    import host.jobs as jobs

    job = jobs.start("tk2", "render")
    jobs.finish(job, ok=False, error="boom")
    assert job.state == jobs.JobState.FAILED and job.error == "boom"


def test_cancel_task_kills_only_registered_pids(monkeypatch):
    import host.jobs as jobs

    killed: list[int] = []
    monkeypatch.setattr(jobs, "_kill_tree", lambda pid: killed.append(pid))

    jobs.bind_task("tk3")
    job = jobs.start("tk3", "render")
    jobs.track_pid(4242)
    jobs.track_pid(0)          # 0 必须被忽略
    assert job.pids == {4242}

    n = jobs.cancel_task("tk3")
    assert n == 1
    assert killed == [4242]
    assert job.cancelled and job.state == jobs.JobState.CANCELLED
    assert not jobs.has_active("tk3")


def test_cancel_unknown_task_is_noop():
    import host.jobs as jobs
    assert jobs.cancel_task("nope") == 0


def test_track_pid_requires_bound_task():
    import host.jobs as jobs

    jobs.bind_task("")
    job = jobs.start("tk4", "render")
    jobs.track_pid(999)
    assert job.pids == set()


def test_watchdog_times_out_job(monkeypatch, state_db):
    import host.jobs as jobs
    import host.tasks as tasks

    monkeypatch.setenv("EARLYZ_JOB_TIMEOUT_S", "1")
    killed: list[int] = []
    monkeypatch.setattr(jobs, "_kill_tree", lambda pid: killed.append(pid))

    tasks.transition("tk5", "working")
    jobs.bind_task("tk5")
    job = jobs.start("tk5", "render")
    jobs.track_pid(777)

    t = threading.Thread(target=jobs._watchdog_loop, kwargs={"interval": 0.05},
                         daemon=True)
    t.start()
    deadline = time.time() + 3
    while time.time() < deadline and job.state == jobs.JobState.RUNNING:
        time.sleep(0.05)

    assert job.state == jobs.JobState.CANCELLED
    assert "超时" in job.error
    assert killed == [777]
    # 看门狗先杀进程再写状态，读之前轮询（避免与看门狗线程赛跑）
    deadline = time.time() + 3
    row = tasks.get("tk5")
    while time.time() < deadline and row and row["state"] != "failed":
        time.sleep(0.05)
        row = tasks.get("tk5")
    assert row["state"] == "failed" and row["substate"] == "timeout"


def test_job_without_task_id_is_not_registered():
    import host.jobs as jobs

    job = jobs.start("", "anon")
    assert jobs.active_count() == 0
    assert not jobs.has_active("")
