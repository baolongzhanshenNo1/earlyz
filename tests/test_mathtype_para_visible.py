"""MathType 公式段不得被当作「不可见段」压 1pt / 并段（2026-09-29）。

真论文 8 个 MathType 公式段：run 序列 = OLE + MACROBUTTON MTPlaceRef + SEQ MTEqn 域，
没有 w:t（编号「(4.1)」写在 instrText 里，MACROBUTTON 把它当显示文本）。
repair_section_references 此前只看 w:t 判空 → 公式段被当「TOC 域尾不可见段」
→ 1pt 字号 + 1pt 固定行距 → Word 真机里公式编号消失（产物 PDF 编号 span 字号 1.0）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.new_actions import _para_is_blank, repair_section_references

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
O = "urn:schemas-microsoft-com:office:office"
V = "urn:schemas-microsoft-com:vml"
Wn = f"{{{W}}}"

_OLE_RUN = (
    '<w:r><w:rPr><w:position w:val="-30"/></w:rPr>'
    f'<w:object><v:shape id="_x0000_i1025" style="width:200pt;height:30pt"/>'
    '<o:OLEObject Type="Embed" ProgID="Equation.DSMT4" ShapeID="_x0000_i1025"/></w:object></w:r>'
)


def _fld(instr: str) -> str:
    return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{instr}</w:instrText></w:r>'
            f'<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _mathtype_para() -> str:
    return ('<w:p><w:pPr><w:pStyle w:val="MTDisplayEquation"/></w:pPr>' + _OLE_RUN
            + '<w:r><w:tab/></w:r>' + _fld(" MACROBUTTON MTPlaceRef \\* MERGEFORMAT ")
            + _fld(" SEQ MTEqn \\h \\* MERGEFORMAT ") + "</w:p>")


def _macrobutton_only_para() -> str:
    """编号段（公式在上一段、编号单独成段的形态）：只有 MACROBUTTON 域。"""
    return "<w:p>" + _fld(" MACROBUTTON MTPlaceRef \\* MERGEFORMAT (4.1)") + "</w:p>"


def _toc_tail_para() -> str:
    return '<w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0"?><w:document xmlns:w="{W}" xmlns:o="{O}" xmlns:v="{V}" '
           f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
           f"<w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles xmlns:w="{W}"/>')
    return path


def _paras(path: Path):
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return list(root.find(f"{Wn}body").findall(f"{Wn}p"))


def _shrunk(p) -> bool:
    sp = p.find(f"{Wn}pPr/{Wn}spacing")
    if sp is not None and sp.get(f"{Wn}line") == "20" and sp.get(f"{Wn}lineRule") == "exact":
        return True
    return any(sz.get(f"{Wn}val") == "2" for sz in p.iter(f"{Wn}sz"))


class TestParaIsBlank:
    def test_mathtype_ole_para_is_visible(self):
        assert _para_is_blank(etree.fromstring(
            _mathtype_para().replace("<w:p>", f'<w:p xmlns:w="{W}" xmlns:o="{O}" xmlns:v="{V}">', 1))) is False

    def test_macrobutton_number_para_is_visible(self):
        assert _para_is_blank(etree.fromstring(
            _macrobutton_only_para().replace("<w:p>", f'<w:p xmlns:w="{W}">', 1))) is False

    def test_toc_field_tail_is_blank(self):
        assert _para_is_blank(etree.fromstring(
            _toc_tail_para().replace("<w:p>", f'<w:p xmlns:w="{W}">', 1))) is True


class TestRepairSectionReferencesKeepsEquations:
    def test_mathtype_para_not_shrunk(self, tmp_path):
        doc = _docx(tmp_path / "in.docx",
                    "<w:p><w:r><w:t>正文段</w:t></w:r></w:p>" + _mathtype_para()
                    + _macrobutton_only_para() + "<w:p><w:r><w:t>后文</w:t></w:r></w:p>")
        repair_section_references(doc, {})
        paras = _paras(doc)
        eq = next(p for p in paras if p.find(f".//{{{O}}}OLEObject") is not None)
        num = next(p for p in paras
                   if any("MACROBUTTON" in (t.text or "") and "(4.1)" in (t.text or "")
                          for t in p.iter(f"{Wn}instrText")))
        assert not _shrunk(eq)
        assert not _shrunk(num)

    def test_toc_field_tail_still_shrunk(self, tmp_path):
        """原机制（TOC 域尾不可见段压 1pt）保持。"""
        doc = _docx(tmp_path / "in.docx",
                    "<w:p><w:r><w:t>目录条目</w:t></w:r></w:p>" + _toc_tail_para()
                    + "<w:p><w:r><w:t>后文</w:t></w:r></w:p>")
        repair_section_references(doc, {})
        tail = [p for p in _paras(doc) if not "".join(t.text or "" for t in p.iter(f"{Wn}t"))]
        assert tail and _shrunk(tail[0])

    def test_mathtype_para_with_sectpr_not_merged_into_prev(self, tmp_path):
        """公式段恰为节尾段（带 sectPr）时不得被并入上一段正文。"""
        eq_with_sect = _mathtype_para().replace(
            '<w:pPr><w:pStyle w:val="MTDisplayEquation"/></w:pPr>',
            '<w:pPr><w:pStyle w:val="MTDisplayEquation"/><w:sectPr/></w:pPr>')
        doc = _docx(tmp_path / "in.docx",
                    "<w:p><w:r><w:t>正文段</w:t></w:r></w:p>" + eq_with_sect
                    + "<w:p><w:r><w:t>下一节</w:t></w:r></w:p>")
        repair_section_references(doc, {})
        paras = _paras(doc)
        first = paras[0]
        assert first.find(f".//{{{O}}}OLEObject") is None, "公式被并进了正文段"
        assert any(p.find(f".//{{{O}}}OLEObject") is not None for p in paras[1:])
