"""目录从零生成（2026-10-17 用户拍板「论文没目录时从零生成，这个要做好」）。

⚠️ 2026-11-15 定案「目录只迁移不生成」（EZI-0038）改写了默认契约：
- 默认（compile 链参数：max_level/toc/toc_title）→ 源无 TOC 域时**一律 skip**
  （`source_has_no_toc_field`），不造条目/书签（`test_pipeline_default_skips_*`）；
- 只有显式 `allow_generate=True`（交互式「生成目录」命令）才走下面这套从零生成，
  其余用例代表的就是这条**显式**路径。

覆盖：
- 显式生成：无目录 + 有正文标题 → 生成「目  录」+ TOC1/TOC2 条目 + PAGEREF + 正文书签；
- 前置章节（摘要/ABSTRACT/关键词）不进目录（目录从正文第 1 页编号，与
  sync_toc_page_numbers 的 offset 口径一致）；
- 幂等：第二次运行 no-op；已有 PAGEREF 的文档 no-op；
- 英文文档标题用 Contents；
- 标题格式取自模板 toc_title，缺省回退 toc.L1。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions import new_actions as NA

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

DOC_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""
STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles {DOC_NS}>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>"""


def _para(text: str, outline: int | None = None) -> str:
    ppr = (
        f'<w:pPr><w:outlineLvl w:val="{outline}"/></w:pPr>'
        if outline is not None
        else ""
    )
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _bulk(prefix: str, n: int) -> str:
    return "".join(_para(f"{prefix}正文段落{i}") for i in range(n))


def _make_docx(path: Path, paras: list[str]) -> Path:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {DOC_NS}><w:body>{''.join(paras)}"
        "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
        '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/></w:sectPr>'
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _texts(path: Path) -> list[str]:
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(f"{W}body")
    return [
        "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
        for p in body.iter(f"{W}p")
    ]


def _cn_doc(tmp_path: Path) -> Path:
    paras = [
        _para("原创性声明", 0),
        _para("本人郑重声明……"),
        _para("摘  要", 0),
        _para("本文研究边缘计算任务卸载。"),
        _para("关键词：边缘计算；卸载"),
        _para("ABSTRACT", 0),
        _para("This thesis studies task offloading."),
        _para("1 绪论", 0),
        _bulk("一、", 2),
        _para("1.1 研究背景与意义", 1),
        _bulk("背景", 2),
        _para("1.2 国内外研究现状", 1),
        _bulk("现状", 2),
        _para("2 系统模型", 0),
        _bulk("模型", 2),
        _para("参考文献", 0),
        _para("[1] 某文献."),
    ]
    return _make_docx(tmp_path / "doc_cn.docx", paras)


