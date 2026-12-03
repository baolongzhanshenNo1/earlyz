"""缺口 10（ADR-020）：任务事件流写穿 + 重放测试。"""

import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import host.audit as audit
from host.audit import query_task_events, record_task_event


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    yield tmp_path


def test_record_and_query_roundtrip(tmp_path):
    record_task_event(1, "task-abc", "start", phase="task",
                      detail={"engine_mode": "cloud", "message": "帮我排版"})
    record_task_event(1, "task-abc", "stage", phase="analyze", detail={"summary": "11 节"})
    record_task_event(1, "task-abc", "done", phase="compile", detail={"success": True})
    evs = query_task_events("task-abc")
    assert [e["event_type"] for e in evs] == ["start", "stage", "done"]
    assert evs[0]["detail"]["engine_mode"] == "cloud"
    assert evs[1]["phase"] == "analyze"
    assert evs[2]["detail"]["success"] is True
    # 按写入顺序（id ASC）
    assert [e["id"] for e in evs] == sorted(e["id"] for e in evs)


def test_query_filters_by_task_id(tmp_path):
    record_task_event(1, "task-a", "start")
    record_task_event(1, "task-b", "start")
    evs = query_task_events("task-a")
    assert len(evs) == 1 and evs[0]["task_id"] == "task-a"


def test_record_without_task_id_is_noop(tmp_path):
    # 无 task_id 的事件不落库（任务域事件必须能归任务）
    record_task_event(1, None, "start")
    assert query_task_events("") == []


def test_record_silent_failure_when_db_missing(tmp_path, monkeypatch):
    # DB 父目录不存在 → 静默返回，不抛（审计三铁律 #3）
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path / "no-such-dir")
    record_task_event(1, "task-abc", "start")  # 不抛即通过


def test_detail_truncation(tmp_path):
    record_task_event(1, "task-abc", "stage", detail={"big": "x" * 50_000})
    evs = query_task_events("task-abc")
    assert len(evs[0]["detail"].get("big", "x")) < 21_000  # 20KB 截断


def test_query_limit(tmp_path):
    for i in range(5):
        record_task_event(1, "task-abc", "stage", phase=f"p{i}")
    evs = query_task_events("task-abc", limit=2)
    assert len(evs) == 2
    assert evs[0]["phase"] == "p0"  # 只截尾部，不丢时序
