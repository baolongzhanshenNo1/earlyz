"""Layer P0：页眉文字按角色落地 + 题注不缩进（2026-10-18）。

真机事故：模板页眉写着「摘要/ABSTRACT/目录/参考文献/致谢/附录」，
apply_template_header_footer 只搬格式不搬文字 → 产物 14 个页眉全是空段落。
"""
from __future__ import annotations

import pathlib
import zipfile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from earlyz.actions.new_actions import (
    apply_section_header_text,
    normalize_table_caption_block,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _mk_doc(path: pathlib.Path) -> pathlib.Path:
    doc = Document()
    doc.add_paragraph("封面标题")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("摘要")
    doc.add_paragraph("摘要正文。")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("第1章 绪论")
    doc.add_paragraph("正文。")
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        sec.header.paragraphs[0].text = ""
    doc.save(str(path))
    return path


def _header_texts(path: pathlib.Path) -> list[str]:
    out = []
    with zipfile.ZipFile(path) as z:
        rels = etree.fromstring(z.read("word/_rels/document.xml.rels"))
        PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        rid = {r.get("Id"): str(r.get("Target") or "") for r in rels.iter(f"{PR}Relationship")}
        doc = etree.fromstring(z.read("word/document.xml"))
        RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        for sp in doc.iter(f"{W}sectPr"):
            txt = ""
            for ref in sp.findall(f"{W}headerReference"):
                t = rid.get(ref.get(RID))
                if not t:
                    continue
                part = "word/" + t.lstrip("/").replace("word/", "")
                if part not in z.namelist():
                    continue
                root = etree.fromstring(z.read(part))
                txt += "".join(x.text or "" for x in root.iter(f"{W}t")).strip()
            out.append(txt)
    return out


def test_fills_role_header_text(tmp_path):
    p = _mk_doc(tmp_path / "d.docx")
    res = apply_section_header_text(p, {"role_texts": {"摘要": "摘要"}})
    assert res["ok"] and res["changed"]
    texts = _header_texts(p)
    assert "摘要" in texts[1]
    assert texts[0] == "" and texts[2] == ""  # 封面、正文不被乱填


def test_idempotent(tmp_path):
    p = _mk_doc(tmp_path / "d.docx")
    apply_section_header_text(p, {"role_texts": {"摘要": "摘要"}})
    second = apply_section_header_text(p, {"role_texts": {"摘要": "摘要"}})
    assert not second["changed"]


def test_placeholder_text_skipped(tmp_path):
    p = _mk_doc(tmp_path / "d.docx")
    res = apply_section_header_text(p, {"role_texts": {"摘要": "2024届XXXX专业毕业设计"}})
    assert not res["changed"]
    assert res.get("skipped") == "placeholder_only"
    assert all(t == "" for t in _header_texts(p))


def test_caption_indent_cleared(tmp_path):
    doc = Document()
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = 480
    run = p.add_run("表 5-1 仿真参数")
    run.bold = False
    doc.save(str(tmp_path / "c.docx"))
    out = tmp_path / "c.docx"

    res = normalize_table_caption_block(out, {})
    assert res["changed"]
    root = etree.fromstring(zipfile.ZipFile(out).read("word/document.xml"))
    capt = [x for x in root.iter(f"{W}p")
            if "".join(t.text or "" for t in x.iter(f"{W}t")).startswith("表 5-1")]
    assert capt
    ppr = capt[0].find(f"{W}pPr")
    assert ppr is not None
    assert ppr.find(f"{W}ind") is None
    assert ppr.find(f"{W}keepNext") is not None
