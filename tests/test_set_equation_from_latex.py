# -*- coding: utf-8 -*-
"""编辑公式：LaTeX → Word 原生公式（OMML）动作测试（2026-09-28 夜班）。

用户拍板（verbatim）：「编辑公式我们得做，而且是拉开和其他排版工具差距的最有力的
能力」——走「显式建议 + 采纳」，不静默转换。

三条铁律（本文件逐条守）：
① **保留原编号**：行尾 `(N)` 原样留着，不生成新编号；
② 不支持的 LaTeX **显式失败**（LatexUnsupported），绝不降级成纯文本；
③ 幂等：同一公式重复调用零变化（比对走同一管线 LaTeX→OMML→LaTeX）。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET
import pytest

from earlyz.actions.new_actions import set_equation_from_latex, verify_equation_from_latex
from earlyz.tools.latex_omml import LatexUnsupported

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')

_PLAIN = ('<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/>'
          '<w:jc w:val="center"/></w:pPr>'
          '<w:r><w:t>Enoff = pn Dn / Rn (3)</w:t></w:r></w:p>')


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}'
           f'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           f'<w:pgMar w:left="1800" w:right="1800"/></w:sectPr></w:body></w:document>')
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return p


def _root(p):
    with zipfile.ZipFile(p) as z:
        return LET.fromstring(z.read("word/document.xml"))


SEL = {"semantic_role": "equation_display", "match_text": "Enoff = pn Dn / Rn"}


def test_converts_plain_text_to_omml(tmp_path):
    p = _mk(tmp_path, "c1.docx", _PLAIN)
    res = set_equation_from_latex(p, {"selector": SEL, "latex": r"E_n^{off} = p_n D_n / R_n"})
    assert res["changed"] is True
    assert res["number_kept"] == "(3)", res
    root = _root(p)
    para = root.find(f".//{_W}p")
    assert para.find(f".//{_M}oMath") is not None
    # 行间公式必须用 m:oMathPara 包（analyzer 与本项目其它环节都认这个形状）
    assert para.find(f".//{_M}oMathPara") is not None
    # 正文文字被真公式取代，只留编号
    txt = "".join(t.text or "" for t in para.iter(f"{_W}t")).strip()
    assert txt == "(3)", txt


def test_sizes_follow_template(tmp_path):
    """尺寸取模板第 14 条：标准 10.5pt=21 / 上下标 5.8pt=12（半磅整数）。"""
    p = _mk(tmp_path, "c2.docx", _PLAIN)
    set_equation_from_latex(p, {"selector": SEL, "latex": r"E_n^{off} = p_n D_n / R_n"})
    para = _root(p).find(f".//{_W}p")
    sizes = sorted({e.get(f"{_W}val") for e in para.iter(f"{_W}sz")})
    assert sizes == ["12", "21"], sizes


def test_idempotent(tmp_path):
    p = _mk(tmp_path, "c3.docx", _PLAIN)
    latex = r"E_n^{off} = p_n D_n / R_n"
    set_equation_from_latex(p, {"selector": SEL, "latex": latex})
    again = set_equation_from_latex(p, {"selector": SEL, "latex": latex})
    assert again["changed"] is False and again["reason"] == "already-equal", again


def test_verifier_ok_after_convert(tmp_path):
    p = _mk(tmp_path, "c4.docx", _PLAIN)
    latex = r"E_n^{off} = p_n D_n / R_n"
    set_equation_from_latex(p, {"selector": SEL, "latex": latex})
    assert verify_equation_from_latex(p, {"selector": SEL, "latex": latex}) is True


def test_verifier_fails_before_convert(tmp_path):
    p = _mk(tmp_path, "c5.docx", _PLAIN)
    assert verify_equation_from_latex(
        p, {"selector": SEL, "latex": r"E_n^{off} = p_n D_n / R_n"}) is False


def test_unsupported_latex_fails_loudly(tmp_path):
    """不支持的构造必须显式失败（绝不静默降级成纯文本）。"""
    p = _mk(tmp_path, "c6.docx", _PLAIN)
    with pytest.raises(LatexUnsupported):
        set_equation_from_latex(p, {"selector": SEL,
                                    "latex": r"\begin{matrix} a & b \end{matrix}"})
    # 文档必须保持原样（没有半成品写入）
    assert "Enoff" in "".join(t.text or "" for t in _root(p).iter(f"{_W}t"))


def test_selector_must_be_unique(tmp_path):
    p = _mk(tmp_path, "c7.docx", _PLAIN)
    with pytest.raises(ValueError):
        set_equation_from_latex(p, {"selector": {"semantic_role": "heading1"},
                                    "latex": "x^2"})


def test_number_tab_optional(tmp_path):
    p = _mk(tmp_path, "c8.docx", _PLAIN)
    set_equation_from_latex(p, {"selector": SEL, "latex": "E = mc^2",
                                "number_tab": False})
    para = _root(p).find(f".//{_W}p")
    assert not any(r.find(f"{_W}tab") is not None for r in para.findall(f"{_W}r"))


def test_formula_without_number(tmp_path):
    """没有编号的公式段也能改写（不强行造编号出来）。"""
    body = ('<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
            '<w:r><w:t>f(x) = ax2 + bx + c</w:t></w:r></w:p>')
    p = _mk(tmp_path, "c9.docx", body)
    res = set_equation_from_latex(p, {"selector": {
        "semantic_role": "equation_display", "match_text": "f(x) = ax2 + bx"},
        "latex": r"f(x) = ax^2 + bx + c"})
    assert res["changed"] is True and res["number_kept"] is None
    para = _root(p).find(f".//{_W}p")
    assert para.find(f".//{_M}oMath") is not None
    assert "".join(t.text or "" for t in para.iter(f"{_W}t")).strip() == ""