def test_generates_toc_when_missing(tmp_path):
    doc = _cn_doc(tmp_path)
    res = NA.insert_toc_if_missing(doc, {
        "enabled": True,
        "allow_generate": True,
        "toc": {"1": {"font_size_pt": 14.0, "font_east_asia": "黑体", "bold": True},
                "2": {"font_size_pt": 12.0, "font_east_asia": "宋体"}},
        "toc_title": {"font_size_pt": 18.0, "font_east_asia": "黑体", "bold": True},
    })
    assert res["changed"] is True
    assert res["title"] == "目  录"
    assert res["title_source"] == "template:toc_title"

    root = etree.fromstring(zipfile.ZipFile(doc).read("word/document.xml"))
    body = root.find(f"{W}body")
    paras = list(body.iter(f"{W}p"))
    texts = ["".join(t.text or "" for t in p.iter(f"{W}t")).strip() for p in paras]

    # 目录在正文第一章之前、摘要之后
    i_toc = texts.index("目  录")
    assert texts.index("1 绪论") > i_toc
    assert texts.index("摘  要") < i_toc

    # 条目：5 个正文标题（1 绪论 / 1.1 / 1.2 / 2 系统模型 / 参考文献），摘要/ABSTRACT 不进
    entries = [p for p in paras if p.find(f"{W}hyperlink") is not None]
    entry_texts = []
    for p in entries:
        first_run = p.find(f"{W}hyperlink/{W}r")
        entry_texts.append("".join(t.text or "" for t in first_run.iter(f"{W}t")) if first_run is not None else "")
    assert res["entries"] == 5
    assert len(entries) == 5
    assert not any("摘要" in t or "ABSTRACT" in t for t in entry_texts)
    assert not any("原创性声明" in t for t in entry_texts)
    assert "参考文献" in entry_texts
    # 条目保留标题原文的空格（不把「第 1 章 引言」压成「第1章引言」）
    assert "1.1 研究背景与意义" in entry_texts

    # 层级：一级 TOC1，二级 TOC2
    styles = []
    for p in entries:
        ps = p.find(f"{W}pPr/{W}pStyle")
        styles.append(ps.get(f"{W}val"))
    assert styles.count("TOC1") == 3
    assert styles.count("TOC2") == 2

    # 目录样式随目录一并建立（模板无 TOC 样式时）；缩进按 2026-08-18 口径不设（层级靠制表位）
    st_root = etree.fromstring(zipfile.ZipFile(doc).read("word/styles.xml"))
    ids = {s.get(f"{W}styleId") for s in st_root.iter(f"{W}style")}
    assert {"TOC1", "TOC2"} <= ids
    toc2 = next(s for s in st_root.iter(f"{W}style") if s.get(f"{W}styleId") == "TOC2")
    assert toc2.find(f"{W}pPr/{W}ind") is None

    # 每条都有 PAGEREF + 书签落在对应标题段
    for p in entries:
        instr = "".join(x.text or "" for x in p.iter(f"{W}instrText"))
        assert "PAGEREF" in instr
    heads = ["1 绪论", "1.1 研究背景与意义", "1.2 国内外研究现状", "2 系统模型", "参考文献"]
    for name in heads:
        p = next(p for p in paras if "".join(t.text or "" for t in p.iter(f"{W}t")).strip() == name)
        assert p.find(f"{W}bookmarkStart") is not None


def test_idempotent_and_existing_toc_noop(tmp_path):
    doc = _cn_doc(tmp_path)
    params = {"enabled": True, "allow_generate": True,
              "toc": {"1": {"font_size_pt": 14.0}}, "toc_title": {}}
    assert NA.insert_toc_if_missing(doc, params)["changed"] is True
    again = NA.insert_toc_if_missing(doc, params)
    assert again["changed"] is False
    assert again.get("skipped") == "toc_exists"

    # 只有「目录」标题、后面没有任何条目 = 空目录页 → 要生成（2026-10-28 改）
    # 旧逻辑把空目录页当「已有目录」跳过，产物就停在一个空目录页上（大连民族实测）。
    doc2 = _make_docx(tmp_path / "doc_title_only.docx", [_para("目  录"), _para("1 绪论", 0), _para("1.1 背景", 1)])
    r2 = NA.insert_toc_if_missing(doc2, params)
    assert r2["changed"] is True and r2.get("entries", 0) >= 2

    # 目录标题 + 纯文本条目（带页码）+ 真标题 → 转成域目录（2026-10-29 用户拍板 A）
    doc3 = _make_docx(tmp_path / "doc_with_entries.docx", [
        _para("目  录"), _para("1 绪论	1"), _para("1.1 背景	2"),
        _para("1 绪论", 0), _para("1.1 背景", 1)])
    r3 = NA.insert_toc_if_missing(doc3, params)
    assert r3["changed"] is True and r3.get("converted_text_toc") is True, r3
    _t3 = "".join(t.text or "" for t in
                  list(etree.fromstring(zipfile.ZipFile(doc3).read("word/document.xml")).iter(f"{W}t")))
    assert "	1" not in _t3 or "PAGEREF" in _t3

    # 目录条目就是“全部标题”（删了就没有可索引标题）→ 保留原文本目录，不删内容
    doc4 = _make_docx(tmp_path / "doc_entries_only.docx", [
        _para("目  录"), _para("1 绪论	1", 0), _para("1.1 背景	2", 1)])
    r4 = NA.insert_toc_if_missing(doc4, params)
    assert r4["changed"] is False and r4.get("skipped") == "no_headings", r4
    assert r4.get("text_toc_kept", 0) >= 2


