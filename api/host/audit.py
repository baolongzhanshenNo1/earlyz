"""AuditLedger：工具调用审计 + prompt 快照（日志不变量"模型可见⟺日志可重建"，§20 混合点 #2）。

铁律（P1 审计三大铁律，2026-08-14 定）：
1. 先落 running 再执行——进程崩溃时停留在 running 本身是中断诊断信号；
2. args_json 为审计主目标（超 100KB 截断），结果只存摘要；
3. 审计异常一律吞掉，绝不破坏主流程。
"""

import json
import sqlite3
from pathlib import Path

from .artifacts import DATA_DIR

# 与 Rust init_db（earlyz-app/src-tauri/src/lib.rs）中的 DDL 保持一致。
# Python 侧兜底建表仅用于旧版 app 二进制（Rust 无此表时）保证功能可用。
_TOOL_CALLS_DDL = (
    "CREATE TABLE IF NOT EXISTS tool_calls ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " conv_id INTEGER, task_id TEXT, tool_name TEXT NOT NULL,"
    " args_json TEXT NOT NULL,"
    " status TEXT NOT NULL DEFAULT 'running' CHECK(status IN ('running','ok','error')),"
    " result_summary TEXT, error TEXT,"
    " created_at TEXT DEFAULT (datetime('now','localtime')), updated_at TEXT)"
)
_PROMPT_SNAPSHOTS_DDL = (
    "CREATE TABLE IF NOT EXISTS prompt_snapshots ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " conv_id INTEGER, task_id TEXT NOT NULL,"
    " seq INTEGER NOT NULL DEFAULT 0,"
    " prompt_json TEXT NOT NULL,"
    " created_at TEXT DEFAULT (datetime('now','localtime')))"
)
# P1 决策依据链日志（§20）：每个动作的「为什么这么改」（source/risk）持久化。
# Rust init_db（src-tauri/src/lib.rs）同步该 DDL。
_DECISION_LOG_DDL = (
    "CREATE TABLE IF NOT EXISTS decision_log ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " conv_id INTEGER, task_id TEXT,"
    " action TEXT NOT NULL, source TEXT DEFAULT '', risk TEXT DEFAULT '',"
    " plan_json TEXT DEFAULT '[]',"
    " created_at TEXT DEFAULT (datetime('now','localtime')))"
)
# ADR-020：任务事件流（append-only）——UI 统计/轨迹为可重建投影。
# Rust init_db（src-tauri/src/lib.rs）同步该 DDL。
_TASK_EVENTS_DDL = (
    "CREATE TABLE IF NOT EXISTS task_events ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " conv_id INTEGER, task_id TEXT NOT NULL,"
    " event_type TEXT NOT NULL CHECK(event_type IN"
    " ('start','stage','action','heartbeat','done','error')),"
    " phase TEXT DEFAULT '', detail_json TEXT DEFAULT '{}',"
    " seq INTEGER NOT NULL DEFAULT 0,"
    " created_at TEXT DEFAULT (datetime('now','localtime')))"
)
_ARGS_JSON_LIMIT = 100_000


def tool_calls_db() -> Path:
    return DATA_DIR / "zaoshu.db"


# 会话级规范模板记忆（2026-09-25 张鑫佳实锤「重试即丢模板」修复）：
# ctx.spec 是单轮参数（由前端请求携带），用户重试/追问时不再随请求带来，
# dispatch 便报 need_spec 并把锅推给用户「请重新上传模板」。把会话最近一次
# 绑定的模板持久化到 local_state（Rust init_db 已建表），缺失时回填。
# 与 Rust init_db 的 local_state DDL 一致。
_LOCAL_STATE_DDL = (
    "CREATE TABLE IF NOT EXISTS local_state ("
    " key TEXT PRIMARY KEY, value TEXT)"
)
_TEMPLATE_KEY_FMT = "conv:{conv_id}:template"


