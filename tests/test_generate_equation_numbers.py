# -*- coding: utf-8 -*-
"""公式编号生成（2026-09-28 用户拍板「公式编号的生成一定要做」）。

守住：
① 只给**行间公式**编号（行内公式 / 解释性正文绝不编号）；
② 已有编号的段落跳过 → 幂等（第二遍 numbered=0）；
③ 格式推断：文档里有 `(2-1)` 这类章编号 → 新编号也用章编号；章号取最近 heading1；
④ 括号半角/全角随文档已有编号；
⑤ 编号文本字体字号取自**模板正文角色**（模板没写就不设）；
⑥ 编号落位 = 制表位模式（居中制表位 + 右制表位 + 行首制表位）。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import (
    _heading_chapter_number,
    generate_equation_numbers,
    verify_equation_numbers,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')

_H1 = '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>第2章 系统设计</w:t></w:r></w:p>'
_H1_ARABIC = '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>3 需求分析</w:t></w:r></w:p>'
_H1_CN = '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>第二章 总体方案</w:t></w:r></w:p>'

_EQ_PLAIN = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
             '<w:r><w:t>R_n = B log₂(1 + p_n h_n / (N₀ B))</w:t></w:r></w:p>')
_EQ_PLAIN2 = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
              '<w:r><w:t>E_n^{off} = p_n D_n / R_n</w:t></w:r></w:p>')
_EQ_NUMBERED = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
                '<w:r><w:t>f(x) = x² + 1 (5)</w:t></w:r></w:p>')
_EQ_CHAPTER_NUMBERED = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
                        '<w:r><w:t>g(x) = sin x (2-1)</w:t></w:r></w:p>')
_EQ_FULLWIDTH = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
                 '<w:r><w:t>h(x) = cos x （3）</w:t></w:r></w:p>')
_PROSE = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
          '<w:r><w:t>其中，D_n 为任务数据量，C_n 为所需CPU周期数。</w:t></w:r></w:p>')


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}'
           f'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           f'<w:pgMar w:left="1800" w:right="1800"/></w:sectPr></w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def _paras(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    return list(root.iter(f"{_W}p"))


def _text(p):
    return "".join(t.text or "" for t in p.iter(f"{_W}t"))


# ── ① 基本编号 ────────────────────────────────────────────────────────

def test_numbers_unnumbered_display_equations(tmp_path):
    path = _mk(tmp_path, "a.docx", _EQ_PLAIN + _EQ_PLAIN2 + _PROSE)
    res = generate_equation_numbers(path, {})
    assert res["changed"] is True
    assert res["numbered"] == 2, res
    texts = [_text(p) for p in _paras(path)]
    assert "(1)" in texts[0] and "(2)" in texts[1]
    # 解释性正文（CJK 闸门）不得被编号
    assert "(3)" not in texts[2] and _PROSE.endswith("</w:p>")


def test_numbering_applies_tab_layout(tmp_path):
    """编号落位 = 制表位模式（居中制表位 + 右制表位 + 行首制表符）。"""
    path = _mk(tmp_path, "b.docx", _EQ_PLAIN)
    generate_equation_numbers(path, {})
    p = _paras(path)[0]
    ppr = p.find(f"{_W}pPr")
    tabs = ppr.find(f"{_W}tabs")
    assert tabs is not None
    got = [(t.get(f"{_W}val"), t.get(f"{_W}pos")) for t in tabs]
    assert ("center", "4153") in got and ("right", "8306") in got, got
    runs = p.findall(f"{_W}r")
    assert runs[0].find(f"{_W}tab") is not None          # 行首制表符
    assert any(r.find(f"{_W}tab") is not None for r in runs[1:])


# ── ② 幂等 / 跳过已有编号 ─────────────────────────────────────────────

def test_skips_already_numbered_and_is_idempotent(tmp_path):
    path = _mk(tmp_path, "c.docx", _EQ_NUMBERED + _EQ_PLAIN)
    res1 = generate_equation_numbers(path, {})
    assert res1["skipped_numbered"] == 1 and res1["numbered"] == 1
    res2 = generate_equation_numbers(path, {})
    assert res2["changed"] is False and res2["numbered"] == 0, res2
    assert "(5)" in _text(_paras(path)[0])               # 原编号未动
    # 续编从**已有编号最大值**起（避免与已有编号撞号）：已有 (5) → 新编号 (6)
    assert "(6)" in _text(_paras(path)[1]), _text(_paras(path)[1])


# ── ③ 格式推断（章编号）──────────────────────────────────────────────

def test_chapter_format_inferred_from_existing_numbers(tmp_path):
    path = _mk(tmp_path, "d.docx", _H1 + _EQ_CHAPTER_NUMBERED + _EQ_PLAIN)
    res = generate_equation_numbers(path, {})
    assert res["format"] == "(C-N)", res
    assert res["numbered"] == 1
    assert "(2-1)" in _text(_paras(path)[1])             # 已有章编号保留
    assert "(2-2)" in _text(_paras(path)[2]), _text(_paras(path)[2])   # 章号 2、序号续编


def test_chapter_counter_restarts_each_chapter(tmp_path):
    path = _mk(tmp_path, "e.docx", _H1 + _EQ_PLAIN + _H1_ARABIC + _EQ_PLAIN2)
    res = generate_equation_numbers(path, {"format": "(C-N)"})
    texts = [_text(p) for p in _paras(path)]
    assert "(2-1)" in texts[1] and "(3-1)" in texts[3], texts


def test_no_chapter_heading_falls_back_to_sequential(tmp_path):
    path = _mk(tmp_path, "f.docx", _EQ_PLAIN)
    res = generate_equation_numbers(path, {"format": "(C-N)"})
    assert res["no_chapter_fallback"] == 1
    assert "(1)" in _text(_paras(path)[0])               # 不猜章号


def test_heading_chapter_number_variants():
    def _p(text, lvl="0"):
        root = LET.fromstring(
            f'<w:p {_NS}><w:pPr><w:outlineLvl w:val="{lvl}"/></w:pPr>'
            f'<w:r><w:t>{text}</w:t></w:r></w:p>')
        return root

    assert _heading_chapter_number(_p("第2章 系统设计")) == "2"
    assert _heading_chapter_number(_p("第二章 总体方案")) == "2"
    assert _heading_chapter_number(_p("3 需求分析")) == "3"
    assert _heading_chapter_number(_p("摘要")) is None          # 无数字 → None（不猜）
    assert _heading_chapter_number(_p("第2章 系统设计", lvl="1")) is None  # 非 H1


# ── ④ 括号形态推断 ───────────────────────────────────────────────────

def test_fullwidth_paren_inferred_from_existing(tmp_path):
    path = _mk(tmp_path, "g.docx", _EQ_FULLWIDTH + _EQ_PLAIN)
    res = generate_equation_numbers(path, {})
    assert res["paren"] == "（）", res
    # 已有 （3） → 续编 （4）（全角形态随文档，序号从已有最大值续起）
    assert "（4）" in _text(_paras(path)[1]), _text(_paras(path)[1])


def test_halfwidth_paren_default(tmp_path):
    path = _mk(tmp_path, "h.docx", _EQ_PLAIN)
    res = generate_equation_numbers(path, {})
    assert res["paren"] == "()"
    assert "(1)" in _text(_paras(path)[0])


# ── ⑤ 字体字号取自模板正文角色 ───────────────────────────────────────

def test_number_style_from_template_body_spec(tmp_path):
    path = _mk(tmp_path, "i.docx", _EQ_PLAIN)
    generate_equation_numbers(path, {"spec": {"body": {
        "font_ascii": "Times New Roman", "font_east_asia": "宋体", "font_size_pt": 10.5}}})
    num_run = _paras(path)[0].findall(f"{_W}r")[-1]
    rpr = num_run.find(f"{_W}rPr")
    rf = rpr.find(f"{_W}rFonts")
    assert rf.get(f"{_W}ascii") == "Times New Roman"
    assert rf.get(f"{_W}eastAsia") == "宋体"
    assert rpr.find(f"{_W}sz").get(f"{_W}val") == "21"     # 10.5pt → 21 半磅


def test_no_spec_means_no_invented_fonts(tmp_path):
    """模板没写 → 一个字体字号都不设（继承样式，不发明）。"""
    path = _mk(tmp_path, "j.docx", _EQ_PLAIN)
    generate_equation_numbers(path, {})
    num_run = _paras(path)[0].findall(f"{_W}r")[-1]
    assert num_run.find(f"{_W}rPr") is None


# ── ⑥ 空文档 / 验证器 ────────────────────────────────────────────────

def test_no_equations_is_noop_and_verifier_passes(tmp_path):
    path = _mk(tmp_path, "k.docx", _PROSE)
    res = generate_equation_numbers(path, {})
    assert res["changed"] is False and res["equations_seen"] == 0
    assert verify_equation_numbers(path, {}) is True


def test_verifier_detects_unnumbered_equation(tmp_path):
    path = _mk(tmp_path, "l.docx", _EQ_PLAIN)
    assert verify_equation_numbers(path, {}) is False     # 未编号 → 不合规
    generate_equation_numbers(path, {})
    assert verify_equation_numbers(path, {}) is True


def test_explicit_format_overrides_inference(tmp_path):
    path = _mk(tmp_path, "m.docx", _H1 + _EQ_CHAPTER_NUMBERED + _EQ_PLAIN)
    res = generate_equation_numbers(path, {"format": "(N)"})
    assert res["format"] == "(N)"
    assert "(1)" in _text(_paras(path)[2]), _text(_paras(path)[2])
