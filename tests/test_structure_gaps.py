"""结构缺口（B）与参考文献样例兜底（A）：2026-10-17。

模板里有表格/图/参考文献章节、但结构里没有机器值时，必须报出来——否则
「未落实 0 条」是假象。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

TBL = ('<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/>{borders}</w:tblPr>'
       '<w:tr><w:tc><w:p><w:r><w:t>单元格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
BORDERS = ('<w:tblBorders>'
           '<w:top w:val="single" w:sz="12" w:color="000000"/>'
           '<w:bottom w:val="single" w:sz="12" w:color="000000"/>'
           '<w:insideH w:val="single" w:sz="6" w:color="000000"/>'
           "</w:tblBorders>")


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _p(text: str, half_pt: int | None = None) -> str:
    rpr = f'<w:rPr><w:sz w:val="{half_pt}"/></w:rPr>' if half_pt else ""
    return f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _gaps(tpl: Path):
    from earlyz.spec.decompiler import decompile_template
    from earlyz.spec.requirements import structure_gaps
    spec = decompile_template(tpl, domain="thesis")
    return spec, [g["category"] for g in structure_gaps(tpl, spec)]


class TestStructureGaps:
    def test_table_without_borders_reported(self, tmp_path):
        tpl = _docx(tmp_path / "a.docx", TBL.format(borders="") + _p("正文"))
        _spec, cats = _gaps(tpl)
        assert "表格" in cats

    def test_table_with_borders_not_reported(self, tmp_path):
        tpl = _docx(tmp_path / "b.docx", TBL.format(borders=BORDERS) + _p("正文"))
        _spec, cats = _gaps(tpl)
        assert "表格" not in cats

    def test_refs_heading_without_sample_reported(self, tmp_path):
        tpl = _docx(tmp_path / "c.docx", _p("参考文献") + _p("说明"))
        _spec, cats = _gaps(tpl)
        assert "参考文献" in cats

    def test_no_objects_no_gaps(self, tmp_path):
        tpl = _docx(tmp_path / "d.docx", _p("正文段落"))
        _spec, cats = _gaps(tpl)
        assert cats == []

    def test_refs_sample_fills_format(self, tmp_path):
        body = (_p("参考文献") +
                _p("J. K. Author, “Name of paper,” Abbrev. Title of Periodical, vol. 1, 2020.", 16))
        tpl = _docx(tmp_path / "e.docx", body)
        from earlyz.spec.decompiler import decompile_template
        st = decompile_template(tpl, domain="thesis").structure
        assert (st.get("refs") or {}).get("font_size_pt") == 8.0, st.get("refs")


class TestGapWording:
    """缺口说明必须讲清「模板没给数值」，且不能编数（2026-10-17 用户口径）。"""

    def test_message_says_no_invented_numbers(self, tmp_path):
        tpl = _docx(tmp_path / "f.docx", TBL.format(borders="") + _p("正文"))
        from earlyz.spec.decompiler import decompile_template
        from earlyz.spec.requirements import unparsed_requirements, warning_text
        spec = decompile_template(tpl, domain="thesis")
        txt = warning_text(unparsed_requirements(tpl, spec)) or ""
        assert "没有自行编造" in txt
        assert "磅" not in txt and "pt" not in txt

    def test_advice_present_and_short(self, tmp_path):
        tpl = _docx(tmp_path / "g.docx", TBL.format(borders="") + _p("正文"))
        from earlyz.spec.decompiler import decompile_template
        from earlyz.spec.requirements import structure_gaps
        spec = decompile_template(tpl, domain="thesis")
        gaps = structure_gaps(tpl, spec)
        assert gaps and gaps[0].get("advice") and gaps[0].get("no_value") is True
