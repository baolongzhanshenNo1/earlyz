"""回归：致谢排在摘要前 + 目录条目 + 共用页眉部件（2026-10-18 真机事故）。

事故形态：文档 15 个 sectPr，目录条目「致  谢」被当成角色标题，
加上索引错位，把「致谢」写进了封面节页眉 → 交付门判 cover polluted，
7 分钟跑完不给文件。
"""
from __future__ import annotations

import zipfile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from earlyz.actions.new_actions import _section_role_texts, apply_section_header_text

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _mk(path, order=("封面标题", "致  谢", "摘  要", "第1章 绪论")):
    doc = Document()
    doc.add_paragraph(order[0])
    for title in order[1:]:
        doc.add_section(WD_SECTION.NEW_PAGE)
        doc.add_paragraph(title)
        doc.add_paragraph("正文。")
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
    doc.save(str(path))
    return path


def _headers(path):
    out = []
    with zipfile.ZipFile(path) as z:
        doc = etree.fromstring(z.read("word/document.xml"))
        rels = etree.fromstring(z.read("word/_rels/document.xml.rels"))
        PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        rid = {r.get("Id"): str(r.get("Target") or "") for r in rels.iter(f"{PR}Relationship")}
        for sp in doc.iter(f"{W}sectPr"):
            txt = ""
            for ref in sp.findall(f"{W}headerReference"):
                t = rid.get(ref.get(RID))
                if not t:
                    continue
                part = "word/" + t.lstrip("/").replace("word/", "")
                if part in z.namelist():
                    txt += "".join(x.text or "" for x in etree.fromstring(z.read(part)).iter(f"{W}t")).strip()
            out.append(txt)
    return out


def test_role_order_is_document_order(tmp_path):
    p = _mk(tmp_path / "d.docx")
    roles = [r for _, r in _section_role_texts(p)]
    assert roles == ["", "致谢", "摘要", "正文"]


def test_cover_header_not_polluted(tmp_path):
    p = _mk(tmp_path / "d.docx")
    apply_section_header_text(p, {"role_texts": {"致谢": "致谢", "摘要": "摘要"}})
    hs = _headers(p)
    assert hs[0] == "", f"封面页眉被污染：{hs[0]!r}"
    assert "致谢" in hs[1]
    assert "摘要" in hs[2]


def test_toc_entry_not_treated_as_role(tmp_path):
    doc = Document()
    doc.add_paragraph("封面标题")
    doc.add_section(WD_SECTION.NEW_PAGE)
    p = doc.add_paragraph("致  谢I")
    _ppr = p._p.get_or_add_pPr()
    _st = OxmlElement("w:pStyle")
    _st.set(qn("w:val"), "TOC1")
    _ppr.insert(0, _st)
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("摘  要")
    doc.save(str(tmp_path / "t.docx"))
    roles = [r for _, r in _section_role_texts(tmp_path / "t.docx")]
    assert roles[1] == "", "目录条目不该被当角色标题"
