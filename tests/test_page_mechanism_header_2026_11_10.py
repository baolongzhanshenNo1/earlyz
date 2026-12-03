"""模板页码机制落进空页眉（2026-11-10 IEEE 英文期刊实锤）。

现象：模板页眉有内容（右上页码 PAGE + 稿件号占位行），目标页眉 part 存在但为空
（只有一个 &nbsp;）。旧逻辑里 `_hf_align_slots` 只在「目标自己的其它页眉里有
相似文本」时克隆重绑，目标全是空页眉时直接跳过 → 模板的页码机制永远落不进
产物 → 整篇没有页码（诊断包报「模板 header/default 有内容、产物为空」）。

修法：模板该槽位的段里带 {PAGE} → 把 PAGE 域链写进目标空页眉 part（机制层），
文字 run 一律不写（2026-10-17 拍板：页眉文字属用户内容）。顺带补嵌套域防护：
目标段已有 PAGE 域时不再二次包域。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

TPL_PARTS = [
    {"kind": "header", "ref_type": "default", "part": "word/header1.xml",
     "text_core": "3>REPLACETHISLINE",
     "paragraphs": [
         {"text_core": "3", "run_sig": ["{PAGE}", "TEXT"], "jc": "right"},
         {"text_core": ">REPLACETHISLINEWITHYOURMANUSCRIPTIDNUMBER",
          "run_sig": ["TEXT"]},
     ]},
]


def _make_docx(path: Path, header_body: str | None) -> Path:
    """最小 docx：一个节 + 可选一个 default 页眉。header_body 为页眉段落 XML。"""
    sect = '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
    if header_body is not None:
        sect = ('<w:sectPr><w:headerReference w:type="default" r:id="rId9"/>'
                '<w:pgSz w:w="11906" w:h="16838"/></w:sectPr>')
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS} {R_NS}><w:body>"
           f"<w:p><w:r><w:t>正文</w:t></w:r></w:p>{sect}</w:body></w:document>")
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>")
    doc_rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    ct_over = ""
    if header_body is not None:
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
        if header_body is not None:
            z.writestr("word/header1.xml",
                       f'<?xml version="1.0"?><w:hdr {NS}>{header_body}</w:hdr>')
    return path


EMPTY_HDR = '<w:p><w:r><w:t xml:space="preserve"> </w:t></w:r></w:p>'


def _header_xml(doc: Path) -> str:
    with zipfile.ZipFile(doc) as z:
        return z.read("word/header1.xml").decode("utf-8")


def _run(doc: Path, parts=None):
    from earlyz.actions.new_actions import apply_template_header_footer
    return apply_template_header_footer(doc, {
        "template_parts": parts if parts is not None else TPL_PARTS,
        "template_slots": [["header", "default"]],
        "create_missing": False,
    })


def test_page_field_written_into_empty_header(tmp_path):
    doc = _make_docx(tmp_path / "a.docx", EMPTY_HDR)
    r = _run(doc)
    assert r["changed"] is True, r
    raw = _header_xml(doc)
    assert "PAGE" in raw, raw            # 页码机制落位
    assert 'fldCharType="begin"' in raw
    assert 'w:val="right"' in raw        # 模板段 jc=right
    assert "REPLACE" not in raw          # 模板占位文字不写（内容保护铁律）


def test_idempotent_no_nested_field(tmp_path):
    doc = _make_docx(tmp_path / "b.docx", EMPTY_HDR)
    _run(doc)
    _run(doc)
    raw = _header_xml(doc)
    assert raw.count(" PAGE ") == 1, raw   # 不能叠加成两个页码域


def test_no_page_mechanism_leaves_empty_header(tmp_path):
    """模板页眉没有 {PAGE}（纯文字身份页眉）→ 空页眉保持为空，不写任何文字。"""
    parts = [{"kind": "header", "ref_type": "default", "part": "word/header1.xml",
              "text_core": "某某大学本科毕业论文",
              "paragraphs": [{"text_core": "某某大学本科毕业论文",
                              "run_sig": ["TEXT"], "jc": "center"}]}]
    doc = _make_docx(tmp_path / "c.docx", EMPTY_HDR)
    _run(doc, parts)
    raw = _header_xml(doc)
    assert "PAGE" not in raw
    assert "某某大学" not in raw


def test_existing_page_field_not_nested(tmp_path):
    """目标页眉已有 PAGE 域 → 不再包第二层域（嵌套域会毁页码）。"""
    body = ('<w:p><w:pPr><w:jc w:val="right"/></w:pPr>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:t>7</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    doc = _make_docx(tmp_path / "d.docx", body)
    _run(doc)
    raw = _header_xml(doc)
    assert raw.count(" PAGE ") == 1, raw
    assert "7" in raw  # 已有域结果不动


def test_real_header_text_untouched(tmp_path):
    doc = _make_docx(tmp_path / "e.docx",
                     '<w:p><w:r><w:t>作者投稿页眉</w:t></w:r></w:p>')
    _run(doc)
    raw = _header_xml(doc)
    assert "作者投稿页眉" in raw
    assert "PAGE" not in raw   # 有真实文字 → 不加页码（内容保护）
