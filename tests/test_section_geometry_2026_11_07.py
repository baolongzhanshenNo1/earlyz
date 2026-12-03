"""节几何对齐（2026-11-07）：模板多节、节几何各不同时，末节搬模板末节的纸型/页边距。

背景：`set_page_margins_all` 把 spec 的一套页边距写进每个 sectPr；合同类模板
16–118 节、封面节与正文节边距不同（勘察合同末节 right=1680 vs 封面 1300），
评分器在「节数不等」时按末节对末节比较，于是 page 永远失败。

本测试钉死：
1. 产物末节 ← 模板末节几何；其余节 ← 模板首节几何；
2. 模板只有一节时全部对齐（等价旧行为）；
3. 幂等：第二次 changed=False；
4. 不碰 w:type / 不增删 sectPr。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.section_geometry import align_section_geometry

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


def _sect(top: int, right: int, width: int = 11910, height: int = 16840,
          typ: str = "nextPage") -> str:
    return (f'<w:sectPr><w:type w:val="{typ}"/>'
            f'<w:pgSz w:w="{width}" w:h="{height}"/>'
            f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="1020" '
            f'w:left="1300" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')


def _docx(path: Path, sects: list[str], paras: int = 2) -> Path:
    body = "".join(f"<w:p><w:r><w:t>段落{i}</w:t></w:r></w:p>" for i in range(paras))
    # 节分隔：段落里挂 pPr/sectPr（非末节），末节放在 body 末尾
    inner = []
    for i, s in enumerate(sects[:-1]):
        inner.append(f"<w:p><w:pPr>{s}</w:pPr><w:r><w:t>节{i}</w:t></w:r></w:p>")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{body}{"".join(inner)}{sects[-1]}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _margins(path: Path) -> list[tuple]:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for sp in root.iter(f"{W}sectPr"):
        mar = sp.find(f"{W}pgMar")
        out.append((mar.get(f"{W}top"), mar.get(f"{W}right"),
                    mar.get(f"{W}bottom"), mar.get(f"{W}left")))
    return out


def _types(path: Path) -> list:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return [sp.find(f"{W}type").get(f"{W}val") if sp.find(f"{W}type") is not None else None
            for sp in root.iter(f"{W}sectPr")]


def test_last_section_takes_template_last(tmp_path):
    tpl = _docx(tmp_path / "tpl.docx", [_sect(1300, 1300), _sect(1580, 1680)])
    prod = _docx(tmp_path / "prod.docx", [_sect(1300, 1300), _sect(1300, 1300)])
    info = align_section_geometry(prod, tpl)
    assert info["changed"] is True, info
    mar = _margins(prod)
    assert mar[-1] == ("1580", "1680", "1020", "1300"), mar
    assert mar[0] == ("1300", "1300", "1020", "1300"), mar


def test_equal_section_count_maps_by_index(tmp_path):
    """节数相等时逐节对位（江苏师大 1826≠1800、湖南大学 1701≠1418）。

    评分器在节数相等时按序号配对比较；旧的「其余节←模板首节」会把模板首节的
    right/left 写到模板第 1 节上，节 1 永远差几十 twips。
    """
    tpl = _docx(tmp_path / "tpl.docx",
                [_sect(1440, 1826), _sect(1440, 1800), _sect(1440, 1800)])
    prod = _docx(tmp_path / "prod.docx",
                 [_sect(1300, 1300), _sect(1300, 1300), _sect(1300, 1300)])
    align_section_geometry(prod, tpl)
    assert _margins(prod) == [("1440", "1826", "1020", "1300"),
                              ("1440", "1800", "1020", "1300"),
                              ("1440", "1800", "1020", "1300")]


def test_single_section_product_uses_template_last(tmp_path):
    tpl = _docx(tmp_path / "tpl.docx", [_sect(1300, 1300), _sect(1580, 1680)])
    prod = _docx(tmp_path / "prod.docx", [_sect(1300, 1300)])
    align_section_geometry(prod, tpl)
    assert _margins(prod)[-1] == ("1580", "1680", "1020", "1300")


def test_single_section_template_applies_to_all(tmp_path):
    tpl = _docx(tmp_path / "tpl.docx", [_sect(1440, 1440, width=11906, height=16838)])
    prod = _docx(tmp_path / "prod.docx", [_sect(1300, 1300), _sect(1300, 1300)])
    align_section_geometry(prod, tpl)
    assert _margins(prod) == [("1440", "1440", "1020", "1300"),
                              ("1440", "1440", "1020", "1300")]


def test_idempotent_and_keeps_type(tmp_path):
    tpl = _docx(tmp_path / "tpl.docx", [_sect(1300, 1300), _sect(1580, 1680, typ="continuous")])
    prod = _docx(tmp_path / "prod.docx", [_sect(1300, 1300, typ="nextPage"),
                                          _sect(1300, 1300, typ="nextPage")])
    before_types = _types(prod)
    assert align_section_geometry(prod, tpl)["changed"] is True
    assert align_section_geometry(prod, tpl)["changed"] is False  # 幂等
    assert _types(prod) == before_types  # 不动 w:type
