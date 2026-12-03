# -*- coding: utf-8 -*-
"""机械门禁：禁止「幽灵 .pyc」—— 陈旧字节码被当成有效缓存悄悄跑（2026-09-28 立）。

## 为什么立这条

实测：`tests/test_toc_builder.py`（源码 `from generator.toc_builder import ...`，
该模块**早已不存在**）在「目录形式」跑全量时是 **17 passed** ✗ —— 因为它的
`.pyc`（07-26，改名前的 docmind 时代编译）比源码（06-21）新，mtime+size 校验
通过 → Python 直接用了**改名前的陈旧字节码**，源码根本没被执行。

同一类坑的兄弟：`pytest tests/` 因为一个模块级 `exit()` 长期跑不起来 →
「全量通过」的说法作废过一轮。**测试是不是真在跑，必须有机械证据。**

## 判据（两条都查）

1. `.pyc` 里记录的源路径**不在本仓内**（改名前的 `docmind` 路径 = 幽灵）；
2. `.pyc` 记录的源文件**已不存在**（孤儿字节码）。

命中就失败，并打印清场命令。修法：删掉对应 `__pycache__` 目录（会重新编译）。
"""
from __future__ import annotations

import marshal
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TREES = ("earlyz", "api", "tests", "scripts", "tools")
SKIP = (".venv", "/.git", "node_modules", "/target/", "build-nuitka")


def _pycs():
    for tree in TREES:
        root = REPO / tree
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            d = str(dirpath).replace("\\", "/")
            if any(s in d for s in SKIP):
                dirnames[:] = []
                continue
            if not d.endswith("__pycache__"):
                continue
            for fn in filenames:
                if fn.endswith(".pyc"):
                    yield Path(dirpath) / fn


def _source_of(pyc: Path) -> str | None:
    try:
        return marshal.loads(pyc.read_bytes()[16:]).co_filename
    except Exception:  # noqa: BLE001
        return None


def test_no_ghost_pyc():
    """仓内源码树不得存在幽灵/孤儿 .pyc。"""
    bad: list[str] = []
    for pyc in _pycs():
        src = _source_of(pyc)
        if src is None:
            continue
        norm = src.replace("\\", "/")
        rel = str(pyc.relative_to(REPO)).replace("\\", "/")
        if "docmind" in norm:
            bad.append(f"幽灵（源路径 = 改名前的 docmind）: {rel} → {norm}")
        elif not os.path.exists(src):
            bad.append(f"孤儿（源文件不存在）: {rel} → {norm}")
    assert not bad, (
        "发现幽灵/孤儿 .pyc —— 它们会让「陈旧字节码」冒充通过：\n  "
        + "\n  ".join(bad[:20])
        + f"\n（共 {len(bad)} 个）\n清场：删掉对应 __pycache__ 目录后重跑。"
    )
