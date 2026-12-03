"""宿主服务层（架构文档 §20.6 分层重构——P0）——runtime 模块。

从 server.py 抽出的 SSE 事件封装/请求生命周期/任务态管理。
行为零变化：只移动代码；SSE 事件契约不变（前端无感知）。
（api/host/ 是包：audit.py=prompt 快照/工具审计；runtime.py=SSE 宿主）
"""
from __future__ import annotations

from typing import Any, Callable, Iterator

try:  # 运行时身份（sys.path=api/）用 host.*；包身份下退回相对导入
    from host import jobs as _jobs
    from host import tasks as _tasks
except ImportError:  # pragma: no cover - 仅测试进程的包身份路径
    from . import jobs as _jobs
    from . import tasks as _tasks


def terminal_state_of(ev: dict) -> tuple[str, str]:
    """把 done 事件映射成任务终态（单一判据，禁止前端猜）。

    优先级：显式 state > need_upload（缺输入）> success=False（失败）> done。
    """
    explicit = str(ev.get("state") or "").strip()
    if explicit in _tasks.STATES:
        return explicit, str(ev.get("substate") or "")
    if ev.get("need_upload"):
        return _tasks.STATE_BLOCKED, "need_upload"
    if ev.get("success") is False or ev.get("error"):
        return _tasks.STATE_FAILED, "engine_error"
    return _tasks.STATE_DONE, ""


_HOOK_READY = False


def _ensure_engine_hook() -> None:
    """把 jobs.track_pid 挂到引擎的进程启动点（幂等、失败不影响主流程）。"""
    global _HOOK_READY
    if _HOOK_READY:
        return
    try:
        from earlyz.validation.renderers import set_process_hook
        set_process_hook(_jobs.track_pid)
        _HOOK_READY = True
    except Exception:  # noqa: BLE001
        pass



def membership_is_active(expires_at: Any) -> bool:
    """会员有效期判断（时区变体：Z / +00:00 / 无时区 / 垃圾输入）。"""
    if not expires_at:
        return False
    s = str(expires_at)
    try:
        from datetime import datetime, timezone
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt > datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return False


def resolve_engine_mode(requested: str, user: dict | None) -> str:
    """引擎解析单一真相源（§20 混合点 #3 修复——server._effective_engine_mode 调用）。

    - 早睡 (EarlyZ) LLM 会员（day/week/month）→ cloud
    - BYOK 会员（plan 以 -byok 结尾）→ local（用自己的 Key）
    - **会员但 plan 未知**（旧令牌没有 plan claim / 服务端未返回 plan）→ 按请求头，
      未指明时取 local。**绝不默认 cloud**：2026-10-12 事故——激活卡之前签发的
      旧令牌没有 plan claim，本地卡会员被判成云端会员 → 云端 token_quota=0 →
      用户看到「会员 Token 额度已用完」（实际是自己买过本地卡）。
    - 非会员 → 按请求头（cloud 需免费额度，local 用自己 Key；auto→local）
    """
    user = user or {}
    plan = str(user.get("plan") or "")
    is_member = membership_is_active(user.get("membership_expires_at"))
    req = (requested or "auto").strip().lower()
    if is_member:
        if plan.endswith("-byok"):
            return "local"
        if plan:
            return "cloud"
        return "cloud" if req == "cloud" else "local"
    if req in ("cloud", "local"):
        return req
    return "local"


def stream_agent_events(
    message: str,
    file_path: str | None,
    history: list[dict] | None,
    spec_path: str | None,
    template_name: str | None,
    engine_mode: str,
    auth_token: str,
    task_id: str,
    device_fp: str,
    expert_mode: bool = False,
    conv_id: int | None = None,
    spec_pack: str | None = None,
    on_success: Callable[[bool], None] | None = None,
    model: str = "",
    reasoning_effort: str = "",
    report_path: str | None = None,
) -> Iterator[dict[str, Any]]:
    """SSE 事件生成器：file 事件 → run_agent_stream 全量事件流。

    on_success(done 的 success)——请求生命周期收尾用（宿主侧记账/状态）。
    """
    from agent_loop import run_agent_stream

    _ensure_engine_hook()

    # ── 任务状态权威起点（2026-11-06）：状态只在这里写，前端不再推断 ──
    _tasks.transition(task_id, _tasks.STATE_WORKING, conv_id=conv_id)
    # 本线程绑定任务 → 引擎起的子进程可被 jobs.track_pid 登记（取消时按 PID 树杀）
    _jobs.bind_task(task_id)
    # 独立心跳线程（每 10s）：不依赖事件流。推理模型可能长时间无输出，
    # 若按"有事件才心跳"，90s 静默就会被清扫误判成进程已死。
    import threading as _threading
    _stop_hb = _threading.Event()

    def _hb_loop() -> None:
        while not _stop_hb.wait(10):
            _tasks.heartbeat(task_id)

    _threading.Thread(target=_hb_loop, name="earlyz-task-heartbeat",
                      daemon=True).start()

    # ── 立即通知前端文件路径（不等 done，确保停止后也能拿到）──
    if file_path:
        yield {"type": "file", "file_path": file_path}
    _finished = False
    try:
        for ev in run_agent_stream(
            message, file_path, history, spec_path, template_name,
            engine_mode=engine_mode, auth_token=auth_token,
            task_id=task_id, device_fp=device_fp,
            expert_mode=expert_mode, conv_id=conv_id, spec_pack=spec_pack,
            model=model, reasoning_effort=reasoning_effort,
            report_path=report_path,
        ):
            # done 事件确保带上 file_path（供下一轮引用，免重复上传）
            if ev.get("type") == "done":
                if not ev.get("file_path"):
                    ev["file_path"] = file_path
                if on_success is not None:
                    on_success(bool(ev.get("success", False)))
                # 终态写库（唯一判据见 terminal_state_of）
                state, substate = terminal_state_of(ev)
                _tasks.transition(task_id, state, conv_id=conv_id,
                                  substate=substate,
                                  reason=str(ev.get("reply") or "")[:200])
                _finished = True
                if state in _tasks.TERMINAL:
                    # 任务结束即清理未完成 job（P1 显式清理；看门狗只是兜底）
                    try:
                        _jobs.cancel_task(task_id, "任务已结束")
                    except Exception:  # noqa: BLE001
                        pass
            yield ev
    finally:
        _stop_hb.set()
        # 断线不杀：看客走了只做标记，job 继续跑到终态并写回结果
        if not _finished:
            try:
                _jobs.mark_detached(task_id)
            except Exception:  # noqa: BLE001
                pass
        _jobs.bind_task("")
