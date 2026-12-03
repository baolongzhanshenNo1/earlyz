"""交叉引用生成（A2）测试 —— M3，2026-10-08。

夹具 = 程序化生成最小论文骨架 docx：目录（PAGEREF 区）+ 三章 + 图/表/式题注
+ 正文引用段（含点号变体 / 式引用语境守卫 / 重号歧义 / 未匹配 / 公式编号段）。
"""
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from earlyz.actions import cross_refs as xr
from earlyz.actions.catalog import AGENT_EXPOSED, build_catalog_registry

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W = f"{{{W_NS}}}"
NS = f'xmlns:w="{W_NS}" xmlns:m="{M_NS}"'
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _eq(text: str) -> str:
    return ('<w:p><m:oMathPara><m:oMath><m:r><m:t>E=mc</m:t></m:r></m:oMath>'
            f'</m:oMathPara><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


_TOC_ENTRY = (
    '<w:p><w:r><w:t xml:space="preserve">图1.1  系统架构图</w:t></w:r>'
    '<w:r><w:tab/></w:r>'
    '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGEREF _Tof0001 \\h </w:instrText></w:r>'
    '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
    '<w:r><w:t>3</w:t></w:r>'
    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
)


def _make_docx(path) -> None:
    body = (
        _p("目录")
        + _TOC_ENTRY                                    # PAGEREF 区：扫描必须跳过
        + _p("第1章 绪论")
        + _p("本系统架构如图1.1所示，详细设计见表1-1，计算过程见式(1-1)与格式(1-1)对照。")
        + _p("图1.1 系统架构图")
        + _p("表1-1 模块说明表")
        + _eq("（1-1）")                                 # 公式编号段
        + _p("第2章 系统设计")
        + _p("流程如图2.1所示，另外参见图9-9。")
        + _p("图2.1 流程图")
        + _p("第3章 系统测试")
        + _p("如见图3-1。")
        + _p("图3-1 重号甲")
        + _p("图3-1 重号乙")
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
          '<w:pgMar w:left="1800" w:right="1800"/></w:sectPr>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:styles {NS}/>")


@pytest.fixture()
def docx(tmp_path):
    p = tmp_path / "paper.docx"
    _make_docx(p)
    return p


def _paras(p):
    root = xr._read_part(p, "word/document.xml")
    return list(root.find(f"{W}body").iter(f"{W}p"))


def _instrs(p_el):
    return [(x.text or "").strip() for x in p_el.iter(f"{W}instrText")]


def _ref_instrs(p_el):
    return [s for s in _instrs(p_el) if s.startswith("REF _Ref")]


# ── 预览 / 落盘 / 幂等 ──────────────────────────────────────────

def test_preview_lists_without_write(docx):
    before = docx.read_bytes()
    r = xr.generate_cross_references(docx, {})
    assert r["changed"] is False and r["applied"] is False
    assert r["totals"] == {"figure": 2, "table": 1, "equation": 1}
    assert docx.read_bytes() == before          # 预览零写入


def test_apply_creates_ref_fields_and_bookmarks(docx):
    r = xr.generate_cross_references(docx, {"apply": True})
    assert r["changed"] is True and r["verified"] is True
    assert not r["failed"] and r["bookmarks_added"] == 4   # 4 个可解析目标（图1.1/表1-1/式(1-1)/图2.1）
    paras = _paras(docx)
    # 正文段：四个引用 → 四个域（含表/式/图各一 + 正文段内不重复）
    body_ref = _ref_instrs(paras[3])
    assert len(body_ref) == 3
    assert any("_RefF0001" in s for s in body_ref)
    assert any("_RefT0001" in s for s in body_ref)
    assert any("_RefE0001" in s for s in body_ref)
    # 域指令携带 \h 与 \* CHARFORMAT（2026-10-12：无 CHARFORMAT 时 Word 会用
    # 被引文本的字符格式渲染域结果 → 正文引用被渲染成题注/标题格式）
    assert all("\\h" in s and "\\* CHARFORMAT" in s for s in body_ref), body_ref
    # 缓存显示值（图1.1 / 表1-1 / （1-1））
    disp = xr._drtext(paras[3])
    assert "图1.1" in disp and "表1-1" in disp and "（1-1）" in disp


def test_bookmark_span_covers_label_and_number_only(docx):
    xr.generate_cross_references(docx, {"apply": True})
    paras = _paras(docx)
    # 题注段 "图1.1 系统架构图"：书签只包 "图1.1"
    seq = []
    for ch in paras[4]:
        tag = etree.QName(ch).localname
        if tag == "bookmarkStart":
            seq.append(f"[{ch.get(f'{W}name')}]")
        elif tag == "bookmarkEnd":
            seq.append("[/]")
        elif tag == "r":
            tx = "".join(t.text or "" for t in ch.iter(f"{W}t"))
            if tx:
                seq.append(tx)
    assert seq == ["[_RefF0001]", "图1.1", "[/]", " 系统架构图"]
    # 公式段：书签只包 "（1-1）"
    seq2 = []
    for ch in paras[6]:
        tag = etree.QName(ch).localname
        if tag == "bookmarkStart":
            seq2.append(f"[{ch.get(f'{W}name')}]")
        elif tag == "bookmarkEnd":
            seq2.append("[/]")
        elif tag == "r":
            tx = "".join(t.text or "" for t in ch.iter(f"{W}t"))
            if tx:
                seq2.append(tx)
    assert seq2 == ["[_RefE0001]", "（1-1）", "[/]"]


def test_idempotent_second_apply_noop(docx):
    xr.generate_cross_references(docx, {"apply": True})
    after_first = docx.read_bytes()
    r2 = xr.generate_cross_references(docx, {"apply": True})
    assert r2["changed"] is False and r2["reason"] == "no_references"
    assert docx.read_bytes() == after_first


# ── 守卫与边界 ─────────────────────────────────────────────────

def test_ambiguous_duplicate_number_skipped(docx):
    r = xr.generate_cross_references(docx, {})
    found = {u["match"]: u["reason"] for u in r["unmatched"]}
    assert "图3-1" in found and "重号歧义" in found["图3-1"]
    r2 = xr.generate_cross_references(docx, {"apply": True})
    paras = _paras(docx)
    assert _ref_instrs(paras[11]) == []          # 歧义段零改动
    assert not any((bs.get(f"{W}name") or "").startswith("_RefF")
                   for bs in xr._read_part(docx, "word/document.xml").iter(f"{W}bookmarkStart")
                   if "重号" in xr._drtext(bs.getparent()))
    # 重号题注段不得有书签
    for p_el in paras:
        tx = xr._drtext(p_el)
        if "重号" in tx:
            assert not [bs for bs in p_el.iter(f"{W}bookmarkStart")]


def test_equation_context_guard(docx):
    xr.generate_cross_references(docx, {"apply": True})
    paras = _paras(docx)
    disp = xr._drtext(paras[3])
    # "式(1-1)" 替换为域缓存 "（1-1）"；"格式(1-1)" 保持字面
    assert "格式(1-1)" in disp                  # 紧跟「格」的式引用不匹配 → 字面保留
    assert disp.count("（1-1）") == 1            # 仅域缓存一处
    assert "格式（1-1）" not in disp


def test_pageref_zone_skipped(docx):
    xr.generate_cross_references(docx, {"apply": True})
    paras = _paras(docx)
    toc = paras[1]                                # 图目录条目
    assert "图1.1" in xr._drtext(toc)             # 文本原样
    assert _ref_instrs(toc) == []                 # 未被包裹


def test_unmatched_reported_not_touched(docx):
    r = xr.generate_cross_references(docx, {})
    ms = [u["match"] for u in r["unmatched"]]
    assert "图9-9" in ms
    xr.generate_cross_references(docx, {"apply": True})
    paras = _paras(docx)
    disp = xr._drtext(paras[8])
    assert "图9-9" in disp and len(_ref_instrs(paras[8])) == 1   # 只换 图2.1


def test_dot_number_variant_matched(docx):
    r = xr.generate_cross_references(docx, {})
    kinds = [(c["kind"], c["find"], c["will_display"]) for c in r["proposed"]]
    # "图2.1"（点号）→ 现编号 "图2.1"（原样）；"图1.1" 同样
    assert ("figure", "图1.1", "图1.1") in kinds


def test_kinds_filter_table_equation(docx):
    r = xr.generate_cross_references(docx, {"kinds": "figure"})
    assert r["totals"]["figure"] >= 1
    assert r["totals"]["table"] == 0 and r["totals"]["equation"] == 0
    xr.generate_cross_references(docx, {"kinds": ["figure"], "apply": True})
    paras = _paras(docx)
    assert _ref_instrs(paras[3]) != []
    all_ref = [s for p_el in paras for s in _ref_instrs(p_el)]
    assert all("_RefT" not in s and "_RefE" not in s for s in all_ref)


def test_no_references_message(tmp_path):
    p = tmp_path / "empty.docx"
    body = _p("第1章 绪论") + _p("没有引用的段落。") + '<w:sectPr/>'
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.styles+xml"/></Types>')
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:styles {NS}/>")
    r = xr.generate_cross_references(p, {"apply": True})
    assert r["changed"] is False and r["reason"] == "no_references"


# ── verify ────────────────────────────────────────────────────

def test_verify_true_before_and_after(docx):
    assert xr.verify_cross_references(docx, {}) is True            # 预览恒真
    xr.generate_cross_references(docx, {"apply": True})
    assert xr.verify_cross_references(docx, {"apply": True}) is True


def test_verify_false_when_bookmark_lost(docx):
    xr.generate_cross_references(docx, {"apply": True})
    root = xr._read_part(docx, "word/document.xml")
    for bs in list(root.iter(f"{W}bookmarkStart")):
        if (bs.get(f"{W}name") or "").startswith("_RefF0001"):
            bs.getparent().remove(bs)
    from earlyz.actions.new_actions import _write_part
    _write_part(docx, "word/document.xml", root)
    assert xr.verify_cross_references(docx, {"apply": True}) is False


# ── 混态：旧引用保留书签、复用命名 ─────────────────────────────

def test_mixed_state_reuses_bookmark(docx):
    xr.generate_cross_references(docx, {"apply": True})
    # 追加一个新引用段（指向已引用过的 图1.1）
    root = xr._read_part(docx, "word/document.xml")
    body = root.find(f"{W}body")
    new_p = etree.Element(f"{W}p")
    r = etree.SubElement(new_p, f"{W}r")
    t = etree.SubElement(r, f"{W}t")
    t.text = "再次参见图1.1。"
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    sect = body.find(f"{W}sectPr")
    body.insert(list(body).index(sect) if sect is not None else len(body), new_p)
    from earlyz.actions.new_actions import _write_part
    _write_part(docx, "word/document.xml", root)

    r2 = xr.generate_cross_references(docx, {"apply": True})
    assert r2["changed"] is True
    root2 = xr._read_part(docx, "word/document.xml")
    # 书签 _RefF0001 仍只有一个（复用），新引用指向它
    n_f1 = len([bs for bs in root2.iter(f"{W}bookmarkStart")
                if bs.get(f"{W}name") == "_RefF0001"])
    assert n_f1 == 1
    paras = _paras(docx)
    last = _ref_instrs(paras[-1])
    assert any("_RefF0001" in s for s in last)


# ── 接线（六触点之 catalog 计数）────────────────────────────────

def test_catalog_wiring():
    reg = build_catalog_registry()
    assert "generate_cross_references" in {s.name for s in reg.all()}
    assert "generate_cross_references" in AGENT_EXPOSED
    spec = reg.get("generate_cross_references")
    assert spec is not None and reg.verifier("generate_cross_references") is not None


# ── noBreakHyphen 题注（不换行连字符）───────────────────────────
# 2026-10-07 回归：题注「表5-1」的短横线是 <w:noBreakHyphen/>（无 w:t），
# 修复=读取/坐标按 "-" 计数，「见表5-1」引用应照常匹配并落书签。


def _write_docx(path, body: str) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0"?><w:document {NS}><w:body>{body}</w:body></w:document>')
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')


def test_nbh_caption_matches_ref_and_bookmark(tmp_path):
    p = tmp_path / "nbh_xr.docx"
    _write_docx(p, (
        _p("第5章 系统实现")
        + _p("数据表结构见表5-1。")
        + ('<w:p><w:r><w:t>表</w:t></w:r><w:r><w:t>5</w:t></w:r>'
           '<w:r><w:noBreakHyphen/><w:t xml:space="preserve">1</w:t></w:r>'
           '<w:r><w:t xml:space="preserve"> 品牌表（brands）</w:t></w:r></w:p>')
        + "<w:sectPr/>"
    ))
    r0 = xr.generate_cross_references(p, {})
    assert r0["totals"]["table"] == 1 and r0["totals"]["figure"] == 0
    assert not r0["unmatched"]
    r1 = xr.generate_cross_references(p, {"apply": True})
    assert r1["changed"] is True and r1["verified"] is True
    assert r1["bookmarks_added"] == 1 and not r1["failed"]
    # 题注段书签精确覆盖「表5-1」（NBH 位在覆盖区内）
    paras = _paras(p)
    inside, seq = False, []
    for ch in paras[2]:
        tag = etree.QName(ch).localname
        if tag == "bookmarkStart":
            inside = True
            seq.append("[BS]")
            continue
        if tag == "bookmarkEnd":
            inside = False
            seq.append("[BE]")
            continue
        if inside and tag == "r":
            rx = ""
            for x in ch.iter():
                lt = etree.QName(x).localname
                if lt == "t":
                    rx += x.text or ""
                elif lt == "noBreakHyphen":
                    rx += "-"
            if rx:
                seq.append(rx)
    assert seq[0] == "[BS]" and "[BE]" in seq
    covered = "".join(seq[1:seq.index("[BE]")])
    assert covered == "表5-1"
    # 正文引用 → REF 域（缓存显示「表5-1」）
    assert len(_ref_instrs(paras[1])) == 1
    assert "表5-1" in xr._drtext(paras[1])
