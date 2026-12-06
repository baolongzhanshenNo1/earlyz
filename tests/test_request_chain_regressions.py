from __future__ import annotations

import importlib
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import server  # noqa: E402


def test_agent_loop_imports_without_runtime_name_error(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EARLYZ_DATA_DIR", str(ROOT / ".test-data"))
    sys.modules.pop("agent_loop", None)
    module = importlib.import_module("agent_loop")
    assert callable(module.run_agent_stream)


def test_membership_expiry_accepts_naive_and_timezone_aware_iso_strings():
    future_naive = (datetime.now() + timedelta(days=1)).isoformat()
    future_aware = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert server._membership_is_active(future_naive)
    assert server._membership_is_active(future_aware)
    assert not server._membership_is_active("not-an-iso-date")


def test_auth_backend_uses_public_https_domain():
    # 2026-09-16 域名定案：仅 baolongzhanshen.cn（earlyz.cn 禁引用）
    assert server.AUTH_BASE == "https://baolongzhanshen.cn"


def test_cloud_llm_client_uses_public_https_domain_by_default():
    from llm_client import CloudLLMClient

    assert CloudLLMClient("member-token").auth_base == "https://baolongzhanshen.cn"


def test_cloud_llm_client_sends_task_device_and_unique_request_ids(monkeypatch):
    from llm_client import CloudLLMClient

    captured = []

    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    def fake_urlopen(req, timeout=0, context=None):
        captured.append(dict(req.header_items()))
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = CloudLLMClient(
        "member-token",
        task_id="task-desktop-0001",
        device_fp="DEVICE-A",
    )
    client.chat([{"role": "user", "content": "first"}])
    client.chat([{"role": "user", "content": "second"}])

    assert [h["X-task-id"] for h in captured] == ["task-desktop-0001"] * 2
    assert [h["X-device-fp"] for h in captured] == ["DEVICE-A"] * 2
    request_ids = [h["X-request-id"] for h in captured]
    assert all(request_ids)
    assert request_ids[0] != request_ids[1]


def test_active_member_with_known_plan_routes_agent_to_cloud(monkeypatch: pytest.MonkeyPatch):
    """会员态 + 已知云端档 → 自动选云端代理（原契约保留）。

    plan 必须来自 /api/auth/me（或 JWT claim 兜底）：2026-10-12 事故后 plan 未知
    不再默认云端，见下一条回归。
    """
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    handler = object.__new__(server.Handler)
    handler.headers = {"Authorization": "Bearer member-token"}
    handler._verify_token = lambda: {
        "id": 7,
        "email": "member@example.com",
        "membership_expires_at": future,
        "plan": "month",
    }

    allowed, reason = handler._check_access()
    assert (allowed, reason) == (True, "")

    captured: dict[str, str] = {}
    import agent_loop

    def fake_stream(*_args, **kwargs):
        captured["engine_mode"] = kwargs["engine_mode"]
        captured["auth_token"] = kwargs["auth_token"]
        yield {"type": "done", "reply": "ok", "changes": []}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    handler._sse_start = lambda: None
    handler._sse_send = lambda _event: None
    handler._start_llm_task = lambda *_args: {"task_id": "test-task"}
    handler._finish_llm_task = lambda *_args: {"status": "completed"}

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert captured["engine_mode"] == "cloud"
    assert captured["auth_token"] == "member-token"


def test_active_member_without_plan_never_defaults_to_cloud(monkeypatch: pytest.MonkeyPatch):
    """2026-10-12 事故回归：会员但 plan 未知（旧令牌没有 plan claim，例如激活卡之前
    签发的令牌）绝不能默认云端——本地卡会员会被送去云端，撞 token_quota=0，界面报
    「会员 Token 额度已用完」，而用户买的是本地卡。
    """
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    handler = object.__new__(server.Handler)
    handler.headers = {"Authorization": "Bearer member-token"}
    handler._verify_token = lambda: {
        "id": 7,
        "email": "member@example.com",
        "membership_expires_at": future,
    }

    allowed, reason = handler._check_access()
    assert (allowed, reason) == (True, "")

    captured: dict[str, str] = {}
    import agent_loop

    def fake_stream(*_args, **kwargs):
        captured["engine_mode"] = kwargs["engine_mode"]
        yield {"type": "done", "reply": "ok", "changes": []}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    handler._sse_start = lambda: None
    handler._sse_send = lambda _event: None
    handler._start_llm_task = lambda *_args: {"task_id": "test-task"}
    handler._finish_llm_task = lambda *_args: {"status": "completed"}

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert captured["engine_mode"] == "local"


def test_agent_task_is_started_once_and_finished_once(monkeypatch: pytest.MonkeyPatch):
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    handler = object.__new__(server.Handler)
    handler.headers = {
        "Authorization": "Bearer member-token",
        "X-Device-FP": "DEVICE-A",
        "X-Task-ID": "task-desktop-0001",
        "X-Engine-Mode": "cloud",
    }
    handler._access_user = {
        "id": 7,
        "membership_expires_at": future,
    }
    events = []
    handler._sse_start = lambda: None
    handler._sse_send = lambda event: events.append(event)

    auth_calls = []

    class Response:
        def __init__(self, payload): self.payload = payload
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def read(self): return json.dumps(self.payload).encode()

    def fake_urlopen(req, timeout=0, context=None):
        body = json.loads(req.data or b"{}")
        auth_calls.append((req.full_url, body))
        if req.full_url.endswith("/start"):
            return Response({"task_id": body["task_id"], "plan": "week", "token_limit": 100000})
        return Response({"task_id": body["task_id"], "status": "completed"})

    monkeypatch.setattr(server.urllib.request, "urlopen", fake_urlopen)
    import agent_loop

    def fake_stream(*_args, **kwargs):
        assert kwargs["task_id"] == "task-desktop-0001"
        assert kwargs["device_fp"] == "DEVICE-A"
        yield {"type": "done", "reply": "ok", "changes": [], "success": True}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert [url.rsplit("/", 1)[-1] for url, _body in auth_calls] == ["start", "finish"]
    assert auth_calls[1][1]["success"] is True
    assert events[-1]["type"] == "done"


def test_agent_multipart_parsing_keeps_message_and_template():
    """文件上传分支必须先解析 fields，不能在运行时触发 NameError。"""
    boundary = "----earlyz-regression-boundary"
    raw = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="message"\r\n\r\n'
        "排版这份论文\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="template"\r\n\r\n'
        "thesis\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    handler = object.__new__(server.Handler)
    handler.headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

    message, history, file_path, spec_path, template_name, _model, _effort, report_path = handler._parse_agent_request(
        raw,
        handler.headers["Content-Type"],
    )

    assert message == "排版这份论文"
    assert history == []
    assert file_path is None
    assert spec_path is None
    assert template_name == "thesis"
    assert report_path is None


def test_agent_stream_passes_report_path_through(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """检测报告槽文件必须一路透传（server → runtime → run_agent_stream）：2026-10-07 事故防线。"""
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    future = (_dt.now(_tz.utc) + _td(days=7)).isoformat()
    handler = object.__new__(server.Handler)
    handler.headers = {"Authorization": "Bearer member-token", "X-Device-FP": "DEVICE-A"}
    handler._access_user = {"id": 7, "membership_expires_at": future}
    events = []
    handler._sse_start = lambda: None
    handler._sse_send = lambda event: events.append(event)
    handler._start_llm_task = lambda *_args: {"task_id": "test-task"}
    handler._finish_llm_task = lambda *_args: {"status": "completed"}

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_format_report import _make_report_docx
    rep = tmp_path / "report_wire.docx"
    _make_report_docx(rep)
    monkeypatch.setattr(server, "UPLOADS", tmp_path)

    boundary = "----earlyz-wire-stream"
    raw = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="message"\r\n\r\n'
        "按检测报告修复\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="report"; filename="report_wire.docx"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + rep.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")
    handler.headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

    captured: dict = {}
    import agent_loop

    def fake_stream(*args, **kwargs):
        captured["message"] = args[0] if args else kwargs.get("message")
        captured.update(kwargs)
        yield {"type": "done", "reply": "ok", "changes": [], "success": True}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)
    handler._handle_agent_stream(raw, f"multipart/form-data; boundary={boundary}")

    assert captured.get("message") == "按检测报告修复"
    assert captured.get("report_path"), "report_path 未透传到 agent"
    assert Path(captured["report_path"]).exists()
    assert Path(captured["report_path"]).read_bytes() == rep.read_bytes()


