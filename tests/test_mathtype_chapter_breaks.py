"""MathType 章节断点（公式组件 W3，2026-10-01）。

真论文取证（nightA/probe_eqraw.log）：8 个 MathType 编号段域链 =
  MACROBUTTON MTPlaceRef { SEQ MTEqn \\h }( { SEQ MTChap \\c →缓存 4 } . { SEQ MTEqn \\c →缓存 N } )
全文 0 处 `SEQ MTChap \\r` / `MTEditEquationSection2` → Word 真机 PDF（word_eq7）显示 (0.1)…(0.8)。
本组测试用与真论文同构的最小文档锁定：模拟求值、插断点、幂等、已有断点不动、无章号不猜。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.new_actions import (
    _mt_number_audit,
    insert_equation_chapter_breaks,
    verify_equation_chapter_breaks,
)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
O = "urn:schemas-microsoft-com:office:office"
V = "urn:schemas-microsoft-com:vml"
Wn = f"{{{W}}}"


def _r(inner: str) -> str:
    return f"<w:r>{inner}</w:r>"


def _begin() -> str:
    return _r('<w:fldChar w:fldCharType="begin"/>')


def _sep() -> str:
    return _r('<w:fldChar w:fldCharType="separate"/>')


def _end() -> str:
    return _r('<w:fldChar w:fldCharType="end"/>')


def _instr(t: str) -> str:
    return _r(f'<w:instrText xml:space="preserve">{t}</w:instrText>')


def _mt_eq_para(cached_chap: str, cached_n: str) -> str:
    """与真论文逐结构一致的 MathType 编号段（缓存值写在 separate 之后的 instrText 里）。"""
    ole = ('<w:r><w:object><v:shape id="s"/>'
           '<o:OLEObject Type="Embed" ProgID="Equation.DSMT4" ShapeID="s"/></w:object></w:r>')
    return ('<w:p><w:pPr><w:pStyle w:val="MTDisplayEquation"/></w:pPr>' + ole
            + _r('<w:t xml:space="preserve">    </w:t>')
            + _begin() + _instr(" MACROBUTTON MTPlaceRef \\* MERGEFORMAT ")
            + _begin() + _instr(" SEQ MTEqn \\h \\* MERGEFORMAT ") + _end()
            + _instr("(")
            + _begin() + _instr(" SEQ MTChap \\c \\* Arabic \\* MERGEFORMAT ") + _sep()
            + _instr(cached_chap) + _end()
            + _instr(".")
            + _begin() + _instr(" SEQ MTEqn \\c \\* Arabic \\* MERGEFORMAT ") + _sep()
            + _instr(cached_n) + _end()
            + _instr(")")
            + _end() + "</w:p>")


def _h1(text: str) -> str:
    return f'<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>'


def _body(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _docx(path: Path, body: str, with_section_style: bool = True) -> Path:
    doc = (f'<?xml version="1.0"?><w:document xmlns:w="{W}" xmlns:o="{O}" xmlns:v="{V}">'
           f"<w:body>{body}<w:sectPr/></w:body></w:document>")
    style = ('<w:style w:type="character" w:customStyle="1" w:styleId="MTEquationSection">'
             '<w:name w:val="MTEquationSection"/><w:rPr><w:vanish w:val="0"/>'
             '<w:color w:val="FF0000"/></w:rPr></w:style>') if with_section_style else ""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles xmlns:w="{W}">{style}</w:styles>')
    return path


def _root(path: Path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _real_like(tmp_path: Path) -> Path:
    """真论文形态：第 4 章 2 个编号 + 第 5 章 1 个编号，全文无断点。"""
    body = (_h1("摘  要") + _body("……") + _h1("4 系统设计") + _body("由公式(4.1)得")
            + _mt_eq_para("4", "1") + _mt_eq_para("4", "2")
            + _h1("5 系统实现") + _mt_eq_para("4", "3") + _h1("结  论"))
    return _docx(tmp_path / "real_like.docx", body)


def test_audit_reproduces_word_zero_chapter(tmp_path):
    """模拟求值与 Word 真机一致：无断点时 MTChap 恒 0（PDF 实测 (0.1)…(0.8)）。"""
    audit = _mt_number_audit(_root(_real_like(tmp_path)))
    assert not audit["has_setter"]
    assert [e["shown_chap"] for e in audit["equations"]] == [0, 0, 0]
    assert [e["heading_chap"] for e in audit["equations"]] == ["4", "4", "5"]


def test_inserts_one_hidden_break_per_chapter(tmp_path):
    p = _real_like(tmp_path)
    info = insert_equation_chapter_breaks(p, {})
    assert info["changed"] and info["breaks_inserted"] == 2 and info["chapters"] == ["4", "5"]
    root = _root(p)
    codes = [t.text for t in root.iter(f"{Wn}instrText")]
    assert codes.count(" SEQ MTChap \\r 4 \\h \\* MERGEFORMAT ") == 1
    assert codes.count(" SEQ MTChap \\r 5 \\h \\* MERGEFORMAT ") == 1
    assert codes.count(" SEQ MTEqn \\r \\h \\* MERGEFORMAT ") == 2
    assert "Equation Chapter 4 Section 1" in codes
    # 断点 run 一律隐藏（run 级 vanish；文档 MTEquationSection 样式是 vanish=0 + 红色）
    for it in root.iter(f"{Wn}instrText"):
        if "MTEditEquationSection2" in (it.text or "") or "\\r" in (it.text or ""):
            rpr = it.getparent().find(f"{Wn}rPr")
            assert rpr is not None and rpr.find(f"{Wn}vanish") is not None
            assert rpr.find(f"{Wn}rStyle").get(f"{Wn}val") == "MTEquationSection"
    # 模拟求值：章号跟章标题；章内编号从 1 起
    audit = _mt_number_audit(root)
    assert [e["shown_chap"] for e in audit["equations"]] == [4, 4, 5]
    assert verify_equation_chapter_breaks(p, {})


def test_breaks_go_before_first_number_field_not_inside_ole(tmp_path):
    p = _real_like(tmp_path)
    insert_equation_chapter_breaks(p, {})
    root = _root(p)
    first_eq = next(pp for pp in root.iter(f"{Wn}p")
                    if pp.find(f".//{{{O}}}OLEObject") is not None)
    kids = list(first_eq)
    ole_idx = next(i for i, k in enumerate(kids) if k.find(f"{Wn}object") is not None)
    brk_idx = next(i for i, k in enumerate(kids)
                   if "MTEditEquationSection2" in "".join(k.itertext()))
    mtplace_idx = next(i for i, k in enumerate(kids) if "MTPlaceRef" in "".join(k.itertext()))
    assert ole_idx < brk_idx < mtplace_idx      # 公式本体不动；断点在编号域链之前


def test_idempotent(tmp_path):
    p = _real_like(tmp_path)
    insert_equation_chapter_breaks(p, {})
    before = p.read_bytes()
    info = insert_equation_chapter_breaks(p, {})
    assert not info["changed"] and info["mismatch"] == 0
    assert p.read_bytes() == before


def test_user_managed_breaks_untouched(tmp_path):
    """文档里已有 MathType 断点（哪怕对不上）→ 不替用户改章号。"""
    brk = ("<w:p>" + _begin() + _instr(" MACROBUTTON MTEditEquationSection2 ")
           + _instr("Equation Chapter 1 Section 1") + _end()
           + _begin() + _instr(" SEQ MTChap \\r 1 \\h \\* MERGEFORMAT ") + _end() + "</w:p>")
    body = _h1("4 系统设计") + brk + _mt_eq_para("1", "1")
    p = _docx(tmp_path / "managed.docx", body)
    before = p.read_bytes()
    info = insert_equation_chapter_breaks(p, {})
    assert info["user_managed"] and not info["changed"]
    assert p.read_bytes() == before
    # 对不上（断点写 1、章标题是 4）也必须放行：handler 按设计不动，verifier 判失败会回滚整笔事务
    assert info["mismatch"] == 1
    assert verify_equation_chapter_breaks(p, {})


def test_verifier_fails_when_break_missing(tmp_path):
    """契约：无任何断点且章号对不上 = 该插没插 → verifier 失败。"""
    p = _real_like(tmp_path)
    assert not verify_equation_chapter_breaks(p, {})


def test_chapter_without_number_is_skipped_not_guessed(tmp_path):
    """公式在「附  录」这类无章号标题下：不猜章号、计数上报。"""
    body = _h1("4 系统设计") + _mt_eq_para("4", "1") + _h1("附  录") + _mt_eq_para("4", "2")
    p = _docx(tmp_path / "appendix.docx", body)
    info = insert_equation_chapter_breaks(p, {})
    assert info["breaks_inserted"] == 1 and info["chapters"] == ["4"]
    assert info["skipped_no_chapter"] == 1


def test_no_mathtype_numbers_is_noop(tmp_path):
    p = _docx(tmp_path / "plain.docx", _h1("1 绪论") + _body("正文"), with_section_style=False)
    before = p.read_bytes()
    info = insert_equation_chapter_breaks(p, {})
    assert not info["changed"] and info["mt_numbered"] == 0
    assert p.read_bytes() == before
    assert verify_equation_chapter_breaks(p, {})


def test_no_section_style_still_hidden(tmp_path):
    """文档没有 MTEquationSection 样式：不引用不存在的样式，靠 run 级 vanish 隐藏。"""
    body = _h1("2 方法") + _mt_eq_para("0", "1")
    p = _docx(tmp_path / "nostyle.docx", body, with_section_style=False)
    insert_equation_chapter_breaks(p, {})
    root = _root(p)
    for it in root.iter(f"{Wn}instrText"):
        if "MTEditEquationSection2" in (it.text or ""):
            rpr = it.getparent().find(f"{Wn}rPr")
            assert rpr.find(f"{Wn}rStyle") is None and rpr.find(f"{Wn}vanish") is not None
