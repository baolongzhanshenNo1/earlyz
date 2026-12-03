# -*- coding: utf-8 -*-
"""机制审计批次回归（2026-09-25）：角色判据 / 目录区终止 / 取值层质量 / 护拦统一。

三批修复的机制口径：
- 批1 取值层 + 边界：模板侧样本不得被空段/说明行/封面大字号污染；弱判据（样式
  推断的 heading）不足以当封面锚点，须有「章节式文本」证据。
- 批2 护拦统一：非 role 定位的全量遍历动作也要跳过封面段，且 verifier 同条件
  （只改动作不改 verifier → 硬错误 failed: verifier returned False）。
- 批3 覆盖：报告类文档的「一、（一）」序号标题要有标题角色，纯报告首页题名要
  拿到 article_title，静态目录区不得吞掉后面的真标题。
"""
import inspect
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "api"))

from lxml import etree as LET  # noqa: E402
from earlyz.actions import new_actions as NA  # noqa: E402
from earlyz.ir.analyzer import analyze_document  # noqa: E402
from earlyz.spec.decompiler import _collect_samples, find_cover_end  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XMLNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _para(text, sz=None, jc=None, pstyle=None):
    ppr = ""
    if jc or pstyle:
        ppr = "<w:pPr>"
        if pstyle:
            ppr += f'<w:pStyle w:val="{pstyle}"/>'
        if jc:
            ppr += f'<w:jc w:val="{jc}"/>'
        ppr += "</w:pPr>"
    if not text:
        return f"<w:p>{ppr}</w:p>"
    rpr = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz else ""
    return f"<w:p>{ppr}<w:r>{rpr}<w:t>{text}</w:t></w:r></w:p>"


def _mk_docx(tmp_path, paras, name="doc.docx", styles=None):
    doc = (_DECL + f"<w:document {_XMLNS}><w:body>"
           + "".join(paras) + "<w:sectPr/></w:body></w:document>")
    st = styles or (
        _DECL + f'<w:styles {_XMLNS}>'
        '<w:style w:type="paragraph" w:styleId="2"><w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="3"><w:name w:val="heading 2"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="7"><w:name w:val="toc 1"/></w:style>'
        "</w:styles>"
    )
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", st)
    return path


def _roles(path):
    ir = analyze_document(str(path))
    return {p.text.strip(): p.semantic_role
            for p in ir.paragraphs if (p.text or "").strip()}


# ── ① 中文序号标题（报告/公文形态） ──────────────────────────────

def test_cn_numbered_headings_get_heading_roles(tmp_path):
    p = _mk_docx(tmp_path, [
        _para("关于社区法律咨询服务现状的调查报告", sz=44, jc="center"),
        _para("一、调查背景与目的"),
        _para("（一）调查对象"),
        _para("1、调查方法"),
        _para("① 补充说明"),
        _para("本次调查走访了若干社区。"),
    ])
    r = _roles(p)
    assert r["一、调查背景与目的"] == "heading1"
    assert r["（一）调查对象"] == "heading2"
    assert r["1、调查方法"] == "heading3"
    assert r["① 补充说明"] == "heading3"
    assert r["本次调查走访了若干社区。"] == "body"


def test_cn_numbered_sentence_and_long_line_stay_body(tmp_path):
    """带句读的长句不得被判成标题（正文句子防误伤）。"""
    long_line = "一、" + "本次调查走访了社区服务中心并与多位居民进行座谈记录了问题若干条并汇总成册归档留存待查"
    assert len(long_line) > 40
    p = _mk_docx(tmp_path, [
        _para("关于社区法律咨询服务现状的调查报告", sz=44, jc="center"),
        _para("一、调查结论如下。"),
        _para(long_line),
        _para("本次调查走访了若干社区。"),
    ])
    r = _roles(p)
    assert r["一、调查结论如下。"] == "body"
    assert r[long_line] == "body"


# ── ② 无封面报告：首页题名 → article_title ──────────────────────

