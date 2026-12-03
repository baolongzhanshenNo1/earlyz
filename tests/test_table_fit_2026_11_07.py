"""表格宽度收进版心（2026-11-07）。

模板/源稿的表常按 A4 全宽排版（9060–9746 twips），目标版心只有 8306–9070，
搬过去就压到右边距外（学位论文(word) 4 张、重庆科技 6 张、北航 1 张实测）。

本测试钉死：
1. 超宽且显式宽度的表被收到版心宽，gridCol / tcW 同比缩放且和 = 版心；
2. type=auto 的表不动；
3. 各表按**自己所属节**的版心判（多节文档里宽节内的表不误伤）；
4. 幂等。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.table_fit import fit_tables_to_page

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _sect(w: int = 11906, left: int = 1800, right: int = 1800) -> str:
    return (f'<w:sectPr><w:pgSz w:w="{w}" w:h="16838"/>'
            f'<w:pgMar w:top="1440" w:right="{right}" w:bottom="1440" w:left="{left}" '
            f'w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')


def _table(width: int, cols: list[int], typ: str = "dxa") -> str:
    grid = "".join(f'<w:gridCol w:w="{c}"/>' for c in cols)
    cells = "".join(
        f'<w:tc><w:tcPr><w:tcW w:w="{c}" w:type="dxa"/></w:tcPr>'
        f'<w:p><w:r><w:t>x</w:t></w:r></w:p></w:tc>' for c in cols)
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{width}" w:type="{typ}"/></w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid><w:tr>{cells}</w:tr></w:tbl>')


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{body}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _tables(path: Path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for tbl in root.iter(f"{W}tbl"):
        tw = tbl.find(f"{W}tblPr/{W}tblW")
        cols = [int(gc.get(f"{W}w")) for gc in tbl.iter(f"{W}gridCol")]
        cells = [int(tc.get(f"{W}w")) for tc in tbl.iter(f"{W}tcW")]
        out.append((tw.get(f"{W}w"), tw.get(f"{W}type"), cols, cells))
    return out


def test_wide_table_is_shrunk(tmp_path):
    # 版心 = 11906 - 1800 - 1800 = 8306
    doc = _docx(tmp_path / "a.docx",
                _table(9060, [3020, 3020, 3020]) + "<w:p/>" + _sect())
    info = fit_tables_to_page(doc)
    assert info["shrunk"] == 1, info
    w, typ, cols, cells = _tables(doc)[0]
    assert w == "8306"
    assert sum(cols) == 8306 and sum(cells) == 8306, (cols, cells)


def test_auto_table_untouched(tmp_path):
    doc = _docx(tmp_path / "b.docx", _table(9060, [3020, 3020, 3020], typ="auto") + "<w:p/>" + _sect())
    info = fit_tables_to_page(doc)
    assert info["changed"] is False
    assert _tables(doc)[0][0] == "9060"


def test_table_uses_own_section_cap(tmp_path):
    """前一张表在窄节（8306），后一张在宽节（9070 − 0 边距 = 9070），后者不该被收。"""
    body = (_table(9060, [3020, 3020, 3020])
            + f'<w:p><w:pPr>{_sect()}</w:pPr></w:p>'
            + _table(9060, [3020, 3020, 3020])
            + "<w:p/>" + _sect(w=11906, left=1418, right=1418))
    doc = _docx(tmp_path / "c.docx", body)
    fit_tables_to_page(doc)
    t = _tables(doc)
    assert t[0][0] == "8306", t  # 窄节里的被收
    assert t[1][0] == "9060", t  # 宽节（cap=9070）里的不动


def test_idempotent(tmp_path):
    doc = _docx(tmp_path / "d.docx", _table(9060, [3020, 3020, 3020]) + "<w:p/>" + _sect())
    assert fit_tables_to_page(doc)["changed"] is True
    assert fit_tables_to_page(doc)["changed"] is False
