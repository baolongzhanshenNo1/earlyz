"""标题 jc 证据下限（EZI-0053，2026-11-18）。

背景（根因链全程实证）：
- 燕山×3：6.48 封面还原按文本指纹整段替换时，封面区边界把示范标题段圈了进去，
  首发写好的 jc 被 pPr 一起抹掉；6.4b 二次修复的 `_JC_SAFE_ROLES` 不含标题角色
  （旧注释断言「标题对齐由结构步骤决定」——不成立，未配对标题没有任何兜底写入
  点），只补字号/行距/缩进、不补 jc → 判定层读 start → FAIL。
- 标书 L3：模板同文仅 1 段（jc=both），判定层按「须 ≥2」退回 spec 规则（left→start）
  判，heading_parity 却无下限照抄孤例 → 产物 both → FAIL。

修复口径（EZI-0053 立、EZI-0062 改判）：
1. 6.4b `_JC_SAFE_ROLES` 补入标题角色——对齐与字号/字体同出 spec 规则，允许补写
   只是与首发同契约；
2. jc 镜像闸（EZI-0062 改判）：0053 拿「同一文本在模板里出现次数
   （same_text_count）」对齐判定层 HEADING_SAME_TEXT_MIN（**跨文本聚合成对数**）
   是假等价——唯一文本标题（深圳「第X章」10 段各自 cnt=1、计算机学报唯一样本
   即产物自己的格式示范）全被误禁，holdout 三红。现行闸：level-matched 路径
   「聚合成对 ≥2 且同文批 jc 众数占比 ≥ TEMPLATE_MODE_MIN_SHARE → 写众数；
   成对不足 → 显式写 spec 规则 jc」；by_text 纯文本兜底恢复无条件照抄
   （0053 计数闸压垮 11-01 原契约，基线红三轮）；
3. 配对候选排除表格内段落（判定层取样同口径，表格副本永不作为标题证据）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.heading_parity import (
    _template_heading_props,
    align_headings_to_template,
)
from earlyz.validation.layout_fidelity import HEADING_SAME_TEXT_MIN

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
           '<w:style w:type="paragraph" w:styleId="Heading3">'
           '<w:name w:val="heading 3"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:outlineLvl w:val="2"/></w:pPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Heading2">'
           '<w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style></w:styles>')


def _p(text, sz=None, bold=False, jc=None, style=None, outline=None):
    ppr = ""
    inner = ""
    if style:
        inner += f'<w:pStyle w:val="{style}"/>'
    if outline is not None:
        inner += f'<w:outlineLvl w:val="{outline}"/>'
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    if inner:
        ppr = f"<w:pPr>{inner}</w:pPr>"
    rpr = ""
    if sz or bold:
        rpr = "<w:rPr>" + ("<w:b/>" if bold else "") + (
            f'<w:sz w:val="{int(round(sz * 2))}"/>' if sz else "") + "</w:rPr>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _tbl_cell(p_xml: str) -> str:
    return ('<w:tbl><w:tr><w:tc>'
            '<w:tcPr><w:tcW w:w="4000" w:type="dxa"/></w:tcPr>'
            f"{p_xml}"
            "</w:tc></w:tr></w:tbl>")


def _mk(path: Path, paras, styles: str = _STYLES) -> Path:
    doc = _DECL + f"<w:document {_NS}><w:body>{''.join(paras)}<w:sectPr/></w:body></w:document>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", styles.encode("utf-8"))
    return path


def _jc_of(path: Path, text: str) -> str | None:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for p in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in p.iter(f"{W}t")).strip()
        if t == text:
            ppr = p.find(f"{W}pPr")
            jc = ppr.find(f"{W}jc") if ppr is not None else None
            return jc.get(f"{W}val") if jc is not None else None
    return None


def test_single_pair_template_jc_not_mirrored(tmp_path):
    """标书 L3 复刻：模板同文仅 1 段（jc=both）→ 不许照抄，产物保持 spec 值。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("正文段落。", sz=12),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p("7. 合同授予", sz=14, jc="left", style="Heading3", outline=2),
        _p("正文段落。", sz=12),
    ])
    align_headings_to_template(tgt, tpl)
    assert _jc_of(tgt, "7. 合同授予") == "left"


