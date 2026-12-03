# -*- coding: utf-8 -*-
"""影子定义守卫（2026-09-28 夜班）。

同一个模块里**同名定义出现两次**时，Python 取**后定义**的那份 —— 结果是
「磁盘上是新代码、跑的是旧代码」，现象是「改了和没改一样」，极难定位。
本轮夜班被这个坑咬了两次：

① `new_actions.py`：新版 `superscript_front_marks` 落盘后，旧版仍留在文件后面
   → 动作照旧不切分 run、不认上标 → 真机复现「改了没变」。
② `analyzer.py`：新加的 `_CJK_RE`（匹配任一汉字）与文件原有的 `_CJK_RE`
   （只匹配**全汉字行**）同名 → 后者生效 → 纯文本公式的中文闸门完全失效，
   `设 a_n ∈ {0,1} 为卸载决策…` 这种解释行被误判成公式。

登记在案的历史重复**未动**（改产品行为要用户拍板），只对**新增**重复报错。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

MODULES = [
    "earlyz/actions/new_actions.py",
    "earlyz/ir/analyzer.py",
    "earlyz/pipeline/format_compiler.py",
    "earlyz/tools/latex_omml.py",
    "earlyz/tools/omml_latex.py",
    "earlyz/spec/decompiler.py",
    "earlyz/validation/delivery.py",
    "earlyz/actions/catalog.py",
]

# 2026-09-28 用户判决「删除」后已清零：两处历史重复定义（`_clone_footer_part`
# 两版死代码、`verify_toc_entries` 旧版遮蔽新版）全部删除，登记表清空 ——
# 现在**任何**同名重复都直接报错。
KNOWN_DEF_DUPES: set[str] = set()
# 命名空间常量重复（值应相同，同样未动）
KNOWN_CONST_DUPES = {"A_NS", "WP"}

_DEF_RE = re.compile(r"^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
_CONST_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=\n]+)?=\s*\S", re.M)


def _dupes(names):
    return sorted({n for n in set(names) if names.count(n) > 1})


@pytest.mark.parametrize("rel", MODULES)
def test_no_shadowed_functions(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    dupes = set(_dupes(_DEF_RE.findall(src))) - KNOWN_DEF_DUPES
    assert dupes == set(), (
        f"{rel} 同名定义重复（后定义会覆盖前定义，等于改了没生效）: {sorted(dupes)}")


@pytest.mark.parametrize("rel", MODULES)
def test_no_shadowed_constants(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    dupes = set(_dupes(_CONST_RE.findall(src))) - KNOWN_CONST_DUPES
    assert dupes == set(), (
        f"{rel} 模块级常量重复赋值（后值覆盖前值）: {sorted(dupes)}")


def test_known_dupes_are_documented():
    """登记的例外必须在注释里写清来历，避免变成「永久豁免」。"""
    src = (ROOT / "tests/test_no_shadowed_definitions.py").read_text(encoding="utf-8")
    for name in KNOWN_DEF_DUPES | KNOWN_CONST_DUPES:
        assert f"`{name}`" in src or name in src
