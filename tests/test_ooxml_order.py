# -*- coding: utf-8 -*-
"""OOXML 子元素顺序：唯一真源 + 收尾规范化 + 违规检查（2026-09-28 用户判决落地）。

背景（真机实证）：真论文产物里 12 个段落的 `w:pPr` 把 `keepNext` 排在 `w:rPr`
之后 —— schema 是 sequence，顺序错 Word 可能静默忽略整段属性。用户判决：
「要修，一切问题都要从源头解决，千万不敢留屎山代码」。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.tools import ooxml_order as OO

W = OO.W


def _p(*children) -> etree._Element:
    p = etree.Element(f"{W}p")
    for ch in children:
        p.append(ch)
    return p


def _el(tag: str, **attrs) -> etree._Element:
    el = etree.Element(f"{W}{tag}")
    for k, v in attrs.items():
        el.set(f"{W}{k}", v)
    return el


# ── 顺序表真源 ────────────────────────────────────────────────────────

def test_seq_tables_match_schema_order():
    """四张表的关键相邻关系（ECMA-376 sequence）。"""
    assert OO.PPR_SEQ[:4] == ["pStyle", "keepNext", "keepLines", "pageBreakBefore"]
    assert OO.PPR_SEQ.index("jc") < OO.PPR_SEQ.index("rPr") < OO.PPR_SEQ.index("sectPr")
    assert OO.PPR_SEQ[-1] == "pPrChange"
    assert OO.RPR_SEQ[0] == "rStyle" and OO.RPR_SEQ[-1] == "oMath"
    assert OO.RPR_SEQ.index("vertAlign") > OO.RPR_SEQ.index("sz")
    assert OO.TBLPR_SEQ[-1] == "tblPrChange"
    assert OO.TRPR_SEQ.index("cantSplit") < OO.TRPR_SEQ.index("trHeight")


def test_new_actions_uses_the_single_source_of_truth():
    """new_actions 的四张表必须**就是**真源对象（不许再抄一份）。"""
    from earlyz.actions import new_actions as NA

    assert NA._PPR_SEQ is OO.PPR_SEQ
    assert NA._RPR_SEQ is OO.RPR_SEQ
    assert NA._TBLPR_SEQ is OO.TBLPR_SEQ
    assert NA._CT_PPR_ORDER is OO.PPR_SEQ
    assert NA._CT_RPR_ORDER is OO.RPR_SEQ
    assert NA._CT_TRPR_ORDER is OO.TRPR_SEQ


def test_writer_has_no_private_ppr_order_copy():
    """engine/writer.py 曾有一份不完整的 `_PPR_ORDER` 字典拷贝 → 已删。"""
    src = (Path(__file__).resolve().parent.parent
           / "earlyz" / "engine" / "writer.py").read_text(encoding="utf-8")
    assert "_PPR_ORDER" not in src, "writer.py 又出现了私有顺序表拷贝"


# ── 规范化 ────────────────────────────────────────────────────────────

def test_canonicalize_reorders_keepnext_after_rpr():
    """真机签名的违规形态：keepNext 排在 rPr 之后 → 归位到第 2 位。"""
    ppr = _el("pPr")
    for tag in ("widowControl", "snapToGrid", "spacing", "jc", "rPr", "keepNext"):
        ppr.append(_el(tag))
    assert OO.canonicalize_element(ppr, OO.PPR_SEQ) == 1
    names = [etree.QName(c).localname for c in ppr]
    assert names == ["keepNext", "widowControl", "snapToGrid", "spacing", "jc", "rPr"]


def test_canonicalize_is_idempotent():
    ppr = _el("pPr")
    for tag in ("jc", "keepNext", "spacing"):
        ppr.append(_el(tag))
    assert OO.canonicalize_element(ppr, OO.PPR_SEQ) == 1
    assert OO.canonicalize_element(ppr, OO.PPR_SEQ) == 0
    assert OO.violations(_p(ppr)) == []


def test_unknown_children_go_last_and_keep_relative_order():
    ppr = _el("pPr")
    ppr.append(_el("jc"))
    ppr.append(_el("zzzUnknownA"))
    ppr.append(_el("keepNext"))
    ppr.append(_el("zzzUnknownB"))
    OO.canonicalize_element(ppr, OO.PPR_SEQ)
    names = [etree.QName(c).localname for c in ppr]
    assert names == ["keepNext", "jc", "zzzUnknownA", "zzzUnknownB"]


def test_ppr_position_moved_to_first_child():
    """pPr 不在首位时 Word 静默忽略整段属性 → 必须搬回首位。"""
    ppr = _el("pPr")
    ppr.append(_el("jc"))
    r = etree.Element(f"{W}r")
    p = _p(r, ppr)
    assert OO.canonicalize_ppr_position(ppr) == 1
    assert p.index(ppr) == 0


def test_canonicalize_root_reports_counts():
    ppr = _el("pPr")
    ppr.append(_el("jc"))
    ppr.append(_el("keepNext"))
    root = etree.Element(f"{W}body")
    root.append(_p(ppr))
    stats = OO.canonicalize_root(root)
    assert stats["reordered"] == 1
    assert OO.violations(root) == []


# ── 检查器 ────────────────────────────────────────────────────────────

def test_violations_detects_bad_order_and_position():
    ppr = _el("pPr")
    for tag in ("jc", "keepNext"):
        ppr.append(_el(tag))
    p = _p(etree.Element(f"{W}r"), ppr)
    root = etree.Element(f"{W}body")
    root.append(p)
    rows = OO.violations(root)
    assert any(r["tag"] == "pPr" for r in rows)
    assert any(r["tag"] == "pPr_position" for r in rows)


# ── 写盘收口点 ────────────────────────────────────────────────────────

def _mk_docx(tmp_path: Path, ppr_tags: list[str]) -> Path:
    """最小 docx：document.xml 里一个段落，pPr 子元素按给定顺序。"""
    doc = etree.Element(f"{W}document")
    body = etree.SubElement(doc, f"{W}body")
    p = etree.SubElement(body, f"{W}p")
    ppr = etree.SubElement(p, f"{W}pPr")
    for tag in ppr_tags:
        etree.SubElement(ppr, f"{W}{tag}")
    etree.SubElement(p, f"{W}r").append(etree.Element(f"{W}t"))
    payload = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    path = tmp_path / "t.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", payload)
    return path


def test_write_part_canonicalizes_before_writing(tmp_path):
    """单一收口点：任何动作经 `_write_part` 落盘后，顺序必然合规。"""
    from earlyz.actions import new_actions as NA

    path = _mk_docx(tmp_path, ["widowControl", "jc", "rPr", "keepNext"])
    root = NA._read_part(path, "word/document.xml")
    NA._write_part(path, "word/document.xml", root)

    written = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    assert OO.violations(written) == [], OO.violations(written)


def test_canonicalize_docx_whole_package(tmp_path):
    path = _mk_docx(tmp_path, ["jc", "keepNext"])
    changed = OO.canonicalize_docx(path)
    assert "word/document.xml" in changed
    written = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    assert OO.violations(written) == []
    assert OO.canonicalize_docx(path) == {}  # 幂等：第二次无改动
