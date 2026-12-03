# -*- coding: utf-8 -*-
"""公式段定型动作 —— 2026-09-28 夜班扩展（纯文本公式 + 居中 + 字体 + 编号制表位）。

用户报的缺陷（verbatim）：「测试文件中有多个公式…但是都没有处理」——产物里 8 个
公式段**全是纯文本**（无 OMML / 无 OLE），老判定只看 OMML/OLE → 它们保持「正文」
角色 → 继承正文首行缩进 2 字符 + 左右对齐。

本文件守住三件事：
① 纯文本公式必须被处理（这是用户的真问题）；
② 伪代码 / 解释性正文**绝不能**被当成公式居中（宁可漏认，不可误认）；
③ 段落级不变量：缩进归零 + 居中 + 清固定行距 + 字体（TNR/宋体）+ 编号右对齐。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import normalize_equation_paragraphs, verify_equation_paragraphs

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')

_IND = '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
# 纯文本公式段（真机原文）——正文缩进 + 左右对齐 + Arial
_PLAIN_EQ = (f'<w:p><w:pPr>{_IND}<w:jc w:val="both"/></w:pPr>'
             f'<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/></w:rPr>'
             f'<w:t>R_n = B log₂(1 + p_n h_n / (N₀ B)) (1)</w:t></w:r></w:p>')
_PSEUDO = (f'<w:p><w:pPr>{_IND}</w:pPr><w:r><w:t>1: FOR episode = 1 TO K do</w:t></w:r></w:p>')
_PROSE = (f'<w:p><w:pPr>{_IND}</w:pPr><w:r>'
          f'<w:t>其中，D_n 为任务数据量，C_n 为所需CPU周期数。 (4)</w:t></w:r></w:p>')
_FIXED_LINE = (f'<w:p><w:pPr>{_IND}<w:spacing w:line="280" w:lineRule="exact"/></w:pPr>'
               f'<w:r><w:t>E = mc² (2)</w:t></w:r></w:p>')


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


def _props(path, i):
    ppr = _paras(path)[i].find(f"{_W}pPr")
    jc = ppr.find(f"{_W}jc") if ppr is not None else None
    ind = ppr.find(f"{_W}ind") if ppr is not None else None
    sp = ppr.find(f"{_W}spacing") if ppr is not None else None
    tabs = ppr.find(f"{_W}tabs") if ppr is not None else None
    return {
        "jc": jc.get(f"{_W}val") if jc is not None else None,
        "ind": {k: ind.get(f"{_W}{k}") for k in
                ("firstLine", "firstLineChars", "hanging")} if ind is not None else None,
        "lineRule": sp.get(f"{_W}lineRule") if sp is not None else None,
        "tab_right": [t.get(f"{_W}pos") for t in tabs
                      if t.get(f"{_W}val") == "right"] if tabs is not None else [],
        "has_tab_run": any(r.find(f"{_W}tab") is not None
                           for r in _paras(path)[i].findall(f"{_W}r")),
    }


# ── ① 纯文本公式必须被处理（用户的真问题） ────────────────────────────────

def test_plain_text_formula_is_processed(tmp_path):
    p = _mk(tmp_path, "plain.docx", _PLAIN_EQ)
    res = normalize_equation_paragraphs(p, {})
    assert res["equations_seen"] == 1, res
    # 2026-09-28：带行尾编号的公式段改走**制表位模式**（居中制表位 + 右制表位），
    # 段落 jc 归左 —— 因为制表符会把行撑满版心宽，jc=center 会失效。
    assert res["indent_cleared"] == 1 and res["numbers_tabbed"] == 1, res
    assert res["centered"] == 0, res
    props = _props(p, 0)
    # 制表位模式：jc 交给制表位（不设 center），公式由居中制表位摆到版心中央
    assert props["jc"] in (None, "left"), props
    tabs_all = [(t.get(f"{_W}val"), t.get(f"{_W}pos")) for t in
                (_paras(p)[0].find(f"{_W}pPr").find(f"{_W}tabs") or [])]
    assert ("center", ) == tuple(v for v, _p in tabs_all if v == "center"), tabs_all
    assert props["ind"] == {"firstLine": "0", "firstLineChars": "0", "hanging": None}
    assert props["tab_right"] and props["tab_right"][0].isdigit()
    assert props["has_tab_run"] is True
    assert verify_equation_paragraphs(p, {}) is True


def test_plain_formula_fonts_become_tnr_songti(tmp_path):
    """西文/数字 Times New Roman、中文宋体（项目字体铁律）。"""
    p = _mk(tmp_path, "font.docx", _PLAIN_EQ)
    normalize_equation_paragraphs(p, {})
    with zipfile.ZipFile(p) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    rf = root.find(f".//{_W}r/{_W}rPr/{_W}rFonts")
    assert rf.get(f"{_W}ascii") == "Times New Roman"
    assert rf.get(f"{_W}eastAsia") == "宋体"


# ── ② 伪代码 / 正文绝不能被当公式（宁可漏认，不可误认） ──────────────────

def test_pseudocode_untouched(tmp_path):
    p = _mk(tmp_path, "pseudo.docx", _PSEUDO)
    res = normalize_equation_paragraphs(p, {})
    assert res["equations_seen"] == 0, res
    props = _props(p, 0)
    assert props["jc"] is None            # 没有被居中
    assert props["ind"]["firstLineChars"] == "200"   # 缩进原样


def test_explanatory_prose_untouched(tmp_path):
    p = _mk(tmp_path, "prose.docx", _PROSE)
    res = normalize_equation_paragraphs(p, {})
    assert res["equations_seen"] == 0, res
    assert _props(p, 0)["ind"]["firstLineChars"] == "200"


# ── ③ 段落级不变量 ────────────────────────────────────────────────────────

def test_fixed_line_spacing_cleared(tmp_path):
    """固定行高会裁切公式字形 → 交回样式。"""
    p = _mk(tmp_path, "line.docx", _FIXED_LINE)
    res = normalize_equation_paragraphs(p, {})
    assert res["line_spacing_unfixed"] == 1, res
    assert _props(p, 0)["lineRule"] is None


def test_center_can_be_disabled(tmp_path):
    p = _mk(tmp_path, "nocenter.docx", _PLAIN_EQ)
    res = normalize_equation_paragraphs(p, {"center": False})
    assert res["centered"] == 0
    assert _props(p, 0)["jc"] != "center"


def test_number_tab_can_be_disabled(tmp_path):
    p = _mk(tmp_path, "notab.docx", _PLAIN_EQ)
    res = normalize_equation_paragraphs(p, {"number_tab": False})
    assert res["numbers_tabbed"] == 0
    assert _props(p, 0)["has_tab_run"] is False


def test_idempotent_after_extension(tmp_path):
    p = _mk(tmp_path, "idem2.docx", _PLAIN_EQ + _FIXED_LINE)
    normalize_equation_paragraphs(p, {})
    second = normalize_equation_paragraphs(p, {})
    assert second["changed"] is False, second
    assert second["centered"] == 0 and second["fonts_set"] == 0
    assert second["numbers_tabbed"] == 0


def test_body_paragraph_never_seen(tmp_path):
    """普通正文段（无公式特征）一个动作都不碰。"""
    body = f'<w:p><w:pPr>{_IND}</w:pPr><w:r><w:t>本文提出的方法在实验中效果良好。</w:t></w:r></w:p>'
    p = _mk(tmp_path, "body.docx", body)
    res = normalize_equation_paragraphs(p, {})
    assert res["equations_seen"] == 0 and res["changed"] is False, res
    assert _props(p, 0)["ind"]["firstLineChars"] == "200"


# ── ④ 双栏文档：制表位必须按**栏宽**（真机坑） ─────────────────────────────

def test_tab_stop_uses_column_width_in_two_col_section(tmp_path):
    """双栏节里编号制表位 = 栏宽，不是版心宽。

    真机：前置单栏节的版心宽 417pt 用到双栏节 → 编号停在栏中间。
    """
    body = (_PLAIN_EQ +
            f'<w:p><w:pPr><w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            f'<w:pgMar w:left="1800" w:right="1800"/>'
            f'<w:cols w:num="2" w:space="425"><w:col w:w="4606"/><w:col w:w="4606"/>'
            f'</w:cols></w:sectPr></w:pPr></w:p>')
    p = _mk(tmp_path, "twocol.docx", body)
    normalize_equation_paragraphs(p, {})
    props = _props(p, 0)
    assert props["tab_right"], props
    assert props["tab_right"][0] == "4606", props   # 栏宽，不是 8306（版心）


def test_tab_stop_fixed_when_lefty_right_tab_exists(tmp_path):
    """段落里已有一个很靠左的 right 制表位 → 必须挪到版心宽（否则编号停在栏中间）。"""
    body = (f'<w:p><w:pPr>{_IND}<w:tabs><w:tab w:val="right" w:pos="900"/></w:tabs></w:pPr>'
            f'<w:r><w:t>R_n = B log₂(1 + p_n h_n / (N₀ B)) (1)</w:t></w:r></w:p>')
    p = _mk(tmp_path, "lefty.docx", body)
    res = normalize_equation_paragraphs(p, {})
    assert res["tab_stops_fixed"] == 1, res
    props = _props(p, 0)
    assert props["tab_right"] == [str(11906 - 1800 - 1800)], props


def test_lxml_proxy_identity_map(tmp_path):
    """宽度表的键必须靠「保留引用的元素身份」——只存 id() 会被代理回收打乱。"""
    from earlyz.actions.new_actions import _eq_number_tab_widths, _read_part
    p = _mk(tmp_path, "proxy.docx", _PLAIN_EQ)
    root = _read_part(p, "word/document.xml")
    pairs = _eq_number_tab_widths(root)
    assert pairs, "必须返回 (元素, 宽度) 且不为空"
    elems = [e for (e, _w) in pairs]
    # 重新从树里取段落，必须与表中元素 **身份相同**
    fresh = list(root.iter(f"{_W}p"))
    assert any(e is f for e in elems for f in fresh)
    assert all(isinstance(w, int) and w > 0 for (_e, w) in pairs)
