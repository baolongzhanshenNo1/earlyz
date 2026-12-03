# -*- coding: utf-8 -*-
"""测试专用引擎引导（R1 测试基座，2026-10-13）。

作用：在引擎进程内**先注册测试公钥**（固定种子 bytes(range(32))），
再以 __main__ 运行 api/server.py。生产源码与信任源零改动——
auth_sig.AUTH_SIGN_PUBKEYS 的硬编码铁律不变；注入只存在于本测试引导文件。

配套：tests/_auth_harness.py 起签名 mock auth server；测试请求带
`Authorization: Bearer r1-test-session`，引擎 _verify_token 走真实
Ed25519 验签成功路径。
"""
from __future__ import annotations

import base64
import hashlib
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import _ed25519  # noqa: E402
import auth_sig  # noqa: E402

_seed = bytes(range(32))
_pub = _ed25519.publickey(_seed)
_kid = hashlib.sha256(_pub).hexdigest()[:8]
auth_sig.AUTH_SIGN_PUBKEYS[_kid] = base64.b64encode(_pub).decode()

runpy.run_path(str(ROOT / "api" / "server.py"), run_name="__main__")
