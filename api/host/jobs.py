"""后台任务契约（P0，2026-11-06）。

方案：docs/tech/方案-任务状态与后台任务契约-2026-11-06.md §5。

边界（与方案的边界一致）：
1. **不侵入排版引擎**：只提供 Job 句柄与进程登记钩子，引擎不知道 Job 的存在。
2. **Python 线程无法强杀**：取消 = 置终态 + 杀已登记的子进程树 + 丢弃结果；
   线程跑完当前的 C 调用后自行结束。
3. **只杀自己起的进程树**：按 PID + `/T` 杀；禁止按镜像名杀 WINWORD
   （那会连带杀掉用户自己打开着的 Word 文档）。
4. 断线不杀：本模块不感知 SSE 连接，任务照跑到终态。
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import tasks as task_state


class JobState:
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _max_seconds() -> int:
    raw = os.environ.get("EARLYZ_JOB_TIMEOUT_S", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return 1800  # 30 分钟上限（方案 §5-3）


@dataclass
class Job:
    id: str
    task_id: str
    kind: str
    started_at: float = field(default_factory=time.time)
    state: str = JobState.RUNNING
    error: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)
    pids: set[int] = field(default_factory=set)
    thread: threading.Thread | None = None
    # 断线标记：SSE 客户端已关闭，但 job 仍在跑（结果要能唤醒/可取）
    detached: bool = False

    @property
    def elapsed(self) -> float:
        return time.time() - self.started_at

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


_lock = threading.RLock()
_jobs: dict[str, Job] = {}
_watchdog_started = False
_tls = threading.local()


# ---------------------------------------------------------------- 线程绑定

def bind_task(task_id: str) -> None:
    """把当前线程绑定到任务，供子进程登记用（线程内生效）。"""
    _tls.task_id = task_id


def bound_task() -> str | None:
    return getattr(_tls, "task_id", None)


def track_pid(pid: int) -> None:
    """登记"本线程所属任务起的子进程"，取消时按 PID 树精确终止。"""
    if not pid:
        return
    task_id = bound_task()
    if not task_id:
        return
    with _lock:
        for job in _jobs.values():
            if job.task_id == task_id and job.state == JobState.RUNNING:
                job.pids.add(int(pid))


# ---------------------------------------------------------------- 生命周期

def start(task_id: str, kind: str) -> Job:
    """登记一个后台 job。task_id 为空时仍返回 Job，但不进注册表。"""
    job = Job(id=uuid.uuid4().hex[:12], task_id=str(task_id or ""), kind=str(kind))
    if job.task_id:
        with _lock:
            _jobs[job.id] = job
        _ensure_watchdog()
    return job


def attach_thread(job: Job, thread: threading.Thread) -> None:
    job.thread = thread


def finish(job: Job, *, ok: bool, error: str = "") -> None:
    """job 自然结束（不含取消）。状态迁移由调用方按业务语义决定。"""
    with _lock:
        if job.state != JobState.RUNNING:
            return
        job.state = JobState.DONE if ok else JobState.FAILED
        job.error = error[:300]
        _jobs.pop(job.id, None)


def active(task_id: str) -> list[Job]:
    with _lock:
        return [j for j in _jobs.values()
                if j.task_id == str(task_id) and j.state == JobState.RUNNING]


def has_active(task_id: str) -> bool:
    return bool(active(task_id))


def active_count() -> int:
    with _lock:
        return sum(1 for j in _jobs.values() if j.state == JobState.RUNNING)


def mark_detached(task_id: str) -> int:
    """标记"这个任务的看客走了"：job 继续跑，跑完用结果唤醒任务。"""
    n = 0
    with _lock:
        for job in _jobs.values():
            if job.task_id == str(task_id) and job.state == JobState.RUNNING:
                job.detached = True
                n += 1
    return n


def wake_with_result(task_id: str, payload: dict, *, detached: bool,
                     reason: str = "结果已生成（客户端已断开），等你查看") -> dict:
    """job 结果落库；若看客已走，把任务唤醒成 waiting_person/review。

    返回 {"stored": bool, "woke": bool}。不抛异常（结果登记失败不该影响交付）。
    """
    stored = task_state.attach_result(task_id, payload)
    woke = False
    if detached and task_id:
        res = task_state.transition(task_id, task_state.STATE_WAITING,
                                    substate="review", reason=reason)
        woke = bool(res.get("ok"))
    return {"stored": stored, "woke": woke}


# ---------------------------------------------------------------- 同文档串行

_doc_locks: dict[str, threading.RLock] = {}


def _doc_key(path) -> str:
    try:
        return str(Path(path).resolve()).lower()
    except Exception:  # noqa: BLE001
        return str(path).lower()


@contextlib.contextmanager
def document_lock(path, *, timeout: float = 600.0):
    """同一文档同时只允许一个任务改（Word COM 串行铁律的进程内守卫）。

    与 `_word_com_serialized` 的区别：那把锁是"渲染时刻"的全局串行，这把锁是
    "整轮排版"的按文档互斥——两个任务改同一份文件、各自渲染，前者防不住。
    """
    key = _doc_key(path)
    with _lock:
        lock = _doc_locks.setdefault(key, threading.RLock())
    if not lock.acquire(timeout=max(1.0, float(timeout))):
        raise TimeoutError(f"文档正被另一个任务处理（等待 {int(timeout)}s 未获得锁）")
    try:
        yield
    finally:
        try:
            lock.release()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 取消

def _kill_tree(pid: int) -> None:
    """按 PID 杀进程树。Windows 用 taskkill /T；失败静默（进程可能已退出）。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            os.kill(pid, 15)
    except Exception:  # noqa: BLE001
        pass


