import hashlib
import hmac
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

# 随机端口避免与运行中的 EarlyZ_Rename_UI dev 后端（8765）冲突
TEST_PORT = os.environ.get("EARLYZ_TEST_PORT") or str(random.randint(20000, 40000))


ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api"
sys.path.insert(0, str(API))

from parent_watchdog import (  # noqa: E402
    _kernel32_functions,
    _open_parent_process,
    _process_creation_time,
)


def _request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None):
    request = urllib.request.Request(url, method=method, headers=headers or {})
    return urllib.request.urlopen(request, timeout=3)


def _proof(token: str, action: str, challenge: str) -> str:
    return hmac.new(
        token.encode("utf-8"),
        f"{action}:{challenge}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


@pytest.mark.skipif(os.name != "nt", reason="Windows parent-handle lifecycle E2E")
def test_lifecycle_hmac_authenticates_before_reading_shutdown_body(tmp_path):
    handle = _open_parent_process(os.getpid())
    assert handle
    try:
        parent_created = _process_creation_time(handle)
    finally:
        _kernel32_functions()[3](handle)
    assert parent_created

    token = "9a" * 32
    env = os.environ.copy()
    env.update(
        {
            "EARLYZ_PARENT_PID": str(os.getpid()),
            "EARLYZ_PARENT_CREATED": str(parent_created),
            "EARLYZ_LIFECYCLE_TOKEN": token,
            "EARLYZ_DATA_DIR": str(tmp_path),
            "EARLYZ_PORT": TEST_PORT,
        }
    )
    process = subprocess.Popen(
        [sys.executable, str(API / "server.py")],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            if process.poll() is not None:
                pytest.fail(f"server exited early: {process.returncode}")
            try:
                with _request(f"http://127.0.0.1:{TEST_PORT}/api/health") as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not become ready")

        with _request(f"http://127.0.0.1:{TEST_PORT}/api/lifecycle?purpose=health") as response:
            lifecycle = json.load(response)
        challenge = lifecycle["challenge"]
        assert lifecycle["status"] == "ok"
        assert hmac.compare_digest(lifecycle["proof"], _proof(token, "lifecycle", challenge))

        with pytest.raises(urllib.error.HTTPError) as exc:
            _request(f"http://127.0.0.1:{TEST_PORT}/api/lifecycle?purpose=shutdown")
        assert exc.value.code == 403

        # An unauthenticated local client cannot block a handler by advertising a
        # huge body and then withholding it: authentication happens first.
        with socket.create_connection(("127.0.0.1", int(TEST_PORT)), timeout=2) as client:
            client.settimeout(2)
            client.sendall(
                b"POST /api/shutdown HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 999999999\r\n"
                b"Connection: close\r\n\r\n"
            )
            response = client.recv(4096)
        assert b" 403 " in response
        assert process.poll() is None

        wrong_request_challenge = "bc" * 32
        with _request(
            f"http://127.0.0.1:{TEST_PORT}/api/lifecycle?purpose=shutdown",
            headers={
                "X-EarlyZ-Lifecycle-Request-Challenge": wrong_request_challenge,
                "X-EarlyZ-Lifecycle-Request-Proof": _proof(
                    token, "request-shutdown", wrong_request_challenge
                ),
            },
        ) as response:
            wrong_issued = json.load(response)
        with pytest.raises(urllib.error.HTTPError) as exc:
            _request(
                f"http://127.0.0.1:{TEST_PORT}/api/shutdown",
                method="POST",
                headers={
                    "X-EarlyZ-Lifecycle-Challenge": wrong_issued["challenge"],
                    "X-EarlyZ-Lifecycle-Proof": "00" * 32,
                },
            )
        assert exc.value.code == 403
        assert process.poll() is None

        shutdown_request_challenge = "de" * 32
        with _request(
            f"http://127.0.0.1:{TEST_PORT}/api/lifecycle?purpose=shutdown",
            headers={
                "X-EarlyZ-Lifecycle-Request-Challenge": shutdown_request_challenge,
                "X-EarlyZ-Lifecycle-Request-Proof": _proof(
                    token, "request-shutdown", shutdown_request_challenge
                ),
            },
        ) as response:
            shutdown_issued = json.load(response)
        shutdown_challenge = shutdown_issued["challenge"]
        assert hmac.compare_digest(
            shutdown_issued["proof"],
            _proof(token, "lifecycle", shutdown_challenge),
        )
        with _request(
            f"http://127.0.0.1:{TEST_PORT}/api/shutdown",
            method="POST",
            headers={
                "X-EarlyZ-Lifecycle-Challenge": shutdown_challenge,
                "X-EarlyZ-Lifecycle-Proof": _proof(token, "shutdown", shutdown_challenge),
            },
        ) as response:
            assert json.load(response)["status"] == "shutting_down"
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
