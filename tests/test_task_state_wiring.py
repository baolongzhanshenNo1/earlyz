"""任务状态接线回归（2026-11-06）：SSE 流是唯一的状态写者。

钉死：
1. terminal_state_of 的判据顺序（显式 state > need_upload > success=False > done）；
2. stream_agent_events 起手写 working、收尾写终态；
3. 断线（生成器提前关闭）不改终态——任务保持 working，由 job 跑到终态。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def state_db(tmp_path, monkeypatch):
    import host.audit as runtime_audit
    import api.host.audit as api_audit

    monkeypatch.setattr(runtime_audit, "DATA_DIR", tmp_path)
    monkeypatch.setattr(api_audit, "DATA_DIR", tmp_path)
    return tmp_path


def test_terminal_state_of_order():
    from host.runtime import terminal_state_of

    assert terminal_state_of({"success": True}) == ("done", "")
    assert terminal_state_of({"success": False}) == ("failed", "engine_error")
    assert terminal_state_of({"need_upload": True}) == ("blocked", "need_upload")
    assert terminal_state_of({"success": False, "need_upload": True}) == (
        "blocked", "need_upload")
    assert terminal_state_of({"state": "cancelled", "success": False}) == (
        "cancelled", "")
    assert terminal_state_of({"state": "bogus"}) == ("done", "")


def _run_stream(monkeypatch, events):
    import agent_loop
    import host.runtime as runtime

    def fake_stream(*a, **kw):
        for ev in events:
            yield ev

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    return list(runtime.stream_agent_events(
        "hi", None, None, None, None, engine_mode="local", auth_token="",
        task_id="tkA", device_fp="fp", conv_id=3,
    ))


def test_stream_writes_working_then_done(monkeypatch, state_db):
    import host.tasks as tasks

    evs = _run_stream(monkeypatch, [
        {"type": "status", "text": "…"},
        {"type": "done", "reply": "ok", "success": True},
    ])
    assert [e["type"] for e in evs] == ["status", "done"]
    row = tasks.get("tkA")
    assert row["state"] == "done" and row["conv_id"] == 3


def test_stream_maps_failure_to_failed(monkeypatch, state_db):
    import host.tasks as tasks

    _run_stream(monkeypatch, [{"type": "done", "reply": "boom", "success": False}])
    row = tasks.get("tkA")
    assert row["state"] == "failed" and row["substate"] == "engine_error"


def test_stream_maps_need_upload_to_blocked(monkeypatch, state_db):
    import host.tasks as tasks

    _run_stream(monkeypatch, [{"type": "done", "reply": "请上传模板",
                               "need_upload": True, "success": False}])
    row = tasks.get("tkA")
    assert row["state"] == "blocked" and row["substate"] == "need_upload"


def test_disconnect_keeps_task_open(monkeypatch, state_db):
    """客户端断开 = 生成器被关闭：任务必须保持 working（断线不杀）。"""
    import agent_loop
    import host.runtime as runtime
    import host.tasks as tasks

    def fake_stream(*a, **kw):
        yield {"type": "status", "text": "…"}
        yield {"type": "status", "text": "…"}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    gen = runtime.stream_agent_events(
        "hi", None, None, None, None, engine_mode="local", auth_token="",
        task_id="tkB", device_fp="fp", conv_id=None,
    )
    next(gen)
    gen.close()
    row = tasks.get("tkB")
    assert row["state"] == "working" and row["ended_at"] is None
