"""Auth 离线宽限：认证服务器不可达时沿用上次验证过的身份。

2026-11-09 用户现场：线路到香港抖动 → 每个本地端点 401「请先登录」，
界面表现成“掉登录 / 没配 API Key / 模型列表空”，任务被中断。
判据：网络类失败才放宽（≤7 天、同令牌），认证服务器明确 401/403 立刻清缓存。
"""
from __future__ import annotations

import json
import socket
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "api"))

import config_store  # noqa: E402
import server as srv  # noqa: E402


@pytest.fixture()
def isolated_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path / "config")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(srv, "CONFIG_DIR", tmp_path / "config", raising=False)
    return tmp_path / "config"


def _handler(token: str):
    h = object.__new__(srv.Handler)
    h.headers = {"Authorization": f"Bearer {token}"}
    h._access_user = None
    return h


def test_cache_roundtrip(isolated_config):
    srv._write_auth_cache("tok-1", {"id": 7, "email": "a@b.c", "membership_expires_at": None})
    got = srv._read_auth_cache("tok-1")
    assert got and got["email"] == "a@b.c"
    # 令牌不一致 → 不认
    assert srv._read_auth_cache("tok-2") is None
    srv._clear_auth_cache()
    assert srv._read_auth_cache("tok-1") is None


def test_cache_expires_after_grace(isolated_config):
    srv._write_auth_cache("tok-1", {"id": 7, "email": "a@b.c"})
    p = srv._auth_cache_path()
    data = json.loads(p.read_text(encoding="utf-8"))
    data["verified_at"] = time.time() - (srv.AUTH_GRACE_DAYS + 1) * 86400
    p.write_text(json.dumps(data), encoding="utf-8")
    assert srv._read_auth_cache("tok-1") is None


def test_network_failure_falls_back_to_cache(isolated_config, monkeypatch):
    srv._write_auth_cache("tok-1", {"id": 7, "email": "a@b.c", "plan": "pro"})
    monkeypatch.setattr("llm_client._is_cloud_retryable", lambda e: False)

    def boom(req, timeout=0):
        raise socket.timeout("timed out")

    monkeypatch.setattr(srv, "_urlopen_verified", boom)
    user = _handler("tok-1")._verify_token()
    assert user and user["email"] == "a@b.c", "网络失败时必须沿用缓存身份"


def test_server_rejection_clears_cache(isolated_config, monkeypatch):
    srv._write_auth_cache("tok-1", {"id": 7, "email": "a@b.c"})
    monkeypatch.setattr("llm_client._is_cloud_retryable", lambda e: False)

    def denied(req, timeout=0):
        raise srv.urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(srv, "_urlopen_verified", denied)
    assert _handler("tok-1")._verify_token() is None
    assert not srv._auth_cache_path().exists(), "令牌真失效必须清缓存"
