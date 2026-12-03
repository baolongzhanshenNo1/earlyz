# -*- coding: utf-8 -*-
"""EZI-0067 页脚页码字号迁移——PAGE 段落样式引用/有效字号随模板。

20261121 基线 10 红实锤：模板页码段 pStyle=Footer(sz18=9pt)，产物页码段落
裸段落 docDefaults(10.5/12/14pt)。两条修复通道：
1. 创建路（源无页脚 → ensure_footer_parts）：size_pt 取模板 **PAGE 段有效字号**
   （与判定层 _hf_page_size 同锚，import 同一实现不另写一套）；
2. 迁移路（源有页脚 → apply_template_header_footer）：模板页码段（旁路
   page_para 或池内 {PAGE} 条目）→ 目标 PAGE 域段移植 pStyle / 直写兜底。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
     ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')

_CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/></Types>')
_RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rDoc" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
_DOC_RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rF1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
             '<Relationship Id="rSt" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')

STYLES_WITH_FOOTER = (
    f'<?xml version="1.0"?><w:styles {W}>'
    '<w:style w:type="paragraph" w:styleId="Footer"><w:rPr><w:sz w:val="18"/></w:rPr></w:style>'
    '</w:styles>')
STYLES_EMPTY = f'<?xml version="1.0"?><w:styles {W}></w:styles>'

PAGE_RUNS = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _mk(path: Path, *, pstyle: str | None = None, cached: str | None = None,
        styles: str = STYLES_WITH_FOOTER, with_footer: bool = True) -> Path:
    """最小 docx：正文 1 段 + 页脚 PAGE 段（可选样式引用/域缓存文字）。"""
    if not with_footer:
        doc = (f'<?xml version="1.0"?><w:document {W}><w:body><w:p>正文</w:p>'
               f'<w:sectPr/></w:body></w:document>')
        rels = _RELS
    else:
        ppr = f'<w:pPr><w:pStyle w:val="{pstyle}"/></w:pPr>' if pstyle else '<w:pPr></w:pPr>'
        cached_run = f'<w:r><w:t>{cached}</w:t></w:r>' if cached else ''
        ftr = (f'<?xml version="1.0"?><w:ftr {W}><w:p>{ppr}{PAGE_RUNS}{cached_run}</w:p></w:ftr>')
        doc = (f'<?xml version="1.0"?><w:document {W}><w:body><w:p>正文</w:p>'
               f'<w:sectPr><w:footerReference w:type="default" r:id="rF1"/></w:sectPr></w:body></w:document>')
        rels = _DOC_RELS
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", rels if with_footer else _RELS)
        z.writestr("word/document.xml", doc)
        if with_footer:
            z.writestr("word/footer1.xml", ftr)
            z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/styles.xml", styles)
    return path


# ── 通道 1：footer_page_size_pt 新锚（与判定层同源）─────────────────────

def test_size_pt_anchor_is_page_para_chain(tmp_path):
    from earlyz.actions.new_actions import footer_page_size_pt
    # 模板 PAGE 段走样式链（pStyle=Footer sz18）→ 9pt（旧直写众数口径= None）
    tpl = _mk(tmp_path / "tpl.docx", pstyle="Footer", styles=STYLES_WITH_FOOTER)
    assert footer_page_size_pt(tpl) == 9.0


def test_size_pt_none_without_page_or_evidence(tmp_path):
    from earlyz.actions.new_actions import footer_page_size_pt
    tpl = _mk(tmp_path / "nopp.docx", with_footer=False)
    assert footer_page_size_pt(tpl) is None
    # PAGE 段存在但样式链无任何字号证据 → None（不拿文字/默认凑）
    tpl2 = _mk(tmp_path / "noev.docx", pstyle="Footer", styles=STYLES_EMPTY)
    assert footer_page_size_pt(tpl2) is None


# ── 通道 2a：analyzer 旁路（纯域段不进主池）────────────────────────────

def test_analyzer_bypass_collects_textless_page_para(tmp_path):
    from earlyz.ir.analyzer import analyze_document
    tpl = _mk(tmp_path / "tpl.docx", pstyle="Footer")   # 无缓存文字 → 纯域段
    ir = analyze_document(str(tpl))
    fp = getattr(ir, "footers_page", None) or {}
    assert "word/footer1.xml" in fp, "纯域 PAGE 段必须进 footers_page 旁路"
    assert fp["word/footer1.xml"][0]["style_id"] == "Footer"
    # 主池零扰动：纯域段不得进 ir.footers
    entries = (ir.footers or {}).get("word/footer1.xml") or []
    assert all(e.get("text") for e in entries), "ir.footers 主池不得混入空文字段"


def test_analyzer_cached_page_para_stays_in_main_pool(tmp_path):
    """域缓存文字段（'9'）走主池（旧路径），带 style_id 供池条目引用。"""
    from earlyz.ir.analyzer import analyze_document
    tpl = _mk(tmp_path / "tpl.docx", pstyle="Footer", cached="9")
    ir = analyze_document(str(tpl))
    entries = (ir.footers or {}).get("word/footer1.xml") or []
    assert entries and entries[0]["style_id"] == "Footer"


# ── 通道 2b：decompiler 池条目带 tpl_pstyle─────────────────────────────

def test_spec_pool_entry_carries_tpl_pstyle(tmp_path):
    from earlyz.spec.compilers import compile_format_spec
    tpl = _mk(tmp_path / "tpl.docx", pstyle="Footer", cached="9",
              styles=STYLES_WITH_FOOTER)
    res = compile_format_spec("uploaded_template_docx", str(tpl), "contract")
    spec = res.spec if hasattr(res, "spec") else res
    st = spec.structure if hasattr(spec, "structure") else spec["structure"]
    hf = st.get("header_footer_parts") or []
    page_entries = [p for c in hf if c.get("kind") == "footer"
                    for p in (c.get("paragraphs") or [])
                    if "{PAGE}" in (p.get("run_sig") or [])]
    assert page_entries, "带 {PAGE} 的池条目必须存在"
    assert page_entries[0].get("tpl_pstyle") == "Footer"
    assert page_entries[0].get("font_size_pt") == 9.0   # 样式链解析


# ── 通道 2c：apply 迁移（pStyle 移植 / 直写兜底）───────────────────────

def _mk_target(tmp_path, styles):
    return _mk(tmp_path / "target.docx", styles=styles)   # 裸 PAGE 段目标


PAGE_FMT = {"tpl_pstyle": "Footer", "font_size_pt": 9.0, "page_only": True}


def test_apply_migrates_pstyle_when_style_exists(tmp_path):
    from earlyz.actions.new_actions import apply_template_header_footer
    tgt = _mk_target(tmp_path, STYLES_WITH_FOOTER)
    r = apply_template_header_footer(tgt, {
        "template_parts": [{"kind": "footer", "ref_type": "default",
                            "part": "word/footer1.xml",
                            "paragraphs": [], "page_para": PAGE_FMT}]})
    assert r["changed"], r
    x = zipfile.ZipFile(tgt).read("word/footer1.xml").decode("utf-8")
    assert '<w:pStyle w:val="Footer"/>' in x, "目标 PAGE 段应移植模板 pStyle"


def test_apply_direct_sz_when_style_missing(tmp_path):
    from earlyz.actions.new_actions import apply_template_header_footer
    tgt = _mk_target(tmp_path, STYLES_EMPTY)   # 目标无 Footer 样式
    r = apply_template_header_footer(tgt, {
        "template_parts": [{"kind": "footer", "ref_type": "default",
                            "part": "word/footer1.xml",
                            "paragraphs": [], "page_para": PAGE_FMT}]})
    assert r["changed"], r
    x = zipfile.ZipFile(tgt).read("word/footer1.xml").decode("utf-8")
    assert '<w:sz w:val="18"/>' in x, "无样式可移植时 PAGE runs 应直写 sz=18"
    assert '<w:pStyle w:val="Footer"/>' not in x


def test_apply_no_page_fmt_no_touch(tmp_path):
    """模板无页码段（无 page_para、池内无 {PAGE}）→ 目标 PAGE 段不动。"""
    from earlyz.actions.new_actions import apply_template_header_footer
    tgt = _mk_target(tmp_path, STYLES_WITH_FOOTER)
    before = zipfile.ZipFile(tgt).read("word/footer1.xml").decode("utf-8")
    r = apply_template_header_footer(tgt, {
        "template_parts": [{"kind": "footer", "ref_type": "default",
                            "part": "word/footer1.xml",
                            "paragraphs": [{"text_core": "无页码段", "run_sig": ["TEXT"]}],
                            }]})
    after = zipfile.ZipFile(tgt).read("word/footer1.xml").decode("utf-8")
    assert before == after


def test_pstyle_removal_policy_unchanged_without_tpl_pstyle(tmp_path):
    """08-23 页眉 jc 偏移回归钉：fmt 无 tpl_pstyle → 目标 pStyle 仍被删。"""
    from earlyz.actions.new_actions import _apply_hf_format
    from lxml import etree as _et
    Wn = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    p = _et.fromstring(f'<w:p {W}><w:pPr><w:pStyle w:val="a5"/></w:pPr>'
                       f'<w:r><w:t>页眉</w:t></w:r></w:p>')
    _apply_hf_format(p, {"jc": "left"})   # 无 tpl_pstyle 的 fmt
    assert p.find(f"{Wn}pPr/{Wn}pStyle") is None, "模板段无 pStyle 时目标 pStyle 必须维持删除政策"
