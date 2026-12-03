"""模板边界锚镜像（EZI-0057）：角色计划饿死时的骨架兜底。

成因（重庆公告 7 节模板 vs 1 节产物实测）：角色词表只认
封面/声明/摘要/ABSTRACT/目录/正文/参考文献/致谢/附录——篇章式标题
（「第一篇 邀请书」「附表2：」）一个都认不出，产物整篇并成单个
title 块 → 0 切点 → 1 节。兜底：模板多节的每节首段锚在产物里按序
全中 → 1:1 镜像模板节骨架（产物第 k 节 = 模板第 k region，几何逐节照抄）。

本测试钉死：

T1. 饿死 + 全锚命中 → 镜像建节，pgMar 逐节照抄；apply 幂等（keep-existing）；
T2. 任一锚缺失 → 不镜像（角色计划 1 节维持，产物不动——不发明结构）；
T3. 角色计划 ≥2 节 → 镜像绝不接管（理由列不得出现「模板边界锚」）；
T4. 锚段前是表格（无处落分节符、不插空段）→ 该 region 并入前一节，其余照建；
T5. 单节模板 → 一律不镜像（沿用既有护栏）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

from earlyz.actions.section_geometry import (
    apply_section_plan,
    plan_sections,
)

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

A = (1134, 1418, 1134, 1418)     # 模板组一：封面/邀请书
B = (1134, 1191, 1134, 1304)     # 模板组二：技术要求/合同/经济
C = (1440, 1797, 1440, 1797)     # 模板组三：附件2 申请书


def _sect(mar: tuple[int, int, int, int], typ: str = "nextPage") -> str:
    top, right, bottom, left = mar
    return (f'<w:sectPr><w:type w:val="{typ}"/>'
            f'<w:pgSz w:w="11906" w:h="16838"/>'
            f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="{bottom}" '
            f'w:left="{left}" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')


def _write_docx(path: Path, inner: list[str], last_mar: tuple) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{"".join(inner)}{_sect(last_mar)}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _paras(texts: list[str]) -> list[str]:
    return [f'<w:p><w:r><w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>'
            for t in texts]


_TBL = '<w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>'


def _template_with_regions(path: Path) -> Path:
    """4 region 模板（篇章式锚）：封面 / 第一篇邀请书(A) / 第二篇技术要求(B) / 附件2(C)。"""
    regions = [
        (["竞争性谈判采购文件", "项目名称：某某课题"], A),
        (["第一篇  竞争性谈判邀请书", "邀请正文。"], A),
        (["第二篇 谈判项目名称、技术要求及限价", "技术正文。"], B),
        (["附表2：", "申请书正文。"], C),
    ]
    inner: list[str] = []
    for texts, mar in regions[:-1]:
        inner.extend(_paras(texts))
        inner.append(f"<w:p><w:pPr>{_sect(mar)}</w:pPr></w:p>")
    inner.extend(_paras(regions[-1][0]))
    return _write_docx(path, inner, C)


def _product_starved(path: Path, *, swap: tuple[str, str] | None = None,
                     tbl_before: str | None = None) -> Path:
    """饿死产物：篇章式锚文本全在（同模板族），无任何角色词表命中。
    （EZI-0075 迁移：原标记「附件2：」已被附件词表合法收编——角色计划优先于
    锚镜像；本夹具代表的是「词表外残余边界」场景，改用词表外的「附表2：」。
    swap = (原锚文本, 新文本)（T2 锚缺失）；tbl_before = 在该锚文本前插表格（T4）。"""
    texts = ["竞争性谈判采购文件", "项目名称：某某课题",
             "第一篇  竞争性谈判邀请书", "邀请正文。",
             "第二篇 谈判项目名称、技术要求及限价", "技术正文。",
             "附表2：", "申请书正文。", "结尾段。"]
    if swap:
        texts = [swap[1] if t == swap[0] else t for t in texts]
    inner: list[str] = []
    for t in texts:
        if tbl_before and t == tbl_before:
            inner.append(_TBL)
        inner.extend(_paras([t]))
    return _write_docx(path, inner, A)


def _margins(path: Path) -> list[tuple[str, ...]]:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for sp in root.iter(f"{W}sectPr"):
        mar = sp.find(f"{W}pgMar")
        out.append(tuple(mar.get(f"{W}{k}") for k in ("top", "right", "bottom", "left")))
    return out


def test_t1_starved_full_anchors_mirrors_template_skeleton(tmp_path: Path) -> None:
    tpl = _template_with_regions(tmp_path / "tpl.docx")
    prod = _product_starved(tmp_path / "prod.docx")
    info = plan_sections(str(prod), str(tpl))
    assert info["template_sections"] == 4
    assert info["sections_planned"] == 4, info
    reasons = [r for s in info["sections"] for r in s["reasons"]]
    assert sum("模板边界锚" in r for r in reasons) == 3, reasons
    res = apply_section_plan(str(prod), str(tpl))
    assert res["sections"] == 4 and res["created"] == 3, res
    m = _margins(prod)
    assert m == [tuple(map(str, A)), tuple(map(str, A)),
                 tuple(map(str, B)), tuple(map(str, C))], m
    # 幂等：P == E → keep-existing，一字不动
    again = apply_section_plan(str(prod), str(tpl))
    assert again["skipped"] == "keep-existing", again
    assert _margins(prod) == m


def test_t2_missing_anchor_no_mirror_no_invention(tmp_path: Path) -> None:
    tpl = _template_with_regions(tmp_path / "tpl.docx")
    prod = _product_starved(
        tmp_path / "prod.docx",
        swap=("第二篇 谈判项目名称、技术要求及限价", "第二篇 谈判项目名称（改过的锚）"))
    info = plan_sections(str(prod), str(tpl))
    assert not any("模板边界锚" in r
                   for s in info.get("sections") or [] for r in s["reasons"]), info
    before = _margins(prod)
    res = apply_section_plan(str(prod), str(tpl))
    assert res.get("skipped") in ("no-change-point", "keep-existing", "single-template"), res
    assert _margins(prod) == before


def _role_template(path: Path) -> Path:
    """角色友好模板：封面(title) / 摘要(abstract, A) / 正文(body, B)。"""
    regions = [
        (["某某大学毕业论文", "题目：某某"], A),
        (["摘  要", "摘要正文。"], A),
        (["1 绪论", "正文内容。"], B),
    ]
    inner: list[str] = []
    for texts, mar in regions[:-1]:
        inner.extend(_paras(texts))
        inner.append(f"<w:p><w:pPr>{_sect(mar)}</w:pPr></w:p>")
    inner.extend(_paras(regions[-1][0]))
    return _write_docx(path, inner, B)


def test_t3_role_plan_wins_mirror_never_takes_over(tmp_path: Path) -> None:
    """角色计划 ≥2 节（模板/产物角色词表命中）→ 镜像分支不接管。"""
    tpl = _role_template(tmp_path / "tpl.docx")
    prod = _write_docx(
        tmp_path / "prod.docx",
        _paras(["某某大学毕业论文", "题目：某某", "摘  要", "摘要正文。",
                "1 绪论", "正文内容。"]), A)
    info = plan_sections(str(prod), str(tpl))
    assert info["sections_planned"] >= 2, info
    assert not any("模板边界锚" in r
                   for s in info.get("sections") or [] for r in s["reasons"]), info


def test_t4_table_blocked_anchor_merges_into_previous(tmp_path: Path) -> None:
    """锚段前是表格 → 分节符无处落（不插空段）→ 该 region 并入前一节。"""
    tpl = _template_with_regions(tmp_path / "tpl.docx")
    prod = _product_starved(tmp_path / "prod.docx", tbl_before="附表2：")
    info = plan_sections(str(prod), str(tpl))
    assert info["sections_planned"] == 3, info
    res = apply_section_plan(str(prod), str(tpl))
    assert res["sections"] == 3, res
    m = _margins(prod)
    assert m == [tuple(map(str, A)), tuple(map(str, A)),
                 tuple(map(str, B))], m


def test_t5_single_template_never_mirrors(tmp_path: Path) -> None:
    tpl = _write_docx(tmp_path / "tpl.docx",
                      _paras(["竞争性谈判采购文件", "正文。"]), A)
    prod = _product_starved(tmp_path / "prod.docx")
    info = plan_sections(str(prod), str(tpl))
    assert info["skipped"] == "single-template", info
    assert info["sections_planned"] == 0, info
