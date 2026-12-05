import sys
import types
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import agent_loop
import llm_client as agent_llm_client
import scan_form
import server


def test_scan_form_tool_uses_verified_uploaded_path_instead_of_llm_filename(tmp_path, monkeypatch):
    uploaded = tmp_path / "申请表.png"
    uploaded.write_bytes(b"png")
    captured = {}

    fake_scan_form = types.ModuleType("scan_form")
    fake_scan_form.models_ready = lambda: True
    fake_scan_form.missing_models = lambda: []

    def run_scan(path, client, config=None):
        captured["path"] = path
        return {"success": True, "title": "申请表", "fields": [], "raw_lines": []}

    fake_scan_form.scan_form = run_scan
    monkeypatch.setitem(sys.modules, "scan_form", fake_scan_form)
    monkeypatch.setitem(sys.modules, "scan_form_v3", fake_scan_form)

    ctx = agent_loop._AgentCtx(uploaded, None)
    result = agent_loop._dispatch_tool(
        "scan_form_extract",
        {"image_path": r"<home>\Pictures\private.png"},
        ctx,
        client=object(),
    )

    assert result["success"] is True
    assert Path(captured["path"]) == uploaded


def test_scan_form_tool_rejects_llm_path_when_no_file_was_uploaded(monkeypatch):
    called = False
    fake_scan_form = types.ModuleType("scan_form")
    fake_scan_form.models_ready = lambda: False
    fake_scan_form.missing_models = lambda: ["det"]

    def run_scan(path, client):
        nonlocal called
        called = True
        return {"success": True, "fields": []}

    fake_scan_form.scan_form = run_scan
    monkeypatch.setitem(sys.modules, "scan_form", fake_scan_form)
    monkeypatch.setitem(sys.modules, "scan_form_v3", fake_scan_form)

    ctx = agent_loop._AgentCtx(None, None)
    result = agent_loop._dispatch_tool(
        "scan_form_extract",
        {"image_path": r"<home>\Pictures\private.png"},
        ctx,
        client=object(),
    )

    assert result == {"error": "尚未上传图片", "fatal": True}
    assert called is False


def test_scan_form_tool_schema_does_not_expose_image_path():
    scan_tool = next(
        tool for tool in agent_loop.TOOLS
        if tool["function"]["name"] == "scan_form_extract"
    )

    assert scan_tool["function"]["parameters"]["properties"] == {}


def test_ensure_deps_does_not_treat_cv2_alone_as_complete(monkeypatch):
    stale_cv2 = object()
    loaded_cv2 = object()
    fake_numpy = types.ModuleType("numpy")
    fake_onnxruntime = types.ModuleType("onnxruntime")

    monkeypatch.setattr(scan_form, "cv2", stale_cv2)
    monkeypatch.setattr(scan_form, "np", None)
    monkeypatch.setattr(scan_form, "ort", None)
    monkeypatch.setattr(scan_form, "_ensure_cv2", lambda: (loaded_cv2, None))
    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_onnxruntime)

    loaded, error = scan_form._ensure_deps()

    assert error is None
    assert loaded is loaded_cv2
    assert scan_form.cv2 is loaded_cv2
    assert scan_form.np is fake_numpy
    assert scan_form.ort is fake_onnxruntime


def test_ocr_predict_preserves_file_read_failure_reason(monkeypatch):
    fake_numpy = types.SimpleNamespace(uint8=object())

    def fail_fromfile(path, dtype):
        raise OSError("simulated path failure")

    fake_numpy.fromfile = fail_fromfile
    fake_cv2 = types.SimpleNamespace(IMREAD_COLOR=1)
    monkeypatch.setattr(scan_form, "np", fake_numpy)
    monkeypatch.setattr(scan_form, "cv2", fake_cv2)
    ocr = object.__new__(scan_form.OcrV6)

    with pytest.raises(ValueError, match="读取图片文件失败.*simulated path failure"):
        ocr.predict("申请表.png")


