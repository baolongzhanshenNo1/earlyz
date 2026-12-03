# -*- coding: utf-8 -*-
"""EZI-0064 页脚页码字号期望锚点——PAGE 段落样式链有效字号。

0063 盲区审计实锤：16 项次页脚页码字号 N-A，旧口径拿「页脚全部件 w:sz 直写
众数」当期望——模板页脚 PAGE run 无直写、字号走样式链继承时众数为 None →
整块 N-A（矿大/北科/国科大形态）。同构 EZI-0044 页眉口径，期望改锚
**页脚 PAGE 段落的样式链有效字号**。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
     ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')

_CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/></Types>')
_RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rDoc" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
_DOC_RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rF1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/></Relationships>')

# 样式链字号：PAGE run 无直写，pStyle f1 的 rPr sz=18（半点）→ 9pt
STYLES_F1 = (f'<?xml version="1.0"?><w:styles {W}>'
             '<w:style w:type="paragraph" w:styleId="f1"><w:rPr><w:sz w:val="18"/></w:rPr></w:style>'
             '</w:styles>')


def _mk(path: Path, *, pstyle: str | None = None, mark_sz: str | None = None,
        styles: str = "", with_page: bool = True) -> Path:
    """最小 docx：正文 1 段 + 页脚 1 段（可选 PAGE 域）。"""
    ppr = "<w:pPr>"
    if pstyle:
        ppr += f'<w:pStyle w:val="{pstyle}"/>'
    if mark_sz:
        ppr += f'<w:rPr><w:sz w:val="{mark_sz}"/></w:rPr>'
    ppr += "</w:pPr>"
    runs = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>') if with_page else ""
    ftr = f'<?xml version="1.0"?><w:ftr {W}><w:p>{ppr}{runs}</w:p></w:ftr>'
    doc = (f'<?xml version="1.0"?><w:document {W}><w:body><w:p>正文</w:p>'
           f'<w:sectPr><w:footerReference w:type="default" r:id="rF1"/></w:sectPr>'
           f'</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/footer1.xml", ftr)
        z.writestr("word/styles.xml", styles or (f'<?xml version="1.0"?><w:styles {W}></w:styles>'))
    return path


def _page_size(path: Path) -> dict:
    from earlyz.validation.layout_fidelity import _load_docx, _hf_page_size
    return _hf_page_size(_load_docx(path), "footer")


def test_style_chain_size_is_anchor(tmp_path):
    """矿大形态：PAGE run 无直写、字号走样式链 → 期望取 9pt（旧口径此处 N-A）。"""
    r = _page_size(_mk(tmp_path / "tpl.docx", pstyle="f1", styles=STYLES_F1))
    assert r["size"] == 9.0, f"样式链有效字号应为 9pt，实得 {r['size']}"


def test_paragraph_mark_size_is_anchor(tmp_path):
    """段落标记 rPr sz=24 → 12pt。"""
    r = _page_size(_mk(tmp_path / "tpl.docx", mark_sz="24"))
    assert r["size"] == 12.0


def test_no_evidence_returns_none(tmp_path):
    """PAGE 段落及样式链均无 w:sz → 无字号证据（不拿默认值凑）。"""
    r = _page_size(_mk(tmp_path / "tpl.docx"))
    assert r["size"] is None and r["size_total"] == 0


def test_full_evaluate_flips_blind_to_judged(tmp_path):
    """端到端：旧口径 N-A 的模板形态，现在 judged=PASS，note 带 EZI-0064 口径。"""
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity
    tpl = _mk(tmp_path / "tpl.docx", pstyle="f1", styles=STYLES_F1)
    prod = _mk(tmp_path / "prod.docx", pstyle="f1", styles=STYLES_F1)
    rep = evaluate_layout_fidelity(prod, tpl)
    items = rep.items if hasattr(rep, "items") and not hasattr(rep, "get") else rep["items"]
    it = next(i for i in items
              if (i["name"] if isinstance(i, dict) else i.name).startswith("页脚页码字号"))
    d = it if isinstance(it, dict) else {k: getattr(it, k)
                                        for k in ("name", "verdict", "expected", "actual", "note")}
    assert d["verdict"] == "PASS", d
    assert d["expected"] == 9.0 and d["actual"] == 9.0
    assert "EZI-0064" in d["note"] and "PAGE 段落有效字号" in d["note"], d["note"]


def test_footer_without_page_stays_na(tmp_path):
    """模板页脚无 PAGE 域 → 仍 N-A（页脚文字字号不是页码字号，红线维持）。"""
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity
    tpl = _mk(tmp_path / "tpl.docx", with_page=False)
    prod = _mk(tmp_path / "prod.docx", with_page=False)
    rep = evaluate_layout_fidelity(prod, tpl)
    items = rep.items if hasattr(rep, "items") and not hasattr(rep, "get") else rep["items"]
    it = next(i for i in items
              if (i["name"] if isinstance(i, dict) else i.name).startswith("页脚页码字号"))
    d = it if isinstance(it, dict) else {k: getattr(it, k) for k in ("name", "verdict", "note")}
    assert d["verdict"] == "N-A", d
    assert "无 PAGE 域" in d["note"], d["note"]