def test_coverless_report_title_gets_article_title(tmp_path):
    p = _mk_docx(tmp_path, [
        _para("关于社区法律咨询服务现状的调查报告", sz=44, jc="center"),
        _para("一、调查背景与目的"),
        _para("本次调查走访了若干社区。"),
    ])
    assert _roles(p)["关于社区法律咨询服务现状的调查报告"] == "article_title"


def test_report_with_abstract_keeps_title_role(tmp_path):
    p = _mk_docx(tmp_path, [
        _para("关于社区法律咨询服务现状的调查报告", sz=44, jc="center"),
        _para("摘  要", sz=36, jc="center"),
        _para("本文围绕社区法律咨询服务展开调查。"),
        _para("关键词：社区；法律服务"),
    ])
    r = _roles(p)
    assert r["关于社区法律咨询服务现状的调查报告"] == "article_title"
    assert r["摘  要"] == "heading1"


# ── ③ 目录区终止：不吞真标题/正文 ───────────────────────────────

def test_toc_region_does_not_swallow_following_heading_and_body(tmp_path):
    p = _mk_docx(tmp_path, [
        _para("关于社区法律咨询服务现状的调查报告", sz=44, jc="center"),
        _para("目  录", pstyle="2"),
        _para("一、调查背景与目的1", pstyle="7"),
        _para("二、调查结果2", pstyle="7"),
        _para("一、调查背景与目的", pstyle="2"),
        _para("本次调查走访了若干社区。"),
    ])
    r = _roles(p)
    assert r["一、调查背景与目的1"] == "toc_entry"
    assert r["二、调查结果2"] == "toc_entry"
    assert r["一、调查背景与目的"] == "heading1", "目录区吞掉了真标题"
    assert r["本次调查走访了若干社区。"] == "body", "目录区吞掉了正文"


# ── 批1：弱判据不压边界（封面内样式残留） ───────────────────────

def test_cover_end_requires_chapterish_text_for_heading_role(tmp_path):
    """封面内被判 heading 的段（校名/题名残留标题样式）不作锚点。"""
    p = _mk_docx(tmp_path, [
        _para("广东司法警官职业学院", pstyle="2"),
        _para("关于社区法律咨询服务现状调查报告", sz=44),
        _para("目  录", pstyle="2"),
        _para("一、导言"),
    ])
    assert find_cover_end(analyze_document(str(p))) == 2


def test_cover_end_positive_control_statement_page(tmp_path):
    """正向对照：「学位论文原创性声明」仍作锚点（词表证据在场）。"""
    p = _mk_docx(tmp_path, [
        _para("广东司法警官职业学院"),
        _para("学位论文原创性声明", pstyle="2"),
        _para("本人郑重声明：所呈交的学位论文是本人在导师指导下进行的研究工作。"),
    ])
    assert find_cover_end(analyze_document(str(p))) == 1


# ── 批1：模板侧取值层 —— 空段/说明行不得污染样本 ─────────────────

def test_template_samples_skip_empty_heading_and_instruction_lines(tmp_path):
    p = _mk_docx(tmp_path, [
        _para("", pstyle="2"),                       # 空段残留 heading 样式
        _para("封面示例：", sz=24),                   # 模板说明行（12pt 批注格式）
        _para("第1章 绪论", pstyle="2"),              # 真章标题 → 封面区终点
        _para("这是正文段落，用来提供正文样本。", sz=24),
        _para("另一段正文内容，用于统计取值。", sz=24),
    ])
    ir = analyze_document(str(p))
    samples, cover_end, _, _ = _collect_samples(ir)
    assert cover_end != 0, "空段 heading 样式把模板封面边界压成了 0"
    assert not samples.get("article_title"), \
        "模板说明行「封面示例：」被采成了 article_title 规则"


# ── 批2：护拦统一（ensure_heading_outline + verifier 同条件） ───

