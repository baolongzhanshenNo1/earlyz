# -*- coding: utf-8 -*-
"""内容推断标题的「形态闸门」回归护栏 —— 2026-09-25 真机缺陷（张鑫佳报告 × 论文模板）。

缺陷：30 段正文句子被 `_is_numeric_heading` 判成 heading1 ——
「2. 基层司法工作者：包括海珠区司法局工作人员、街道司法所干警共8名，重点了解官方法律
咨询服务的供给情况；」这类**列表序号开头的正文**当时只受「≤80 字」一道闸约束（48 字 →
落网），而同日收紧过的中文序号判据 `_is_cn_numbered_heading`（≤40 字 + 尾部句读 + 目录尾）
漏同步 → 正文整段套上模板标题格式（18pt 加粗居中 + 段前分页 + 进大纲）→ 用户看到
「正文被改成一级标题」，Word 导航窗格与目录页码随之失真。

修法：两条路径共用 `_looks_like_heading_shape`（短 ≤40 + 无段内句读 + 无尾随句读），
模板侧 `_collect_samples` 走同一判据，两侧自洽。
"""
from __future__ import annotations

import zipfile

import pytest

from earlyz.ir.analyzer import (_is_cn_numbered_heading, _is_numeric_heading,
                                _looks_like_heading_shape, analyze_document)

# 真机跑出来的正文句子（必须判成 body）
_BODY_SENTENCES = [
    "2. 基层司法工作者：包括海珠区司法局工作人员、街道司法所干警共8名，重点了解官方法律咨询服务的供给情况；",
    "3. 实地观察法：对3个样本社区的法律咨询服务站点、宣传栏、服务窗口等进行实地考察，记录服务场地设施、服务流程、宣传推广等实际情况。",
    "1. 准备阶段：查阅海珠区司法局、民政局相关公开资料，明确调查范围和核心问题，设计问卷和访谈提纲并进行预调查（选取20名居民试填），根据反馈优化调查工具；",
    "3. 整理阶段：对回收的问卷进行录入，进行数据统计分析，对访谈记录和实地观察资料进行分类整理和质性分析。",
    "1. 服务供给与居民需求不匹配：服务时间、渠道、内容未能精准对接居民实际需求，线上服务渠道建设滞后，周末及晚间服务缺失；",
    "5. 社区矫正与法律咨询服务融合不足：未建立针对社区矫正对象的专项法律帮扶模式，法律咨询未能有效助力社区矫正对象顺利回归社会。",
]

# 真机里的真标题（必须仍是标题）—— 档位为 `_is_numeric_heading`/`_is_cn_numbered_heading` 的实测输出
_REAL_HEADINGS = [
    ("第1章  绪论", "heading1"),
    ("1.1 研究背景", "heading2"),
    ("1.3.1 国内研究现状", "heading3"),
    ("2. 法律咨询服务供给分析", "heading1"),
    ("4. 基层司法工作者与机构工作人员反馈", "heading1"),
    ("一、导言", "heading1"),
    ("（一）调查对象", "heading2"),
    ("1、调查方法", "heading3"),
]


# ── ① 形态判据本体 ────────────────────────────────────────────

def test_shape_gate_rejects_sentences():
    for t in _BODY_SENTENCES:
        assert not _looks_like_heading_shape(t), t[:20]


def test_shape_gate_accepts_phrases():
    for t, _ in _REAL_HEADINGS:
        assert _looks_like_heading_shape(t), t


def test_shape_gate_edges():
    assert not _looks_like_heading_shape("")
    assert not _looks_like_heading_shape("   ")
    assert not _looks_like_heading_shape("标题" + "长" * 40)      # 超 40 字
    assert not _looks_like_heading_shape("调查方法：问卷调查")     # 段内冒号
    assert not _looks_like_heading_shape("调查方法：")            # 尾随冒号
    assert not _looks_like_heading_shape("优化供给，提升精准度")   # 段内逗号
    # 纯序号段与模板说明行不得被本闸门否（回归：曾把「第一章」判掉，
    # 致 has_heading=False → 前置角色机器不启动 → 正文段被吞成 authors）
    assert _looks_like_heading_shape("第一章")
    assert _looks_like_heading_shape("1.")
    assert _looks_like_heading_shape("1 引言（一级标题：黑体五号）")  # 尾部括号标注


# ── ② 数字序号路径（缺陷本体）──────────────────────────────────

@pytest.mark.parametrize("text", _BODY_SENTENCES)
def test_numeric_heading_rejects_body_sentences(text):
    assert _is_numeric_heading(text) is None


@pytest.mark.parametrize("text,level", _REAL_HEADINGS)
def test_numeric_heading_keeps_real_headings(text, level):
    got = _is_numeric_heading(text) or _is_cn_numbered_heading(text)
    assert got == level


def test_toc_entry_still_excluded():
    assert _is_numeric_heading("1.1 研究背景1") is None
    assert _is_numeric_heading("二、调查对象与方法2") is None


# ── ③ 中文序号路径（与数字路径同闸门）─────────────────────────

@pytest.mark.parametrize("text", [
    "一、调查背景：本次调查以海珠区3个社区为样本，覆盖不同人群；",
    "（一）本项目旨在摸清居民法律需求与服务供给之间的错配情况，",
])
def test_cn_numbered_heading_rejects_body_sentences(text):
    assert _is_cn_numbered_heading(text) is None


# ── ④ 文档级：角色确实落在正确的段上 ─────────────────────────

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_STYLES = (_DECL + f'<w:styles {_WNS}>'
           '<w:style w:type="paragraph" w:styleId="h1">'
           '<w:name w:val="heading 1"/></w:style></w:styles>')


def _p(text=""):
    if not text:
        return "<w:p/>"
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _mk(tmp_path, name, texts):
    doc = (_DECL + f"<w:document {_WNS}><w:body>"
           + "".join(_p(t) for t in texts) + "<w:sectPr/></w:body></w:document>")
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _STYLES.encode("utf-8"))
    return str(path)


def test_analyzer_roles_on_report_shapes(tmp_path):
    """文档级：整段正文句（含冒号、逗号、分号）不得被抬成标题。"""
    src = _mk(tmp_path, "report_shapes.docx", [
        "关于广州海珠区社区法律咨询服务现状调查报告",
        "二、调查对象与方法",
        "（一）调查对象",
        _BODY_SENTENCES[0],
        _BODY_SENTENCES[2],
        "2. 法律咨询服务供给分析",
    ])
    roles = [p.semantic_role for p in analyze_document(src).paragraphs]
    assert roles[3] == "body", _BODY_SENTENCES[0][:20]
    assert roles[4] == "body", _BODY_SENTENCES[2][:20]
    assert roles[1] == "heading1"
    assert roles[2] == "heading2"
    assert roles[5].startswith("heading")
