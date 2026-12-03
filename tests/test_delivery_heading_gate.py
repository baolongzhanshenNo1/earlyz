# -*- coding: utf-8 -*-
"""标题形态门（delivery 层 3.6）回归 —— 2026-09-26 用户「识别层得加强一下」。

真机背景：识别层把 30 段序号开头的正文句判成 heading1，模板标题取值下发
（18pt + outlineLvl + 段前分页）→ 导航/目录层级失真，而既有门禁全部报成功。
本层只看**产物格式证据**（大纲级别 / 居中大字号）+ 文本形态是否自相矛盾，
与识别判据独立 —— 识别层将来再松，出海前也会被拦。

对照实验要求（与封面保全门同规格）：
  · 干净产物 → 0 报错（不误杀含「，」「：」的真标题、目录条目、图题）
  · 注入污染（正文句挂大纲级别 / 居中大字号）→ 报错
"""
from __future__ import annotations

import zipfile

from earlyz.validation.delivery import _heading_shape_errors

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

# 真机产物里的两段（必须被判为句子形态）
_BODY_SENT = "2. 基层司法工作者：包括海珠区司法局工作人员、街道司法所干警共8名，重点了解官方法律咨询服务的供给情况；"
_BODY_SENT2 = "3. 实地观察法：对3个样本社区的法律咨询服务站点、宣传栏、服务窗口等进行实地考察，记录实际情况。"


def _p(text="", *, outline=None, jc=None, sz=None, instr=None) -> str:
    ppr = "<w:pPr>"
    if outline is not None:
        ppr += f'<w:outlineLvl w:val="{outline}"/>'
    if jc:
        ppr += f'<w:jc w:val="{jc}"/>'
    ppr += "</w:pPr>"
    runs = ""
    if instr:
        runs += f'<w:r><w:instrText xml:space="preserve"> {instr} </w:instrText></w:r>'
    if text:
        rpr = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz else ""
        runs += f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'
    return f"<w:p>{ppr}{runs}</w:p>"


def _mk(path, paras):
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + "".join(paras)
           + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return str(path)


def test_clean_product_has_no_error(tmp_path):
    p = _mk(tmp_path / "clean.docx", [
        _p("第一章 绪论", outline=0, jc="center"),
        _p("（二）优化服务供给模式，提升服务精准度", outline=1),   # 真标题：含「，」不判
        _p("一、研究背景：理论基础", outline=0),                 # 真标题：含「：」不判
        _p("1.1 研究背景", outline=1),
        _p("图 3-1 系统架构图（数据来源：作者整理）", jc="center", sz=21),  # 图题不判（无「。；」）
        _p("正文段落。这里是一句很长的正文，用来确认不会误判。"),
        _p("第一章 绪论1", outline=0, instr="PAGEREF _Toc1 \\h"),   # 目录条目豁免
    ])
    assert _heading_shape_errors(p) == []


def test_sporadic_hits_are_downgraded_not_blocking(tmp_path):
    """零星命中只提示不拦截（2026-10-26 真实场景口径）。

    该门目标是抓「识别层批量把正文句刷成标题」（30 段级），单段/两段多半是
    封面说明行、摘要里居中 14~16pt 的句子 —— 拦截会把整篇交付拖死。
    """
    p = _mk(tmp_path / "dirty.docx", [
        _p("一、导言", outline=0),
        _p(_BODY_SENT, outline=0, jc="center", sz=36),          # 污染：正文句挂大纲
        _p(_BODY_SENT2, outline=2, sz=28),
    ])
    warns: list[str] = []
    errs = _heading_shape_errors(p, warns)
    assert errs == []
    assert len(warns) == 2 and all("已降级" in w for w in warns)


def test_mass_promotion_is_still_blocked(tmp_path):
    """≥3 段命中 = 系统性误升，仍判硬错误。"""
    p = _mk(tmp_path / "mass.docx", [_p(f"{i}、正文句子，长度足够触发判定；", outline=0, sz=32)
                                     for i in range(1, 5)])
    errs = _heading_shape_errors(p)
    assert len(errs) >= 3 and all("heading shape" in e for e in errs)


def test_body_sentence_center_big_without_outline_is_flagged(tmp_path):
    """轴 B：没有大纲级别，但被套成居中 + 18pt —— 与轴 A 合并计数后仍拦。"""
    sent = "这是一整段被错误套成居中大字号正文，长度必须超过三十个字符才会触发轴 B 的判定条件。"
    p = _mk(tmp_path / "dirty2.docx", [_p(sent, jc="center", sz=36) for _ in range(3)])
    errs = _heading_shape_errors(p)
    assert len(errs) >= 3 and "18pt" in errs[0]


def test_missing_part_is_tolerated(tmp_path):
    """部件缺失/无法解析 → 返回空（保守降级，不阻断交付）。"""
    bad = tmp_path / "notzip.docx"
    bad.write_text("not a zip", encoding="utf-8")
    assert _heading_shape_errors(str(bad)) == []