def test_english_doc_uses_contents(tmp_path):
    doc = _make_docx(tmp_path / "doc_en.docx", [
        _para("Abstract", 0),
        _para("1 Introduction", 0),
        _para("1.1 Background", 1),
        _para("2 Method", 0),
        _para("References", 0),
    ])
    res = NA.insert_toc_if_missing(doc, {"enabled": True, "allow_generate": True,
                                         "toc": {"1": {"font_size_pt": 14.0}}, "toc_title": {}})
    assert res["changed"] is True
    assert res["title"] == "Contents"
    assert "Contents" in _texts(doc)


def test_no_headings_noop(tmp_path):
    doc = _make_docx(tmp_path / "plain.docx", [_para("只有正文。"), _para("没有标题。")])
    res = NA.insert_toc_if_missing(doc, {"enabled": True, "allow_generate": True,
                                         "toc": {"1": {}}, "toc_title": {}})
    assert res["changed"] is False
    assert res["skipped"] == "no_headings"
    # 无标题 = 无事可做，校验不能算失败（否则结构段会报假失败）
    assert NA.verify_toc_generated(doc, {"enabled": True, "allow_generate": True}) is True


def test_pipeline_default_skips_when_source_has_no_toc_field(tmp_path):
    """EZI-0038 A1（本文件的轻量版；完整守卫见 tests/test_toc_bookmarks.py）。

    2026-11-15 定案「目录只迁移不生成」：源文档没有 TOC 域时，产物不许出现
    TOC 域/PAGEREF/超链接条目/`_Toc*` 书签——否则这些书签一旦被后续步骤
    （封面还原整段替换）带走，PAGEREF 就全部悬空，Word 报「错误！未找到引用源」。
    """
    doc = _cn_doc(tmp_path)
    texts_before = _texts(doc)
    # compile 链（format_compiler 5.6 结构段）真实下发的参数形状
    res = NA.insert_toc_if_missing(doc, {
        "max_level": 2,
        "toc": {"1": {"font_size_pt": 14.0}, "2": {"font_size_pt": 12.0}},
        "toc_title": {},
    })
    assert res["changed"] is False, res
    assert res["skipped"] == "source_has_no_toc_field", res
    assert _texts(doc) == texts_before


def test_verify_toc_generated(tmp_path):
    doc = _cn_doc(tmp_path)
    # 迁移语义：默认不生成 → 没有目录是预期结果（EZI-0038）
    assert NA.verify_toc_generated(doc, {"enabled": True}) is True
    # 显式允许生成时才追目录是否存在
    params = {"enabled": True, "allow_generate": True}
    assert NA.verify_toc_generated(doc, params) is False
    NA.insert_toc_if_missing(doc, {"enabled": True, "allow_generate": True,
                                   "toc": {"1": {}}, "toc_title": {}})
    assert NA.verify_toc_generated(doc, params) is True


def test_toc_page_offset_continuous_vs_restart(tmp_path):
    """连续编号 offset=0；有 pgNumType/@start 才用首条目物理页−1（2026-10-17 实锤修正）。"""
    doc = _cn_doc(tmp_path)
    root = etree.fromstring(zipfile.ZipFile(doc).read("word/document.xml"))
    body = root.find(f"{W}body")
    entries = [(None, "_Toc1")]
    page_map = {"_Toc1": 6}
    assert NA._toc_page_offset(body, page_map, entries) == 0

    sect = body.find(f"{W}sectPr")
    pn = etree.SubElement(sect, f"{W}pgNumType")
    pn.set(f"{W}start", "1")
    assert NA._toc_page_offset(body, page_map, entries) == 5
