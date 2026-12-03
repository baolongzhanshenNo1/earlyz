# -*- coding: utf-8 -*-
"""章号引用联动回归（2026-10-08 用户线「序号」）：正文「第 X 章」提及 → REF 域。

- 提案（apply=false）× 落盘（apply=true）× 幂等；
- 章标题段自身/目录条目不参与；「全文共六章」类不误命中；
- 章标题书签 `_RefChapNNNN` 精确覆盖「第 N 章」；找不到章标题的提及只报不改。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions.cross_refs import (link_chapter_references,
                                       scan_chapter_candidates,
                                       verify_chapter_links)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _mk_docx(path):
    def _h(text):
        return (f'<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
                f'<w:r><w:t>{text}</w:t></w:r></w:p>')

    body = (
        '<w:p><w:r><w:t>摘\u3000要</w:t></w:r></w:p>'      # 结构锚点：封面区到此为止
        + _h('第 1 章 引言')
        + '<w:p><w:r><w:t>第 2 章的模型见后续章节。</w:t></w:r></w:p>'
        + '<w:p><w:r><w:t>参见第 2 章与第 3 章的相关论述。</w:t></w:r></w:p>'
        + '<w:p><w:r><w:t>全文共六章，内容安排如下。</w:t></w:r></w:p>'
        + _h('第 2 章 相关技术与理论基础')
        + '<w:p><w:r><w:t>第 9 章不存在。</w:t></w:r></w:p>'
    )
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + body
           + "<w:sectPr/></w:body></w:document>")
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


def test_propose_lists_mentions_and_reports_others(tmp_path):
    p = _mk_docx(tmp_path / "ch.docx")
    cat = scan_chapter_candidates(p)
    assert cat == {"headings": 2, "mentions": 2}, cat
    res = link_chapter_references(p, {"apply": False})
    assert res["applied"] is False and res["changed"] is False
    finds = sorted(x["find"] for x in res["proposed"])
    assert finds == ["第 2 章", "第 2 章"], finds
    reasons = " ".join(u["reason"] for u in res["unmatched"])
    assert "未找到对应章标题" in reasons, reasons
    # 「全文共六章」不误命中；提案不动文件
    assert "_RefChap" not in _instr_texts(p)


def test_apply_creates_ref_fields_and_bookmarks(tmp_path):
    p = _mk_docx(tmp_path / "ch2.docx")
    res = link_chapter_references(p, {"apply": True})
    assert res["changed"] is True, res
    assert res["bookmarks_added"] == 1, res          # 两处提及共用同一章书签
    assert res["verified"] is True
    names = _bookmark_names(p)
    assert "_RefChap0001" in names, names
    instr = _instr_texts(p)
    assert instr.count("_RefChap0001") == 2, instr   # 两条域各引用一次
    # 幂等：已包裹的提及不再进入提案
    again = link_chapter_references(p, {"apply": False})
    assert again["reason"] == "no_mentions", again
    assert verify_chapter_links(p, {"apply": True}) is True


def test_heading_and_toc_paras_not_scanned(tmp_path):
    """章标题段自身与目录条目（点 leader）不参与提及扫描。"""
    p = _mk_docx(tmp_path / "ch3.docx")
    res = link_chapter_references(p, {"apply": True})
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for para in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in para.iter(f"{W}t"))
        if t.strip() == "第 2 章 相关技术与理论基础":
            # 标题段只加书签，整段文本不得出现域字符
            assert not any(instr_el.text and "_RefChap" in instr_el.text
                           for instr_el in para.iter(f"{W}instrText"))
    # 目录条目守卫：点 leader 段里的「第 X 章」不参与
    td = tmp_path / "toc.docx"
    doc = (_DECL + f"<w:document {_WNS}><w:body>"
           '<w:p><w:r><w:t>摘\u3000要</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>第 2 章 相关技术…………5</w:t></w:r></w:p>'
           '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
           '<w:r><w:t>第 2 章 相关技术</w:t></w:r></w:p>'
           "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(td, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
    res2 = link_chapter_references(str(td), {"apply": False})
    assert res2.get("reason") == "no_mentions", res2


# ── 2026-10-12 用户报缺陷回归：「第 x 章」域在 PDF 里被改了字体字号 ──
# 机制：REF 域结果默认采用被引书签文本（章标题）的字符格式 → Word 导出时正文
# 提及被渲染成标题的黑体加粗字号。修法：域指令带 \* CHARFORMAT。
def test_chapter_ref_field_has_charformat_switch(tmp_path):
    p = _mk_docx(tmp_path / "ch4.docx")
    res = link_chapter_references(p, {"apply": True})
    assert res["changed"] is True, res
    instr = _instr_texts(p)
    assert "REF _RefChap0001 \h \* CHARFORMAT" in instr, instr
    # 提及 run 保持正文格式：不得被写上标/下标
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for para in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in para.iter(f"{W}t"))
        if "第 2 章的模型见后续章节" in t:
            for r in para.iter(f"{W}r"):
                rpr = r.find(f"{W}rPr")
                assert rpr is None or rpr.find(f"{W}vertAlign") is None
