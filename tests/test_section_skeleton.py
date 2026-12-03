"""节骨架能力测试（Layer 1，2026-10-18）。

目标：把「封面/声明/目录/正文共用同一套页眉」这个结构缺陷变成可描述、可验证的能力。
"""
from __future__ import annotations

import pathlib
import zipfile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from earlyz.actions.integrity import snapshot


def make_thesis(path: pathlib.Path) -> pathlib.Path:
    doc = Document()
    doc.add_paragraph("封面标题")
    doc.add_paragraph("指导教师：李四")
    doc.add_page_break()
    doc.add_paragraph("原创性声明")
    doc.add_paragraph("本人声明……")
    doc.add_page_break()
    doc.add_paragraph("摘要")
    doc.add_paragraph("本文研究了……")
    doc.add_page_break()
    doc.add_paragraph("目录")
    doc.add_paragraph("第一章 绪论 ........ 1")
    doc.add_page_break()
    doc.add_paragraph("第一章 绪论")
    doc.add_paragraph("正文内容。")
    doc.add_page_break()
    doc.add_paragraph("参考文献")
    doc.add_paragraph("[1] 某文献")
    # 给唯一一节加页眉与页边框，模拟真实模板痕迹
    sec = doc.sections[0]
    sec.header.is_linked_to_previous = False
    para = sec.header.paragraphs[0]
    para.text = "页眉"
    p_pr = para._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    p_bdr.append(bottom)
    p_pr.append(p_bdr)
    doc.save(str(path))
    return path


def test_skeleton_creates_full_sections(tmp_path):
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    before = snapshot(p)
    assert len(before.sects) == 1

    res = apply_operations(p, [{
        "action": "build_section_skeleton",
        "params": {"boundaries": [
            {"heading": "原创性声明", "role": "front"},
            {"heading": "摘要", "role": "front"},
            {"heading": "目录", "role": "front"},
            {"heading": "第一章 绪论", "role": "body"},
            {"heading": "参考文献", "role": "back"},
        ]},
    }])
    assert res["ok"] is True, res["logs"]
    after = snapshot(p)
    assert len(after.sects) == 6, f"应有 6 节，实际 {len(after.sects)}"
    for i, s in enumerate(after.sects):
        assert s["has_pgSz"] and s["has_pgMar"], f"第 {i} 节缺版式参数"
    # 页眉引用不许丢
    assert sum(len(s["headers"]) for s in after.sects) >= sum(len(s["headers"]) for s in before.sects)
    # 前置罗马、正文阿拉伯从 1 起
    assert after.sects[3]["has_pgNumType"], "正文节应有 pgNumType"
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    assert 'w:fmt="upperRoman"' in xml
    assert 'w:fmt="decimal"' in xml


def test_skeleton_is_idempotent(tmp_path):
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    params = {"boundaries": [{"heading": "摘要", "role": "front"},
                             {"heading": "参考文献", "role": "back"}]}
    first = apply_operations(p, [{"action": "build_section_skeleton", "params": params}])
    assert first["ok"] is True
    n1 = len(snapshot(p).sects)
    second = apply_operations(p, [{"action": "build_section_skeleton", "params": params}])
    assert second["ok"] is True
    assert second["changed"] == 0, "第二次不应再改文档"
    assert len(snapshot(p).sects) == n1


def test_skeleton_rejects_empty_boundaries(tmp_path):
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    before = p.read_bytes()
    res = apply_operations(p, [{"action": "build_section_skeleton", "params": {"boundaries": []}}])
    assert res["ok"] is False
    assert p.read_bytes() == before


def _parts_by_section(path):
    import zipfile as _zip
    from lxml import etree as _et
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    with _zip.ZipFile(path) as z:
        doc = _et.fromstring(z.read("word/document.xml"))
        rels = _et.fromstring(z.read("word/_rels/document.xml.rels"))
    rid2t = {r.get("Id"): r.get("Target") for r in rels}
    out = []
    for sp in doc.iter(f"{W}sectPr"):
        out.append([rid2t.get(h.get(R)) for h in sp.findall(f"{W}headerReference")])
    return out


def test_skeleton_clones_parts_per_section(tmp_path):
    """每节必须有独立页眉部件，否则「只改封面页眉」物理上做不到。"""
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    res = apply_operations(p, [{"action": "build_section_skeleton", "params": {"boundaries": [
        {"heading": "原创性声明", "role": "front"},
        {"heading": "摘要", "role": "front"},
        {"heading": "第一章 绪论", "role": "body"},
    ]}}])
    assert res["ok"] is True, res["logs"]
    per_section = _parts_by_section(p)
    flat = [t for group in per_section for t in group if t]
    assert len(per_section) == 4
    assert len(set(flat)) == len(flat), f"各节仍在共用页眉部件：{per_section}"


def test_border_removal_can_be_scoped_to_one_section(tmp_path):
    """只去掉第一节（封面）的页眉横线，其余节必须保持原样。"""
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    apply_operations(p, [{"action": "build_section_skeleton", "params": {"boundaries": [
        {"heading": "摘要", "role": "front"},
        {"heading": "第一章 绪论", "role": "body"},
    ]}}])
    res = apply_operations(p, [{"action": "format_headers",
                                "params": {"properties": {"p_bdr_bottom": False}, "sections": [0]}}])
    assert res["ok"] is True, res["logs"]
    per_section = _parts_by_section(p)
    first = per_section[0][0]
    other = per_section[1][0]
    assert first and other and first != other
    with zipfile.ZipFile(p) as z:
        x1 = z.read("word/" + first).decode("utf-8")
        x2 = z.read("word/" + other).decode("utf-8")
    assert "<w:bottom" not in x1, "首页页眉线应被删掉"
    assert "<w:bottom" in x2, "其余节页眉线必须保留"


def test_footer_parts_created_and_bound(tmp_path):
    """产物必须有页脚和页码：没有页脚就没有页码（审计发现 ftr=0）。"""
    from api.agent_loop import apply_operations
    p = make_thesis(tmp_path / "thesis.docx")
    res = apply_operations(p, [{"action": "ensure_footer_parts",
                                "params": {"format": "{PAGE}", "alignment": "center"}}])
    assert res["ok"] is True, res["logs"]
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        doc = z.read("word/document.xml").decode("utf-8")
        ftr = z.read("word/footer1.xml").decode("utf-8")
    assert "word/footer1.xml" in names
    assert "footerReference" in doc
    assert "PAGE" in ftr
