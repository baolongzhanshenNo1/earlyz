"""节几何必须按模板逐节/按角色套用（EZI-0018）。

EZI-0016 把页边距判定改成**逐节按索引对齐比**后，本科/本科论文这一对仍 FAIL：
模板 8 节两套边距（封面/摘要 1417 组；目录/正文/参考文献/致谢/附录 1440 组），
产物 9 节（多一个「声明」节）却只有「模板首节 + 模板末节」两套几何——目录/正文/
参考文献/致谢全拿到封面边距。

本测试钉死：

A1. 节数相等 → 逐节按索引对位（与判定器同口径，即使角色顺序不同）；
A2. 节数不等 → 按角色（封面/声明/摘要/ABSTRACT/目录/正文/参考文献/致谢/附录）
    映射到模板同类节，禁止「其余节一律用模板首节」；
A3. 本科形态：产物目录/正文/参考文献/致谢必须拿模板正文那套（1440/1800），
    不得停在封面那套（1417/1701）；
A4. 角色认不出时退回旧的「末节←模板末节、其余←模板首节」；幂等、不动 w:type、
    不增删 sectPr。
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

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

#: 本科模板两套边距（EZI-0016 实测）
FRONT = (1417, 1701, 1134, 1701)   # 封面/声明/摘要/ABSTRACT
BODY = (1440, 1800, 1440, 1800)    # 目录/正文/参考文献/致谢/附录


def _sect(mar: tuple[int, int, int, int], typ: str = "nextPage") -> str:
    top, right, bottom, left = mar
    return (f'<w:sectPr><w:type w:val="{typ}"/>'
            f'<w:pgSz w:w="11906" w:h="16838"/>'
            f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="{bottom}" '
            f'w:left="{left}" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')


def _docx(path: Path, blocks: list[tuple[list[str], tuple[int, int, int, int]]],
          typ: str = "nextPage") -> Path:
    """``blocks`` = [(本节段落文本, 本节边距), ...]，最后一节放 body 级 sectPr。"""
    inner: list[str] = []
    for texts, mar in blocks[:-1]:
        for t in texts:
            inner.append(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>")
        inner.append(f"<w:p><w:pPr>{_sect(mar, typ)}</w:pPr></w:p>")
    for t in blocks[-1][0]:
        inner.append(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{"".join(inner)}'
           f'{_sect(blocks[-1][1], typ)}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _read(path: Path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _margins(path: Path) -> list[tuple[str, str, str, str]]:
    root = _read(path)
    out = []
    for sp in root.iter(f"{W}sectPr"):
        mar = sp.find(f"{W}pgMar")
        out.append(tuple(mar.get(f"{W}{k}") for k in ("top", "right", "bottom", "left")))
    return out


def _types(path: Path) -> list:
    root = _read(path)
    return [sp.find(f"{W}type").get(f"{W}val") if sp.find(f"{W}type") is not None else None
            for sp in root.iter(f"{W}sectPr")]


def _tpl(text: str, mar: tuple) -> tuple[list[str], tuple]:
    return ([text], mar)


def _bachelor_template(path: Path) -> Path:
    """本科模板 8 节：封面+声明 / 摘要 / ABSTRACT / 目录 / 正文 / 参考文献 / 致谢 / 附录。"""
    return _docx(path, [
        (["封面示例：", "毕业设计（论文）", "郑 重 声 明"], FRONT),
        (["摘□□要"], FRONT),
        (["ABSTRACT"], FRONT),
        (["目□□录", "1□绪论……………………1", "参考文献……………………59", "致谢……………………62"], BODY),
        (["1□绪论", "1.1□概述"], BODY),
        (["参考文献", "[1] 某某. 某某研究[J]. 某某学报，2020."], BODY),
        (["致谢", "感谢导师。"], BODY),
        (["附录", "附录正文。"], BODY),
    ])


def _bachelor_product(path: Path) -> Path:
    """本科产物 9 节：声明被拆成独立节（与判定器实测同形）。"""
    return _docx(path, [
        (["毕业设计（论文）", "Altera DDR IPCore"], FRONT),
        (["郑 重 声 明", "本人呈交的学位论文……"], FRONT),
        (["摘  要", "目前对于CCD相机……"], FRONT),
        (["ABSTRACT", "This paper is carried out……"], FRONT),
        (["目  录", "1 绪论4", "参考文献8", "致谢9"], FRONT),
        (["1 绪论", "IP就是常说的知识产权……"], FRONT),
        (["参考文献", "[1] 戴军，袁惠新……"], FRONT),
        (["致谢", "正文部分...."], FRONT),
        (["附录", "正文部分...."], BODY),
    ])


def test_equal_section_count_applies_template_per_index(tmp_path):
    """A1：节数相等时逐节对位，即使角色顺序与模板不同也不按角色跳。"""
    tpl = _docx(tmp_path / "tpl.docx", [
        _tpl("封面", (1400, 1300, 1100, 1300)),
        _tpl("参考文献", (1450, 1810, 1450, 1810)),
        _tpl("1 绪论", (1430, 1790, 1430, 1790)),
    ])
    prod = _docx(tmp_path / "prod.docx", [
        _tpl("封面", FRONT),
        _tpl("1 绪论", FRONT),
        _tpl("参考文献", FRONT),
    ])
    info = align_section_geometry(prod, tpl)
    assert info["mapping"] == "index", info
    assert _margins(prod) == [
        ("1400", "1300", "1100", "1300"),
        ("1450", "1810", "1450", "1810"),
        ("1430", "1790", "1430", "1790"),
    ]


def test_unequal_count_maps_by_role_not_first_section(tmp_path):
    """A2/A3：产物多一个「声明」节时，目录/正文/参考文献/致谢拿模板正文边距。"""
    tpl = _bachelor_template(tmp_path / "tpl.docx")
    prod = _bachelor_product(tmp_path / "prod.docx")
    info = align_section_geometry(prod, tpl)
    assert info["changed"] is True, info
    assert info["mapping"] == "role", info
    assert info["template_sections"] == 8 and info["sections"] == 9
    mar = _margins(prod)
    assert mar == [
        ("1417", "1701", "1134", "1701"),  # 封面
        ("1417", "1701", "1134", "1701"),  # 声明（模板里与封面同节）
        ("1417", "1701", "1134", "1701"),  # 摘要
        ("1417", "1701", "1134", "1701"),  # ABSTRACT
        ("1440", "1800", "1440", "1800"),  # 目录
        ("1440", "1800", "1440", "1800"),  # 正文
        ("1440", "1800", "1440", "1800"),  # 参考文献
        ("1440", "1800", "1440", "1800"),  # 致谢
        ("1440", "1800", "1440", "1800"),  # 附录
    ], mar
    # 不许停在封面那套（旧实现产物节 0~7 全是 1417 组）
    assert mar[4:8] == [("1440", "1800", "1440", "1800")] * 4


def test_body_subsections_keep_body_geometry(tmp_path):
    """正文被切成多节且子节没有标题时，沿用前一节（正文）几何，不掉回封面。"""
    tpl = _docx(tmp_path / "tpl.docx", [
        _tpl("封面", FRONT),
        _tpl("摘 要", FRONT),
        _tpl("目 录", BODY),
        _tpl("1 绪论", BODY),
        _tpl("参考文献", BODY),
    ])
    prod = _docx(tmp_path / "prod.docx", [
        _tpl("毕业设计（论文）", FRONT),
        _tpl("摘 要", FRONT),
        _tpl("目 录", FRONT),
        _tpl("1 绪论", FRONT),
        (["（无标题的续页）", "正文续页……"], FRONT),
        _tpl("参考文献", FRONT),
    ])
    align_section_geometry(prod, tpl)
    mar = _margins(prod)
    assert mar[2] == mar[3] == mar[4] == mar[5] == ("1440", "1800", "1440", "1800"), mar
    assert mar[0] == mar[1] == ("1417", "1701", "1134", "1701"), mar


def test_unrecognized_roles_fall_back_to_first_last(tmp_path):
    """A4：角色认不出时保持旧规则（单节产物 ← 模板末节）。"""
    tpl = _docx(tmp_path / "tpl.docx", [
        _tpl("段落0", (1300, 1300, 1020, 1300)),
        _tpl("段落1", (1580, 1680, 1020, 1300)),
    ])
    prod = _docx(tmp_path / "prod.docx", [_tpl("只有一节", (1200, 1200, 1000, 1200))])
    info = align_section_geometry(prod, tpl)
    assert info["mapping"] == "first-last", info
    assert _margins(prod)[-1] == ("1580", "1680", "1020", "1300")


def test_single_template_section_applies_to_all(tmp_path):
    tpl = _docx(tmp_path / "tpl.docx", [_tpl("唯一节", (1440, 1440, 1020, 1300))])
    prod = _docx(tmp_path / "prod.docx", [
        _tpl("甲", (1300, 1300, 1020, 1300)),
        _tpl("乙", (1300, 1300, 1020, 1300)),
    ])
    info = align_section_geometry(prod, tpl)
    assert info["mapping"] == "single-template", info
    assert _margins(prod) == [("1440", "1440", "1020", "1300")] * 2


def test_role_mapping_is_idempotent_and_keeps_type(tmp_path):
    """幂等；不动 w:type、不增删 sectPr。"""
    tpl = _bachelor_template(tmp_path / "tpl.docx")
    prod = _bachelor_product(tmp_path / "prod.docx")
    before_types = _types(prod)
    before_count = len(before_types)
    assert align_section_geometry(prod, tpl)["changed"] is True
    after = align_section_geometry(prod, tpl)
    assert after["changed"] is False, after
    assert len(_types(prod)) == before_count
    assert _types(prod) == before_types


def test_role_mapping_with_fewer_product_sections(tmp_path):
    """产物节比模板少：只按能对上的角色取几何，没对上的模板节跳过。"""
    tpl = _bachelor_template(tmp_path / "tpl.docx")
    prod = _docx(tmp_path / "prod.docx", [
        _tpl("封面", FRONT),
        _tpl("摘 要", FRONT),
        _tpl("1 绪论", FRONT),
        _tpl("参考文献", FRONT),
    ])
    info = align_section_geometry(prod, tpl)
    assert info["mapping"] == "role", info
    assert _margins(prod) == [
        ("1417", "1701", "1134", "1701"),
        ("1417", "1701", "1134", "1701"),
        ("1440", "1800", "1440", "1800"),
        ("1440", "1800", "1440", "1800"),
    ]
