"""源文档没有页眉时，按模板补「只带格式的空白页眉」（2026-10-17 用户拍板 A）。

只补格式（边框/制表位/字号）不写占位文字；页眉文字由用户手工补或让 agent 加。
同时 delivery 层要给出对应提示。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

PPR_BORDER = ('<w:pPr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
              '<w:pBdr><w:bottom w:val="double" w:sz="4" w:space="1" w:color="auto"/></w:pBdr>'
              "<w:rPr><w:rFonts w:hint=\"eastAsia\"/></w:rPr></w:pPr>")
RPR = ('<w:rPr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
       '<w:sz w:val="18"/></w:rPr>')


def _make_docx(path: Path, with_header: bool = False) -> Path:
    sect = '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS} {R_NS}><w:body>"
           f"<w:p><w:r><w:t>正文</w:t></w:r></w:p>{sect}</w:body></w:document>")
    ct_over = ""
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>")
    doc_rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    if with_header:
        doc = doc.replace("</w:sectPr>",
                          '<w:headerReference w:type="default" r:id="rId9"/></w:sectPr>')
        doc_rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
                    "</Relationships>")
        ct_over = ('<Override PartName="/word/header1.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          + ct_over + "</Types>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        if with_header:
            z.writestr("word/header1.xml",
                       f'<?xml version="1.0"?><w:hdr {NS}><w:p><w:r><w:t>既有页眉</w:t></w:r></w:p></w:hdr>')
    return path


TEMPLATE_PARTS = [
    {"kind": "header", "ref_type": "even", "part": "word/header1.xml", "text_core": "自动化学报",
     "paragraphs": [{"text_core": "自动化学报", "ppr_extra_xml": PPR_BORDER, "rpr_extra_xml": RPR,
                     "font_size_pt": 9.0}]},
    {"kind": "header", "ref_type": "first", "part": "word/header3.xml", "text_core": "卷期",
     "paragraphs": [{"text_core": "卷期", "p_bdr_bottom": True,
                     "ppr_extra_xml": PPR_BORDER, "rpr_extra_xml": RPR, "font_size_pt": 9.0}]},
]


def test_creates_formatted_empty_header(tmp_path):
    doc = _make_docx(tmp_path / "a.docx", with_header=False)
    from earlyz.actions.new_actions import apply_template_header_footer
    r = apply_template_header_footer(doc, {"template_parts": TEMPLATE_PARTS,
                                           "template_slots": [],
                                           "create_missing": True})
    assert r["parts_created"] >= 1, r
    with zipfile.ZipFile(doc) as z:
        names = z.namelist()
        headers = [n for n in names if n.startswith("word/header")]
        assert headers, names
        raw = z.read(headers[0]).decode("utf-8")
        assert "pBdr" in raw            # 只补格式
        assert "卷期" not in raw and "自动化学报" not in raw  # 不写占位文字
        ct = z.read("[Content_Types].xml").decode("utf-8")
        assert "header+xml" in ct
        doc_xml = z.read("word/document.xml").decode("utf-8")
        assert "headerReference" in doc_xml


def test_idempotent(tmp_path):
    doc = _make_docx(tmp_path / "b.docx", with_header=False)
    from earlyz.actions.new_actions import apply_template_header_footer
    apply_template_header_footer(doc, {"template_parts": TEMPLATE_PARTS, "create_missing": True})
    r2 = apply_template_header_footer(doc, {"template_parts": TEMPLATE_PARTS, "create_missing": True})
    assert r2["parts_created"] == 0, r2


def test_existing_header_untouched(tmp_path):
    doc = _make_docx(tmp_path / "c.docx", with_header=True)
    from earlyz.actions.new_actions import apply_template_header_footer
    r = apply_template_header_footer(doc, {"template_parts": TEMPLATE_PARTS, "create_missing": True})
    assert r.get("parts_created", 0) == 0
    with zipfile.ZipFile(doc) as z:
        headers = [n for n in z.namelist() if n.startswith("word/header")]
        assert len(headers) == 1
        assert "既有页眉" in z.read(headers[0]).decode("utf-8")


def test_delivery_warns_when_source_has_no_header(tmp_path):
    from earlyz.validation.delivery import _count_header_parts
    no_hdr = _make_docx(tmp_path / "d.docx", with_header=False)
    with_hdr = _make_docx(tmp_path / "e.docx", with_header=True)
    assert _count_header_parts(no_hdr) == 0
    assert _count_header_parts(with_hdr) == 1