def remember_template(conv_id: int | None, path: str, name: str | None = None) -> None:
    """记住会话最近使用的规范模板路径（尽力而为，异常一律吞掉）。"""
    if conv_id is None or not path:
        return None
    try:
        db = tool_calls_db()
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_LOCAL_STATE_DDL)
            key = _TEMPLATE_KEY_FMT.format(conv_id=int(conv_id))
            val = json.dumps({"path": str(path), "name": name or ""},
                             ensure_ascii=False)
            conn.execute(
                "INSERT INTO local_state(key, value) VALUES(?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, val),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — 模板记忆是增强项，失败不阻断主流程
        return None


def recall_template(conv_id: int | None) -> dict | None:
    """读回会话最近使用的规范模板 {path, name}；无记录返回 None。"""
    if conv_id is None:
        return None
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return None
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_LOCAL_STATE_DDL)
            key = _TEMPLATE_KEY_FMT.format(conv_id=int(conv_id))
            row = conn.execute(
                "SELECT value FROM local_state WHERE key=?", (key,)
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


# 会话级「检测报告」记忆（2026-10-07 事故修复）：报告有独立槽位，永不进模板位。
# 与模板记忆同构（conv:{id}:report），供 read/fix 报告工具在追问/重试轮回填。
_REPORT_KEY_FMT = "conv:{conv_id}:report"


def remember_report(conv_id: int | None, path: str) -> None:
    """记住会话最近使用的检测报告路径（尽力而为，异常一律吞掉）。"""
    if conv_id is None or not path:
        return None
    try:
        db = tool_calls_db()
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_LOCAL_STATE_DDL)
            key = _REPORT_KEY_FMT.format(conv_id=int(conv_id))
            val = json.dumps({"path": str(path)}, ensure_ascii=False)
            conn.execute(
                "INSERT INTO local_state(key, value) VALUES(?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, val),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — 报告记忆是增强项，失败不阻断主流程
        return None


def recall_report(conv_id: int | None) -> dict | None:
    """读回会话最近使用的检测报告 {path}；无记录返回 None。"""
    if conv_id is None:
        return None
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return None
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_LOCAL_STATE_DDL)
            key = _REPORT_KEY_FMT.format(conv_id=int(conv_id))
            row = conn.execute(
                "SELECT value FROM local_state WHERE key=?", (key,)
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def tool_result_summary(r) -> str | None:
    """工具的紧凑结果摘要（全量 result 不入库——args 才是审计主目标）。"""
    if not isinstance(r, dict):
        return None
    parts = []
    for k in ("changed", "fixed_count", "remaining", "success", "need_spec", "need_models"):
        if k in r and r[k] is not None:
            parts.append(f"{k}={r[k]}")
    return "; ".join(parts) if parts else None


def record_tool_call(conv_id: int | None, task_id: str | None, fn: str, args: dict, *,
                     phase: str, row_id: int | None = None,
                     result=None, error: str | None = None) -> int | None:
    """start：先落日志（status=running，工具未执行就有记录）；end：按 row_id 更新终态。"""
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return None
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_TOOL_CALLS_DDL)
            if phase == "start":
                args_json = json.dumps(args, ensure_ascii=False)
                if len(args_json) > _ARGS_JSON_LIMIT:  # 防极端膨胀（超大 apply_operations 操作集）
                    args_json = args_json[:_ARGS_JSON_LIMIT] + "…(截断)"
                cur = conn.execute(
                    "INSERT INTO tool_calls(conv_id, task_id, tool_name, args_json, status)"
                    " VALUES(?,?,?,?,'running')",
                    (conv_id, task_id or None, str(fn)[:120], args_json),
                )
                conn.commit()
                return int(cur.lastrowid)
            if row_id is not None:
                conn.execute(
                    "UPDATE tool_calls SET status=?, result_summary=?, error=?,"
                    " updated_at=datetime('now','localtime') WHERE id=?",
                    (phase, (result or "")[:1000] if result else None,
                     (error or "")[:1000] if error else None, row_id),
                )
                conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # 审计日志尽力而为
    return None


