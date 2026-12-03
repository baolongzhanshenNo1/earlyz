"""任务状态权威表（2026-11-06，方案见 docs/tech/方案-任务状态与后台任务契约-2026-11-06.md）。

边界（写代码前先钉死，防止长成"第二个审计库"）：
1. 只记**任务级状态**，不记进度。进度仍在 task_events / SSE 的 status 事件里。
2. 状态是**权威**：前端不得再由文案或 isSending 推断。
3. 非法迁移一律拒绝并留痕（对应"不容忍静默失败"），返回 ok=False 而不抛异常。
4. 写失败不阻断主流程（沿用审计三铁律 #3），但也不静默改状态。

词表：working / waiting_person / blocked / failed / done / cancelled
子状态只用于文案，不参与分支判断。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from .audit import record_task_event, tool_calls_db

STATE_WORKING = "working"
STATE_WAITING = "waiting_person"
STATE_BLOCKED = "blocked"
STATE_FAILED = "failed"
STATE_DONE = "done"
STATE_CANCELLED = "cancelled"

STATES = (STATE_WORKING, STATE_WAITING, STATE_BLOCKED, STATE_FAILED, STATE_DONE,
          STATE_CANCELLED)
TERMINAL = (STATE_DONE, STATE_CANCELLED)

# 子状态白名单：只影响展示文案，禁止用于状态判断。
SUBSTATES = {
    STATE_WAITING: ("answer", "review"),
    STATE_BLOCKED: ("missing_template", "auth", "file_locked", "need_upload"),
    STATE_FAILED: ("timeout", "engine_error", "interrupted", "cancelled"),
    STATE_DONE: ("",),
    STATE_WORKING: ("",),
    STATE_CANCELLED: ("",),
}

# 合法迁移边。None 代表"行不存在"（首次落库）。
_LEGAL: dict[str | None, set[str]] = {
    None: {STATE_WORKING},
    STATE_WORKING: {STATE_WAITING, STATE_BLOCKED, STATE_FAILED, STATE_DONE,
                    STATE_CANCELLED},
    STATE_WAITING: {STATE_WORKING, STATE_FAILED, STATE_CANCELLED},
    STATE_BLOCKED: {STATE_WORKING, STATE_FAILED, STATE_CANCELLED},
    STATE_FAILED: {STATE_WORKING, STATE_DONE, STATE_CANCELLED},
    STATE_DONE: set(),
    STATE_CANCELLED: set(),
}

# 与 Rust init_db（earlyz-app/src-tauri/src/lib.rs）保持一致的 DDL。
_TASKS_DDL = (
    "CREATE TABLE IF NOT EXISTS tasks ("
    " task_id TEXT PRIMARY KEY,"
    " conv_id INTEGER,"
    " state TEXT NOT NULL,"
    " substate TEXT DEFAULT '',"
    " reason TEXT DEFAULT '',"
    " started_at TEXT DEFAULT (datetime('now','localtime')),"
    " updated_at TEXT DEFAULT (datetime('now','localtime')),"
    " ended_at TEXT,"
    " heartbeat_at TEXT,"
    " result_json TEXT)"
)


def _db() -> sqlite3.Connection | None:
    db = tool_calls_db()
    if not db.parent.exists():
        return None
    conn = sqlite3.connect(db, timeout=3.0)
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute(_TASKS_DDL)
    # 幂等迁移：P0 建的旧表没有 result_json（P1 唤醒带结果用）
    try:
        conn.execute("ALTER TABLE tasks ADD COLUMN result_json TEXT")
    except Exception:  # noqa: BLE001 — 列已存在
        pass
    return conn


def legal_transition(frm: str | None, to: str) -> bool:
    """纯函数：判断迁移是否合法（测试直接用它，不碰库）。"""
    if to not in STATES:
        return False
    return to in _LEGAL.get(frm, set())


def get(task_id: str) -> dict | None:
    """读任务状态；无记录返回 None（历史会话不猜状态）。"""
    if not task_id:
        return None
    try:
        conn = _db()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT task_id, conv_id, state, substate, reason, started_at,"
                " updated_at, ended_at, heartbeat_at, result_json"
                " FROM tasks WHERE task_id=?",
                (str(task_id),),
            ).fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    keys = ("task_id", "conv_id", "state", "substate", "reason", "started_at",
            "updated_at", "ended_at", "heartbeat_at")
    out = dict(zip(keys, row))
    try:
        out["result"] = json.loads(row[9]) if row[9] else None
    except Exception:  # noqa: BLE001
        out["result"] = None
    return out


def attach_result(task_id: str, payload: dict) -> bool:
    """把任务产物指针写到 tasks 行（P1 唤醒带结果：断线后重连可取）。

    只存紧凑字段（输出路径/是否成功/错误/动作数），禁止塞大对象。
    """
    if not task_id:
        return False
    try:
        js = json.dumps(payload or {}, ensure_ascii=False)
        if len(js) > 8000:
            js = js[:8000]
        conn = _db()
        if conn is None:
            return False
        try:
            conn.execute(
                "UPDATE tasks SET result_json=?, updated_at=datetime('now','localtime')"
                " WHERE task_id=?",
                (js, str(task_id)),
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def transition(task_id: str, state: str, *, conv_id: int | None = None,
               substate: str = "", reason: str = "") -> dict:
    """写一次状态迁移。返回 {ok, from, to, error}。

    非法迁移不抛异常、不改库，但会写一条 task_events 留痕。
    """
    out: dict[str, Any] = {"ok": False, "from": None, "to": state, "error": ""}
    if not task_id:
        out["error"] = "task_id 为空"
        return out
    if state not in STATES:
        out["error"] = f"未知状态: {state}"
        return out
    allowed_sub = SUBSTATES.get(state, ())
    if substate and substate not in allowed_sub:
        out["error"] = f"状态 {state} 不接受子状态 {substate}"
        return out
    try:
        conn = _db()
        if conn is None:
            out["error"] = "数据库目录不存在"
            return out
        try:
            row = conn.execute(
                "SELECT state, conv_id FROM tasks WHERE task_id=?", (str(task_id),)
            ).fetchone()
            frm = row[0] if row else None
            out["from"] = frm
            if not legal_transition(frm, state):
                out["error"] = f"非法迁移 {frm}→{state}"
                conn.execute(
                    "INSERT INTO task_events(conv_id, task_id, event_type, phase,"
                    " detail_json, seq) VALUES(?,?,?,?,?,0)",
                    (conv_id or (row[1] if row else None), str(task_id), "error",
                     f"state {frm}→{state}",
                     '{"rejected":"illegal_transition"}'),
                )
                conn.commit()
                return out
            if row is None:
                conn.execute(
                    "INSERT INTO tasks(task_id, conv_id, state, substate, reason)"
                    " VALUES(?,?,?,?,?)",
                    (str(task_id), conv_id, state, substate, reason[:300]),
                )
            else:
                sets = ["state=?", "substate=?", "reason=?",
                        "updated_at=datetime('now','localtime')"]
                vals: list[Any] = [state, substate, reason[:300]]
                if state == STATE_WORKING:
                    # 重试/继续：重新计时
                    sets.append("ended_at=NULL")
                    sets.append("heartbeat_at=datetime('now','localtime')")
                elif state in (STATE_DONE, STATE_FAILED, STATE_CANCELLED):
                    sets.append("ended_at=datetime('now','localtime')")
                else:  # waiting_person / blocked 仍在进行中
                    sets.append("heartbeat_at=datetime('now','localtime')")
                conn.execute(
                    f"UPDATE tasks SET {', '.join(sets)} WHERE task_id=?",
                    (*vals, str(task_id)),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        out["error"] = f"写库失败: {e}"
        return out
    out["ok"] = True
    # 状态迁移写进既有事件流（event_type 受 CHECK 约束，用 stage + phase 表达）
    record_task_event(conv_id, task_id, "stage",
                      phase=f"state {out['from'] or 'new'}→{state}",
                      detail={"substate": substate, "reason": reason[:120]})
    return out


def heartbeat(task_id: str) -> None:
    """刷心跳；供看门狗区分"还在跑"与"进程已死"。"""
    if not task_id:
        return
    try:
        conn = _db()
        if conn is None:
            return
        try:
            conn.execute(
                "UPDATE tasks SET heartbeat_at=datetime('now','localtime')"
                " WHERE task_id=? AND state IN (?,?,?)",
                (str(task_id), STATE_WORKING, STATE_WAITING, STATE_BLOCKED),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        pass


def open_tasks(conv_id: int | None = None) -> list[dict]:
    """列出未结束任务（重连回放 / 启动清扫用）。"""
    try:
        conn = _db()
        if conn is None:
            return []
        try:
            sql = ("SELECT task_id, conv_id, state, substate, reason, started_at"
                   " FROM tasks WHERE state IN (?,?,?)")
            args: list[Any] = [STATE_WORKING, STATE_WAITING, STATE_BLOCKED]
            if conv_id is not None:
                sql += " AND conv_id=?"
                args.append(int(conv_id))
            rows = conn.execute(sql + " ORDER BY started_at DESC", args).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return []
    keys = ("task_id", "conv_id", "state", "substate", "reason", "started_at")
    return [dict(zip(keys, r)) for r in rows]


def sweep_stale(reason: str = "进程重启，任务已中断",
                grace_seconds: int = 90,
                keep=None) -> int:
    """清扫"心跳已停"的未结束任务 → failed/interrupted。

    不做这件事，崩溃后 UI 会永远显示"正在处理"——这正是"静默失败"的反面。

    `grace_seconds`（默认 90s）：心跳每 10s 一次，90s 没心跳即可认定进程已死；
    取值必须显著大于心跳间隔，否则会误杀正在跑的长任务。
    `keep(task_id)->bool`：调用方可提供"仍活着"的判据（如 jobs 里有活动 job），
    命中则不清扫——这是"断线不杀"的实现点。
    """
    import datetime as _dt

    cutoff = (_dt.datetime.now() - _dt.timedelta(seconds=max(0, grace_seconds))
              ).strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    try:
        conn = _db()
        if conn is None:
            return 0
        try:
            rows = conn.execute(
                "SELECT task_id, conv_id FROM tasks"
                " WHERE state IN (?,?,?)"
                " AND datetime(COALESCE(heartbeat_at, started_at)) <= datetime(?)",
                (STATE_WORKING, STATE_WAITING, STATE_BLOCKED, cutoff),
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return 0
    for task_id, conv_id in rows:
        if keep is not None:
            try:
                if keep(task_id):
                    continue
            except Exception:  # noqa: BLE001 — 判据异常时保守跳过
                continue
        res = transition(task_id, STATE_FAILED, conv_id=conv_id,
                         substate="interrupted", reason=reason)
        if res.get("ok"):
            n += 1
    return n
