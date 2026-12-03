# -*- coding: utf-8 -*-
"""前置角色「形态证据」单测 —— 2026-09-25 审计发现 2 的回归护栏。

真机缺陷：封面版式下相位机器漂移——「毕业设计（论文）」被当题名后，真题名
被判 `authors` → 套模板「作者」取值（26pt 居中加粗），日期被判 `authors_en`
→ 10.5pt；模板侧同源：「（1号宋体居中）」这类说明行被采成样本，题名落在
`authors_en` 且取值 = 说明行字号。修法=作者行必须有「名字列表/作者标签」
证据（目标侧归位 + 模板侧形态核对），题名靠说明行的「标题」提示反向路由。
"""
from __future__ import annotations

import zipfile

from earlyz.ir.analyzer import (_is_authorish_line, _looks_like_cover_title,
                                analyze_document)

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_STYLES = (_DECL + f'<w:styles {_WNS}>'
           '<w:style w:type="paragraph" w:styleId="h1">'
           '<w:name w:val="heading 1"/></w:style></w:styles>')


def _p(text="", *, jc=None, sz=None, style=None, bold=False):
    ppr = ""
    if jc or sz or style or bold:
        ppr = "<w:pPr>"
        if style:
            ppr += f'<w:pStyle w:val="{style}"/>'
        if jc:
            ppr += f'<w:jc w:val="{jc}"/>'
        ppr += "</w:pPr>"
    if not text:
        return f"<w:p>{ppr}</w:p>"
    rpr = ""
    if sz or bold:
        rpr = "<w:rPr>" + (f'<w:sz w:val="{sz}"/>' if sz else "")
        rpr += "<w:b/>" if bold else ""
        rpr += "</w:rPr>"
    return f"<w:p>{ppr}<w:r>{rpr}<w:t>{text}</w:t></w:r></w:p>"


def _mk(tmp_path, name, paras):
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + "".join(paras)
           + "<w:sectPr/></w:body></w:document>")
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _STYLES.encode("utf-8"))
    return str(path)


# ── ① 形态判据 ──────────────────────────────────────────────────

def test_authorish_line_shapes():
    assert _is_authorish_line("张三")
    assert _is_authorish_line("张小明")
    assert _is_authorish_line("张三 李四 王五")
    assert _is_authorish_line("作者名1) 作者名2),3)")
    assert _is_authorish_line("张 三1)  李 四2)")       # 拆字名 + 脚注序号
    assert _is_authorish_line("ZHANG San, LI Si")      # 拼音作者行
    assert _is_authorish_line("姓    名：张小明")        # 标签
    assert _is_authorish_line("John Smith, Jane Doe")
    # 非作者行
    assert not _is_authorish_line("护肤产品电商管理系统设计与实现分析")
    assert not _is_authorish_line("毕业设计（论文）")
    assert not _is_authorish_line("郑 重 声 明")
    assert not _is_authorish_line("二○二四年五月")
    assert not _is_authorish_line("Application of Altera DDR IP Core")


def test_cover_title_shape():
    assert _looks_like_cover_title("护肤产品电商管理系统设计与实现分析")
    assert not _looks_like_cover_title("二○二四年五月")
    assert not _looks_like_cover_title("学 生 学 号：20260000001")
    assert not _looks_like_cover_title("（2号黑体加粗居中，标题行间距为32磅）")
    assert not _looks_like_cover_title("封面示例：")
    assert not _looks_like_cover_title("郑 重 声 明")     # 拆字行不当题名
    assert not _looks_like_cover_title("张 三  李 四")
    assert not _looks_like_cover_title("本文围绕电商管理系统的设计与实现展开论述。")


# ── ② 目标侧：封面题名/日期不再被套「作者」取值 ─────────────────

def test_cover_title_not_assigned_authors(tmp_path):
    p = _mk(tmp_path, "cover.docx", [
        _p("毕业设计（论文）", jc="center", sz=52, bold=True),
        _p("护肤产品电商管理系统设计与实现分析", jc="center", sz=44, bold=True),
        _p("二○二四年五月", jc="center"),
        _p("学 生 姓 名：张小明", jc="center", sz=30),
        _p("第一章 绪论", style="h1", jc="center", sz=32),
        _p("本文围绕电商管理系统的设计与实现展开论述，首先分析现状与问题。"),
    ])
    roles = {p.text.strip(): p.semantic_role
             for p in analyze_document(p).paragraphs if (p.text or "").strip()}
    # 封面头行（「毕业设计（论文）」）不是题名：不参与题名取值（保持原稿）
    assert roles["毕业设计（论文）"] == "body"
    assert roles["护肤产品电商管理系统设计与实现分析"] == "article_title"
    assert roles["二○二四年五月"] == "body"          # 日期不套作者取值
    assert roles["学 生 姓 名：张小明"] == "body"     # 标签行保持原稿
    assert "authors" not in roles.values()
    assert "authors_en" not in roles.values()


def test_real_author_line_still_gets_authors(tmp_path):
    """真作者行（名字列表）不被误伤。"""
    p = _mk(tmp_path, "journal.docx", [
        _p("基于深度学习的社区法律服务系统设计", jc="center", sz=42, bold=True),
        _p("张三 李四 王五", jc="center", sz=24),
        _p("XX大学法学院", jc="center", sz=21),
        _p("第一章 绪论", style="h1", jc="center", sz=32),
        _p("本文围绕社区法律服务系统的设计与实现展开论述，首先分析现状。"),
    ])
    roles = {p.text.strip(): p.semantic_role
             for p in analyze_document(p).paragraphs if (p.text or "").strip()}
    assert roles["张三 李四 王五"] == "authors"


# ── ③ 模板侧：说明行不入样本池 + 反向路由出题名取值 ─────────────

def _decompile(path):
    from earlyz.spec.decompiler import decompile_template
    return decompile_template(path)


def _rule(spec, role):
    for r in spec.rules:
        if (r.selector or {}).get("semantic_role") == role:
            return r.expected
    return None


def test_template_annotation_routes_title_and_is_not_sampled(tmp_path):
    p = _mk(tmp_path, "tpl.docx", [
        _p("封面示例： ", sz=24),
        _p("毕业设计（论文）", jc="center", sz=52, bold=True),
        _p("（1号宋体居中）", jc="center", sz=21),
        _p("护肤产品电商管理系统设计与实现分析", jc="center", sz=44, bold=True),
        _p("（2号黑体加粗居中，标题行间距为32磅）", jc="center", sz=21),
        _p("第一章 绪论", style="h1", jc="center", sz=32),
        _p("本文围绕电商管理系统的设计与实现展开论述，首先分析现状与问题。"),
    ])
    from earlyz.spec.decompiler import _collect_samples
    samples = _collect_samples(analyze_document(p))[0]
    title_props = [(s.get("font_size_pt"), s.get("jc")) for s in
                   (samples.get("article_title") or [])]
    # 真题名（22pt 居中）被采成题名取值
    assert (22.0, "center") in title_props, title_props
    # 说明行不入样本池（它的 10.5pt 不许成为题名取值的一部分）
    assert all(sz == 22.0 for sz, _ in title_props), title_props
    # 封面头行/说明行不得成为「作者」样本（26pt 居中加粗曾被采成作者取值）
    for s in (samples.get("authors") or []) + (samples.get("authors_en") or []):
        assert s.get("font_size_pt") != 26.0, samples
