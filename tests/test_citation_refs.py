# -*- coding: utf-8 -*-
"""文献引用联动回归（2026-10-08 用户拍板）：正文 [n] ↔ 文末条目 → REF 域。

- 提案（apply=false）× 落盘（apply=true）× 幂等；
- 组合/范围引用（[1,2]/[3-5]）与未收录编号只报不改；
- 条目书签 `_RefCiteNNNN` 精确覆盖数字，正文 [n] 的数字替换为 REF 域。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions.cross_refs import (link_citation_references,
                                       scan_citation_candidates,
                                       verify_citation_links)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _mk_docx(path):
    body = (
        '<w:p><w:r><w:t>摘\u3000要</w:t></w:r></w:p>'      # 结构锚点：封面区到此为止
        '<w:p><w:r><w:t>如文献[1]所述，文献[2]提出了改进方法。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>该结论参见文献[3]的验证。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>多引用[1,2]与范围[2-3]暂不改，[9]未收录。</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:t>参考文献</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[1] Author A. Title A[J]. Journal, 2020.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[2] Author B. Title B[J]. Journal, 2021.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[3] Author C. Title C[J]. Journal, 2022.</w:t></w:r></w:p>'
    )
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + body + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode("utf-8"))
    return str(path)


def _instr_texts(path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return "".join(t.text or "" for t in root.iter(f"{W}instrText"))


def _bookmark_names(path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return {b.get(f"{W}name") for b in root.iter(f"{W}bookmarkStart")}


def test_propose_lists_single_citations_and_reports_others(tmp_path):
    p = _mk_docx(tmp_path / "c.docx")
    cat = scan_citation_candidates(p)
    assert cat == {"items": 3, "citations": 3}, cat
    res = link_citation_references(p, {"apply": False})
    assert res["applied"] is False and res["changed"] is False
    finds = sorted(x["find"] for x in res["proposed"])
    assert finds == ["[1]", "[2]", "[3]"], finds
    reasons = " ".join(u["reason"] for u in res["unmatched"])
    assert "组合/范围引用" in reasons and "未找到对应条目" in reasons
    # 提案不动文件
    assert "_RefCite" not in _instr_texts(p)


def test_apply_creates_ref_fields_and_bookmarks(tmp_path):
    p = _mk_docx(tmp_path / "c2.docx")
    res = link_citation_references(p, {"apply": True})
    assert res["changed"] is True, res
    assert res["bookmarks_added"] == 3, res
    assert res["verified"] is True
    names = _bookmark_names(p)
    assert {"_RefCite0001", "_RefCite0002", "_RefCite0003"} <= names, names
    instr = _instr_texts(p)
    assert "_RefCite0001" in instr and "_RefCite0003" in instr
    # 域结果 = 原编号字面（视觉 [1] 不变）
    assert res["totals"]["citations"] == 3
    # 幂等：已包裹的引用不再进入提案
    again = link_citation_references(p, {"apply": False})
    assert again["reason"] == "no_citations", again
    assert verify_citation_links(p, {"apply": True}) is True


def test_multi_and_range_untouched(tmp_path):
    p = _mk_docx(tmp_path / "c3.docx")
    link_citation_references(p, {"apply": True})
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    joined = "".join(t.text or "" for t in root.iter(f"{W}t")) + \
        "".join(t.text or "" for t in root.iter(f"{W}instrText"))
    assert "[1,2]" in joined, "组合引用必须原样保留"
    assert "[2-3]" in joined, "范围引用必须原样保留"


# ── 2026-10-12 用户报缺陷回归：REF 域格式 + 引用上标 ──────────────

def _runs_of_para_with(path, needle):
    """返回含 needle 的段落里每个 run 的 (文本, vertAlign, 含域) 列表。"""
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    W_ = W
    out = []
    for p in root.iter(f"{W_}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{W_}t"))
        if needle not in txt:
            continue
        for r in p.findall(f"{W_}r"):
            rpr = r.find(f"{W_}rPr")
            va = rpr.find(f"{W_}vertAlign") if rpr is not None else None
            rt = "".join(t.text or "" for t in r.iter(f"{W_}t"))
            has_fld = r.find(f"{W_}fldChar") is not None
            out.append((rt, va.get(f"{W_}val") if va is not None else None, has_fld))
    return out


def test_ref_field_has_charformat_switch(tmp_path):
    """REF 域必须带 \\* CHARFORMAT：否则 Word 会用被引文本（条目/标题）的格式
    渲染域结果（2026-10-12 实测：章号引用被渲染成标题的黑体 18pt）。"""
    p = _mk_docx(tmp_path / "c4.docx")
    link_citation_references(p, {"apply": True})
    instr = _instr_texts(p)
    assert instr.count("CHARFORMAT") >= 3, instr
    assert "REF _RefCite0001 \\h \\* CHARFORMAT" in instr, instr


def test_citation_superscript_applied_when_asked(tmp_path):
    """用户点名「引用要上标」：superscript=true → [n] 整体（含括号）上标。"""
    p = _mk_docx(tmp_path / "c5.docx")
    res = link_citation_references(p, {"apply": True, "superscript": True})
    assert res["changed"] is True, res
    runs = _runs_of_para_with(p, "如文献")
    seq = [r for r in runs]
    sup_texts = [t for (t, va, _f) in seq if va == "superscript"]
    assert "如文献" not in sup_texts, "正文文字不能被上标"
    # [1] 的括号与域承载 run 都是上标
    assert any(t == "[" and va == "superscript" for (t, va, _f) in seq), seq
    assert any(_f and va == "superscript" for (_t, va, _f) in seq), seq
    assert any(t.startswith("]") and va == "superscript" for (t, va, _f) in seq), seq


def test_citation_superscript_on_by_default(tmp_path):
    """默认口径=上标（2026-10-12 用户把「没做上标」按缺陷报）→ 不传参也是上标。"""
    p = _mk_docx(tmp_path / "c6.docx")
    res = link_citation_references(p, {"apply": True})
    assert res["changed"] is True, res
    runs = _runs_of_para_with(p, "如文献")
    assert any(t == "[" and va == "superscript" for (t, va, _f) in runs), runs


def test_citation_superscript_can_be_disabled(tmp_path):
    """superscript=false → 保留正文形态（不产生上标 run）。"""
    p = _mk_docx(tmp_path / "c7.docx")
    res = link_citation_references(p, {"apply": True, "superscript": False})
    assert res["changed"] is True, res
    runs = _runs_of_para_with(p, "如文献")
    assert all(va is None for (_t, va, _f) in runs), runs


def test_citation_superscript_covers_fullwidth_brackets(tmp_path):
    """【n】形态引用：上标覆盖全角括号（扫描器支持 【】，上标要跟上）。"""
    path = tmp_path / "c8.docx"
    body = (
        '<w:p><w:r><w:t>摘要</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>该方法已被验证【1】。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>参考文献</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>[1] Author A. Title A[J]. Journal, 2020.</w:t></w:r></w:p>'
    )
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body>' + body + '<w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml",
                   ('<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/'
                    'wordprocessingml/2006/main"/>').encode("utf-8"))
    res = link_citation_references(str(path), {"apply": True})
    assert res["changed"] is True, res
    runs = _runs_of_para_with(str(path), "该方法已被验证")
    assert any(t == "【" and va == "superscript" for (t, va, _f) in runs), runs
    assert any(t.startswith("】") and va == "superscript" for (t, va, _f) in runs), runs
