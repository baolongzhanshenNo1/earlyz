# -*- coding: utf-8 -*-
"""P4：授权异常遥测上报（2026-10-09 加固；best-effort，不阻塞、不重试、不抛错）。

触发点：auth/me 或 free-usage/consume 响应验签失败（= 疑似假服务器/重定向攻击），
以及官方域名被降级 http 的调用尝试。上报优先发往当前 AUTH_BASE；若 AUTH_BASE 已被改
（!= 官方域名），**同时**向官方域名补发一份（防攻击者把上报也一起重定向走）。
"""
from __future__ import annotations

import json
import os
import platform
import threading
import urllib.request

from secure_http import urlopen_verified

_OFFICIAL = "https://baolongzhanshen.cn"


def _platform_tag() -> str:
    try:
        return f"{platform.system()}-{platform.release()}"[:32]
    except Exception:  # noqa: BLE001
        return ""


def _app_ver() -> str:
    return os.environ.get("EARLYZ_APP_VERSION", "")[:32]


def _post(kind: str, note: str, token: str | None) -> None:
    base_env = os.environ.get("EARLYZ_AUTH_BASE", _OFFICIAL).rstrip("/")
    bases = [base_env]
    if base_env != _OFFICIAL:
        bases.append(_OFFICIAL)
    body = json.dumps({"kind": kind[:64], "note": note[:500],
                       "app_ver": _app_ver(), "platform": _platform_tag()}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for base in bases:
        try:
            req = urllib.request.Request(base + "/api/telemetry/event", data=body, headers=headers)
            with urlopen_verified(req, timeout=6):
                pass
            return
        except Exception:  # noqa: BLE001
            continue


def report_auth_event(kind: str, note: str = "", token: str | None = None) -> None:
    """fire-and-forget：绝不抛错、绝不阻塞调用线程。"""
    try:
        threading.Thread(target=_post, args=(kind, note, token), daemon=True,
                         name=f"auth-telemetry-{kind[:16]}").start()
    except Exception:  # noqa: BLE001
        pass
