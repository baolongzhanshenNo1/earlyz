"""按内容角色建节（EZI-0034）：产物节数 = 属性变化点数。

背景：清洗集 43 对里 8 项页边距 FAIL + 1 项正文分栏 FAIL 全是同一个成因——产物只有
1 节，模板 2~8 节，只能拿一套几何铺全篇。本测试钉死建节判据与属性复制：

A1. 建节只认三类变化：`w:cols` 栏数 / `w:pgMar` 边距 / 页码体系切换（封面无页码 →
    前置罗马 → 正文阿拉伯），且页码体系一类只在「模板 ≥3 节且首节是首页块」时生效；
    纯换页不建节；单节模板一律不切（不发明结构）。
A2. **`w:type` 随模板复制**：continuous 模板的产物分节必须是 continuous（写成
    nextPage 会凭空多一页空白），nextPage 模板（或缺 `w:type`）保持 nextPage。
A3. 三份参考文件的形态：本科 3 节（1417 组无页码 / 1417 组罗马 / 1440 组阿拉伯）、
    IEEE 2 节（题名单栏 / 其余双栏）、CJC 3 节（题名+摘要单栏 / 正文双栏 / 附录单栏）。
A5. 反例：单节模板产物节数不增加；每节首段文本与源文档角色块起点一致（不许切错位置）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

from earlyz.actions.section_geometry import apply_section_plan, plan_sections

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS_R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

#: 本科模板两套边距（EZI-0016 实测）
FRONT = (1417, 1701, 1134, 1701)   # 封面/声明/摘要/ABSTRACT
BODY = (1440, 1800, 1440, 1800)    # 目录/正文/参考文献/致谢/附录


def _sect(cols: int = 1, mar: tuple[int, int, int, int] = BODY,
          typ: str | None = None, ftr: tuple[str, ...] = (),
          pg: tuple[str, int] | None = None) -> str:
    top, right, bottom, left = mar
    ty = f'<w:type w:val="{typ}"/>' if typ else ""
    cols_xml = ('<w:cols w:space="425"/>' if cols == 1
                else f'<w:cols w:num="{cols}" w:space="425"/>')
    pg_xml = f'<w:pgNumType w:fmt="{pg[0]}" w:start="{pg[1]}"/>' if pg else ""
    refs = "".join(f'<w:footerReference w:type="{t}" r:id="{rid}"/>' for t, rid in ftr)
    return (f"<w:sectPr>{refs}{ty}"
            f'<w:pgSz w:w="11906" w:h="16838"/>'
            f'<w:pgMar w:top="{top}" w:right="{right}" w:bottom="{bottom}" '
            f'w:left="{left}" w:header="851" w:footer="992" w:gutter="0"/>'
            f"{pg_xml}{cols_xml}</w:sectPr>")


def _paras(items: list[str | tuple[str, str]]) -> list[str]:
    out = []
    for item in items:
        text, sp = item if isinstance(item, tuple) else (item, "")
        ppr = f"<w:pPr>{sp}</w:pPr>" if sp else ""
        run = (f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
               if text else "")
        out.append(f"<w:p>{ppr}{run}</w:p>")
    return out


def _write_docx(path: Path, inner: list[str], body_sect: str,
                footers: dict[str, bool] | None = None) -> Path:
    """``footers`` = {部件名: 是否含 PAGE 域}（为「封面无页码」造真页脚部件）。"""
    footers = footers or {}
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS} {NS_R}><w:body>{''.join(inner)}{body_sect}</w:body></w:document>")
    rels = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>']
    ct = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/word/document.xml" ContentType="application/vnd.'
          'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>']
    for i, (name, has_page) in enumerate(sorted(footers.items()), start=1):
        rid = f"rId{100 + i}"
        rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                    f'officeDocument/2006/relationships/footer" Target="{name}"/>')
        ct.append(f'<Override PartName="/word/{name}" ContentType="application/vnd.'
                  'openxmlformats-officedocument.wordprocessingml.footer+xml"/>')
    rels_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(rels) + "</Relationships>")
    ct_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              + "".join(ct) + "</Types>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct_xml)
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels_xml)
        for name, has_page in footers.items():
            body = ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                    '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
                    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
                    if has_page else
                    '<w:p><w:r><w:t>内部资料</w:t></w:r></w:p>')
            z.writestr(f"word/{name}",
                       f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       f'<w:ftr {NS}>{body}</w:ftr>')
    return path


def _doc(path: Path, para_texts: list[str], mar: tuple[int, int, int, int] = BODY,
         typ: str | None = None) -> Path:
    """单节产物（源稿形态）。"""
    return _write_docx(path, _paras(para_texts), _sect(1, mar, typ))


def _tpl(path: Path, sections: list[tuple[list[str], int, tuple[int, int, int, int],
                                         str | None]]) -> Path:
    """多节模板：``[(本节段落, 栏数, 边距, w:type)]``，最后一节放 body 级 sectPr。"""
    inner: list[str] = []
    for texts, cols, mar, typ in sections[:-1]:
        inner += _paras(list(texts))
        inner.append(f"<w:p><w:pPr>{_sect(cols, mar, typ)}</w:pPr></w:p>")
    texts, cols, mar, typ = sections[-1]
    inner += _paras(list(texts))
    return _write_docx(path, inner, _sect(cols, mar, typ))


# ────────────────────────────── 读取 ──────────────────────────────

def _read(path: Path) -> etree._Element:
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _sections(path: Path) -> list[dict]:
    """按文档顺序切节：``[{sect, texts}]``（段内 sectPr 结束本节；body 级属末节）。"""
    body = _read(path).find(f"{W}body")
    out: list[dict] = []
    texts: list[str] = []
    for el in body:
        if el.tag == f"{W}p":
            txt = "".join(t.text or "" for t in el.iter(f"{W}t")).strip()
            if txt:
                texts.append(txt)
            ppr = el.find(f"{W}pPr")
            sp = ppr.find(f"{W}sectPr") if ppr is not None else None
            if sp is not None:
                out.append({"sect": sp, "texts": texts})
                texts = []
        elif el.tag == f"{W}sectPr":
            out.append({"sect": el, "texts": texts})
            texts = []
    return out


def _cols(sp) -> str:
    c = sp.find(f"{W}cols")
    return (c.get(f"{W}num") or "1") if c is not None else "1"


def _mar(sp) -> tuple[str, ...]:
    m = sp.find(f"{W}pgMar")
    return tuple(m.get(f"{W}{k}") for k in ("top", "right", "bottom", "left"))


def _type(sp) -> str:
    t = sp.find(f"{W}type")
    return (t.get(f"{W}val") or "") if t is not None else "nextPage(默认)"


def _pg(sp) -> str | None:
    p = sp.find(f"{W}pgNumType")
    return f"{p.get(f'{W}fmt')}/{p.get(f'{W}start')}" if p is not None else None


def _ftr_rids(sp) -> list[str]:
    return [r.get(RID) for r in sp.findall(f"{W}footerReference")]


# ────────────────────────────── 模板装置 ──────────────────────────────

BK_SOURCE = ["XX大学", "本科毕业论文", "题目：基于深度强化学习的移动边缘计算任务卸载方法研究",
             "原创性声明", "本人呈交的学位论文是在导师指导下独立完成的成果。",
             "摘 要", "针对移动边缘计算场景，本文提出……", "关键词：移动边缘计算；任务卸载",
             "Abstract", "This paper addresses mobile edge computing task offloading.",
             "Key words: MEC; offloading",
             "第 1 章 引言", "正文第一段。", "参考文献", "[1] 某某. 论文[J]. 2024.",
             "致 谢", "感谢导师。"]


def _bk_template(path: Path) -> Path:
    return _tpl(path, [
        (["封面示例：", "毕业设计（论文）", "题目：xxxx"], 1, FRONT, None),
        (["中文摘要示例：", "摘 要"], 1, FRONT, None),
        (["英文摘要示例：", "Abstract"], 1, FRONT, None),
        (["目录示例: （自动生成）", "1 绪论…………1"], 1, BODY, None),
        (["论文章节标题示例：", "第 1 章 引言"], 1, BODY, None),
        (["参考文献示例：", "[1] 某某"], 1, BODY, None),
        (["致谢"], 1, BODY, None),
        (["附录"], 1, BODY, None),
    ])


def _cjc_template(path: Path) -> Path:
    """中文期刊：8 节全 continuous，首节就是「题名+摘要」同栏（没有封面这一档）。"""
    return _tpl(path, [
        (["题目*（中英文题目一致）字体为2号黑体", "摘要*中文摘要内容置于此处",
          "abstract*abstract(500英文单词)"], 1, (1474, 1134, 1474, 1134), "continuous"),
        (["一级标题*字体为4号黑体*标题1", "正文文字"], 2, (1474, 1134, 1474, 1134), "continuous"),
        (["附录X.", "附录内容置于此处"], 1, (1474, 1134, 1474, 1134), "continuous"),
        (["*附录内容说明*"], 2, (1474, 1134, 1474, 1134), "continuous"),
        (["第一作者照片"], 2, (1474, 1134, 1474, 1134), "continuous"),
        (["Background"], 1, (1474, 1134, 1474, 1134), "continuous"),
        (["*论文背景介绍为英文*"], 2, (1474, 1134, 1474, 1134), "continuous"),
        ([""], 2, (1474, 1134, 1474, 1134), "continuous"),
    ])


def _ieee_template(path: Path) -> Path:
    return _tpl(path, [
        (["Preparation of Articles for IEEE TRANSACTIONS"], 1, (1008, 936, 1008, 936),
         "continuous"),
        (["Abstract—This document provides a guide for authors.",
          "I. INTRODUCTION", "Body text"], 2, (1008, 936, 1008, 936), "continuous"),
    ])


# ────────────────────────────── A1：判据 ──────────────────────────────

def test_plan_three_sections_for_thesis(tmp_path: Path):
    """本科形态：封面 / 声明+摘要+Abstract / 正文+后置 = 3 节（A3）。"""
    doc = _doc(tmp_path / "d.docx", BK_SOURCE)
    tpl = _bk_template(tmp_path / "t.docx")
    info = plan_sections(doc, tpl)
    assert info["errors"] == []
    assert info["template_sections"] == 8
    assert info["sections_planned"] == 3
    secs = info["sections"]
    assert secs[0]["stage"] == "none" and secs[0]["pg_num"] is None
    assert secs[1]["stage"] == "front" and secs[1]["pg_num"] == "upperRoman/1"
    assert secs[2]["stage"] == "body" and secs[2]["pg_num"] == "decimal/1"
    assert secs[1]["pgMar"] == secs[0]["pgMar"] == "1417/1701/1134/1701"
    assert secs[2]["pgMar"] == "1440/1800/1440/1800"
    assert [s["start_text"] for s in secs] == ["XX大学", "原创性声明", "第 1 章 引言"]
    # 判据写明：第 2 节由页码体系切换触发，第 3 节由边距 + 页码体系触发
    assert secs[1]["reasons"] == ["页码体系 none→front"]
    assert "边距变" in secs[2]["reasons"]


def test_plan_column_change_splits_ieee(tmp_path: Path):
    """IEEE 形态：题名单栏 / 其余双栏 = 2 节（A3）。"""
    doc = _doc(tmp_path / "d.docx", [
        "Adaptive Task Offloading in Mobile Edge Computing",
        "Abstract—Mobile edge computing (MEC) has attracted much attention.",
        "I. INTRODUCTION", "Body text.", "REFERENCES", "[1] X. Author, paper, 2023.",
    ])
    tpl = _ieee_template(tmp_path / "t.docx")
    info = plan_sections(doc, tpl)
    assert info["sections_planned"] == 2
    starts = [s["start_text"] for s in info["sections"]]
    assert starts[0].startswith("Adaptive Task Offloading")
    assert starts[1].startswith("Abstract—Mobile edge computing")
    assert info["sections"][0]["cols"] == "1"
    assert info["sections"][1]["cols"] == "2"
    assert info["sections"][1]["reasons"] == ["栏数 1→2"]
    # 2 节模板没有前置区这一档 → 页码体系不参与建节、也不动 pgNumType
    assert info["allow_page_stage"] is False
    assert all(s["pg_num"] is None for s in info["sections"])


def test_plan_cjc_three_sections_merges_title_and_abstract(tmp_path: Path):
    """CJC 形态：题名+摘要 / 正文+致谢+参考文献 / 附录 = 3 节（A3）。

    模板首节就是「题名+摘要」同栏（8 节但无封面）→ 页码体系一类**不生效**，
    否则会在题名与摘要之间凭空切一刀（4 节）。
    """
    doc = _doc(tmp_path / "d.docx", [
        "能量高效的移动边缘计算自适应任务卸载方法",
        "摘 要 针对移动边缘计算场景，提出一种任务卸载方法。",
        "Abstract To address the offloading problem, we propose a method.",
        "1. 引言", "正文第一段。", "参 考 文 献", "[1] 某某. 论文[J]. 2024.",
        "附录A.", "附录内容。",
    ])
    tpl = _cjc_template(tmp_path / "t.docx")
    info = plan_sections(doc, tpl)
    assert info["allow_page_stage"] is False
    assert info["sections_planned"] == 3
    secs = info["sections"]
    assert secs[0]["roles"] == ["title", "abstract", "abstract_en"]
    assert secs[0]["cols"] == "1" and secs[1]["cols"] == "2" and secs[2]["cols"] == "1"
    assert [s["start_text"] for s in secs][1:] == ["1. 引言", "附录A."]


def test_single_section_template_never_splits(tmp_path: Path):
    """A5 反例：单节模板（公文/合同）不发明结构。"""
    doc = _doc(tmp_path / "d.docx", ["合同名称", "第一条 本合同……", "第二条 付款方式……"])
    tpl = _tpl(tmp_path / "t.docx", [(["合同模板"], 1, BODY, None)])
    info = plan_sections(doc, tpl)
    assert info["skipped"] == "single-template"
    assert info["sections_planned"] == 0
    out = apply_section_plan(doc, tpl)
    assert out["skipped"] == "single-template"
    assert out["changed"] is False
    assert len(_sections(doc)) == 1


def test_no_change_point_keeps_structure(tmp_path: Path):
    """模板多节但各节属性全同 → 没有属性变化点 → 不切（也不拍平）。"""
    doc = _doc(tmp_path / "d.docx", ["题名行", "摘 要", "摘要正文", "第 1 章 引言", "正文"])
    tpl = _tpl(tmp_path / "t.docx", [
        (["题名行"], 1, BODY, None),
        (["第 1 章 引言"], 1, BODY, None),
    ])
    info = plan_sections(doc, tpl)
    assert info["sections_planned"] == 1
    out = apply_section_plan(doc, tpl)
    assert out["changed"] is False
    assert len(_sections(doc)) == 1


def test_no_page_stage_split_without_front_region(tmp_path: Path):
    """合同形态：模板只有「题名 + 正文」（没有声明/摘要/目录）→ 页码体系不参与建节。

    模板没表达「前置区」时，题名/正文之间切一刀等于发明结构——参考探针在
    「劳动合同」这一类上同样是 0 建节（EZI-0034 v6 审阅表）。
    """
    doc = _doc(tmp_path / "d.docx", [
        "劳动合同（通用文本）",
        "一、本合同文本供用人单位与劳动者签订劳动合同时使用。",
        "二、双方应按约定履行。",
    ])
    tpl = _tpl(tmp_path / "t.docx", [
        (["劳动合同（通用文本）"], 1, BODY, None),
        (["注 意 事 项"], 1, BODY, None),
        (["甲方（用人单位）："], 1, BODY, None),
    ])
    info = plan_sections(doc, tpl)
    assert info["allow_page_stage"] is False
    assert info["sections_planned"] == 1
    out = apply_section_plan(doc, tpl)
    assert out["changed"] is False
    assert len(_sections(doc)) == 1


def test_attachment_form_section_not_used_as_body(tmp_path: Path):
    """模板的「附件N」表单节（常是横向页）不能被当成正文节。

    2026-11-16 实测（标书/招标采购文件）：模板 3 节 = 正文(竖) / 附件2(横向
    1420/1440) / 附件4；若附件节被当成「正文」的映射目标，整篇正文会套上横向纸张。
    """
    doc = _doc(tmp_path / "d.docx", [
        "招标采购文件", "一、项目概况", "正文第一段。", "附件1", "投标报价总表",
    ])
    tpl = _tpl(tmp_path / "t.docx", [
        (["招标采购文件", "一、项目概况"], 1, (1440, 1418, 1440, 1644), None),
        (["附件1", "投标报价总表"], 1, (1418, 1440, 1134, 1440), None),
    ])
    info = plan_sections(doc, tpl)
    assert info["template_roles"][1] == ["attachment"]
    assert [s["roles"] for s in info["sections"]] == [["title", "body"], ["attachment"]]
    # 正文节用模板第 1 节（竖版 1440/1418），不是附件节的横向页
    assert info["sections"][0]["pgMar"] == "1440/1418/1440/1644"
    assert info["sections"][1]["pgMar"] == "1418/1440/1134/1440"


# ────────────────────────────── A2：w:type 复制 ──────────────────────────────

def test_continuous_template_keeps_continuous(tmp_path: Path):
    """A2：continuous 模板的产物分节必须是 continuous（写成 nextPage 会多空白页）。"""
    doc = _doc(tmp_path / "d.docx", [
        "能量高效的移动边缘计算自适应任务卸载方法",
        "摘 要 针对移动边缘计算场景。",
        "1. 引言", "正文第一段。", "参 考 文 献", "[1] 某某.",
        "附录A.", "附录内容。",
    ])
    tpl = _cjc_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["changed"] is True
    assert out["sections"] == 3
    secs = _sections(doc)
    assert len(secs) == 3
    assert [_type(s["sect"]) for s in secs] == ["continuous"] * 3


def test_missing_type_in_template_means_next_page(tmp_path: Path):
    """A2：模板没有 `w:type` = nextPage（默认）——产物不能残留 continuous。"""
    doc = _doc(tmp_path / "d.docx", BK_SOURCE, typ="continuous")
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["changed"] is True
    secs = _sections(doc)
    assert len(secs) == 3
    assert [_type(s["sect"]) for s in secs] == ["nextPage(默认)"] * 3


# ────────────────────────────── A3：属性与首段 ──────────────────────────────

def test_apply_thesis_three_sections_with_attributes(tmp_path: Path):
    doc = _doc(tmp_path / "d.docx", BK_SOURCE, mar=BODY)
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["errors"] == [] and out["changed"] is True
    secs = _sections(doc)
    assert len(secs) == 3
    assert [_mar(s["sect"]) for s in secs] == [
        ("1417", "1701", "1134", "1701"),
        ("1417", "1701", "1134", "1701"),
        ("1440", "1800", "1440", "1800"),
    ]
    assert [_pg(s["sect"]) for s in secs] == [None, "upperRoman/1", "decimal/1"]
    # 每节首段与源文档角色块起点一致（内容不错位）
    assert secs[0]["texts"][0] == "XX大学"
    assert secs[1]["texts"][0] == "原创性声明"
    assert secs[2]["texts"][0] == "第 1 章 引言"
    # 末节到文末：正文+参考文献+致谢都在第 3 节
    assert "致 谢" in secs[2]["texts"]


def test_apply_ieee_two_sections(tmp_path: Path):
    doc = _doc(tmp_path / "d.docx", [
        "Adaptive Task Offloading in Mobile Edge Computing",
        "Abstract—Mobile edge computing (MEC) has attracted much attention.",
        "I. INTRODUCTION", "Body text.", "REFERENCES", "[1] X. Author.",
    ])
    tpl = _ieee_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["sections"] == 2 and out["changed"] is True
    secs = _sections(doc)
    assert len(secs) == 2
    assert [_cols(s["sect"]) for s in secs] == ["1", "2"]
    assert [_mar(s["sect"]) for s in secs] == [("1008", "936", "1008", "936")] * 2
    assert [_type(s["sect"]) for s in secs] == ["continuous", "continuous"]
    assert secs[1]["texts"][0].startswith("Abstract—")


def test_apply_cjc_three_sections(tmp_path: Path):
    doc = _doc(tmp_path / "d.docx", [
        "能量高效的移动边缘计算自适应任务卸载方法",
        "摘 要 针对移动边缘计算场景。",
        "1. 引言", "正文第一段。", "参 考 文 献", "[1] 某某.",
        "附录A.", "附录内容。",
    ], mar=BODY)
    tpl = _cjc_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["sections"] == 3 and out["changed"] is True
    secs = _sections(doc)
    assert [_cols(s["sect"]) for s in secs] == ["1", "2", "1"]
    assert [_mar(s["sect"]) for s in secs] == [("1474", "1134", "1474", "1134")] * 3
    assert [_type(s["sect"]) for s in secs] == ["continuous"] * 3
    assert secs[0]["texts"][0] == "能量高效的移动边缘计算自适应任务卸载方法"
    assert secs[1]["texts"][0] == "1. 引言"
    assert secs[2]["texts"][0] == "附录A."


# ────────────────────────────── 结构收口（keep / add / rebuild 三态）────────────────

def test_equal_section_count_keeps_existing_breaks(tmp_path: Path):
    """`P == E` → 整份不动（`skipped="keep-existing"`）。

    现有结构是按角色建的（骨架/栏变化/目录分节），边界落在角色标题上；按计划重锚定只会
    把边界挪走，判定层按内容判角色再配对就全变（北航本科实测：5 节重锚定后 `1134` top
    从附录节漂到参考文献节 → 页边距 PASS→FAIL；开封标书 2 节边距一字未改、只是节内区间
    挪了，verdict 也翻）。这里文档自带 2 条段落级边界（3 节）== 计划 3 节。
    """
    inner = _paras([
        "XX大学", "本科毕业论文", ("题目：xxx", _sect(1, FRONT)),   # 源稿自带
        "原创性声明", "本人呈交的学位论文。",
        ("摘 要", _sect(1, FRONT, "nextPage")),                     # 源稿自带
        "摘要正文。", "Abstract", "英文摘要。",
        "第 1 章 引言", "正文。", "参考文献", "[1] 某某", "致 谢", "感谢。",
    ])
    doc = _write_docx(tmp_path / "d.docx", inner, _sect(1, BODY))
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["sections_planned"] == 3
    assert out["skipped"] == "keep-existing"
    assert out["changed"] is False
    assert out["created"] == 0 and out["removed"] == 0 and out["touched"] == 0
    assert out["existing_sections"] == 3
    assert len(_sections(doc)) == 3          # 边界一条没少、也没多


def test_equal_count_reanchors_when_breaks_are_mid_sentence(tmp_path: Path):
    """节数相等但分节符在条款正文中间 → 重锚定到角色标题，不 keep-existing。"""
    inner = _paras([
        "XX大学", "本科毕业论文", "题目：xxx",
        "原创性声明", "本人呈交的学位论文。",
        ("这一句没有角色。", _sect(1, FRONT)),
        "下一句仍是正文。",
        "摘 要", "摘要正文。", "Abstract", "英文摘要。",
        ("另一句也没有角色。", _sect(1, FRONT, "nextPage")),
        "再一句普通正文。",
        "第 1 章 引言", "正文。", "参考文献", "[1] 某某", "致 谢", "感谢。",
    ])
    doc = _write_docx(tmp_path / "d.docx", inner, _sect(1, BODY))
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["sections_planned"] == 3
    assert out.get("skipped") != "keep-existing", out
    assert out["changed"] is True
    starts = [s["texts"][0] for s in _sections(doc)]
    assert starts[0] == "XX大学"
    assert any(t.startswith("摘") or t.startswith("第") for t in starts[1:]), starts


def test_extra_break_blocks_add_mode(tmp_path: Path):
    """`P > E` 但已有边界里有一条不在计划切点上 → 不建（`skipped="extra-breaks"`）。

    删不掉它，补上新切点会让节数超过计划（E + 新切点 > P），模板属性就抄到错的内容上。
    """
    items: list = list(BK_SOURCE)
    items[items.index("正文第一段。")] = ("正文第一段。", _sect(1, BODY, "nextPage"))
    doc = _doc(tmp_path / "d.docx", items)
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["existing_sections"] == 2 and out["sections_planned"] == 3
    assert out["skipped"] == "extra-breaks"
    assert out["changed"] is False and out["created"] == 0 and out["removed"] == 0
    assert len(_sections(doc)) == 2


def test_extra_break_is_collapsed_in_rebuild_mode(tmp_path: Path):
    """`P < E` → rebuild：计划外的边界被收回，节数回到计划值。"""
    inner = _paras([
        "XX大学", "本科毕业论文",
        ("题目：xxx", _sect(1, FRONT)), ("原创性声明", _sect(1, FRONT, "nextPage")),
        "本人呈交的学位论文。",
        ("摘 要", _sect(1, FRONT, "nextPage")), "摘要正文。", "Abstract", "英文摘要。",
        ("第 1 章 引言", _sect(1, BODY, "nextPage")),            # 计划外
        "正文。", ("参考文献", _sect(1, BODY, "nextPage")),      # 计划外
        "[1] 某某", "致 谢", "感谢。",
    ])
    doc = _write_docx(tmp_path / "d.docx", inner, _sect(1, BODY))
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["existing_sections"] == 6 and out["sections_planned"] == 3
    assert out["mode"] == "rebuild"
    assert out["removed"] >= 2          # 计划外边界被收回
    assert len(_sections(doc)) == 3


def test_toc_boundary_refuses_to_add_cut(tmp_path: Path):
    """`P > E` 且切点紧跟在目录块之后 → 不建（`skipped="toc-boundary"`）。

    目录在 `_product_blocks` 里是透明块，计划把切点放在目录块之后；源稿自带目录时真实
    分节边界在「目录前」，两种放法打架会把目录并进封面节（开封标书实测 PASS→FAIL）。
    """
    doc = _doc(tmp_path / "d.docx", [
        "项目名称", "采购招标文件", "招标文件编制的委托与批准",
        "目 录", "第一章 公开招标公告", "一、项目基本情况",
    ])
    tpl = _tpl(tmp_path / "t.docx", [
        (["招标文件"], 1, (1417,) * 4, None),
        (["第一章 公开招标公告"], 1, (1440, 1800, 1440, 1800), None),
    ])
    out = apply_section_plan(doc, tpl)
    assert out["skipped"] == "toc-boundary"
    assert out["changed"] is False and out["created"] == 0
    assert len(_sections(doc)) == 1


def test_single_product_section_gets_breaks(tmp_path: Path):
    """反例的另一面：产物只有 1 节（计划 > 现有）→ 按计划补切点，一条不删。"""
    doc = _doc(tmp_path / "d.docx", BK_SOURCE, mar=BODY)
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["existing_sections"] == 1
    assert out["created"] == 2 and out["removed"] == 0
    assert len(_sections(doc)) == 3 == out["sections_planned"]


def test_keeps_header_footer_refs_and_drops_cover_page_number(tmp_path: Path):
    """切点已有 sectPr → 复用（保住页眉页脚引用）；封面节的 PAGE 页脚要删（无页码）。

    源稿已有的那条边界必须落在**计划切点**上（本条 = 声明节前），否则按「只增不删」
    闸门 2 会整份不动（见 `test_extra_existing_break_blocks_the_plan`）。
    """
    inner = _paras([
        "XX大学", "本科毕业论文",
        # 源稿已有边界，正好是计划里第 2 节（声明/前置）的切点 → 复用
        ("题目：基于深度强化学习的移动边缘计算任务卸载方法研究",
         _sect(1, FRONT, ftr=(("default", "rId101"),))),
        "原创性声明", "本人呈交的学位论文是在导师指导下独立完成的成果。",
        "摘 要", "针对移动边缘计算场景，本文提出……",
        "Abstract", "This paper addresses mobile edge computing task offloading.",
        "第 1 章 引言", "正文第一段。", "参考文献", "[1] 某某. 论文[J]. 2024.",
    ])
    doc = _write_docx(tmp_path / "d.docx", inner,
                      _sect(1, BODY, ftr=(("default", "rId101"),)),
                      footers={"footer1.xml": True})
    tpl = _bk_template(tmp_path / "t.docx")
    out = apply_section_plan(doc, tpl)
    assert out["sections"] == 3
    assert out["existing_sections"] == 2 and out["created"] == 1
    secs = _sections(doc)
    assert _ftr_rids(secs[0]["sect"]) == []          # 封面无页码（复用已有边界）
    assert _ftr_rids(secs[1]["sect"]) == ["rId101"]  # 前置罗马（页脚保留）
    assert _ftr_rids(secs[2]["sect"]) == ["rId101"]  # 正文阿拉伯


def test_new_section_does_not_restart_page_numbers(tmp_path: Path):
    """新建的中间节不能继承末节的 pgNumType（否则中间节从 1 重新编号）。

    页码体系不归计划管时（模板不区分前置区），新建节是 body 级 sectPr 的拷贝，
    它的 `start=1` 必须删掉 = 续前节。
    """
    doc = _write_docx(tmp_path / "d.docx",
                      _paras(["标书封面", "一、项目概况", "正文。", "附件1", "表格"]),
                      _sect(1, BODY, pg=("decimal", 1)))
    tpl = _tpl(tmp_path / "t.docx", [
        (["标书封面", "一、项目概况"], 1, (1440, 1418, 1440, 1644), None),
        (["附件1"], 1, (1418, 1440, 1134, 1440), None),
    ])
    out = apply_section_plan(doc, tpl)
    assert out["sections"] == 2 and out["created"] == 1
    secs = _sections(doc)
    assert _pg(secs[0]["sect"]) is None      # 新建的中间节：续前节
    assert _pg(secs[1]["sect"]) == "decimal/1"  # 末节保持文档原样


def test_idempotent(tmp_path: Path):
    doc = _doc(tmp_path / "d.docx", BK_SOURCE, mar=BODY)
    tpl = _bk_template(tmp_path / "t.docx")
    first = apply_section_plan(doc, tpl)
    assert first["changed"] is True
    second = apply_section_plan(doc, tpl)
    assert second["changed"] is False
    assert second["created"] == 0 and second["removed"] == 0
    assert len(_sections(doc)) == 3


def test_plan_is_read_only(tmp_path: Path):
    doc = _doc(tmp_path / "d.docx", BK_SOURCE)
    tpl = _bk_template(tmp_path / "t.docx")
    before = doc.read_bytes()
    plan_sections(doc, tpl)
    assert doc.read_bytes() == before