def test_same_text_repetition_is_not_pair_evidence(tmp_path):
    """EZI-0062 改判：模板同文**重复 2 次** ≠ 判定层成对数达标——判定层
    `_same_text_pairs` 只拿首个模板行配对，1 个产物标题永远只成 1 对 →
    走 spec 兜底（直接调用无 spec 时保持现值），不镜像孤例 both。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("正文段落。", sz=12),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p("7. 合同授予", sz=14, jc="left", style="Heading3", outline=2),
        _p("正文段落。", sz=12),
    ])
    align_headings_to_template(tgt, tpl)
    assert _jc_of(tgt, "7. 合同授予") == "left"


def test_multi_pair_distinct_texts_jc_mode_mirrored(tmp_path):
    """EZI-0062 正形（深圳式）：≥2 个产物标题各自同文命中模板（聚合 ≥2 对）
    → 写同文批 jc 众数（center），且唯一文本 cnt=1 不再挡镜像。"""
    paras_tpl = [
        _p(f"第{c}章 使用说明之{c}", sz=16, bold=True, jc="center", outline=0)
        for c in ("一", "二", "三")
    ] + [_p("正文段落。", sz=12)]
    paras_tgt = [
        _p(f"第{c}章 使用说明之{c}", sz=14, jc="left", style="Heading1", outline=0)
        for c in ("一", "二", "三")
    ] + [_p("正文段落。", sz=12)]
    tpl = _mk(tmp_path / "tpl.docx", paras_tpl)
    tgt = _mk(tmp_path / "tgt.docx", paras_tgt)
    align_headings_to_template(tgt, tpl)
    for c in ("一", "二", "三"):
        assert _jc_of(tgt, f"第{c}章 使用说明之{c}") == "center"


def test_single_pair_falls_back_to_spec_jc(tmp_path):
    """EZI-0062 ②：成对不足 → 显式写 spec 规则 jc（判定层同分支兜底期望）——
    计算机学报 L2/L3 形态（6.4b 对自定义样式段没写到，靠这里补）。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        _p("1.1 二级标题示范", sz=10.5, bold=True, jc="start", outline=1),
        _p("正文段落。", sz=12),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p("1.1 二级标题示范", sz=12, jc="both", style="Heading2", outline=1),
        _p("正文段落。", sz=12),
    ])
    align_headings_to_template(tgt, tpl, spec_heading_jc={2: "start"})
    assert _jc_of(tgt, "1.1 二级标题示范") == "start"


def test_table_copy_never_paired(tmp_path):
    """表格内段落不是标题样本（判定层取样同口径）→ 全在表格里 = 不配对。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        _tbl_cell(_p("7. 合同授予", sz=14, bold=True, jc="both", outline=2)),
        _p("正文段落。", sz=12),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p("7. 合同授予", sz=14, jc="left", style="Heading3", outline=2),
        _p("正文段落。", sz=12),
    ])
    align_headings_to_template(tgt, tpl)
    assert _jc_of(tgt, "7. 合同授予") == "left"


def test_same_text_count_carried_in_spec(tmp_path):
    """配对段数随 spec 带出（判定层下限同源），孤例 = 1。"""
    tpl1 = _mk(tmp_path / "t1.docx", [
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("正文段落。", sz=12),
    ])
    tpl2 = _mk(tmp_path / "t2.docx", [
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("7. 合同授予", sz=14, bold=True, jc="both", outline=2),
        _p("正文段落。", sz=12),
    ])
    from earlyz.ir.analyzer import analyze_document
    _norm = lambda s: "".join(ch for ch in s if not ch.isspace())
    for tpl, want in ((tpl1, 1), (tpl2, 2)):
        tmap = _template_heading_props(tpl, analyze_document(tpl))
        hits = [s for (lvl, txt), s in tmap.items() if _norm(txt) == _norm("7. 合同授予")]
        assert hits, f"{tpl} 未配对"
        assert hits[0]["same_text_count"] == want
    assert HEADING_SAME_TEXT_MIN == 2


def test_compile_writes_spec_heading_jc(tmp_path):
    """标题 jc 全链冒烟：spec 规则的 jc 必须落到未配对标题段。

    构造：模板 2 个 L2 样本（jc=both）→ spec heading2 规则带 jc；产物标题段与
    模板同文**异文**（heading_parity 不配对，jc 唯一来源 = 规则链：首发 +
    6.4b 二次修复）。封面区边界分歧（raw vs IR）导致的「还原抹除 + 6.4b 补写」
    全链依赖 textbox 段交错，不在单测复刻——由真实语料案例钉（EZI-0053 A3：
    燕山×3 FAIL→PASS）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p("（二）其他标题", sz=15, bold=True, jc="both", outline=1),
        _p("（二）其他标题", sz=15, bold=True, jc="both", outline=1),
        _p("第一章 总则", sz=16, bold=True, jc="center", outline=0),
        _p("正文句子。", sz=12),
    ])
    src = _mk(tmp_path / "src.docx", [
        _p("示例报告标题", sz=18, jc="center"),
        _p("（一）二级标题", outline=1),
        _p("第一章 总则", sz=16, bold=True, jc="center", outline=0),
        _p("正文句子。", sz=12),
    ])
    from earlyz.pipeline.format_compiler import compile_document
    res = compile_document(
        str(src), spec_source_type="uploaded_template_docx", spec_source=str(tpl),
        domain="thesis", workdir=str(tmp_path / "work"),
        word_render_callback=None, libreoffice_path=None)
    prod = res.transaction.output_path
    assert _jc_of(Path(prod), "（一）二级标题") == "both"