def record_prompt_snapshot(conv_id: int | None, task_id: str | None,
                           seq: int, prompt_json: str) -> None:
    """每轮 LLM 请求前落一条完整 prompt JSON（决策点 ①：完整存，可完全重建）。

    尽力而为：写失败不干扰主流程。
    """
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_PROMPT_SNAPSHOTS_DDL)
            conn.execute(
                "INSERT INTO prompt_snapshots(conv_id, task_id, seq, prompt_json)"
                " VALUES(?,?,?,?)",
                (conv_id, task_id or "", seq, prompt_json),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # 快照尽力而为


def record_decision_log(conv_id: int | None, task_id: str | None,
                        plan_details: list | None) -> None:
    """P1 决策依据链日志（§20）：compile plan 的「为什么这么改」持久化。

    每条 action 的 source（规则来源）/risk（风险评级）落库；
    尽力而为：写失败不干扰主流程。
    """
    try:
        if not plan_details:
            return
        db = tool_calls_db()
        if not db.parent.exists():
            return
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_DECISION_LOG_DDL)
            plan_json = json.dumps(plan_details, ensure_ascii=False)[:100_000]
            for d in plan_details:
                conn.execute(
                    "INSERT INTO decision_log(conv_id, task_id, action, source, risk)"
                    " VALUES(?,?,?,?,?)",
                    (conv_id, task_id or "", str(d.get("action") or ""),
                     str(d.get("source") or ""), str(d.get("risk") or "")),
                )
                conn.execute(
                    "UPDATE decision_log SET plan_json=? WHERE id=last_insert_rowid()",
                    (plan_json,),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # 决策链日志尽力而为


def prune_prompt_snapshots(keep_tasks: int = 10) -> int:
    """LRU 清理：仅保留最近 keep_tasks 个任务的 prompt 快照，返回删除行数。

    任务粒度 = task_id（空 task_id 归为一组）。
    """
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return 0
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_PROMPT_SNAPSHOTS_DDL)
            cur = conn.execute(
                "DELETE FROM prompt_snapshots WHERE task_id NOT IN ("
                " SELECT task_id FROM prompt_snapshots"
                " GROUP BY task_id ORDER BY MAX(created_at) DESC LIMIT ?)",
                (keep_tasks,),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()
    except Exception:
        return 0


def record_task_event(conv_id: int | None, task_id: str | None,
                      event_type: str, *, phase: str = "",
                      detail: dict | None = None, seq: int = 0) -> None:
    """ADR-020 任务事件流写穿（append-only）：stage/action/heartbeat/done/error。

    尽力而为：写失败静默，绝不破坏主流程（审计三铁律 #3）。
    detail 仅存紧凑字段（JSON），禁止塞入超大对象。
    """
    try:
        if not task_id:
            return
        db = tool_calls_db()
        if not db.parent.exists():
            return
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_TASK_EVENTS_DDL)
            detail_json = json.dumps(detail or {}, ensure_ascii=False)
            if len(detail_json) > 20_000:
                detail_json = detail_json[:20_000] + "…(截断)"
            conn.execute(
                "INSERT INTO task_events(conv_id, task_id, event_type, phase,"
                " detail_json, seq) VALUES(?,?,?,?,?,?)",
                (conv_id, task_id, str(event_type)[:32], str(phase)[:120],
                 detail_json, int(seq)),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # 事件流尽力而为


def query_task_events(task_id: str, limit: int = 500) -> list[dict]:
    """按任务重放事件流（轨迹 Tab / 统计投影用；按写入顺序返回）。"""
    try:
        db = tool_calls_db()
        if not db.parent.exists():
            return []
        conn = sqlite3.connect(db, timeout=3.0)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(_TASK_EVENTS_DDL)
            rows = conn.execute(
                "SELECT id, conv_id, task_id, event_type, phase, detail_json,"
                " seq, created_at FROM task_events"
                " WHERE task_id=? ORDER BY id ASC LIMIT ?",
                (str(task_id), int(limit)),
            ).fetchall()
            out = []
            for r in rows:
                try:
                    detail = json.loads(r[5] or "{}")
                except Exception:
                    detail = {}
                out.append({
                    "id": r[0], "conv_id": r[1], "task_id": r[2],
                    "event_type": r[3], "phase": r[4],
                    "detail": detail, "seq": r[6], "created_at": r[7],
                })
            return out
        finally:
            conn.close()
    except Exception:
        return []