def _mk_outline_docx(tmp_path):
    return _mk_docx(tmp_path, [
        _para("广东司法警官职业学院", pstyle="2"),      # 封面（样式残留，role=heading1）
        _para("目  录", pstyle="2"),
        _para("一、导言", pstyle="2"),                 # 正文标题（应补 outlineLvl）
        _para("本次调查走访了若干社区。"),
    ], name="outline.docx")


def test_heading_outline_skips_cover_and_keeps_body(tmp_path):
    path = _mk_outline_docx(tmp_path)
    NA.ensure_heading_outline(path, {})
    root = LET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    paras = {NA._text_of(p).strip(): p for p in root.find(f"{W}body").iter(f"{W}p")}
    cover = paras["广东司法警官职业学院"]
    assert cover.find(f"{W}pPr/{W}outlineLvl") is None, "封面段落被写入 outlineLvl（会进目录）"
    body_h = paras["一、导言"]
    lvl = body_h.find(f"{W}pPr/{W}outlineLvl")
    assert lvl is not None and lvl.get(f"{W}val") == "0", "正文标题未补 outlineLvl"
    assert NA.verify_heading_outline(path, {}) is True, "verifier 与动作不同条件"


def test_toc_levels_2_3_get_template_values(tmp_path):
    """模板 toc2/toc3 取值必须落到 TOC2/TOC3 样式（此前只应用 toc1）。"""
    styles = (_DECL + f'<w:styles {_XMLNS}>'
              + "".join(f'<w:style w:type="paragraph" w:styleId="{s}">'
                        f'<w:name w:val="{s}"/><w:pPr/></w:style>'
                        for s in ("TOC1", "TOC2", "TOC3"))
              + "</w:styles>")
    p = _mk_docx(tmp_path, [_para("目  录", pstyle="2"), _para("一、导言")],
                 name="tocstyles.docx", styles=styles)
    NA.ensure_toc_tab_stops(p, {"toc": {
        "1": {"font_east_asia": "黑体", "font_size_pt": 14.0},
        "2": {"font_east_asia": "宋体", "font_size_pt": 12.0},
        "3": {"font_east_asia": "宋体", "font_size_pt": 12.0}}})
    root = LET.fromstring(zipfile.ZipFile(p).read("word/styles.xml"))
    got = {}
    for st in root.iter(f"{W}style"):
        rpr = st.find(f"{W}rPr")
        if rpr is None:
            continue
        rf, sz = rpr.find(f"{W}rFonts"), rpr.find(f"{W}sz")
        got[st.get(f"{W}styleId")] = (
            rf.get(f"{W}eastAsia") if rf is not None else None,
            sz.get(f"{W}val") if sz is not None else None)
    assert got.get("TOC1") == ("黑体", "28"), got
    assert got.get("TOC2") == ("宋体", "24"), got
    assert got.get("TOC3") == ("宋体", "24"), got


from earlyz.spec.structure import _extract_footnote_format  # noqa: E402


def _mk_fn_docx(tmp_path, name, notes):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", _DECL + f"<w:document {_XMLNS}><w:body>"
                   + _para("正文段落，含脚注引用。") + "<w:sectPr/></w:body></w:document>")
        if notes:
            z.writestr("word/footnotes.xml", notes)
    return path


_FN_PROPS_XML = ('<w:rPr><w:rFonts w:eastAsia="宋体" w:ascii="Times New Roman"/>'
                 '<w:sz w:val="18"/></w:rPr>')

_TEMPLATE_NOTES = (_DECL + f'<w:footnotes {_XMLNS}>'
                   '<w:footnote w:type="separator" w:id="-1"><w:p><w:r>'
                   '<w:rPr><w:sz w:val="20"/></w:rPr><w:t>分隔符</w:t></w:r></w:p></w:footnote>'
                   '<w:footnote w:id="1"><w:p>'
                   '<w:pPr><w:spacing w:line="240" w:lineRule="auto"/></w:pPr>'
                   f'<w:r>{_FN_PROPS_XML}<w:t>一条模板脚注。</w:t></w:r>'
                   "</w:p></w:footnote></w:footnotes>")

