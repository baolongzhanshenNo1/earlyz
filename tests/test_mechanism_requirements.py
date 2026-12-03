"""机制类要求（2026-10-17）：公式字号接线 + 脚注每页重编号。

背景：模板明写了机制，但引擎只记不用 / 根本没实现。
- CJC「公式尺寸：标准 10.5 磅」→ 新生成公式对象的预览尺寸必须跟模板；
- CJC「每页的脚注从 1 开始编序号」→ sectPr/footnotePr/@numRestart=eachPage。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT = ("<?xml version=\"1.0\"?><Types "
      "xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
      "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
      "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
      "<Default Extension=\"wmf\" ContentType=\"image/x-wmf\"/>"
      "<Override PartName=\"/word/document.xml\" "
      "ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
      "</Types>")
RELS = ('<?xml version="1.0"?><Relationships '
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>')
DOC_RELS = ('<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')


def _p(text: str) -> str:
    return (f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


def _docx(path: Path, body: str, sect: str = "<w:sectPr/>") -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}{sect}</w:body></w:document>")
    styles = f'<?xml version="1.0"?><w:styles {NS}/>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _shape_style(path: Path) -> str:
    """取产物里第一个公式 v:shape 的 style（width/height pt）。"""
    root = __import__("lxml.etree", fromlist=["etree"]).fromstring(
        zipfile.ZipFile(path).read("word/document.xml"))
    for el in root.iter():
        if el.tag.endswith("}shape") and (el.get("style") or ""):
            return el.get("style") or ""
    return ""


def _h(style: str) -> float:
    m = re.search(r"height:([0-9.]+)pt", style)
    return float(m.group(1)) if m else 0.0


class TestEquationFontSize:
    def test_tpl_size_changes_preview(self, tmp_path):
        """模板字号 14 磅 → 预览比默认 10.5 磅更高（形状尺寸随字号）。"""
        a = _docx(tmp_path / "a.docx", _p("$x^{2}+y^{2}=z^{2}$"))
        b = _docx(tmp_path / "b.docx", _p("$x^{2}+y^{2}=z^{2}$"))
        from earlyz.actions.equation_text import toggle_tex_equations
        ra = toggle_tex_equations(a, {})
        rb = toggle_tex_equations(b, {"font_size_pt": 14.0})
        assert ra.get("changed") and rb.get("changed"), (ra, rb)
        ha, hb = _h(_shape_style(a)), _h(_shape_style(b))
        assert ha > 0 and hb > 0
        assert hb > ha * 1.15, (ha, hb)


class TestFootnoteNumbering:
    def _sect(self, path: Path):
        from lxml import etree
        return etree.fromstring(zipfile.ZipFile(path).read("word/document.xml")) \
            .find(f"{W}body").find(f"{W}sectPr")

    def test_write_and_idempotent(self, tmp_path):
        doc = _docx(tmp_path / "a.docx", _p("正文"))
        from earlyz.actions.new_actions import (
            set_footnote_numbering, verify_footnote_numbering,
        )
        r1 = set_footnote_numbering(doc, {"restart": "eachPage"})
        assert r1["changed"] is True and r1["sections"] == 1
        sp = self._sect(doc)
        assert sp.find(f"{W}footnotePr") is not None
        assert sp.find(f"{W}footnotePr").find(f"{W}numRestart").get(f"{W}val") == "eachPage"
        assert verify_footnote_numbering(doc, {"restart": "eachPage"}) is True
        r2 = set_footnote_numbering(doc, {"restart": "eachPage"})
        assert r2["changed"] is False

    def test_invalid_restart_rejected(self, tmp_path):
        doc = _docx(tmp_path / "b.docx", _p("正文"))
        from earlyz.actions.new_actions import set_footnote_numbering
        r = set_footnote_numbering(doc, {"restart": "everyPage"})
        assert r.get("changed") is False and "error" in r

    def test_sectpr_child_order_kept(self, tmp_path):
        """footnotePr 必须排在 type/pgSz/pgMar 之前（CT_SectPr 顺序）。"""
        doc = _docx(tmp_path / "c.docx", _p("正文"),
                    sect='<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                         '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>')
        from earlyz.actions.new_actions import set_footnote_numbering
        set_footnote_numbering(doc, {"restart": "eachPage"})
        tags = [etree_tag for etree_tag in
                (c.tag.split("}")[-1] for c in self._sect(doc))]
        assert tags.index("footnotePr") < tags.index("pgSz")


class TestFootnoteRestartFromTemplate:
    def test_detected_from_prose(self, tmp_path):
        from tests.test_spec_structure_extras import _BODY_PPR, _p as _tp
        tpl = _docx(tmp_path / "t.docx", _tp("正文", _BODY_PPR)
                    + _tp("请采用脚注放于正文出现处，每页的脚注从1开始编序号。"))
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(tpl)
        assert st.get("footnote_restart") == "eachPage"

    def test_silent_template_stays_empty(self, tmp_path):
        from tests.test_spec_structure_extras import _BODY_PPR, _p as _tp
        tpl = _docx(tmp_path / "t2.docx", _tp("正文，没有脚注要求。", _BODY_PPR))
        from earlyz.spec.structure import extract_template_structure
        assert not extract_template_structure(tpl).get("footnote_restart")


class TestMechanismGaps:
    """机制级判定：类别有值 ≠ 机制落地。"""

    def _tpl(self, tmp_path):
        from tests.test_spec_structure_extras import _BODY_PPR, _p as _tp
        return _docx(tmp_path / "t.docx", _tp("正文", _BODY_PPR)
                     + _tp("请采用脚注放于正文出现处，每页的脚注从1开始编序号。"))

    def test_reported_when_structure_missing(self, tmp_path):
        from types import SimpleNamespace
        from earlyz.spec.requirements import mechanism_gaps
        gaps = mechanism_gaps(self._tpl(tmp_path),
                              SimpleNamespace(structure={"footnote_restart": None}))
        assert any("脚注每页重编号" in g["category"] for g in gaps)

    def test_not_reported_when_present(self, tmp_path):
        from types import SimpleNamespace
        from earlyz.spec.requirements import mechanism_gaps
        gaps = mechanism_gaps(self._tpl(tmp_path),
                              SimpleNamespace(structure={"footnote_restart": "eachPage"}))
        assert not any("脚注每页重编号" in g["category"] for g in gaps)


class TestHeaderFormatFromParts:
    def test_header_part_format_extracted(self, tmp_path):
        hdr = (f'<?xml version="1.0"?><w:hdr {NS}><w:p>'
               '<w:pPr><w:jc w:val="center"/><w:pBdr><w:bottom w:val="single"/></w:pBdr>'
               '<w:rPr><w:rFonts w:eastAsia="宋体" w:ascii="Times New Roman"/>'
               '<w:sz w:val="18"/></w:rPr></w:pPr>'
               '<w:r><w:t>某某大学硕士学位论文</w:t></w:r></w:p></w:hdr>')
        doc = _docx(tmp_path / "h.docx", _p("正文"))
        with zipfile.ZipFile(doc, "a") as z:
            z.writestr("word/header1.xml", hdr)
        from earlyz.spec.structure import _header_format_from_parts
        fmt = _header_format_from_parts(doc)
        assert fmt.get("font_east_asia") == "宋体"
        assert fmt.get("font_size_pt") == 9.0
        assert fmt.get("jc") == "center"
        assert fmt.get("p_bdr_bottom") is True


class TestWarningDetail:
    """未落实要求要能说出「缺哪一条、为什么」（2026-10-17）。"""

    def test_why_classifies_writing_vs_layout(self):
        from earlyz.spec.requirements import _why_unresolved
        assert "写作要求" in _why_unresolved("Be sure that the symbols in your equation have been defined")
        assert "样例" in _why_unresolved("Table captions are set in 8 pt bold")

    def test_warning_quotes_sample_and_reason(self):
        from earlyz.spec.requirements import warning_text
        txt = warning_text([{
            "category": "公式", "count": 1,
            "samples": ["Be sure that the symbols in your equation have been defined"],
            "why": "属写作规范，引擎不代写",
        }])
        assert "「Be sure" in txt and "写作规范" in txt and "公式" in txt
        assert warning_text([]) is None


class TestBodyColumns:
    """正文分栏只看非首个 2 栏节（2026-10-17：短文模板第 0 节是前部 2 栏，正文 1 栏）。"""

    def _tpl(self, tmp_path, first_cols, last_cols):
        p1 = ('<w:p><w:pPr><w:sectPr><w:cols w:num="%d" w:space="420"/></w:sectPr>'
              '</w:pPr><w:r><w:t>前部样本</w:t></w:r></w:p>' % first_cols)
        last = '<w:sectPr><w:cols w:num="%d" w:space="425"/></w:sectPr>' % last_cols
        doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               f"<w:document {NS}><w:body>" + p1 + _p("正文段落。") + last + "</w:body></w:document>")
        path = tmp_path / "cols.docx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
        return path

    def test_front_section_two_cols_body_one(self, tmp_path):
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(self._tpl(tmp_path, 2, 1))
        assert (st.get("body_cols") or {}).get("cols_num") == 1

    def test_body_section_two_cols(self, tmp_path):
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(self._tpl(tmp_path, 1, 2))
        assert (st.get("body_cols") or {}).get("cols_num") == 2


class TestProseNumbering:
    """散文里的编号约定（2026-10-17）：能落实进结构，做不到的显式声明。"""

    def _tpl(self, tmp_path, sentence):
        from tests.test_spec_structure_extras import _BODY_PPR, _p as _tp
        return _docx(tmp_path / "n.docx", _tp("正文示例。", _BODY_PPR) + _tp(sentence))

    def test_equation_arabic_continuous(self, tmp_path):
        tpl = self._tpl(tmp_path, "公式请用阿拉伯数字全文统一编号, 外文字母大小写易混淆的.")
        from earlyz.spec.structure import extract_template_structure
        eq = extract_template_structure(tpl).get("equation") or {}
        assert eq.get("numbering") == "arabic"
        assert eq.get("numbering_scope") == "continuous"

    def test_table_roman_sets_number_style(self, tmp_path):
        """2026-10-17：罗马数字表格编号从「只能提示」变成真能力 → 结构里落样式。"""
        tpl = self._tpl(tmp_path, "Tables should be numbered with Roman numerals.")
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(tpl)
        assert ((st.get("caption") or {}).get("table_number_style")) == "roman"
        # 已支持的能力不应再进「未落实」清单
        cats = [x.get("category") for x in (st.get("unsupported_requirements") or [])]
        assert "表格编号" not in cats
