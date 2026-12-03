# -*- coding: utf-8 -*-
"""EZI-0014 回归护栏：引擎不得给非标题段落新增 outlineLvl。

实测由来（2026-11-16 交大中期检查报告）：模板规范把 outline_lvl 当「可移植
类型属性」抄进非标题角色规则（affiliation 规则的 expected 里带 outline_lvl=0，
decompiler `_PORTABLE_TYPED_KEYS` 含 outline_lvl），`set_paragraph_format` 按
role 批量下发后，封面表单字段「学院 （系）:」被打上一级大纲级别。`outlineLvl`
正是 Word 判定「进目录/进导航」的依据 → 表单字段作为一条一级条目进 TOC。

两条防线：
① 计划层：非标题角色动作不得带 outline_lvl（`_drop_non_heading_outline_levels`）——
   必须在 TOC 生成之前拦住，否则目录已经把它收进去了；
② 交付前：`strip_invented_outline_levels` 按「源文档没有 + 不是标题」收口
   （A1 不变量：产物 outlineLvl 集合 ⊆ 源文档 ∪ 真标题集合）。

保留红线（A3）：真标题（22pt）与源文档自带的大纲级别一律不动——不许为了
「干净」把真标题也摘了。

EZI-0023 续（同一条红线的另一半）：上面管「不得**新增**」，本文件第 ④ 段管
「不得**照搬**」——源文档自己标成 `outlineLvl=0` 的条款项（东台招标 14 段）、
以及引擎按「一、」编号认成一级的公告条目，都不是模板意义的一级标题。判据是
文档级事实 `chapter_tier`（一级层级是否已被「第X章」占据）：章层级文档里
「一、」只能是条款，但**无章标题的报告/公文类必须保持旧行为**（「一、」就是
一级）——所以这个事实默认不生效，只在能证明「文档有章层级」时生效。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions.cover_guard import strip_invented_outline_levels
from earlyz.pipeline.format_compiler import _drop_non_heading_outline_levels

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NSW = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# ── docx 夹具 ───────────────────────────────────────────────────────

def _p(text: str, *, ol: int | None = None, sz: int | None = None,
       style: str | None = None, jc: str | None = None) -> str:
    """段落 XML；sz 用「半磅」（44 = 22pt）。"""
    ppr = ""
    inner = ""
    if style:
        inner += f'<w:pStyle w:val="{style}"/>'
    if ol is not None:
        inner += f'<w:outlineLvl w:val="{ol}"/>'
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    if inner:
        ppr = f"<w:pPr>{inner}</w:pPr>"
    rpr = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz is not None else ""
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _table(*cells: str) -> str:
    rows = "".join(f"<w:tr><w:tc>{c}</w:tc></w:tr>" for c in cells)
    return f"<w:tbl>{rows}</w:tbl>"


def _write_docx(path, body: str):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{NSW}"><w:body>{body}<w:sectPr/></w:body></w:document>')
    ct = ('<?xml version="1.0"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships '
                   'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" '
                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                   'Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", rels)
        z.writestr("word/document.xml", doc)
    return path


def _outline(path) -> dict[str, str]:
    """归一文本 → outlineLvl（只取带文字的段）。"""
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = {}
    for p in root.iter(f"{W}p"):
        ppr = p.find(f"{W}pPr")
        ol = ppr.find(f"{W}outlineLvl") if ppr is not None else None
        if ol is None:
            continue
        txt = "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
        if txt:
            out[txt] = ol.get(f"{W}val")
    return out


def _run_sizes(path) -> dict[str, list[str]]:
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = {}
    for p in root.iter(f"{W}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
        sizes = []
        for r in p.iter(f"{W}r"):
            rpr = r.find(f"{W}rPr")
            sz = rpr.find(f"{W}sz") if rpr is not None else None
            if sz is not None:
                sizes.append(sz.get(f"{W}val"))
        if txt:
            out[txt] = sorted(set(sizes))
    return out


# 交大中期原样（源文档两段自带 outlineLvl=0，第三段是引擎新增的表单字段）
_SRC = (
    _p("SHANGHAI JIAO TONG UNIVERSITY", ol=0, sz=36)
    + _p("本科生毕业设计（论文）中期检查报告", ol=0, sz=44)
    + _p("论文题目：")
    + _p("学院 （系）:")
    + _p("教务处制表")
)


def _src(tmp_path, name: str = "src.docx"):
    return _write_docx(tmp_path / name, _SRC)


def _prod(tmp_path, name: str = "prod.docx"):
    return _write_docx(
        tmp_path / name,
        _p("SHANGHAI JIAO TONG UNIVERSITY", ol=0, sz=36)
        + _p("本科生毕业设计（论文）中期检查报告", ol=0, sz=44)
        + _p("论文题目：")
        + _p("学院 （系）:", ol=0, sz=21)     # ← 引擎新增的表单字段
        + _p("教务处制表"),
    )


# ── ① 缺陷本体（A2）─────────────────────────────────────────────────

def test_strips_outline_from_form_field(tmp_path):
    src, prod = _src(tmp_path), _prod(tmp_path)
    info = strip_invented_outline_levels(prod, src)

    assert info["stripped"] == 1
    assert info["kept_inherited"] == 2
    got = _outline(prod)
    assert "学院 （系）:" not in got, "封面表单字段不得带大纲级别（会进目录）"
    assert got == {"SHANGHAI JIAO TONG UNIVERSITY": "0",
                   "本科生毕业设计（论文）中期检查报告": "0"}


def test_keeps_true_heading_level_and_font(tmp_path):
    """A3：真标题的 outlineLvl=0 与 22pt 字号都不得被「洗干净」。"""
    src, prod = _src(tmp_path), _prod(tmp_path)
    strip_invented_outline_levels(prod, src)

    got = _outline(prod)
    assert got.get("本科生毕业设计（论文）中期检查报告") == "0"
    assert _run_sizes(prod)["本科生毕业设计（论文）中期检查报告"] == ["44"]  # 22pt


def test_inherited_source_marks_kept(tmp_path):
    """源文档自己标错的封面行（拉丁大写）不在本 issue 职责内 → 原样保留。"""
    src, prod = _src(tmp_path), _prod(tmp_path)
    strip_invented_outline_levels(prod, src)
    assert _outline(prod).get("SHANGHAI JIAO TONG UNIVERSITY") == "0"


def test_idempotent(tmp_path):
    src, prod = _src(tmp_path), _prod(tmp_path)
    assert strip_invented_outline_levels(prod, src)["stripped"] == 1
    second = strip_invented_outline_levels(prod, src)
    assert second["stripped"] == 0
    assert second["applied"] is True


# ── ② 真标题不得被误剥 ──────────────────────────────────────────────

def test_keeps_engine_added_real_headings(tmp_path):
    """引擎给真标题新加的大纲级别必须留（源文档没有也要留）。

    EZI-0023 口径：这份夹具同时有「第 1 章 引言」/「第一章 绪论」→ 章层级文档，
    所以两个「0 级但非章级」的形态被收口（「一、技术部分」= 章内编号条目、
    「1 INTRODUCTION」= 与章层级冲突的编号形态）；其余 7 种真标题（编号章/小节/
    摘要/参考文献/附录/英文 REFERENCES/标题样式）照旧保留。
    """
    src = _write_docx(tmp_path / "src2.docx", _p("正文一段。"))
    prod = _write_docx(
        tmp_path / "prod2.docx",
        _p("第 1 章 引言", ol=0, sz=36)
        + _p("1.1 研究背景", ol=1, sz=28)
        + _p("一、技术部分", ol=0, sz=36)
        + _p("ABSTRACT", ol=0, sz=36)
        + _p("参考文献", ol=0, sz=36)
        + _p("APPENDIX A", ol=0, sz=36)
        + _p("REFERENCES", ol=0, sz=36)
        + _p("1 INTRODUCTION", ol=0, sz=24)
        + _p("第一章 绪论", ol=0, style="Heading1"),
    )
    info = strip_invented_outline_levels(prod, src)
    assert info["chapter_tier"] is True
    assert info["stripped"] == 2, info["details"]
    assert {d["text"] for d in info["details"]} == {"一、技术部分", "1 INTRODUCTION"}
    assert len(_outline(prod)) == 7


def test_strips_table_cell_and_lone_caps_line(tmp_path):
    """表格内段落 / 新增的封面大写行不是标题 → 剥。"""
    src = _write_docx(tmp_path / "src3.docx", _p("正文一段。"))
    prod = _write_docx(
        tmp_path / "prod3.docx",
        _p("SHANGHAI JIAO TONG UNIVERSITY", ol=0, sz=36)   # 源没有，纯封面行
        + _table(_p("12Gb 2端口SAS HBA卡（支持8个SAS口）", ol=0))
        + _p("本合同文本供双方参照执行。", ol=0),
    )
    info = strip_invented_outline_levels(prod, src)
    assert info["stripped"] == 3
    assert _outline(prod) == {}


# ── ③ 计划层：非标题角色不得下发 outline_lvl ────────────────────────

def test_plan_drops_outline_for_non_heading_roles():
    actions = [
        {"action": "set_paragraph_format",
         "params": {"selector": {"semantic_role": "affiliation"},
                    "properties": {"outline_lvl": 0, "font_size_pt": 10.5}}},
        # 只剩 outline_lvl → 整条撤掉（空 properties 只会空跑一趟）
        {"action": "set_paragraph_format",
         "params": {"selector": {"semantic_role": "body"},
                    "properties": {"outline_lvl": 2}}},
        {"action": "set_paragraph_format",
         "params": {"selector": {"semantic_role": "heading1", "title_key": "摘要"},
                    "properties": {"outline_lvl": 0}}},
        {"action": "set_paragraph_format",
         "params": {"selector": {"semantic_role": "heading3"},
                    "properties": {"outline_lvl": 2}}},
        {"action": "set_paragraph_format",
         "params": {"selector": {"semantic_role": "refs_heading"},
                    "properties": {"outline_lvl": 0}}},
        # 无角色（node_id/text 定位）→ 不猜，留给交付前守卫
        {"action": "set_paragraph_format",
         "params": {"selector": {}, "properties": {"outline_lvl": 0}}},
    ]
    info = _drop_non_heading_outline_levels(actions)

    assert info["dropped"] == 2
    assert info["roles"] == ["affiliation", "body"]
    assert len(actions) == 5, "body 那条只剩 outline_lvl，应整条撤掉"
    roles = [(a["params"]["selector"].get("semantic_role") or "") for a in actions]
    assert roles == ["affiliation", "heading1", "heading3", "refs_heading", ""]
    assert "outline_lvl" not in actions[0]["params"]["properties"]
    assert actions[0]["params"]["properties"]["font_size_pt"] == 10.5   # 字号照旧下发
    assert actions[1]["params"]["properties"]["outline_lvl"] == 0       # 标题规则不动
    assert actions[2]["params"]["properties"]["outline_lvl"] == 2
    assert actions[3]["params"]["properties"]["outline_lvl"] == 0       # 后置章节不动
    assert actions[4]["params"]["properties"]["outline_lvl"] == 0       # 无角色不动


# ── ④ EZI-0023：不得照搬源文档的错级别 ────────────────────────────────
# 这一段的判据是**文档级事实** `chapter_tier`：一级层级已被「第X章」占据。
# 东台招标实测（34 段「一级标题」逐段归因）：真章标题 3 / 源标 outlineLvl=0 的
# 条款项 14 / 源 2 级被抬 1 / 源无级别被引擎按「一、」认成一级 16。
# 这里的每条断言都对应那份归因表的一行，正反例成对：章层级文档改，报告类不改。


def _roles(path) -> dict[str, tuple[str, int | None]]:
    """归一文本 → (语义角色, heading_level)。走真分析器，不调私有分支。"""
    from earlyz.ir.analyzer import analyze_document

    ir = analyze_document(path)
    return {(p.text or "").strip(): (p.semantic_role, p.heading_level)
            for p in ir.paragraphs if (p.text or "").strip()}


def _para_props(path, text: str) -> tuple[str | None, list[str]]:
    """某段的 (jc, run 字号列表)；用来钉「真章标题 16pt/center 不变」。"""
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    for p in root.iter(f"{W}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
        if txt != text:
            continue
        ppr = p.find(f"{W}pPr")
        jc = ppr.find(f"{W}jc") if ppr is not None else None
        sizes = []
        for r in p.iter(f"{W}r"):
            sz = r.find(f"{W}rPr/{W}sz") if r.find(f"{W}rPr") is not None else None
            if sz is not None:
                sizes.append(sz.get(f"{W}val"))
        return (jc.get(f"{W}val") if jc is not None else None), sizes
    raise AssertionError(f"段落不存在: {text}")


def test_cn_h1_needs_chapter_tier_to_count_as_level1():
    """A2 判据本体：同样是「一、」，两种文档结论相反。"""
    from earlyz.ir.analyzer import _is_cn_numbered_heading

    assert _is_cn_numbered_heading("一、项目基本情况") == "heading1"       # 报告/公文
    assert _is_cn_numbered_heading("一、项目基本情况", chapter_tier=True) is None
    # 二级/三级不受影响（它们本来就不是一级，改它们会动别的模板的层级）
    assert _is_cn_numbered_heading("（一）调查对象", chapter_tier=True) == "heading2"
    assert _is_cn_numbered_heading("1、调查方法", chapter_tier=True) == "heading3"


def test_announcement_item_is_not_heading1_when_chapters_exist(tmp_path):
    """A2：章层级文档里「一、xx」是公告条目/合同条款 → body（不是一级）。"""
    doc = _write_docx(
        tmp_path / "announce.docx",
        _p("第一章 投标人须知", ol=0, sz=32, jc="center")
        + _p("一、项目基本情况")
        + _p("三、获取招标文件")
        + _p("一、甲方职责")
        + _p("本合同自双方签字之日起生效。"),
    )
    roles = _roles(doc)
    assert roles["第一章 投标人须知"] == ("heading1", 1)
    for t in ("一、项目基本情况", "三、获取招标文件", "一、甲方职责"):
        assert roles[t] == ("body", None), f"{t} 在章层级文档里不得升成一级"


def test_report_without_chapter_titles_keeps_cn_level1(tmp_path):
    """A2 反面：无章标题的报告/公文类必须保持旧行为（不许「一、」整类掉标题）。"""
    doc = _write_docx(
        tmp_path / "report.docx",
        _p("一、调查背景")
        + _p("（一）调查对象")
        + _p("本次调查覆盖三个街道。"),
    )
    roles = _roles(doc)
    assert roles["一、调查背景"][0] == "heading1", "报告类「一、」就是一级标题"
    assert roles["（一）调查对象"][0] == "heading2"


def test_source_outline_level_on_clause_is_not_inherited(tmp_path):
    """A3：源文档自带 outlineLvl=0 的条款项/数字不得被继承成一级标题。"""
    doc = _write_docx(
        tmp_path / "source_ol.docx",
        _p("第一章 投标人须知", ol=0, sz=32, jc="center")
        + _p("2.采购代理机构信息", ol=0)
        + _p("1.供货时间及地点", ol=0)
        + _p("2.质量及验收方法", ol=0)
        + _p("60天", ol=0)
        + _p("1.6", ol=0)
        + _p("2.2", ol=0),
    )
    roles = _roles(doc)
    assert roles["第一章 投标人须知"] == ("heading1", 1)   # 真章标题照旧
    for t in ("2.采购代理机构信息", "1.供货时间及地点", "2.质量及验收方法",
              "60天", "1.6", "2.2"):
        assert roles[t] == ("body", None), f"{t} 的源 0 级不得照搬"


def test_single_level_numeric_item_not_promoted_in_chapter_doc(tmp_path):
    """「6. 投标函」= 章内条目（源 2 级）：章层级文档里不得被 `1 绪论` 分支抬成一级。"""
    doc = _write_docx(
        tmp_path / "fmt.docx",
        _p("第二章  投标文件格式", ol=0, sz=32, jc="center")
        + _p("6. 投 标 函", ol=1)
        + _p("1.报价一览表（一标段）", ol=1),
    )
    roles = _roles(doc)
    assert roles["第二章  投标文件格式"] == ("heading1", 1)
    assert roles["6. 投 标 函"] == ("heading2", 2)
    assert roles["1.报价一览表（一标段）"] == ("heading2", 2)


def test_true_chapter_keeps_level0_and_16pt_center(tmp_path):
    """A4：真章标题 outlineLvl=0 + 16pt + center 都不得被「洗干净」。"""
    src = _write_docx(
        tmp_path / "s4.docx",
        _p("第一章 投标人须知", ol=0, sz=32, jc="center") + _p("一、项目基本情况"),
    )
    prod = _write_docx(
        tmp_path / "p4.docx",
        _p("第一章 投标人须知", ol=0, sz=32, jc="center") + _p("一、项目基本情况"),
    )
    info = strip_invented_outline_levels(prod, src)
    assert info["stripped"] == 0, info["details"]
    assert _outline(prod) == {"第一章 投标人须知": "0"}
    jc, sizes = _para_props(prod, "第一章 投标人须知")
    assert jc == "center" and sizes == ["32"]        # 32 半磅 = 16pt


def test_chapter_tier_inferred_from_lxml_tree(tmp_path):
    """动作层（`ensure_heading_outline` 等）只拿得到段落：靠 getroottree 反查文档。

    反查不到（游离副本）必须退回 False —— 宁可旧行为，不凭半截树猜文档结构。
    """
    from lxml import etree

    from earlyz.ir.analyzer import _chapter_tier

    root = etree.fromstring(
        f'<w:document xmlns:w="{NSW}"><w:body>'
        + _p("第一章 投标人须知", ol=0)
        + _p("一、项目基本情况")
        + "</w:body></w:document>"
    )
    body = root.find(f"{W}body")
    chapter, clause = body.findall(f"{W}p")[0], body.findall(f"{W}p")[1]
    assert _chapter_tier(chapter) is True
    assert _chapter_tier(clause) is True                      # 同文档同结论
    detached = etree.fromstring(etree.tostring(clause))        # 游离副本（cover_guard 用法）
    assert _chapter_tier(detached) is False
    assert _chapter_tier(None) is False


def test_chapter_tier_recorded_in_metadata_and_false_without_chapters(tmp_path):
    """文档级事实进 IR metadata；没有「第X章」的文档必须是 False（旧行为闸门）。"""
    from earlyz.ir.analyzer import analyze_document

    with_ch = _write_docx(
        tmp_path / "ch.docx",
        _p("第一章 总则") + _p("一、适用范围") + _p("本文件适用于本项目。"),
    )
    no_ch = _write_docx(
        tmp_path / "noch.docx",
        _p("一、适用范围") + _p("本文件适用于本项目。"),
    )
    assert analyze_document(with_ch).metadata["chapter_tier"] is True
    assert analyze_document(no_ch).metadata["chapter_tier"] is False


def test_toc_entry_alone_does_not_claim_chapter_tier(tmp_path):
    """目录里列着「第一章 ……1」不等于正文有章层级（页码尾是目录条目特征）。"""
    from earlyz.ir.analyzer import analyze_document

    doc = _write_docx(
        tmp_path / "toc.docx",
        _p("第一章 投标人须知……1")
        + _p("一、调查背景")
        + _p("本次调查覆盖三个街道。"),
    )
    ir = analyze_document(doc)
    assert ir.metadata["chapter_tier"] is False
    assert {(p.text or "").strip(): p.semantic_role for p in ir.paragraphs}[
        "一、调查背景"] == "heading1"

