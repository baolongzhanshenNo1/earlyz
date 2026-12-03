# -*- coding: utf-8 -*-
"""标题识别修复回归（2026-10-08 真机）：章号空格 / 单位行误判 / □ 占位归一 / 声明类兜底。

真机背景（用户报告「无法识别标题 + 表格被改成大标题」）：
- 「第 5 章 仿真实验与结果分析」（章号两侧带空格）→ 全文档 6 个章标题全漏（被当正文）；
- 「10 MHz」「4 GHz」「2 MB」（表数据行）→ 被 `_NUM_CHAP_RE` 单字母分支误判章级标题，
  套上「黑体小2加粗居中」→ 用户看到表格数据被当成大标题；
- 模板样本「摘□□要」（□ 占位）不进同名规则、不命中分页词表 → 摘要格式不落、不另起页；
- 「原创性声明」（文档）× 「郑重声明」（模板）→ 声明类兜底同池（2026-10-08 用户拍板）。
"""
from __future__ import annotations

import zipfile

import pytest
from lxml import etree

from earlyz.ir.analyzer import (_is_chapter_title_text, _is_numeric_heading,
                                heading_title_key)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


# ── ① 「第 X 章」章号两侧空格 ─────────────────────────────────

@pytest.mark.parametrize("text", [
    "第 5 章 仿真实验与结果分析",
    "第 6 章 结论与展望",
    "第 4 章 基于强化学习的任务卸载",
    "第1章  绪论",
    "第三章 系统设计",
])
def test_chapter_heading_with_inner_spaces(text):
    assert _is_numeric_heading(text) == "heading1", text


# ── ② 单位/数量行不得再误判章级 ───────────────────────────────

@pytest.mark.parametrize("text", [
    "10 MHz", "4 GHz", "1 GHz", "2 MB", "0.5~2 MB", "100 mW",
    "10 MHz 带宽", "4 GHz 主频",
])
def test_unit_lines_not_heading(text):
    assert _is_numeric_heading(text) is None, text


@pytest.mark.parametrize("text,level", [
    ("1 绪论", "heading1"),
    ("1 Introduction", "heading1"),
    ("5.1 实验设置", "heading2"),
    ("1.3.1 国内研究现状", "heading3"),
])
def test_real_numbered_headings_still_work(text, level):
    assert _is_numeric_heading(text) == level, text


# ── ③ □ 占位归一 + 声明类兜底 ────────────────────────────────

@pytest.mark.parametrize("text,key", [
    ("摘□□要", "摘要"),
    ("目□□录", "目录"),
    ("致 谢", "致谢"),
    ("郑 重 声 明", "声明"),
    ("原创性声明", "声明"),
    ("学位论文原创性声明", "声明"),
    ("abstract", "ABSTRACT"),
    ("ABSTRACT", "ABSTRACT"),
])
def test_title_key_normalizes_placeholder_and_declaration_class(text, key):
    assert _is_chapter_title_text(text) is True, text
    assert heading_title_key(text) == key, text


def test_declaration_regex_does_not_match_sentences():
    # 长句/带冒号句不是标题（≤20 字 + 纯声明式）
    assert _is_chapter_title_text("本人郑重声明：所呈交的论文是本人在导师指导下独立完成的研究成果") is False
    assert _is_chapter_title_text("作者声明学术不端行为的处理办法说明") is False


# ── ④ 分页词表 □ 归一（动作侧，旧 spec 也生效）───────────────

def _mk_docx(path, paragraphs):
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>'
                   for t in paragraphs)
    doc = (_DECL + f"<w:document {_WNS}><w:body>"
           + body + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode("utf-8"))
    return str(path)


def test_section_break_words_match_with_placeholder(tmp_path):
    """模板词表带 □（「摘□□要」）也要能匹配文档里的「摘 要」→ 补 pageBreakBefore。"""
    from earlyz.actions.new_actions import ensure_section_page_breaks
    p = _mk_docx(tmp_path / "b.docx", ["正文内容示例。", "摘 要", "摘要正文。"])
    res = ensure_section_page_breaks(p, {"section_break_words": ["摘□□要", "ABSTRACT"]})
    assert res["page_breaks_added"] >= 1, res
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    hit = False
    for para in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in para.iter(f"{W}t"))
        if t.strip() == "摘 要":
            ppr = para.find(f"{W}pPr")
            hit = ppr is not None and ppr.find(f"{W}pageBreakBefore") is not None
    assert hit


def test_extract_section_break_words_strips_placeholder(tmp_path):
    """结构抽取侧：模板「摘□□要」存成「摘要」（而非带 □ 的原文）。"""
    from earlyz.spec.structure import _fill_section_break_words
    xml = (_DECL + f"<w:document {_WNS}><w:body>"
           '<w:p><w:pPr><w:pageBreakBefore/></w:pPr>'
           '<w:r><w:t>摘□□要</w:t></w:r></w:p>'
           "<w:sectPr/></w:body></w:document>")
    root = etree.fromstring(xml.encode("utf-8"))
    out: dict = {}
    _fill_section_break_words(list(root.find(f"{W}body")), out)
    assert "摘要" in out["section_break_words"], out
    assert not any("□" in w for w in out["section_break_words"]), out


