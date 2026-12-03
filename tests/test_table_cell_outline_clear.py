# -*- coding: utf-8 -*-
"""EZI-0068 表内段落标题残留——heading 样式单元格 outlineLvl=9 覆盖闸。

真机实锤（journal 源·表1）：数值单元格设成 heading 1/2 样式（样式带
outlineLvl + numId 编号链）→ Word 探针按 OutlineLevel 枚举 doc.Paragraphs
（含表格内段）把 '10 MHz' 当标题、ListString 续上正文标题号 → dup ×6 硬红。
段级 outlineLvl=9（正文级）覆盖样式级标题，最小侵入。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

_CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/></Types>')
_RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rDoc" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
         '<Relationship Id="rSt" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
STYLES = (
    f'<?xml version="1.0"?><w:styles {W}>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Normal" w:default="1"><w:name w:val="Normal"/></w:style>'
    '</w:styles>')


def _mk(path: Path) -> Path:
    """表1 数值格带 Heading1 样式 + 一格带直写 outlineLvl + 正文真标题。"""
    doc = (
        f'<?xml version="1.0"?><w:document {W}><w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>1 引言</w:t></w:r></w:p>'
        f'<w:tbl><w:tr>'
        f'<w:tc><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>10 MHz</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>0.9</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:p><w:r><w:t>Normal 格</w:t></w:r></w:p></w:tc>'
        f'</w:tr></w:tbl>'
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>2 方法</w:t></w:r></w:p>'
        f'</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _table_outline(path: Path) -> list[tuple[str, str | None]]:
    from lxml import etree
    Wn = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = []
    for tbl in root.iter(f"{Wn}tbl"):
        for p in tbl.iter(f"{Wn}p"):
            t = "".join(x.text or "" for x in p.iter(f"{Wn}t")).strip()
            ppr = p.find(f"{Wn}pPr")
            ol = ppr.find(f"{Wn}outlineLvl") if ppr is not None else None
            out.append((t, ol.get(f"{Wn}val") if ol is not None else None))
    return out


def test_clears_style_and_direct_outline_in_table(tmp_path):
    from earlyz.actions.new_actions import clear_table_cell_outline
    fx = _mk(tmp_path / "a.docx")
    r = clear_table_cell_outline(fx, {})
    assert r["ok"] and r["cleared"] == 2, r
    rows = _table_outline(fx)
    # heading 样式格 → 默认段落样式；直写格 → 删直写；Normal 格不动。
    # Word 真机语义：段级 9=移除直接格式回落样式，覆盖无效（二轮实锤）。
    assert rows == [("10 MHz", None), ("0.9", None), ("Normal 格", None)], rows
    from lxml import etree
    Wn = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = etree.fromstring(zipfile.ZipFile(fx).read("word/document.xml"))
    st_els = root.findall(f".//{Wn}tbl//{Wn}p/{Wn}pPr/{Wn}pStyle")
    # 表内 pStyle 只剩一个：heading 样式格已换默认样式（另两格本无 pStyle）
    assert [s.get(f"{Wn}val") for s in st_els] == ["Normal"]


def test_body_headings_untouched(tmp_path):
    from earlyz.actions.new_actions import clear_table_cell_outline
    from lxml import etree
    fx = _mk(tmp_path / "a.docx")
    clear_table_cell_outline(fx, {})
    Wn = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = etree.fromstring(zipfile.ZipFile(fx).read("word/document.xml"))
    body = root.find(f"{Wn}body")
    outlines = []
    for p in body.findall(f"{Wn}p"):   # 只看 body 直挂段
        ppr = p.find(f"{Wn}pPr")
        ol = ppr.find(f"{Wn}outlineLvl") if ppr is not None else None
        outlines.append(ol is None)    # 正文标题靠样式级 outline，不许被写 9
    assert all(outlines), "正文段不得被写段级 outlineLvl"


def test_verify_and_idempotent(tmp_path):
    from earlyz.actions.new_actions import clear_table_cell_outline, verify_table_cell_outline
    fx = _mk(tmp_path / "a.docx")
    assert verify_table_cell_outline(fx) is False   # 修前不达标
    clear_table_cell_outline(fx, {})
    assert verify_table_cell_outline(fx) is True
    r2 = clear_table_cell_outline(fx, {})          # 幂等
    assert r2["cleared"] == 0 and r2["changed"] is False


def test_fuse_cap(tmp_path):
    from earlyz.actions.new_actions import clear_table_cell_outline
    Wn = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    cells = "".join(
        f'<w:tc><w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>c{i}</w:t></w:r></w:p></w:tc>'
        for i in range(350))
    doc = (f'<?xml version="1.0"?><w:document {W}><w:body>'
           f'<w:tbl><w:tr>{cells}</w:tr></w:tbl></w:body></w:document>')
    fx = tmp_path / "big.docx"
    with zipfile.ZipFile(fx, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    r = clear_table_cell_outline(fx, {})
    assert r["cleared"] == 300 and r["fused"] is True, r
