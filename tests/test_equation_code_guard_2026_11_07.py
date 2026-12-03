"""公式转换的代码护栏（2026-11-07）。

`toggle_tex_equations` 把 `$…$` 文本转成 MathType 对象。模板代码里的 `$item_list`
也会被当成行内公式，转完正文文字整段消失（软件编码说明书 content 项丢 112 字）。

本测试钉死：代码形态的跨度不转换，真数学照转。
"""
from __future__ import annotations

from earlyz.actions.equation_text import _looks_like_code, _looks_like_math


def test_code_spans_are_not_math():
    for s in ["item_list as ", "item.type_id == ", "$item ", "foreach $x$",
              "if (a) {", "<html lang=\"zh-CN\">", "x = 1;"]:
        assert _looks_like_code(s) is True, s
        assert _looks_like_math(s) is False, s


def test_real_math_still_converts():
    for s in ["E=mc^{2}", "T_n^loc", "x^2+y^2=r^2", "\\alpha+\\beta", "f(x)=x_1+x_2"]:
        assert _looks_like_code(s) is False, s
        assert _looks_like_math(s) is True, s


def test_currency_not_math():
    assert _looks_like_math("3.9 … ") is False
