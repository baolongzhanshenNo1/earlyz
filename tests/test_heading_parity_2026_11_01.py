"""同文标题对齐（2026-11-01）：模板对同一段文字怎么排，产物照抄。

背景：标题规则按级取众数，模板同级本来不一致时必然错一半（浙江政采 55 个标题段：公告区
居中、格式区两端对齐；勘察合同 11pt vs 12pt）。模板对**同一段文字**已经给了排法，照抄。

取值口径必须与评分器一致：**run 直接格式 > 段落直接格式 > 样式链**（不能拿段落标记
pPr/rPr 当兜底——勘察合同的 12pt 写在样式链里，段落标记是 11pt，抄错就还是失败）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.heading_parity import _para_props, align_headings_to_template

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_CT = (_DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
       'officedocument.wordprocessingml.document.main+xml"/></Types>')

_STYLES = (_DECL + f"<w:styles {_NS}>"
           '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
           '<w:name w:val="Normal"/></w:style>'
           '<w:style w:type="paragraph" w:styleId="BodyText">'
           '<w:name w:val="Body Text"/><w:basedOn w:val="Normal"/>'
           '<w:rPr><w:sz w:val="24"/></w:rPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Heading1">'
           '<w:name w:val="Heading 1"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:jc w:val="center"/></w:pPr>'
           '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style></w:styles>')


def _p(text, sz=None, bold=False, jc=None, style=None):
    ppr = ""
    inner = ""
    if style:
        inner += f'<w:pStyle w:val="{style}"/>'
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    if inner:
        ppr = f"<w:pPr>{inner}</w:pPr>"
    rpr = ""
    if sz or bold:
        rpr = "<w:rPr>" + ("<w:b/>" if bold else "") + (
            f'<w:sz w:val="{int(round(sz * 2))}"/>' if sz else "") + "</w:rPr>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _mk(path: Path, paras) -> Path:
    doc = _DECL + f"<w:document {_NS}><w:body>{''.join(paras)}<w:sectPr/></w:body></w:document>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _STYLES.encode("utf-8"))
    return path


def _find(path: Path, text: str):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for p in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in p.iter(f"{W}t"))
        if t.strip() == text:
            return p
    return None


_BODY = "正文参考段落，提供正文字号与行距的参照。"


def test_copies_alignment_and_size_from_template(tmp_path):
    tpl = _mk(tmp_path / "tpl.docx", [
        _p("一、项目基本情况", sz=14, bold=True, jc="center"),
        _p(_BODY, sz=12),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p("一、项目基本情况", sz=11),
        _p(_BODY, sz=12),
    ])
    info = align_headings_to_template(tgt, tpl)
    assert info.get("applied", 0) >= 1, info
    p = _find(tgt, "一、项目基本情况")
    jc = p.find(f"{W}pPr/{W}jc")
    sz = p.find(f".//{W}sz")
    assert jc is not None and jc.get(f"{W}val") == "center"
    assert sz is not None and sz.get(f"{W}val") == "28"


def test_prefers_marked_occurrence_over_toc_entry(tmp_path):
    """模板里同名的两处（目录条目小字 / 真标题段）——取排成标题样子的那处。"""
    tpl = _mk(tmp_path / "tpl2.docx", [
        _p("一、项目基本情况", sz=10.5),                       # 目录条目样式
        _p("一、项目基本情况", sz=14, bold=True, jc="center"),  # 真标题
        _p(_BODY, sz=12),
    ])
    tgt = _mk(tmp_path / "tgt2.docx", [_p("一、项目基本情况", sz=11), _p(_BODY, sz=12)])
    align_headings_to_template(tgt, tpl)
    sz = _find(tgt, "一、项目基本情况").find(f".//{W}sz")
    assert sz.get(f"{W}val") == "28", "应抄真标题的 14pt，而不是目录条目的 10.5pt"


def test_style_chain_fallback_when_runs_have_no_size(tmp_path):
    """模板标题的字号写在样式链里（run 没写）时也要取到。"""
    tpl = _mk(tmp_path / "tpl3.docx", [
        _p("一、项目基本情况", style="BodyText", jc="center"),   # 样式里 sz=24 → 12pt
        _p(_BODY, sz=12),
    ])
    tgt = _mk(tmp_path / "tgt3.docx", [_p("一、项目基本情况", sz=11), _p(_BODY, sz=12)])
    align_headings_to_template(tgt, tpl)
    sz = _find(tgt, "一、项目基本情况").find(f".//{W}sz")
    assert sz is not None and sz.get(f"{W}val") == "24", sz is not None and sz.get(f"{W}val")


def test_non_heading_paragraphs_untouched(tmp_path):
    tpl = _mk(tmp_path / "tpl4.docx", [_p("一、项目基本情况", sz=14, bold=True, jc="center"),
                                      _p(_BODY, sz=12)])
    tgt = _mk(tmp_path / "tgt4.docx", [_p("一、项目基本情况", sz=11), _p(_BODY, sz=12)])
    before = etree.tostring(_find(tgt, _BODY))
    align_headings_to_template(tgt, tpl)
    after = etree.tostring(_find(tgt, _BODY))
    assert before == after


def test_para_props_run_beats_style_chain(tmp_path):
    """run 上写的字号优先于样式链（评分器 sz_eff 同口径）。"""
    tpl = _mk(tmp_path / "tpl5.docx", [_p("一、项目基本情况", sz=16, style="BodyText"),
                                      _p(_BODY, sz=12)])
    with zipfile.ZipFile(tpl) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    p = next(x for x in root.iter(f"{W}p")
             if "".join(t.text or "" for t in x.iter(f"{W}t")).startswith("一、"))
    props = _para_props(p, {"BodyText": {"font_size_pt": 12.0}}, {})
    assert props["size"] == 16.0


def test_text_pass_formats_semantic_heading_not_classified(tmp_path):
    """模板侧是标题、产物侧没被判成标题的段（摘要/ABSTRACT/参考文献）也要照抄。

    实测来源：北京大学博士「摘要」未加粗、Springer LNCS「References」字号 10≠12。
    """
    tpl = _mk(tmp_path / "tpl6.docx", [
        _p("摘　要", sz=16, bold=True, jc="center"),
        _p(_BODY, sz=12),
    ])
    tgt = _mk(tmp_path / "tgt6.docx", [
        _p("摘　要", sz=12),          # 产物侧只是普通段（未被判成 heading）
        _p(_BODY, sz=12),
    ])
    info = align_headings_to_template(tgt, tpl)
    assert info.get("roles", {}).get("text_only", 0) >= 1, info
    p = _find(tgt, "摘　要")
    sz = p.find(f".//{W}sz")
    assert sz is not None and sz.get(f"{W}val") == "32"


def test_text_pass_skips_toc_styled_paragraphs(tmp_path):
    """目录条目（pStyle 以 TOC 开头）不许被当成标题改格式。"""
    tpl = _mk(tmp_path / "tpl7.docx", [_p("摘　要", sz=16, bold=True, jc="center"),
                                       _p(_BODY, sz=12)])
    tgt = _mk(tmp_path / "tgt7.docx", [
        _p("摘　要", sz=10.5, style="TOC1"),
        _p(_BODY, sz=12),
    ])
    before = etree.tostring(_find(tgt, "摘　要"))
    align_headings_to_template(tgt, tpl)
    assert etree.tostring(_find(tgt, "摘　要")) == before