# ── ⑤ 行尾括号注记标题（2026-10-08 用户报「英文摘要也没处理」）─────────

def test_abstract_annotated_title():
    """「Abstract（Times New Roman 三号加粗，居中）」→ 同名标题键 ABSTRACT。"""
    from earlyz.ir.analyzer import strip_trailing_annotation
    assert strip_trailing_annotation('Abstract（Times New Roman 三号加粗，居中）') == 'Abstract'
    assert _is_chapter_title_text('Abstract（Times New Roman 三号加粗，居中）') is True
    assert heading_title_key('Abstract（Times New Roman 三号加粗，居中）') == 'ABSTRACT'
    assert heading_title_key('Abstract') == 'ABSTRACT'
    # 干净文本行为不变（回归）
    assert heading_title_key('摘 要') == '摘要'
    assert heading_title_key('原创性声明') == '声明'


def test_appendix_descriptive_heading():
    """「附录 A 公式(3-5) 的 NP-hard 性证明（…批注…）」→ appendix_heading；句子形态拒绝。"""
    from earlyz.ir.analyzer import _back_heading_role
    r = _back_heading_role('附录 A 公式(3-5) 的 NP-hard 性证明（详细证明置于此处，正文从略）')
    assert r == 'appendix_heading', r
    assert _back_heading_role('附录A') == 'appendix_heading'
    assert _back_heading_role('附录说明材料') is None
    assert _back_heading_role('附录 A 是补充材料') is None


def test_break_key_strips_annotation_and_casefolds():
    """分页词表匹配键：注记剥离 + ASCII 大写（Abstract（…）↔ ABSTRACT）。"""
    from earlyz.actions.new_actions import _break_cands, _break_key
    assert _break_key('Abstract（Times New Roman 三号加粗，居中）') == 'ABSTRACT'
    assert _break_cands('摘□□要') == {'摘要'}
    assert '附录' in _break_cands('附录 A 公式(3-5) 的 NP-hard 性证明')


def test_section_break_abstract_annotated(tmp_path):
    """带注记的 Abstract 标题命中模板词表 → 补 pageBreakBefore。"""
    from earlyz.actions.new_actions import ensure_section_page_breaks
    p = _mk_docx(tmp_path / "ab.docx",
                 ["正文内容示例。", "Abstract（Times New Roman 三号加粗，居中）",
                  "English body text."])
    res = ensure_section_page_breaks(p, {"section_break_words": ["ABSTRACT"]})
    assert res["page_breaks_added"] >= 1, res
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    hit = False
    for para in root.iter(f"{W}p"):
        text = "".join(x.text or "" for x in para.iter(f"{W}t"))
        if text.strip().startswith("Abstract"):
            ppr = para.find(f"{W}pPr")
            hit = ppr is not None and ppr.find(f"{W}pageBreakBefore") is not None
    assert hit


# ── ⑥ 章标题按类另起页（2026-10-08；模板证据：样张「1□绪论」「结论」均带 PBB）──

def test_chapter_title_page_break_by_class(tmp_path):
    from earlyz.actions.new_actions import (ensure_section_page_breaks,
                                            verify_section_page_breaks)
    p = _mk_docx(tmp_path / "chap.docx", [
        "摘　要",
        "第 1 章 引言",
        "正文第一段内容。",
        "第 2 章 相关技术",
        "正文第二段。",
    ])
    res = ensure_section_page_breaks(p, {"section_break_words": ["摘要", "ABSTRACT"]})
    assert res["page_breaks_added"] >= 3, res   # 摘要 + 两章标题
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    pbb = {}
    for para in root.iter(f"{W}p"):
        t2 = "".join(x.text or "" for x in para.iter(f"{W}t")).strip()
        ppr = para.find(f"{W}pPr")
        pbb[t2] = ppr is not None and ppr.find(f"{W}pageBreakBefore") is not None
    assert pbb["第 1 章 引言"] and pbb["第 2 章 相关技术"]
    assert verify_section_page_breaks(p, {"section_break_words": ["摘要", "ABSTRACT"]}) is True
    res2 = ensure_section_page_breaks(p, {"section_break_words": ["摘要", "ABSTRACT"]})
    assert res2["page_breaks_added"] == 0       # 幂等


def test_chapter_break_skips_toc_and_long_text(tmp_path):
    from earlyz.actions.new_actions import ensure_section_page_breaks
    p = _mk_docx(tmp_path / "toc2.docx", [
        "摘　要",
        "第 2 章 相关技术…………5",
        "第 2 章介绍理论基础，第 3 章建立系统模型，第 4 章提出方法，这里是很长的正文段。",
    ])
    res = ensure_section_page_breaks(p, {"section_break_words": ["摘要"]})
    assert res["page_breaks_added"] == 1, res    # 仅摘要；目录点线与长正文段不补
