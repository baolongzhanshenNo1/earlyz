"""EZI-0042：封面与扉页是两个页面单元 —— 扉页首段必须另起一页。

缺陷（真机，矿大 2-1-1 硕士论文）：产物第 1 页把「封面 + 扉页」挤成一页（渲染可见
两处「硕 士 学 位 论 文」），第 2 页整页纯空白（PNG 9.9KB）。结构侧：源稿 1 节、封面
与扉页之间没有任何分页/分节符——靠封面高度自然溢出分页；产物把封面格式调小后溢出
消失，扉页并进封面页，扉页末尾那条 ``nextPage`` 分节符再强开一页 → 空白页 2
（Word COM 实测：``s1=[1..1] s2=[3..11]``；加 pbb 后 ``s1=[1..2] s2=[3..11]``）。

守卫口径：
* 只在**语义位置**建分页（封面大标题在封面区里重复出现 + 之后有「中文题目：」字段），
  不照抄源（源里没有分页）、也不按高度猜；
* 只加 ``w:pageBreakBefore``，不动节结构、不删任何已有分页/空白页（源稿有意的留白）；
* 已有分页（pbb / ``w:br type=page`` / 非 continuous 分节符）时不重复加（幂等）；
* 模板没表达前置区分页（单节或首节不是封面）时不发明结构。

EZI-0048 补同一缺陷的另一个模板形状：封面标题写作「硕士**专业学位**论文」（层次 +
学位类型 + 文献三段）。旧词表把层次与类型混在一个前缀表里，只剩 `专业学位论文` 拼不进
后缀表 → 整段判据被跳过，封面与内封又挤回一页。这里钉住三种写法都必须认出、必须切，
以及「没有重复大标题」时仍然不许切。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from lxml import etree

from earlyz.actions.new_actions import (
    ensure_cover_page_unit_breaks,
    plan_cover_page_units,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

CT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def _p(text: str = "", *, pbb: bool = False, sect: str = "",
       pstyle: str = "") -> str:
    """一个段落；``sect`` 传 ``w:type`` 值（nextPage/continuous）= 这段结束本节。"""
    inner = ""
    if pbb:
        inner += "<w:pageBreakBefore/>"
    if pstyle:
        inner = f'<w:pStyle w:val="{pstyle}"/>' + inner
    if sect:
        inner += f'<w:sectPr><w:type w:val="{sect}"/></w:sectPr>'
    ppr = f"<w:pPr>{inner}</w:pPr>" if inner else ""
    run = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    return f"<w:p>{ppr}{run}</w:p>"


def _docx(path: Path, body: str, sect_body: str = "<w:sectPr/>") -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}{sect_body}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


#: 封面（7 段）+ 扉页（8 段）——与矿大 2-1-1 产物同形：大标题只出现两次，
#: 第二次就是扉页首段（源稿靠高度溢出分页，产物里溢出消失了）。
COVER = [
    "", "硕 士 学 位 论 文", "煤中伴生元素的地质地球化学习性与富集模式",
    "作    者：", "学科专业：", "导    师：",
    "中图分类号：   xxxxx                     单位代码： 11413",
    "UDC分类号：   xxxxx                    密 级： 公开",
]
TITLE_PAGE = [
    "硕 士 学 位 论 文",
    "中文题目：煤中伴生元素的地质地球化学习性与富集模式",
    "英文题目：Geological-geochemical Behaviors",
    "作    者：                    学    号：",
    "学科专业：                    研究方向：",
    "导    师：                    职    称：",
    "学习方式：                    论文提交日期：20xx年xx月xx日",
    "中国矿业大学（北京）",
]
FRONT = ["独创性声明", "本人声明所呈交的学位论文是我个人在导师指导下进行的研究工作。", "摘  要"]


def _pro_cover(degree: str = "硕士", kind: str = "") -> list[str]:
    """专业学位封面（3-3-1 法律硕士同形，EZI-0048）：标题 = 层次 + 学位类型 + 文献。

    ``kind`` 给大摘要版留后缀（``硕士专业学位论文摘要``）。封面标题**不带空格**，
    内封那行**带空格**——判据靠归一后相等，这里顺手把归一也钉住。
    """
    return [
        "", f"{degree}专业学位论文{kind}", "PPP 协议准用缔约过失责任研究——以 33 个司法案例为样本",
        "作       者：", "专业学位类别：       法律", "专业学位领域：",
        "中图分类号：   xxxxx                     单位代码：   11413",
        "UDC分类号：   xxxxx                     密    级：   公开",
    ]


def _pro_title_page(degree: str = "硕士", kind: str = "") -> list[str]:
    """内封（扉页）：首段重复同一行大标题，后面才有中英文题目字段。"""
    spaced = " ".join(f"{degree}专业学位论文{kind}")
    return [
        spaced,
        "中文题目：PPP 协议准用缔约过失责任研究——以 33 个司法案例为样本",
        "英文题目：Research on the Application of Analogy of Liability",
        "作        者：                  学        号：",
        "专业学位类别：     法律         专业学位领域：",
        "校 内 导 师：                  校 外 导 师：",
        "中国矿业大学（北京）",
    ]


def _body(cover=COVER, title_page=TITLE_PAGE, front=FRONT, *, sect_at_title_page: str = "") -> str:
    """拼正文；``sect_at_title_page`` = 扉页末段上的分节符（真产物就是这样）。"""
    out = []
    for t in cover:
        out.append(_p(t))
    for i, t in enumerate(title_page):
        sect = sect_at_title_page if i == len(title_page) - 1 else ""
        out.append(_p(t, sect=sect))
    for t in front:
        out.append(_p(t))
    return "".join(out)


def _template(path: Path, *, sections: int = 2) -> Path:
    """模板：首节封面、次节声明（≥2 节时才允许产物建「扉页」页）。"""
    if sections <= 1:
        return _docx(path, _p("封面标题") + _p("摘 要"))
    body = (_p("封面标题") + _p("硕士 学位 论文") + _p("作 者：", sect="nextPage")
            + _p("独创性声明") + _p("摘  要"))
    return _docx(path, body)


def _read_doc(path: Path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _paras(path: Path):
    root = _read_doc(path)
    return [el for el in root.find(W + "body") if el.tag == f"{W}p"]


def _texts(path: Path) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in _paras(path)]


def test_plan_points_at_title_page_heading(tmp_path):
    """扉页首段 = 封面大标题的重复（第 8 段），不是「中图分类号」也不是摘要。"""
    doc = _docx(tmp_path / "p.docx", _body())
    plan = plan_cover_page_units(_read_doc(doc))
    assert plan["skipped"] is None
    assert plan["index"] == 8
    assert plan["text"] == "硕 士 学 位 论 文"
    assert plan["block"] == [0, 15]


def test_inserts_page_break_before_title_page(tmp_path):
    """封面/扉页之间加 pbb（只加页属性：节数不变、段落数不变、其他段不动）。"""
    doc = _docx(tmp_path / "p.docx", _body())
    tpl = _template(tmp_path / "tpl.docx")
    before = _texts(doc)

    info = ensure_cover_page_unit_breaks(doc, tpl)

    assert info["changed"] is True and info["errors"] == []
    assert info["inserted"] == [{"index": 8, "text": "硕 士 学 位 论 文"}]
    paras = _paras(doc)
    # 段落数不变（不插空段）、节数不变（不加分节符）
    assert len(paras) == len(before)
    assert len(list(_read_doc(doc).iter(f"{W}sectPr"))) == 1
    pbb = [i for i, p in enumerate(paras)
           if (p.find(f"{W}pPr") is not None
               and p.find(f"{W}pPr").find(f"{W}pageBreakBefore") is not None)]
    assert pbb == [8]
    assert _texts(doc) == before


def test_page_break_is_idempotent(tmp_path):
    """重复编译不得加第二个 pbb（第二次 changed=False）。"""
    doc = _docx(tmp_path / "p.docx", _body())
    tpl = _template(tmp_path / "tpl.docx")
    assert ensure_cover_page_unit_breaks(doc, tpl)["changed"] is True
    second = ensure_cover_page_unit_breaks(doc, tpl)
    assert second["changed"] is False
    assert second["skipped"] == "already-pageBreakBefore"
    assert len(list(_read_doc(doc).iter(f"{W}pageBreakBefore"))) == 1


def test_existing_section_break_is_not_duplicated(tmp_path):
    """扉页已经是新的一节（分节符 nextPage）时不重复加 pbb。"""
    # 封面最后一段带分节符 = 真机上「封面单独一节、扉页从下一节开始」的形态
    body = ("".join(_p(t) for t in COVER[:-1]) + _p(COVER[-1], sect="nextPage")
            + "".join(_p(t) for t in TITLE_PAGE + FRONT))
    doc = _docx(tmp_path / "p.docx", body)
    tpl = _template(tmp_path / "tpl.docx")
    info = ensure_cover_page_unit_breaks(doc, tpl)
    assert info["changed"] is False
    assert info["skipped"] == "already-section-break"
    assert len(list(_read_doc(doc).iter(f"{W}pageBreakBefore"))) == 0


def test_manual_page_break_before_title_page_is_kept(tmp_path):
    """前面已有 ``w:br type="page"`` 时不再加（不重复分页 → 不会多出空白页）。"""
    body = ("".join(_p(t) for t in COVER[:-1])
            + f'<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            + "".join(_p(t) for t in TITLE_PAGE + FRONT))
    doc = _docx(tmp_path / "p.docx", body)
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is False
    assert info["skipped"] == "already-break-run"


def test_no_title_page_shape_is_untouched(tmp_path):
    """没有「重复大标题 + 题目字段」的封面（合同/期刊）一律不动。"""
    body = "".join(_p(t) for t in [
        "技术服务合同", "甲方：某某公司", "乙方：某某公司", "第一条 服务内容", "摘  要",
    ])
    doc = _docx(tmp_path / "p.docx", body)
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is False
    assert info["skipped"] in ("cover-title-not-recognized", "no-title-page-heading")


def test_repeated_title_without_title_field_is_untouched(tmp_path):
    """封面区里重复写标题但**没有**「中文题目：」字段 → 不像扉页，不动。"""
    title_page = ["硕 士 学 位 论 文", "作    者：        ", "学科专业：        "]
    doc = _docx(tmp_path / "p.docx", _body(title_page=title_page))
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is False
    assert info["skipped"] == "no-title-page-field"


def test_single_section_template_does_not_invent_pages(tmp_path):
    """模板没表达前置区（单节）→ 不发明「扉页」页。"""
    doc = _docx(tmp_path / "p.docx", _body())
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl1.docx", sections=1))
    assert info["changed"] is False
    assert info["skipped"] == "template-no-front-pages"
    assert len(list(_read_doc(doc).iter(f"{W}pageBreakBefore"))) == 0


def test_page_break_sits_in_schema_order(tmp_path):
    """``w:pageBreakBefore`` 必须排在 pStyle/keepNext 之后、spacing/rPr 之前。

    位置写错 Word 直接判文档损坏（CT_PPr 是 sequence），所以钉死。
    """
    doc = _docx(tmp_path / "p.docx", _body())
    assert ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))["changed"]
    ppr = _paras(doc)[8].find(f"{W}pPr")
    tags = [etree.QName(c).localname for c in ppr]
    assert "pageBreakBefore" in tags
    i = tags.index("pageBreakBefore")
    assert all(t not in tags[:i] for t in ("spacing", "ind", "jc", "rPr", "sectPr"))


def test_intentional_blank_pages_are_not_deleted(tmp_path):
    """A3 反例：源稿有意的空段分页（空段 + pbb）原样保留，一个都不删。"""
    body = (_p("", pbb=True) + "".join(_p(t) for t in COVER[1:])
            + "".join(_p(t) for t in TITLE_PAGE)
            + _p("", pbb=True)                       # 摘要前有意留白（空段分页）
            + "".join(_p(t) for t in FRONT))
    doc = _docx(tmp_path / "p.docx", body)
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is True
    paras = _paras(doc)
    # 空段一个都没被删/被合
    assert len(paras) == 1 + len(COVER) - 1 + len(TITLE_PAGE) + 1 + len(FRONT)
    pbb_idx = [i for i, p in enumerate(paras)
               if p.find(f"{W}pPr") is not None
               and p.find(f"{W}pPr").find(f"{W}pageBreakBefore") is not None]
    # 原有的两处（首个空段、摘要前空段）+ 新加的扉页首段，顺序与位置都对
    assert pbb_idx == [0, len(COVER), len(COVER) + len(TITLE_PAGE)]


# ── EZI-0048：封面标题写作「硕士**专业学位**论文」的同一缺陷 ──────────────
# 旧词表 `(?:本科|硕士|…|专业学位|专业)?(?:学位论文|…)` 把「层次」与「学位类型」
# 混在一个可选前缀里：`硕士` 吃掉后剩 `专业学位论文`，后缀表里没有 → 判据整段跳过
# → 封面与内封挤回一页、第 2 页纯白（3-3-1 法律硕士真机）。断言的是「认出并切」，
# 而不是「换个写法也能认出」的软判定。


@pytest.mark.parametrize("degree,kind", [("硕士", ""), ("博士", ""), ("硕士", "摘要")])
def test_professional_degree_cover_title_is_recognized(tmp_path, degree, kind):
    """`硕士/博士专业学位论文`（含大摘要版后缀）必须认出，并把扉页首段指出来。"""
    cover, title_page = _pro_cover(degree, kind), _pro_title_page(degree, kind)
    doc = _docx(tmp_path / "p.docx", _body(cover=cover, title_page=title_page))
    plan = plan_cover_page_units(_read_doc(doc))
    assert plan["skipped"] is None
    assert plan["index"] == len(cover)
    assert plan["text"] == title_page[0]
    assert plan["block"] == [0, len(cover) + len(title_page) - 1]


@pytest.mark.parametrize("degree", ["硕士", "博士"])
def test_professional_degree_title_page_starts_new_page(tmp_path, degree):
    """落地断言：pbb 只加在扉页首段；段落数/节数不变、文字一个字不动。"""
    cover, title_page = _pro_cover(degree), _pro_title_page(degree)
    doc = _docx(tmp_path / "p.docx", _body(cover=cover, title_page=title_page))
    before = _texts(doc)

    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))

    assert info["changed"] is True and info["errors"] == []
    assert info["inserted"] == [{"index": len(cover), "text": title_page[0]}]
    paras = _paras(doc)
    assert len(paras) == len(before)
    assert len(list(_read_doc(doc).iter(f"{W}sectPr"))) == 1
    pbb = [i for i, p in enumerate(paras)
           if p.find(f"{W}pPr") is not None
           and p.find(f"{W}pPr").find(f"{W}pageBreakBefore") is not None]
    assert pbb == [len(cover)]
    assert _texts(doc) == before


def test_professional_degree_without_repeated_title_is_untouched(tmp_path):
    """负例：专业学位封面但内封**没有**重复大标题（直接以「中文题目：」开场）→ 不切。

    词表只负责「这行字像不像封面大标题」，切页仍要「重复标题 + 题目字段」两个硬条件
    同时成立；这里去掉重复标题，必须退回 `no-title-page-heading`。
    """
    doc = _docx(tmp_path / "p.docx",
                _body(cover=_pro_cover("硕士"), title_page=_pro_title_page("硕士")[1:]))
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is False
    assert info["skipped"] == "no-title-page-heading"
    assert len(list(_read_doc(doc).iter(f"{W}pageBreakBefore"))) == 0


def test_professional_degree_without_title_field_is_untouched(tmp_path):
    """负例：重复了大标题但**没有**「中文题目：」字段 → 不像内封，仍不动（硬条件 2）。"""
    title_page = _pro_title_page("硕士")[:1] + ["作        者：        ", "专业学位类别：        "]
    doc = _docx(tmp_path / "p.docx", _body(cover=_pro_cover("硕士"), title_page=title_page))
    info = ensure_cover_page_unit_breaks(doc, _template(tmp_path / "tpl.docx"))
    assert info["changed"] is False
    assert info["skipped"] == "no-title-page-field"
