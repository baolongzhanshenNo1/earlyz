# -*- coding: utf-8 -*-
"""OMML → LaTeX 文本化测试（2026-09-27）。

目标：公式对 LLM 可见（OMML 里没有 w:t，纯文本抽取只能看到空段）。
不追求 LaTeX 完美，但结构必须正确：上下标/分式/根式/求和/矩阵/定界符/重音。
未知构造必须递归兜底（宁可不完整，绝不丢内容）。
"""
from lxml import etree as LET

from earlyz.tools.omml_latex import omml_to_latex, omath_latex_in

M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _m(inner: str):
    return LET.fromstring(f'<m:oMath {M} {W}>{inner}</m:oMath>')


def _ms(inner: str) -> str:
    """字符串形态的 oMath（嵌进更大 XML 片段时用）。"""
    return LET.tostring(_m(inner), encoding="unicode")


def _r(text: str) -> str:
    return f'<m:r><m:t>{text}</m:t></m:r>'


def test_fraction_and_superscript():
    el = _m(f'<m:f><m:num>{_r("a")}</m:num><m:den>{_r("b")}</m:den></m:f>'
            f'<m:sSup><m:e>{_r("x")}</m:e><m:sup>{_r("2")}</m:sup></m:sSup>')
    latex = omml_to_latex(el)
    assert r"\frac{a}{b}" in latex, latex
    assert "{x}^{2}" in latex, latex


def test_subsup_and_radical():
    el = _m(f'<m:sSubSup><m:e>{_r("T")}</m:e><m:sub>{_r("n")}</m:sub>'
            f'<m:sup>{_r("off")}</m:sup></m:sSubSup>'
            f'<m:rad><m:deg><m:r><m:t>3</m:t></m:r></m:deg><m:e>{_r("y")}</m:e></m:rad>')
    latex = omml_to_latex(el)
    assert "{T}_{n}^{off}" in latex, latex
    assert r"\sqrt[3]{y}" in latex, latex


def test_nary_sum_with_limits():
    el = _m(f'<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr>'
            f'<m:sub>{_r("i=1")}</m:sub><m:sup>{_r("n")}</m:sup>'
            f'<m:e>{_r("i")}</m:e></m:nary>')
    latex = omml_to_latex(el)
    assert r"\sum" in latex and "_{i=1}" in latex and "^{n}" in latex, latex


def test_delimiter_and_matrix():
    el = _m(f'<m:d><m:dPr><m:begChr m:val="("/><m:endChr m:val=")"/></m:dPr>'
            f'<m:e>{_r("x")}</m:e></m:d>'
            f'<m:m><m:mr><m:e>{_r("a")}</m:e><m:e>{_r("b")}</m:e></m:mr>'
            f'<m:mr><m:e>{_r("c")}</m:e><m:e>{_r("d")}</m:e></m:mr></m:m>')
    latex = omml_to_latex(el)
    assert "(x)" in latex, latex
    assert r"\begin{matrix}a & b \\ c & d\end{matrix}" in latex, latex


def test_unknown_construct_recurses_and_keeps_content():
    """未知构造（m:groupChr 等）必须把里面的文字带出来，不能丢。"""
    el = _m(f'<m:groupChr><m:e>{_r("保留我")}</m:e></m:groupChr>')
    assert "保留我" in omml_to_latex(el)


def test_paragraph_with_two_maths_and_no_math():
    para = LET.fromstring(f'<w:p {W} {M}>{_ms(_r("a"))}<w:r><w:t>和</w:t></w:r>{_ms(_r("b"))}</w:p>')
    latex = omath_latex_in(para)
    assert "a" in latex and "b" in latex, latex
    para2 = LET.fromstring(f'<w:p {W} {M}><w:r><w:t>无公式</w:t></w:r></w:p>')
    assert omath_latex_in(para2) == ""
