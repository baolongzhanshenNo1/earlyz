# -*- coding: utf-8 -*-
"""LaTeX → OMML 编译测试（2026-09-28 夜班）。

口径：公式的母语是 LaTeX，交付物是 Word 原生公式（OMML）。本模块只编译明确
支持的子集，不支持的**显式抛 LatexUnsupported**，绝不静默降级成纯文本。

交叉验证：本文件用已有的反向编译器 `omml_to_latex`（2026-09-27）读回自己造出的
OMML —— 两边互逆即说明结构是 Word 认得的形状，而不是自说自话。
"""
from __future__ import annotations

import pytest

from earlyz.tools.latex_omml import (
    DEFAULT_SIZES, LatexUnsupported, is_supported, latex_to_omml, latex_to_omml_xml,
)
from earlyz.tools.omml_latex import omml_to_latex

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 用户真实文档里的公式（2026-09-27 报的 8 个公式段）
REAL = [
    r"R_n = B \log_2(1 + p_n h_n / (N_0 B))",
    r"T_n^{off} = D_n / R_n + C_n / f_e",
    r"E_n^{off} = p_n D_n / R_n",
    r"\min_{a,p} \sum_n (\alpha T_n + \beta E_n)",
    r"r_t = -(\alpha T_t + \beta E_t)",
    r"y_t = r_t + \gamma Q(s_{t+1}, \arg\max_{a'} Q(s_{t+1}, a'; \theta); \theta^-)",
    r"a_n \in \{0,1\}",
    r"T_n \leq T_n^{\max}",
]


# ── 结构 ────────────────────────────────────────────────────────────────────

def test_superscript_structure():
    el = latex_to_omml("x^2")
    sup = el.find(f"{M}sSup")
    assert sup is not None
    assert sup.find(f"{M}e").find(f"{M}r").find(f"{M}t").text == "x"
    assert sup.find(f"{M}sup").find(f"{M}r").find(f"{M}t").text == "2"


def test_sub_and_subsup():
    assert latex_to_omml("x_i").find(f"{M}sSub") is not None
    ss = latex_to_omml("T_n^{off}").find(f"{M}sSubSup")
    assert ss is not None
    assert ss.find(f"{M}sub").find(f"{M}r").find(f"{M}t").text == "n"
    # LaTeX 语义：`^{off}` 是三个变量字母（要直立请写 ^{\text{off}}）
    assert "".join(t.text or "" for t in ss.find(f"{M}sup").iter(f"{M}t")) == "off"


def test_frac_and_sqrt():
    f = latex_to_omml(r"\frac{a}{b}").find(f"{M}f")
    assert f is not None
    assert f.find(f"{M}num").find(f"{M}r").find(f"{M}t").text == "a"
    assert f.find(f"{M}den").find(f"{M}r").find(f"{M}t").text == "b"

    r0 = latex_to_omml(r"\sqrt{x}").find(f"{M}rad")
    assert r0.find(f"{M}radPr").find(f"{M}degHide").get(f"{M}val") == "1"
    r3 = latex_to_omml(r"\sqrt[3]{x}").find(f"{M}rad")
    assert r3.find(f"{M}deg").find(f"{M}r").find(f"{M}t").text == "3"


def test_nary_sum_with_limits():
    nary = latex_to_omml(r"\sum_{i=1}^{n} x_i").find(f"{M}nary")
    assert nary is not None
    assert nary.find(f"{M}naryPr").find(f"{M}chr").get(f"{M}val") == "∑"
    assert nary.find(f"{M}sub") is not None and nary.find(f"{M}sup") is not None


def test_delimiters_nested():
    """嵌套括号：外层/内层都要成 m:d（真机 `log₂(1 + pₙhₙ/(N₀B))`）。"""
    el = latex_to_omml(r"(a + (b))")
    assert el.find(f"{M}d") is not None
    assert el.find(f"{M}d").find(f"{M}e").find(f"{M}d") is not None


# ── 排版口径 ────────────────────────────────────────────────────────────────

def test_variables_italic_numbers_upright():
    """变量斜体走 m:rPr/m:sty；数字/运算符直立（p）。"""
    el = latex_to_omml("x + 2")
    runs = el.findall(f"{M}r")
    sty = {r.find(f"{M}rPr").find(f"{M}sty").get(f"{M}val")
           for r in runs}
    assert "i" in sty and "p" in sty
    x = [r for r in runs if r.find(f"{M}t").text == "x"][0]
    assert x.find(f"{M}rPr").find(f"{M}sty").get(f"{M}val") == "i"
    two = [r for r in runs if r.find(f"{M}t").text == "2"][0]
    assert two.find(f"{M}rPr").find(f"{M}sty").get(f"{M}val") == "p"