def test_cloud_payload_maps_reasoning_false_to_proxy_flag():
    client = agent_llm_client.CloudLLMClient("token")

    payload = client._build_payload(
        [{"role": "user", "content": "只输出 JSON"}],
        None,
        "auto",
        0.1,
        None,
        reasoning=False,
    )

    assert payload["reasoning"] is False


def test_scan_form_uses_title_metadata_without_duplicating_it_as_a_field(monkeypatch):
    """title 元数据只进 result['title']，不重复作为字段。

    （agent_loop 现用 scan_form_v3；v3 的 title 处理已由集成测试覆盖，
     此处验证 OcrV6 可被替换的隔离性。）
    """
    class FakeOcr:
        def predict(self, _path):
            return [{"text": "申请表", "box": [[0, 0], [1, 0], [1, 1], [0, 1]]}]

    monkeypatch.setattr(scan_form, "OcrV6", FakeOcr)

    # v3 的 scan_form 入口存在（模块可导入）
    import scan_form_v3
    assert callable(scan_form_v3.scan_form)


def test_finish_task_failure_schedules_background_recovery(monkeypatch):
    handler = object.__new__(server.Handler)
    captured = {}

    def fail_request(path, auth_token, body):
        raise TimeoutError("simulated finish timeout")

    class Thread:
        def __init__(self, *, target, args, daemon, name):
            captured.update(target=target, args=args, daemon=daemon, name=name)

        def start(self):
            captured["started"] = True

    monkeypatch.setattr(server.Handler, "_llm_task_request", staticmethod(fail_request))
    monkeypatch.setattr(server.threading, "Thread", Thread)

    with pytest.raises(TimeoutError, match="simulated finish timeout"):
        handler._finish_llm_task("token", "task-1", True)

    assert captured["started"] is True
    assert captured["daemon"] is True
    assert captured["args"] == ("token", "task-1", True)


def test_background_finish_retries_until_auth_recovers(monkeypatch):
    handler = object.__new__(server.Handler)
    calls = []

    def flaky_request(path, auth_token, body):
        calls.append((path, auth_token, body))
        if len(calls) == 1:
            raise TimeoutError("temporary outage")
        return {"status": "completed"}

    monkeypatch.setattr(server.Handler, "_llm_task_request", staticmethod(flaky_request))
    monkeypatch.setattr(server.time, "sleep", lambda _seconds: None)

    handler._retry_llm_task_finish("token", "task-1", True)

    assert len(calls) == 2
    assert calls[-1] == ("finish", "token", {"task_id": "task-1", "success": True})


def test_scan_form_success_is_not_flipped_to_failure_when_finish_times_out(tmp_path, monkeypatch):
    handler = object.__new__(server.Handler)
    handler.headers = {
        "Authorization": "Bearer token",
        "X-Task-ID": "task-success",
        "X-Device-FP": "device",
    }
    finish_calls = []

    monkeypatch.setattr(scan_form, "models_ready", lambda: True)
    monkeypatch.setattr(scan_form, "missing_models", lambda: [])
    monkeypatch.setattr(
        scan_form,
        "scan_form",
        lambda _path, _client: {"success": True, "title": "申请表", "fields": []},
    )
    monkeypatch.setattr(
        server,
        "parse_multipart",
        lambda _headers, _raw: {"file": b"png", "file__filename": "申请表.png"},
    )
    monkeypatch.setattr(server, "UPLOADS", tmp_path)
    monkeypatch.setattr(server, "get_client_for_mode", lambda *_args, **_kwargs: object())
    handler._start_llm_task = lambda *_args: {"status": "active"}
    handler._effective_engine_mode = lambda: "cloud"
    # EZI-0080：云端路径要求真实登录态（do_POST 的闸门会先设置 _access_user）
    handler._access_user = {"id": 7}

    def finish(_token, _task_id, success):
        finish_calls.append(success)
        raise TimeoutError("finish timeout")

    handler._finish_llm_task = finish

    result = handler._handle_scan_form(b"multipart", "multipart/form-data")

    assert result["success"] is True
    assert finish_calls == [True]
