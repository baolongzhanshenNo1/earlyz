# -*- coding: utf-8 -*-
"""P0：验证 auth server 对授权响应的 Ed25519 签名（2026-10-09 加固）。

对称实现 = auth 仓库 app/signing.py。协议契约：
  响应 JSON = 原字段 + "sig"（base64 64B）+ "sig_kid"（sha256(pub)[:8] hex）
  签名覆盖「除 sig/sig_kid 外全部字段」的规范 JSON：
  json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

设计铁律：公钥硬编码在源码里（AUTH_SIGN_PUBKEYS），**禁止任何 env/文件覆盖入口**——
任何可注入的信任源都会重开「重定向即绕过」的攻击面（正是本次修复的对象）。
轮换：kid 字典新旧并存，旧 kid 用量归零后再删。
"""
from __future__ import annotations

import base64
import json

import _ed25519

# kid -> 公钥 base64（32B raw）。2026-10-09 首发（auth 仓库 credentials/auth-signing 有私钥归档）。
AUTH_SIGN_PUBKEYS: dict[str, str] = {
    "4d897dc2": "891J3MB4h4ASurxcUSgAeyFFDnhknp8aVJuua7nQ424=",
}

RESERVED_FIELDS = ("sig", "sig_kid")


def canonical_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_flat(payload) -> tuple[bool, str]:
    """校验带签名的平铺响应。返回 (ok, reason)；reason 供日志与遥测（不含敏感值）。"""
    if not isinstance(payload, dict):
        return False, "not-dict"
    sig_b64 = payload.get("sig")
    kid = payload.get("sig_kid")
    if not sig_b64 or not kid:
        return False, "missing-sig"
    pub_b64 = AUTH_SIGN_PUBKEYS.get(str(kid))
    if not pub_b64:
        return False, f"unknown-kid:{str(kid)[:16]}"
    try:
        pub = base64.b64decode(pub_b64)
        sig = base64.b64decode(sig_b64)
    except Exception:  # noqa: BLE001
        return False, "bad-encoding"
    body = {k: v for k, v in payload.items() if k not in RESERVED_FIELDS}
    if _ed25519.verify(sig, canonical_bytes(body), pub):
        return True, ""
    return False, "bad-signature"


def strip_sig(payload: dict) -> dict:
    """去掉签名包装字段后的可信载荷。"""
    return {k: v for k, v in payload.items() if k not in RESERVED_FIELDS}
