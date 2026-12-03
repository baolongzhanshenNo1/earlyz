# -*- coding: utf-8 -*-
"""结构步顺序铁律 + 动作明细上报通道（2026-09-28 真机定位的两条）。

## 顺序铁律（真论文 pass1 shrunk=0 / pass2 shrunk=2 的根因）

公式步 `normalize_equation_paragraphs` 的「可用宽度 + 编号制表位」按**所属节的栏宽**
计算；若它排在 `apply_section_columns` 之前，拿到的就是**尚未定稿**的宽度 →
第一遍判「放得下」、第二遍才发现超宽要缩 → 幂等被打破。本测试锁死顺序。

## 上报通道

`executor` 把 action 返回值 journal 化时只留标量 → `shrink_details`（列表）被静默丢弃 →
编译器读不到 → 用户永远收不到「公式太长已自动缩小字号」的说明。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from earlyz.transaction.executor import _journal_safe_info

_SPEC = importlib.util.spec_from_file_location(
    "tfc_order", Path(__file__).with_name("test_format_compiler.py"))
_tfc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_tfc)


def test_journal_keeps_flat_lists_and_drops_nested():
    """标量/扁平列表要留住（shrink_details 靠它），嵌套结构丢弃。"""
    info = {
        "changed": True,
        "shrunk": 2,
        "shrink_details": [
            {"text": "y = ax + b", "from_half_pt": 21, "to_half_pt": 18, "fits": True},
            {"text": "z = c", "from_half_pt": 21, "to_half_pt": 20, "fits": True},
        ],
        "nested": {"a": {"b": 1}},          # 嵌套 → 丢
        "objects": [object()],              # 非标量列表 → 丢
        "none_val": None,                   # None 保留
    }
    out = _journal_safe_info(info)
    assert out["shrunk"] == 2 and out["changed"] is True
    assert out["shrink_details"][0]["to_half_pt"] == 18, out
    assert "nested" not in out and "objects" not in out
    assert "none_val" in out


def test_journal_list_is_capped():
    """列表必须有上限（journal 体积）。"""
    out = _journal_safe_info({"rows": [{"i": i} for i in range(120)]})
    assert len(out["rows"]) == 50


def test_equation_step_runs_after_section_columns(tmp_path):
    """⚠️ 顺序铁律：公式步必须在 apply_section_columns **之后**。

    用产物里 `structural_fixes` 的键序（dict 保序）当证据 —— 它是结构步的真实执行序。
    """
    from earlyz.pipeline.format_compiler import compile_document

    doc = tmp_path / "in.docx"
    _tfc._mk_docx(str(doc))
    spec = _tfc._mk_spec(tmp_path)
    res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                           workdir=str(tmp_path / "w"))
    fixes = (res.artifacts or {}).get("structural_fixes") or {}
    keys = list(fixes.keys())
    if "normalize_equation_paragraphs" not in keys:
        pytest.skip("本样例未调度公式步（模板带公式样本规则时会跳过）")
    assert "apply_section_columns" in keys, f"分栏步没跑？keys={keys}"
    assert keys.index("normalize_equation_paragraphs") > keys.index("apply_section_columns"), \
        f"公式步跑到分栏步前面了（会拿未定稿宽度）keys={keys}"