def test_agent_import_failure_becomes_sse_error_instead_of_disconnect(monkeypatch: pytest.MonkeyPatch):
    broken = types.ModuleType("agent_loop")

    def missing(_name: str):
        raise RuntimeError("synthetic lazy import failure")

    broken.__getattr__ = missing  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agent_loop", broken)

    handler = object.__new__(server.Handler)
    handler.headers = {}
    events: list[object] = []
    handler._sse_start = lambda: events.append("started")
    handler._sse_send = lambda event: events.append(event)
    handler._start_llm_task = lambda *_args: {"task_id": "test-task"}
    handler._finish_llm_task = lambda *_args: {"status": "failed"}

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert events[0] == "started"
    assert any(isinstance(event, dict) and event.get("type") == "error" for event in events)
    assert any(isinstance(event, dict) and event.get("type") == "done" for event in events)


def test_template_loader_parses_inline_mapping():
    from pipeline.template_loader import _parse_simple_yaml

    parsed = _parse_simple_yaml("page_number: { format: arabic, start: 1 }")
    assert parsed["page_number"] == {"format": "arabic", "start": 1}


def test_header_xml_fallback_never_references_a_missing_helper(monkeypatch: pytest.MonkeyPatch):
    import docx
    from earlyz.engine.writer import _make_hdr_xml_via_python_docx

    monkeypatch.setattr(docx, "Document", lambda: (_ for _ in ()).throw(RuntimeError("synthetic")))
    xml = _make_hdr_xml_via_python_docx("测试页眉")
    assert b"<w:hdr" in xml
    assert "测试页眉" in xml.decode("utf-8")