_TARGET_NOTES = (_DECL + f'<w:footnotes {_XMLNS}>'
                 '<w:footnote w:type="separator" w:id="-1"><w:p><w:r>'
                 '<w:t>分隔符</w:t></w:r></w:p></w:footnote>'
                 '<w:footnote w:id="1"><w:p><w:r><w:t>目标文档脚注。</w:t></w:r></w:p>'
                 "</w:footnote></w:footnotes>")


def test_footnote_format_extracted_from_template(tmp_path):
    """模板脚注素材 → structure["footnote"] 取值（跳过分隔符段）。"""
    tpl = _mk_fn_docx(tmp_path, "tpl.docx", _TEMPLATE_NOTES)
    cfg = _extract_footnote_format(tpl)
    assert cfg.get("footnote", {}).get("font_east_asia") == "宋体"
    assert cfg.get("footnote", {}).get("font_size_pt") == 9.0
    assert cfg.get("footnote", {}).get("line") == 240


def test_footnote_action_applies_and_verifies(tmp_path):
    """动作把模板取值写到目标脚注段；分隔符段不动；verifier 同条件为真。"""
    tpl = _mk_fn_docx(tmp_path, "tpl2.docx", _TEMPLATE_NOTES)
    cfg = _extract_footnote_format(tpl)
    tgt = _mk_fn_docx(tmp_path, "tgt.docx", _TARGET_NOTES)
    res = NA.format_footnotes(tgt, {"footnote": cfg})
    assert res["changed"] is True
    root = LET.fromstring(zipfile.ZipFile(tgt).read("word/footnotes.xml"))
    notes = {n.get(f"{W}id"): n for n in root.iter(f"{W}footnote")}
    real = notes["1"].find(f"{W}p/{W}r")
    assert real.find(f"{W}rPr/{W}sz").get(f"{W}val") == "18"
    assert real.find(f"{W}rPr/{W}rFonts").get(f"{W}eastAsia") == "宋体"
    sp = notes["1"].find(f"{W}p/{W}pPr/{W}spacing")
    assert sp.get(f"{W}line") == "240" and sp.get(f"{W}lineRule") == "auto"
    assert notes["-1"].find(f"{W}p/{W}r/{W}rPr") is None, "分隔符段被改了"
    assert NA.verify_footnotes(tgt, {"footnote": cfg}) is True


def test_footnote_action_skips_without_template_material(tmp_path):
    """模板无脚注素材（西安理工模板即是）→ 不猜值、不落地、整体跳过。"""
    tgt = _mk_fn_docx(tmp_path, "tgt2.docx", _TARGET_NOTES)
    res = NA.format_footnotes(tgt, {"footnote": {}})
    assert res["changed"] is False
    assert NA.verify_footnotes(tgt, {"footnote": {}}) is True
    root = LET.fromstring(zipfile.ZipFile(tgt).read("word/footnotes.xml"))
    real = [n for n in root.iter(f"{W}footnote")
            if n.get(f"{W}id") == "1"][0].find(f"{W}p/{W}r")
    assert real.find(f"{W}rPr") is None, "无素材时脚注被写了取值"


def test_action_verifier_pairs_share_cover_guard():
    """静态护栏：已加封面守卫的动作，其 verifier 必须同谓词（防将来漂移）。"""
    pairs = [("ensure_heading_outline", "verify_heading_outline"),
             ("format_caption_fonts", "verify_caption_fonts"),
             ("format_caption_numbers", "verify_caption_numbers"),
             ("normalize_table_caption_block", "verify_table_caption_block"),
             ("format_toc_entries", "verify_toc_entries")]
    for act, ver in pairs:
        a_src = inspect.getsource(getattr(NA, act))
        v_src = inspect.getsource(getattr(NA, ver))
        assert "_cover_paragraphs" in a_src, f"{act} 缺封面守卫"
        assert "_cover_paragraphs" in v_src, f"{ver} 与动作不同条件（会报 verifier False）"
