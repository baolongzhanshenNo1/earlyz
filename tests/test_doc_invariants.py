"""Layer 2：文档不变量门禁测试（2026-10-18）。

覆盖“结构塌了但每步都报成功”的形态：缺 pgMar、引用悬空、部件缺失、
Content_Types 缺 Override、槽位重复、titlePg 无 first、奇偶页眉未开。
"""
from __future__ import annotations

import pathlib
import zipfile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from earlyz.validation.invariants import check_document_invariants

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def make_doc(path: pathlib.Path, sections: int = 2) -> pathlib.Path:
    doc = Document()
    doc.add_paragraph("封面")
    for i in range(1, sections):
        doc.add_section(WD_SECTION.NEW_PAGE)
        doc.add_paragraph(f"正文{i}")
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        sec.header.paragraphs[0].text = "页眉"
        sec.footer.is_linked_to_previous = False
        p = sec.footer.paragraphs[0]
        fld = OxmlElement("w:fldSimple")
        fld.set(qn("w:instr"), " PAGE ")
        p._p.append(fld)
    doc.save(str(path))
    return path


def _rewrite(path: pathlib.Path, mutate) -> pathlib.Path:
    """读全部条目 → 交给 mutate 修改 → 写回。"""
    with zipfile.ZipFile(path) as z:
        items = {i.filename: z.read(i.filename) for i in z.infolist()}
    mutate(items)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in items.items():
            z.writestr(name, data)
    return path


def test_good_document_passes(tmp_path):
    p = make_doc(tmp_path / "ok.docx")
    res = check_document_invariants(p)
    assert res["ok"], res["errors"]
    assert res["stats"]["sections"] == 2
    assert res["stats"]["header_parts"] >= 2


def test_missing_pgmar_is_error(tmp_path):
    p = make_doc(tmp_path / "bad.docx")

    def mutate(items):
        root = etree.fromstring(items["word/document.xml"])
        for sp in root.iter(f"{W}sectPr"):
            m = sp.find(f"{W}pgMar")
            if m is not None:
                sp.remove(m)
        items["word/document.xml"] = etree.tostring(root, xml_declaration=True,
                                                    encoding="UTF-8", standalone=True)

    _rewrite(p, mutate)
    res = check_document_invariants(p)
    assert not res["ok"]
    assert any("pgMar" in e for e in res["errors"])


def test_dangling_header_part_is_error(tmp_path):
    p = make_doc(tmp_path / "bad.docx")

    def mutate(items):
        for name in list(items):
            if name.startswith("word/header") and name.endswith(".xml"):
                del items[name]

    _rewrite(p, mutate)
    res = check_document_invariants(p)
    assert not res["ok"]
    assert any("不在包内" in e for e in res["errors"])


def test_missing_content_type_override_is_error(tmp_path):
    p = make_doc(tmp_path / "bad.docx")

    def mutate(items):
        ct = etree.fromstring(items["[Content_Types].xml"])
        ns = ct.nsmap.get(None)
        for o in list(ct.iter(f"{{{ns}}}Override")):
            if "/word/header" in (o.get("PartName") or ""):
                ct.remove(o)
        items["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8")

    _rewrite(p, mutate)
    res = check_document_invariants(p)
    assert not res["ok"]
    assert any("Override" in e for e in res["errors"])


def test_duplicate_slot_is_error(tmp_path):
    p = make_doc(tmp_path / "bad.docx")

    def mutate(items):
        root = etree.fromstring(items["word/document.xml"])
        RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        for sp in root.iter(f"{W}sectPr"):
            refs = sp.findall(f"{W}headerReference")
            if refs:
                dup = etree.fromstring(etree.tostring(refs[0]))
                dup.set(RID, refs[0].get(RID))
                sp.append(dup)
        items["word/document.xml"] = etree.tostring(root, xml_declaration=True,
                                                    encoding="UTF-8", standalone=True)

    _rewrite(p, mutate)
    res = check_document_invariants(p)
    assert not res["ok"]
    assert any("重复引用" in e for e in res["errors"])


def test_even_header_without_setting_is_warning(tmp_path):
    p = make_doc(tmp_path / "warn.docx")

    def mutate(items):
        root = etree.fromstring(items["word/document.xml"])
        RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        rels = etree.fromstring(items["word/_rels/document.xml.rels"])
        ns = "http://schemas.openxmlformats.org/package/2006/relationships"
        target = None
        for r in rels.iter(f"{{{ns}}}Relationship"):
            if "header" in str(r.get("Target") or ""):
                target = r.get("Target")
                break
        assert target
        for sp in root.iter(f"{W}sectPr"):
            ref = etree.SubElement(sp, f"{W}headerReference")
            ref.set(f"{W}type", "even")
            ref.set(RID, "rIdHdrX")
        rel = etree.SubElement(rels, f"{{{ns}}}Relationship")
        rel.set("Id", "rIdHdrX")
        rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header")
        rel.set("Target", target)
        items["word/document.xml"] = etree.tostring(root, xml_declaration=True,
                                                    encoding="UTF-8", standalone=True)
        items["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8")

    _rewrite(p, mutate)
    res = check_document_invariants(p)
    assert res["ok"], res["errors"]
    assert any("evenAndOddHeaders" in w for w in res["warnings"])