def test_h1_regex_is_not_shadowed_by_rollback_exception_name(tmp_path: Path):
    from pipeline.agent import EarlyZAgent

    missing = tmp_path / "missing.docx"
    with pytest.raises(Exception) as exc_info:
        EarlyZAgent().run(target_path=missing, h1_pattern=r"^第.+章$")
    assert not isinstance(exc_info.value, UnboundLocalError)


def test_llm_task_finish_not_found_is_idempotent_and_not_retried(monkeypatch: pytest.MonkeyPatch):
    """2026-10-12 实测：finish 收到 404「任务不存在」（start 未成功/任务已被收尾）——
    这是幂等已关闭，不许当瞬断走 5 次退避重试（曾刷 4 分钟且永不成功）。"""
    handler = object.__new__(server.Handler)
    retried: list[str] = []

    def _raise_not_found(*_a, **_k):
        raise RuntimeError("任务不存在")

    class _NoThread:
        def __init__(self, *a, **k):
            retried.append(str(k.get("name")))

        def start(self):
            retried.append("started")

    monkeypatch.setattr(server.Handler, "_llm_task_request", staticmethod(_raise_not_found))
    monkeypatch.setattr(server.threading, "Thread", _NoThread)

    out = handler._finish_llm_task("tok", "task-404", False)
    assert out.get("status") == "not_found" and out.get("idempotent") is True
    assert retried == []


def test_llm_task_finish_transient_error_still_retries_in_background(monkeypatch: pytest.MonkeyPatch):
    """护栏：真正的瞬断（网络类）仍安排一次后台补重试——别把重试机制一起关掉。"""
    handler = object.__new__(server.Handler)
    started: list[str] = []

    def _raise_network(*_a, **_k):
        raise RuntimeError("网络连接异常")

    class _FakeThread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            started.append(str(name))

        def start(self):
            started.append("started")

    monkeypatch.setattr(server.Handler, "_llm_task_request", staticmethod(_raise_network))
    monkeypatch.setattr(server.threading, "Thread", _FakeThread)

    with pytest.raises(RuntimeError):
        handler._finish_llm_task("tok", "task-transient", False)
    assert "started" in started


def test_non_member_local_agent_does_not_open_ledger(monkeypatch: pytest.MonkeyPatch):
    """EZI-0079：本地引擎/BYOK 任务不进 auth 账本。

    旧实现 `_handle_agent_stream` 无条件 `_start_llm_task` → 非会员落到 plan=free，
    `FREE_ACCOUNT_MONTHLY=3` 的每月上限发生在服务端，用户第 4 次本地排版被 403
    「免费次数已用完」。付费面收敛后：只有 cloud 模式开单，本地不计次、不占并发槽。
    """
    handler = object.__new__(server.Handler)
    handler.headers = {
        "Authorization": "Bearer free-token",
        "X-Device-FP": "DEVICE-LOCAL",
        "X-Engine-Mode": "local",
    }
    handler._access_user = {"id": 9, "membership_expires_at": None}

    calls = {"start": 0, "finish": 0}

    def _start(*_a, **_k):
        calls["start"] += 1
        raise AssertionError("本地任务不得开账本")

    def _finish(*_a, **_k):
        calls["finish"] += 1
        return {"status": "completed"}

    handler._start_llm_task = _start
    handler._finish_llm_task = _finish
    handler._sse_start = lambda: None
    events: list[dict] = []
    handler._sse_send = lambda event: events.append(event)

    import agent_loop

    def fake_stream(*_args, **kwargs):
        assert kwargs["engine_mode"] == "local"
        yield {"type": "done", "reply": "ok", "changes": [], "success": True}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert calls["start"] == 0
    assert calls["finish"] == 0
    assert any(ev.get("type") == "done" for ev in events)