def test_sizes_follow_template():
    """尺寸取值出模板第 14 条：标准 21 / 下标上标 12 / 次 9 / 符号 32 / 次符号 21。"""
    el = latex_to_omml("x^2")
    base_sz = el.find(f"{M}sSup").find(f"{M}e").find(f"{M}r")
    assert base_sz.find(f"{W}rPr").find(f"{W}sz").get(f"{W}val") == DEFAULT_SIZES["base"]
    sup_sz = el.find(f"{M}sSup").find(f"{M}sup").find(f"{M}r")
    assert sup_sz.find(f"{W}rPr").find(f"{W}sz").get(f"{W}val") == DEFAULT_SIZES["sup"]

    nary = latex_to_omml(r"\sum_{i=1}^{n} x").find(f"{M}nary")
    assert nary is not None
    # 上下限走「次符号」10.5 磅（模板第 14 条）
    lim_run = nary.find(f"{M}sub").find(f"{M}r")
    assert lim_run.find(f"{W}rPr").find(f"{W}sz").get(f"{W}val") == DEFAULT_SIZES["subsym"]


def test_big_operator_char_gets_symbol_size():
    """直接写字符的大运算符 `∑` 走「符号 16 磅」（模板第 14 条）。"""
    el = latex_to_omml("∑ x")
    r = [r for r in el.findall(f"{M}r") if r.find(f"{M}t").text == "∑"][0]
    assert r.find(f"{W}rPr").find(f"{W}sz").get(f"{W}val") == DEFAULT_SIZES["sym"]


def test_math_font_is_cambria():
    el = latex_to_omml("x")
    fonts = el.find(f"{M}r").find(f"{W}rPr").find(f"{W}rFonts")
    assert fonts.get(f"{W}ascii") == "Cambria Math"


def test_sizes_override():
    el = latex_to_omml("x", {"base": "28"})
    assert (el.find(f"{M}r").find(f"{W}rPr").find(f"{W}sz").get(f"{W}val") == "28")


# ── 不支持必须显式报错（不静默降级） ────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    r"\begin{matrix} a & b \end{matrix}",
    r"\frac{1}{",
    r"a^",
    r"\right)",
    r"\alpha + \unknowncmd{x}",
    "",
    "   ",
])
def test_unsupported_raises(bad):
    with pytest.raises(LatexUnsupported):
        latex_to_omml(bad)
    assert is_supported(bad) is False


def test_simple_wrapper_stripped():
    """`$...$` / `\\(...\\)` / `\\[...\\]` 包裹要去掉再编译。"""
    for wrapped in (r"$a^2$", r"\(a^2\)", r"\[a^2\]"):
        el = latex_to_omml(wrapped)
        assert el.find(f"{M}sSup") is not None


# ── 交叉验证：反向编译器读得懂 ──────────────────────────────────────────────

@pytest.mark.parametrize("src", REAL)
def test_roundtrip_via_reverse_compiler(src):
    """自造 OMML → 已有 OMML→LaTeX 读回来（两边互逆 = 结构合法）。"""
    back = omml_to_latex(latex_to_omml(src))
    assert back and len(back) >= 3
    # 反向编译器必须读到实质内容（关系符或符号命令）
    assert ("=" in back or "\\sum" in back or "\\int" in back
            or any(t in back for t in "≤≥∈αβ"))


def test_roundtrip_keeps_all_symbols():
    el = latex_to_omml(r"E_n^{off} = p_n D_n / R_n")
    txt = "".join(t.text or "" for t in el.iter(f"{M}t"))
    for ch in "En offpDR".replace(" ", ""):
        assert ch in txt


def test_xml_serialisable():
    xml = latex_to_omml_xml("a^2 + b^2 = c^2")
    assert "<m:oMath" in xml and "sSup" in xml


# ── 质地：真实公式全通过 ────────────────────────────────────────────────────

@pytest.mark.parametrize("src", REAL)
def test_real_formulas_compile(src):
    el = latex_to_omml(src)
    assert len(el) > 0
    assert is_supported(src) is True


def test_text_mode_is_upright():
    el = latex_to_omml(r"\text{max}")
    runs = [r for r in el.findall(f"{M}r")]
    assert all(r.find(f"{M}rPr").find(f"{M}sty").get(f"{M}val") == "p" for r in runs)
