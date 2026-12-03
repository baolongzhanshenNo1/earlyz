# -*- coding: utf-8 -*-
"""P0/P3/P4 引擎侧测试（2026-10-09 加固）。

覆盖：
- auth_sig 验签原语：roundtrip / 篡改 / 未知 kid / 缺签名 / 规范 JSON 与键序无关 / strip
- _verify_token：无签名响应被拒（fail-closed）且上报遥测；有签名放行
- _consume_free_usage：无签名响应 → (False, 授权校验失败)
- secure_http：official_host 识别 + 官方域名 http 降级被拒
- auth_telemetry：网络全失败不抛错，且 AUTH_BASE 被改时向官方域名补发
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import _ed25519  # noqa: E402
import auth_sig  # noqa: E402
import auth_telemetry  # noqa: E402
import secure_http  # noqa: E402
import server  # noqa: E402


def _test_keypair():
    seed = bytes(range(32))  # 固定测试种子
    pub = _ed25519.publickey(seed)
    kid = hashlib.sha256(pub).hexdigest()[:8]
    return seed, pub, kid


def _signed(payload: dict, seed, pub, kid) -> dict:
    body = dict(payload)
    sig = _ed25519.sign(auth_sig.canonical_bytes(body), seed, pub)
    body["sig"] = base64.b64encode(sig).decode()
    body["sig_kid"] = kid
    return body


@pytest.fixture()
def test_keys(monkeypatch):
    seed, pub, kid = _test_keypair()
    monkeypatch.setitem(auth_sig.AUTH_SIGN_PUBKEYS, kid, base64.b64encode(pub).decode())
    return seed, pub, kid


@pytest.fixture()
def telemetry_recorder(monkeypatch):
    calls = []
    monkeypatch.setattr(
        server, "_report_auth_event",
        lambda kind, note="", token=None: calls.append((kind, note)),
    )
    return calls


class _Resp:
    def __init__(self, data: bytes):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _handler(headers: dict) -> server.Handler:
    h = object.__new__(server.Handler)
    h.headers = headers
    return h


# ── auth_sig 原语 ────────────────────────────────────────────


def test_auth_sig_roundtrip_and_rejections(test_keys):
    seed, pub, kid = test_keys
    payload = {"id": 7, "email": "a@b.c", "membership_expires_at": None, "uid": "AbC"}
    signed = _signed(payload, seed, pub, kid)
    ok, why = auth_sig.verify_flat(signed)
    assert ok and why == ""
    assert auth_sig.strip_sig(signed) == payload

    t = dict(signed)
    t["id"] = 8
    assert auth_sig.verify_flat(t) == (False, "bad-signature")

    assert auth_sig.verify_flat(payload) == (False, "missing-sig")

    u = dict(signed)
    u["sig_kid"] = "ffffffff"
    ok2, why2 = auth_sig.verify_flat(u)
    assert not ok2 and why2.startswith("unknown-kid")

    assert auth_sig.verify_flat(None) == (False, "not-dict")


def test_auth_sig_canonical_order_independent(test_keys):
    seed, pub, kid = test_keys
    p1 = {"b": "中文", "a": 1}
    p2 = {"a": 1, "b": "中文"}
    assert auth_sig.canonical_bytes(p1) == auth_sig.canonical_bytes(p2)
    assert _signed(p1, seed, pub, kid)["sig"] == _signed(p2, seed, pub, kid)["sig"]


# ── _verify_token（闸门信任点）───────────────────────────────


def test_verify_token_without_authorization_is_none():
    h = _handler({})
    assert h._verify_token() is None


def test_verify_token_rejects_unsigned(monkeypatch, test_keys, telemetry_recorder):
    payload = {"id": 7, "email": "a@b.c", "membership_expires_at": None}
    monkeypatch.setattr(
        server, "_urlopen_verified",
        lambda req, timeout: _Resp(json.dumps(payload).encode()),
    )
    h = _handler({"Authorization": "Bearer x.y.z"})
    assert h._verify_token() is None
    assert telemetry_recorder == [("auth_me_sig_fail", "missing-sig")]


def test_verify_token_accepts_signed(monkeypatch, test_keys, telemetry_recorder):
    seed, pub, kid = test_keys
    payload = {"id": 7, "email": "a@b.c", "membership_expires_at": None}
    signed = _signed(payload, seed, pub, kid)
    monkeypatch.setattr(
        server, "_urlopen_verified",
        lambda req, timeout: _Resp(json.dumps(signed).encode()),
    )
    h = _handler({"Authorization": "Bearer x.y.z"})
    user = h._verify_token()
    assert user is not None and user["id"] == 7
    assert "sig" not in user and "sig_kid" not in user
    assert telemetry_recorder == []


def test_check_access_denied_on_unsigned(monkeypatch, test_keys, telemetry_recorder):
    payload = {"id": 7, "email": "a@b.c", "membership_expires_at": None}
    monkeypatch.setattr(
        server, "_urlopen_verified",
        lambda req, timeout: _Resp(json.dumps(payload).encode()),
    )
    h = _handler({"Authorization": "Bearer x.y.z"})
    allowed, reason = h._check_access()
    assert allowed is False and reason == "请先登录"


# ── _consume_free_usage ──────────────────────────────────────


def test_consume_free_usage_requires_signature(monkeypatch, test_keys, telemetry_recorder):
    seed, pub, kid = test_keys
    h = _handler({"X-Device-FP": "fp123"})
    user = {"id": 7}

    monkeypatch.setattr(
        server, "_urlopen_verified",
        lambda req, timeout: _Resp(json.dumps({"used_count": 1, "quota": 3, "remaining": 2}).encode()),
    )
    ok, reason = h._consume_free_usage(user)
    assert ok is False and reason == "授权校验失败，请重试"
    assert telemetry_recorder and telemetry_recorder[0][0] == "free_consume_sig_fail"

    signed = _signed({"used_count": 2, "quota": 3, "remaining": 1}, seed, pub, kid)
    monkeypatch.setattr(
        server, "_urlopen_verified",
        lambda req, timeout: _Resp(json.dumps(signed).encode()),
    )
    ok2, reason2 = h._consume_free_usage(user)
    assert ok2 is True and reason2 == ""


# ── secure_http（P3）─────────────────────────────────────────


def test_official_host_detection():
    assert secure_http.official_host("https://baolongzhanshen.cn/api/x") == "baolongzhanshen.cn"
    assert secure_http.official_host("https://www.baolongzhanshen.cn/x") == "www.baolongzhanshen.cn"
    assert secure_http.official_host("http://127.0.0.1:8799/x") is None
    assert secure_http.official_host("https://example.com/x") is None


def test_official_http_downgrade_rejected():
    req = urllib.request.Request("http://baolongzhanshen.cn/api/auth/me")
    with pytest.raises(RuntimeError, match="官方域名必须 https"):
        secure_http.urlopen_verified(req, timeout=1)


# ── auth_telemetry（P4）──────────────────────────────────────


def test_telemetry_never_raises_and_falls_back_to_official(monkeypatch):
    calls = []

    def _boom(req, timeout):
        calls.append(getattr(req, "full_url", str(req)))
        raise OSError("no network")

    monkeypatch.setattr(auth_telemetry, "urlopen_verified", _boom)
    monkeypatch.setenv("EARLYZ_AUTH_BASE", "http://127.0.0.1:9")
    auth_telemetry.report_auth_event("probe", "note")  # 立即返回、不抛错
    for _ in range(100):
        if len(calls) >= 2:
            break
        time.sleep(0.02)
    assert len(calls) == 2, f"expected env-base + official fallback, got {calls}"
    assert any("baolongzhanshen.cn" in u for u in calls)
    assert any("127.0.0.1:9" in u for u in calls)


# ── 2026-10-12：免费额度调用必须转发 Bearer（服务端 A1/#14 配套）────────────


def test_consume_free_usage_forwards_bearer(monkeypatch, test_keys, telemetry_recorder):
    """引擎调用 Auth 的 consume 时必须透传调用方 Authorization。

    服务端自 2026-09-26 起以账号为权威计数：带 JWT 走「账号」路径，
    不带 JWT 只能回落到「请求体自报 user_id」——后者任何人填别人的 id 就能
    消耗对方的免费次数。引擎本来就持有 JWT，必须转发。
    """
    seed, pub, kid = test_keys
    h = _handler({"X-Device-FP": "fp123", "Authorization": "Bearer header.payload.sig"})
    seen = {}
    signed = _signed({"used_count": 1, "quota": 3, "remaining": 2}, seed, pub, kid)

    def _resp(req, timeout):
        seen["headers"] = dict(req.headers)
        seen["url"] = req.full_url
        return _Resp(json.dumps(signed).encode())

    monkeypatch.setattr(server, "_urlopen_verified", _resp)
    ok, reason = h._consume_free_usage({"id": 7})

    assert ok is True and reason == ""
    assert seen["url"].endswith("/api/free-usage/consume")
    # urllib.request.Request 会把 header 名规范成 Authorization
    assert seen["headers"].get("Authorization") == "Bearer header.payload.sig"