def test_member_cloud_agent_still_opens_ledger(monkeypatch: pytest.MonkeyPatch):
    """护栏：云端会员任务仍必须开单（账本管并发与额度，别把云端一起关掉）。"""
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    handler = object.__new__(server.Handler)
    handler.headers = {
        "Authorization": "Bearer member-token",
        "X-Device-FP": "DEVICE-CLOUD",
    }
    handler._access_user = {
        "id": 7, "email": "m@example.com",
        "membership_expires_at": future, "plan": "month",
    }

    calls = {"start": 0, "finish": 0}

    def _start(*_a, **_k):
        calls["start"] += 1
        return {"task_id": "t1"}

    def _finish(*_a, **_k):
        calls["finish"] += 1
        return {"status": "completed"}

    handler._start_llm_task = _start
    handler._finish_llm_task = _finish
    handler._sse_start = lambda: None
    events: list[dict] = []
    handler._sse_send = lambda event: events.append(event)

    import agent_loop

    def fake_stream(*_args, **kwargs):
        assert kwargs["engine_mode"] == "cloud"
        yield {"type": "done", "reply": "ok", "changes": [], "success": True}

    monkeypatch.setattr(agent_loop, "run_agent_stream", fake_stream)

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert calls["start"] == 1
    assert calls["finish"] == 1


# ── EZI-0080：本机 token 解锁本地、云端仍须登录 ──────────────────────────

def test_local_token_grants_access_without_login(monkeypatch: pytest.MonkeyPatch):
    """本机 token 正确 → 本地端点放行，且完全不做 auth 网络校验。"""
    monkeypatch.setattr(server, "LOCAL_API_TOKEN", "tok-local-123")
    handler = object.__new__(server.Handler)
    handler.headers = {"X-Local-Token": "tok-local-123"}

    def _boom():
        raise AssertionError("本机 token 命中时不得再走 _verify_token（离线必须可用）")

    handler._verify_token = _boom
    assert handler._check_access() == (True, "")
    assert handler._access_user is None  # token-only：引擎模式解析落到 local


def test_missing_or_wrong_local_token_falls_back_to_login(monkeypatch: pytest.MonkeyPatch):
    """没带/带错 token → 退回登录闸门（旧客户端与浏览器 dev 行为不变）。"""
    monkeypatch.setattr(server, "LOCAL_API_TOKEN", "tok-local-123")
    handler = object.__new__(server.Handler)
    handler.headers = {"X-Local-Token": "wrong"}
    handler._verify_token = lambda: None
    assert handler._check_access() == (False, "请先登录")


def test_empty_local_token_config_never_opens(monkeypatch: pytest.MonkeyPatch):
    """未注入 token（旧壳/CLI）→ 本机 token 闸门恒关，不允许裸奔。"""
    monkeypatch.setattr(server, "LOCAL_API_TOKEN", "")
    handler = object.__new__(server.Handler)
    handler.headers = {"X-Local-Token": ""}
    handler._verify_token = lambda: None
    assert handler._check_access() == (False, "请先登录")


def test_cloud_without_login_refused_before_ledger(monkeypatch: pytest.MonkeyPatch):
    """无登录态请求云端 → 明确 need_login，不进账本、不进 agent（token 不授予云端）。"""
    handler = object.__new__(server.Handler)
    handler.headers = {"X-Local-Token": "tok", "X-Engine-Mode": "cloud", "X-Task-ID": "t-cloud"}
    handler._access_user = None
    started = {"n": 0}

    def _start(*_a, **_k):
        started["n"] += 1
        return {"task_id": "t-cloud"}

    handler._start_llm_task = _start
    handler._finish_llm_task = lambda *_a, **_k: {"status": "completed"}
    handler._sse_start = lambda: None
    events: list[dict] = []
    handler._sse_send = lambda event: events.append(event)

    import agent_loop

    def _no_agent(*_a, **_k):
        raise AssertionError("云端无登录不应进入 agent")
        yield  # pragma: no cover

    monkeypatch.setattr(agent_loop, "run_agent_stream", _no_agent)

    handler._handle_agent_stream(b'{"message":"ping"}', "application/json")

    assert started["n"] == 0
    assert any(ev.get("need_login") for ev in events)
    assert any(ev.get("type") == "done" for ev in events)


def test_cors_preflight_allows_local_token_header():
    """真机断链（2026-12-06）：前端每个请求都带 X-Local-Token，预检没放行它 →
    浏览器直接 block（Failed to fetch），本机 token 放行逻辑形同不存在。

    单测走进程内调用不触发预检，所以这里钉住 Allow-Headers 那份字面量：
    少一个头就是真机全站打不开，不能靠「看着没问题」。
    """
    src = (API_DIR / "server.py").read_text(encoding="utf-8")
    marker = '"Access-Control-Allow-Headers"'
    assert src.count(marker) == 1, "Allow-Headers 只应有一处真相源"
    line = next(l for l in src.splitlines() if marker in l)
    for header in ("X-Local-Token", "Authorization", "Content-Type", "X-Spec-Pack"):
        assert header in line, f"预检白名单缺 {header}"
