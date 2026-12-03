# -*- coding: utf-8 -*-
"""建议层白名单必须包含公式/角标类动作（2026-09-28）。

白名单只取前 60 行 + 关键词过滤 —— 新增动作很容易被**静默挤掉**（真机实测
`superscript_front_marks` 就被 60 行上限截掉了，用户说「作者编号改成上标」时
模型看不见这个动作）。本测试把「必须能走建议层」的动作钉死。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_MUST_HAVE = [
    "set_equation_from_latex",     # 「把这个公式改成 …」（LaTeX → Word 原生公式）
    "superscript_front_marks",     # 「作者/单位编号改成上标」
    "normalize_equation_paragraphs",  # 公式段居中/缩进
    "set_paragraph_format",        # 基础段落格式
    "bold_toc_page_numbers",       # 目录页码加粗
]


def test_whitelist_contains_key_actions():
    from api.agent_loop import _suggest_action_hint

    wl = _suggest_action_hint()
    assert wl, "建议层白名单为空（构建异常被吞？）"
    missing = [k for k in _MUST_HAVE if k not in wl]
    assert not missing, f"建议层白名单缺少动作（会被静默挤掉）: {missing}"


def test_param_hints_present_for_new_actions():
    from earlyz.tools.suggest_fixes import ACTION_PARAM_HINTS

    for k in ("set_equation_from_latex", "superscript_front_marks"):
        assert k in ACTION_PARAM_HINTS, f"缺少参数要点: {k}"
