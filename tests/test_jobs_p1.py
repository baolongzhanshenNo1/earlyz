"""后台任务契约 P1 回归（2026-11-06）。

只覆盖 P1 四项的**行为契约**，不碰 Word/LibreOffice：
  1) proc_track.run —— 与 subprocess.run 语义一致 + 登记 PID + 超时按树杀；
  2) document_lock —— 同文档串行、超时报错；
  3) wake_with_result —— 结果落库；看客走了转 waiting_person/review；
  4) mark_detached —— 只标运行中的 job。
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    import host.audit as runtime_audit
    import api.host.audit as api_audit

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _clean_registry():
    import host.jobs as jobs
    jobs.reset_for_tests()
    yield
    jobs.reset_for_tests()


# ── proc_track ────────────────────────────────────────────────────────────

class _Proc:
    def __init__(self, rc=0, out=b"", err=b"", timeout=False):
        self.pid = 555
        self.returncode = rc
        self._out, self._err = out, err
        self._timeout = timeout
        self.communicate_calls = 0

    def communicate(self, timeout=None):
        self.communicate_calls += 1
        if self._timeout and self.communicate_calls == 1:
            raise subprocess.TimeoutExpired("cmd", timeout or 1)
        return self._out, self._err


def test_proc_track_run_reports_pid(monkeypatch):
    from earlyz.validation import proc_track

    seen: list[int] = []
    monkeypatch.setattr(proc_track.subprocess, "Popen", lambda *a, **k: _Proc(0, b"hi"))
    proc_track.set_process_hook(seen.append)
    try:
        res = proc_track.run(["x"], timeout=5)
    finally:
        proc_track.set_process_hook(None)
    assert res.returncode == 0 and res.stdout == b"hi"
    assert seen == [555]


def test_proc_track_run_check_raises(monkeypatch):
    from earlyz.validation import proc_track

    monkeypatch.setattr(proc_track.subprocess, "Popen", lambda *a, **k: _Proc(2, b"", b"bad"))
    with pytest.raises(subprocess.CalledProcessError):
        proc_track.run(["x"], check=True)


def test_proc_track_timeout_kills_tree(monkeypatch):
    from earlyz.validation import proc_track

    killed: list[int] = []
    monkeypatch.setattr(proc_track.subprocess, "Popen",
                        lambda *a, **k: _Proc(0, b"", b"", timeout=True))
    monkeypatch.setattr(proc_track, "kill_tree", killed.append)
    with pytest.raises(subprocess.TimeoutExpired):
        proc_track.run(["x"], timeout=1)
    assert killed == [555]


# ── document_lock ─────────────────────────────────────────────────────────

def test_document_lock_serializes_same_path(tmp_path):
    import host.jobs as jobs

    doc = tmp_path / "a.docx"
    doc.write_text("x", encoding="utf-8")
    order: list[str] = []

    def worker(tag: str):
        with jobs.document_lock(str(doc), timeout=5):
            order.append(f"{tag}:in")
            time.sleep(0.15)
            order.append(f"{tag}:out")

    t1 = threading.Thread(target=worker, args=("A",))
    t1.start()
    time.sleep(0.03)
    t2 = threading.Thread(target=worker, args=("B",))
    t2.start()
    t1.join(5)
    t2.join(5)
    # 不允许交叉：第二个必须等第一个出来
    assert order == ["A:in", "A:out", "B:in", "B:out"]


def test_document_lock_is_reentrant(tmp_path):
    import host.jobs as jobs

    doc = tmp_path / "b.docx"
    doc.write_text("x", encoding="utf-8")
    with jobs.document_lock(str(doc), timeout=1):
        with jobs.document_lock(str(doc), timeout=1):
            pass


def test_document_lock_timeout(tmp_path):
    import host.jobs as jobs

    doc = tmp_path / "c.docx"
    doc.write_text("x", encoding="utf-8")
    hold = threading.Event()
    release = threading.Event()

    def holder():
        with jobs.document_lock(str(doc), timeout=5):
            hold.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    hold.wait(5)
    try:
        with pytest.raises(TimeoutError):
            with jobs.document_lock(str(doc), timeout=1):
                pass
    finally:
        release.set()
        t.join(5)


# ── 唤醒带结果 ────────────────────────────────────────────────────────────

def test_wake_with_result_stores_and_keeps_state_when_attached(state_db):
    import host.jobs as jobs
    import host.tasks as tasks

    tasks.transition("tkA", "working", conv_id=1)
    out = jobs.wake_with_result("tkA", {"output": "C:/out.docx", "success": True},
                                detached=False)
    assert out == {"stored": True, "woke": False}
    row = tasks.get("tkA")
    assert row["state"] == "working"
    assert row["result"]["output"] == "C:/out.docx"


def test_wake_with_result_moves_to_review_when_detached(state_db):
    import host.jobs as jobs
    import host.tasks as tasks

    tasks.transition("tkB", "working", conv_id=2)
    out = jobs.wake_with_result("tkB", {"output": "C:/out.docx", "success": True},
                                detached=True)
    assert out == {"stored": True, "woke": True}
    row = tasks.get("tkB")
    assert row["state"] == "waiting_person" and row["substate"] == "review"
    assert row["result"]["output"] == "C:/out.docx"


def test_wake_is_idempotent_after_late_delivery(state_db):
    import host.jobs as jobs
    import host.tasks as tasks

    tasks.transition("tkC", "working")
    jobs.wake_with_result("tkC", {"output": "a"}, detached=True)
    second = jobs.wake_with_result("tkC", {"output": "b"}, detached=True)
    # waiting_person 再次 wake → 非法迁移被拒（不静默改写），结果仍更新
    assert second["woke"] is False
    assert tasks.get("tkC")["result"]["output"] == "b"


def test_mark_detached_only_running_jobs(state_db):
    import host.jobs as jobs

    job = jobs.start("tkD", "compile")
    assert jobs.mark_detached("tkD") == 1
    assert job.detached is True
    jobs.finish(job, ok=True)
    assert jobs.mark_detached("tkD") == 0
