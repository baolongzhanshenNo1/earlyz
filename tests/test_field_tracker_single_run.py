# -*- coding: utf-8 -*-
"""字段追踪器：单 run 域回归（2026-10-12 事故）。

事故链：引用联动写出的 REF 域是「begin+instrText+separate+结果+end 同 run」形态；
_FieldTracker.feed 旧实现用 find(fldChar) 只看第一个就 return ⇒ 单 run 域永远
判残缺 ⇒ 交付验证 hard error「broken field」⇒ 整篇编译被拦。
"""

import zipfile

from earlyz.ir.analyzer import analyze_document

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _mk_docx(path: str, body_inner: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}">'
        f"<w:body>{body_inner}</w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{W_NS}"></w:styles>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


SINGLE_RUN_REF = (
    '<w:p><w:r>'
    '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
    '<w:t xml:space="preserve">[</w:t>'
    '<w:fldChar w:fldCharType="begin"/>'
    '<w:instrText xml:space="preserve"> REF _RefCite0001 \\h \\* CHARFORMAT </w:instrText>'
    '<w:fldChar w:fldCharType="separate"/>'
    '<w:t xml:space="preserve">1</w:t>'
    '<w:fldChar w:fldCharType="end"/>'
    '<w:t xml:space="preserve">]</w:t>'
    "</w:r></w:p>"
)

MULTI_RUN_PAGE_FIELD = (
    '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
    '<w:r><w:fldChar w:fldCharType="separate"/><w:t>3</w:t></w:r>'
    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
)

TRULY_BROKEN = (
    '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r></w:p>'
)

TWO_FIELDS_ONE_RUN = (
    '<w:p><w:r>'
    '<w:fldChar w:fldCharType="begin"/><w:instrText xml:space="preserve"> REF _RefA </w:instrText>'
    '<w:fldChar w:fldCharType="separate"/><w:t>1</w:t><w:fldChar w:fldCharType="end"/>'
    '<w:t xml:space="preserve"> </w:t>'
    '<w:fldChar w:fldCharType="begin"/><w:instrText xml:space="preserve"> REF _RefB </w:instrText>'
    '<w:fldChar w:fldCharType="separate"/><w:t>2</w:t><w:fldChar w:fldCharType="end"/>'
    "</w:r></w:p>"
)


def test_single_run_ref_field_is_complete(tmp_path):
    """单 run REF 域必须解析为完整字段（事故直接复现）。"""
    p = _mk_docx(str(tmp_path / "a.docx"), SINGLE_RUN_REF)
    ir = analyze_document(p)
    assert len(ir.fields) == 1, f"应识别 1 个字段，实际 {len(ir.fields)}"
    f = ir.fields[0]
    assert f.complete is True, "单 run 域被误判残缺"
    assert f.field_type == "REF"
    assert "_RefCite0001" in f.instruction
    assert f.result == "1"


def test_multi_run_field_still_complete(tmp_path):
    """经典多 run 域不得回归。"""
    p = _mk_docx(str(tmp_path / "b.docx"), MULTI_RUN_PAGE_FIELD)
    ir = analyze_document(p)
    assert len(ir.fields) == 1
    f = ir.fields[0]
    assert f.complete is True
    assert f.field_type == "PAGE"
    assert f.result == "3"


def test_truly_unclosed_begin_is_still_broken(tmp_path):
    """真正缺 end 的字段仍须判残缺（不误放行）。"""
    p = _mk_docx(str(tmp_path / "c.docx"), TRULY_BROKEN)
    ir = analyze_document(p)
    assert len(ir.fields) == 1
    assert ir.fields[0].complete is False


def test_two_fields_in_one_run(tmp_path):
    """同一 run 里的两个完整字段都要认（流式解析语义）。"""
    p = _mk_docx(str(tmp_path / "d.docx"), TWO_FIELDS_ONE_RUN)
    ir = analyze_document(p)
    assert len(ir.fields) == 2
    assert all(f.complete for f in ir.fields)
    assert [f.result for f in ir.fields] == ["1", "2"]
