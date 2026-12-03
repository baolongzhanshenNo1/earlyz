# -*- coding: utf-8 -*-
"""R1 测试基座（2026-10-13）：带测试密钥的引擎 + 签名 auth mock。

用法（两个 pytest 文件共用）：
    from _auth_harness import AuthMock, AUTH_HEADERS, free_port, spawn_engine, wait_ready

设计：生产源码零改动。测试引擎经 tests/_engine_with_testkey.py 启动，
进程内注册测试公钥；本模块用测试私钥对 /api/auth/me 响应签名，
使引擎的 P0 验签（fail-closed）在测试里走「真实签名成功」路径。
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

TEST_SEED = bytes(range(32))

import _ed25519  # noqa: E402
import auth_sig  # noqa: E402

TEST_PUB = _ed25519.publickey(TEST_SEED)
TEST_KID = hashlib.sha256(TEST_PUB).hexdigest()[:8]

AUTH_HEADERS = {"Authorization": "Bearer r1-test-session"}


def signed(payload: dict) -> dict:
    """按 auth 仓库 app/signing.py 的协议对 payload 签名。"""
    body = dict(payload)
    sig = _ed25519.sign(auth_sig.canonical_bytes(body), TEST_SEED, TEST_PUB)
    body["sig"] = base64.b64encode(sig).decode()
    body["sig_kid"] = TEST_KID
    return body


class _MockAuthHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102
        pass

    def _send(self, status: int, obj: dict) -> None:
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/auth/me"):
            self._send(200, signed({
                "id": 777001,
                "email": "r1-test@local",
                "status": "active",
                "membership_expires_at": "2099-01-01T00:00:00",
                "plan": "month",
            }))
        else:
            self._send(404, {"detail": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self._send(404, {"detail": "not found"})


class AuthMock:
    """本地签名 auth 服务器（线程内跑，端口随机）。"""

    def __init__(self):
        self.port = None
        self._server = None
        self._thread = None

    def start(self) -> "AuthMock":
        self._server = http.server.HTTPServer(("127.0.0.1", 0), _MockAuthHandler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def spawn_engine(port: int, data_dir, auth_base: str) -> subprocess.Popen:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.update({
        "EARLYZ_ALLOW_UNMANAGED": "1",
        "EARLYZ_DATA_DIR": str(data_dir),
        "EARLYZ_PORT": str(port),
        "EARLYZ_AUTH_BASE": auth_base,
    })
    return subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "_engine_with_testkey.py")],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def wait_ready(port: int, proc: subprocess.Popen, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"engine exited early: {out}")
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            c.request("GET", "/api/llm-providers")
            if c.getresponse().status == 200:
                return
        except OSError:
            time.sleep(0.3)
    raise RuntimeError("engine did not start within timeout")