def cancel_task(task_id: str, reason: str = "用户取消") -> int:
    """取消该任务下所有运行中的 job：置标记 + 杀已登记进程树。

    返回被取消的 job 数。不负责改任务状态（调用方决定是 cancelled 还是 failed）。
    """
    n = 0
    killed: list[int] = []
    with _lock:
        targets = [j for j in _jobs.values()
                   if j.task_id == str(task_id) and j.state == JobState.RUNNING]
        for job in targets:
            job.cancel_event.set()
            job.state = JobState.CANCELLED
            job.error = reason[:300]
            killed.extend(job.pids)
            _jobs.pop(job.id, None)
            n += 1
    for pid in killed:
        _kill_tree(pid)
    return n


# ---------------------------------------------------------------- 看门狗

def _ensure_watchdog() -> None:
    global _watchdog_started
    if _watchdog_started:
        return
    _watchdog_started = True
    t = threading.Thread(target=_watchdog_loop, name="earlyz-job-watchdog",
                         daemon=True)
    t.start()


def _watchdog_loop(interval: float = 5.0) -> None:
    """超过上限的 job：杀进程树 + 任务迁 failed/timeout + 留原因。

    顺带每 60s 做一次"心跳已停"清扫（keep=本注册表里还有活动 job 的任务），
    保证崩溃重启后不会留下永远"正在处理"的幽灵任务。
    """
    limit = _max_seconds()
    last_sweep = 0.0
    while True:
        time.sleep(interval)
        try:
            expired: list[Job] = []
            with _lock:
                for job in list(_jobs.values()):
                    if job.state == JobState.RUNNING and job.elapsed > limit:
                        job.state = JobState.CANCELLED
                        job.error = f"超时 {int(job.elapsed)}s（上限 {limit}s）"
                        expired.append(job)
                        _jobs.pop(job.id, None)
            for job in expired:
                for pid in list(job.pids):
                    _kill_tree(pid)
                if job.task_id:
                    task_state.transition(
                        job.task_id, task_state.STATE_FAILED,
                        substate="timeout", reason=job.error)
            if time.time() - last_sweep > 60:
                last_sweep = time.time()
                task_state.sweep_stale(keep=has_active)
        except Exception:  # noqa: BLE001 — 看门狗不许把自己搞死
            continue


def reset_for_tests() -> None:
    """测试用：清空注册表（不动看门狗线程）。"""
    with _lock:
        _jobs.clear()
