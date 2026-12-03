# -*- coding: utf-8 -*-
"""R1 运行时闸门（2026-10-13）：本地敏感端点必须要求登录会话。

背景（报告《运行时渗透-R1-2026-10-13.md》F1/F7）：Windows 回环 TCP 全机可达，
同机其他用户/低权进程可直连 127.0.0.1:8765。templates/save、templates/delete、
llm-config（读/写）、llm-test、llm-models、llm-import-scan/apply、
llm-config-export、chat、task-events、tasks/cancel 原先无鉴权，构成跨用户
读/写面（实测无鉴权写模板落盘、可改写 provider base_url）。

本测试锁死两条不变量：
1. 无会话 → 401 + need_login:true（全部 12 个端点）
2. 带合法签名会话 → 放行（不因闸门 401）
"""
from __future__ import annotations

import http.client
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._auth_harness import AUTH_HEADERS, AuthMock, free_port, spawn_engine, wait_ready  # noqa: E402


def _req(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    mock = AuthMock().start()
    port = free_port()
    data = tmp_path_factory.mktemp("gates-data")
    proc = spawn_engine(port, data, f"http://127.0.0.1:{mock.port}")
    try:
        wait_ready(port, proc)
        yield port, data
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        if proc.stdout is not None:
            proc.stdout.close()
        mock.stop()


# (method, path, body, content_type)
GATED = [
    ("GET", "/api/llm-config", None, None),
    ("GET", "/api/task-events?task_id=1", None, None),
    ("GET", "/api/llm-import-scan", None, None),
    ("GET", "/api/llm-config-export", None, None),
    ("POST", "/api/llm-config", b"{}", "application/json"),
    ("POST", "/api/llm-test", b"{}", "application/json"),
    ("POST", "/api/llm-models", b"{}", "application/json"),
    ("POST", "/api/llm-import-apply", b'{"ids": []}', "application/json"),
    ("POST", "/api/tasks/cancel", b"{}", "application/json"),
    ("POST", "/api/chat", b'{"messages": []}', "application/json"),
    ("POST", "/api/templates/save", b"", "application/json"),
    ("POST", "/api/templates/delete/nope", b"", None),
]


def test_all_gated_endpoints_require_session(engine):
    port, _ = engine
    for method, path, body, ctype in GATED:
        headers = {}
        if ctype:
            headers["Content-Type"] = ctype
        headers["Content-Length"] = str(len(body or b""))
        st, _, raw = _req(port, method, path, headers, body)
        assert st == 401, f"{method} {path} 无会话应为 401，实得 {st}: {raw[:160]!r}"
        data = json.loads(raw)
        assert data.get("need_login") is True, f"{method} {path} need_login 缺失: {data}"
        assert data.get("error")


def test_gated_endpoints_pass_with_signed_session(engine):
    port, _ = engine

    st, _, raw = _req(port, "GET", "/api/llm-config", dict(AUTH_HEADERS))
    assert st == 200 and "provider" in json.loads(raw)

    st, _, raw = _req(port, "GET", "/api/task-events?task_id=1", dict(AUTH_HEADERS))
    assert st == 200 and "events" in json.loads(raw)

    st, _, _ = _req(port, "GET", "/api/llm-import-scan", dict(AUTH_HEADERS))
    assert st == 200

    st, _, _ = _req(port, "GET", "/api/llm-config-export", dict(AUTH_HEADERS))
    assert st == 200

    def _post(path: str, payload: bytes, headers_extra=None):
        headers = {"Content-Type": "application/json",
                   "Content-Length": str(len(payload)), **AUTH_HEADERS}
        headers.update(headers_extra or {})
        return _req(port, "POST", path, headers, payload)

    # 指向必然拒绝的本地端口，避免测试触发外部网络
    dead = b'{"base_url": "http://127.0.0.1:1/v1", "model": "x"}'
    st, _, _ = _post("/api/llm-test", dead)
    assert st != 401
    st, _, _ = _post("/api/llm-models", dead)
    assert st != 401

    st, _, raw = _post("/api/chat", b'{"messages": [{"role": "user", "content": "hi"}]}')
    assert st == 200 and "reply" in json.loads(raw)

    st, _, raw = _req(port, "POST", "/api/templates/delete/nope",
                      {"Content-Length": "0", **AUTH_HEADERS})
    assert st == 200 and json.loads(raw)["success"] is False

    st, _, _ = _post("/api/llm-import-apply", b'{"ids": []}')
    assert st != 401

    st, _, raw = _post("/api/llm-config", b'{"api_key": ""}')
    assert st == 200 and json.loads(raw)["success"] is True

    st, _, _ = _post("/api/tasks/cancel", b'{}')
    assert st != 401
