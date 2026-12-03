"""封面还原不得丢分节符 + 诊断包不得把「只有页码域」判成空页眉（2026-11-10 IEEE 实锤）。

两个缺陷同一根因链：期刊题名区的最后一个段落（作者行）挂着分节符，
`restore_cover_from_source` 用源文档段落整段替换时把 `w:pPr/w:sectPr`
一并换掉 → 题名区（1 栏）与正文（2 栏）合并成单节 → 题名被挤进左栏。
诊断侧则把「模板页眉有页码、产物页眉有页码」误报成「模板有内容、产物为空」，
因为判空只看文字不看页码域。
"""
from __future__ import annotations

import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _make_docx(path, paras: list[str], sect_in: int | None = None,
               header_xml: str | None = None, body_cols: int = 2):
    """paras=段落 XML；sect_in=第几段 pPr 挂分节符（1 栏）；body 末尾总是 2 栏分节符。"""
    out = []
    for i, p in enumerate(paras):
        if i == sect_in:
            # 分节符必须挂在**已有的** pPr 里（重复 pPr 是非法 OOXML）
            if "<w:pPr>" in p:
                p = p.replace("</w:pPr>", '<w:sectPr><w:cols w:num="1"/></w:sectPr></w:pPr>', 1)
            else:
                p = p.replace("</w:p>",
                              '<w:pPr><w:sectPr><w:cols w:num="1"/></w:sectPr></w:pPr></w:p>')
        out.append(p)
    hdr_ref = ('<w:headerReference w:type="default" r:id="rId9"/>' if header_xml else "")
    body = "".join(out) + f"<w:sectPr>{hdr_ref}<w:cols w:num=\"{body_cols}\"/></w:sectPr>"
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS} {R_NS}><w:body>{body}</w:body></w:document>")
    ct = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          + ('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>' if header_xml else "")
          + "</Types>")
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + ('<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>' if header_xml else "")
            + "</Relationships>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels)
        if header_xml:
            z.writestr("word/header1.xml", header_xml)
    return path


def _sect_count(path) -> int:
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return len(list(root.iter(f"{W}sectPr")))


def _para(text: str, jc: str = "center") -> str:
    return f'<w:p><w:pPr><w:jc w:val="{jc}"/></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>'


# ---- 1. 封面还原保分节符 -------------------------------------------------

def test_cover_restore_keeps_section_break(tmp_path):
    """目标作者行带 sectPr、源作者行不带 → 还原后分节符必须还在。"""
    from earlyz.actions.cover_guard import restore_cover_from_source

    head = '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>I. INTRODUCTION</w:t></w:r></w:p>'
    src = _make_docx(tmp_path / "src.docx",
                     [_para("英文题名"), _para("作者甲，作者乙"), head])
    tgt = _make_docx(tmp_path / "tgt.docx",
                     [_para("英文题名"), _para("作者甲，作者乙"), head], sect_in=1)
    assert _sect_count(tgt) == 2
    info = restore_cover_from_source(tgt, src)
    assert info.get("reason") != "封面区为空", info
    assert _sect_count(tgt) == 2, f"封面还原把分节符丢了：{info}"


def test_cover_restore_keeps_cols_settings(tmp_path):
    """分节符里的栏数（题名区 1 栏）必须原样保留，不能被源文档覆盖成 2 栏。"""
    from earlyz.actions.cover_guard import restore_cover_from_source

    src = _make_docx(tmp_path / "s2.docx", [_para("题名 X")])
    tgt = _make_docx(tmp_path / "t2.docx", [_para("题名 X")], sect_in=0)
    restore_cover_from_source(tgt, src)
    root = etree.fromstring(zipfile.ZipFile(tgt).read("word/document.xml"))
    sps = list(root.iter(f"{W}sectPr"))
    assert len(sps) == 2
    cols = sps[0].find(f"{W}cols")
    assert cols is not None and cols.get(f"{W}num") == "1"


# ---- 2. 诊断包：只有页码域的页眉不算空 ------------------------------------

PAGE_FIELD_HDR = (f'<?xml version="1.0"?><w:hdr {NS}><w:p><w:pPr><w:jc w:val="right"/></w:pPr>'
                  '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                  '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
                  '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
                  '<w:r><w:t></w:t></w:r>'
                  '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:hdr>')

EMPTY_HDR = f'<?xml version="1.0"?><w:hdr {NS}><w:p><w:r><w:t> </w:t></w:r></w:p></w:hdr>'


def test_diagnose_header_page_field_counts_as_content(tmp_path):
    from earlyz.tools import diagnose as dg

    doc = _make_docx(tmp_path / "pf.docx", [_para("正文")], header_xml=PAGE_FIELD_HDR)
    out = dg.build_diagnose(str(doc))
    slots = (out.get("headers_footers") or {}).get("slots") or []
    assert slots, out
    assert all(s.get("empty") is False for s in slots), slots


def test_diagnose_truly_empty_header_still_empty(tmp_path):
    from earlyz.tools import diagnose as dg

    doc = _make_docx(tmp_path / "eh.docx", [_para("正文")], header_xml=EMPTY_HDR)
    out = dg.build_diagnose(str(doc))
    slots = (out.get("headers_footers") or {}).get("slots") or []
    assert slots, out
    assert all(s.get("empty") is True for s in slots), slots
