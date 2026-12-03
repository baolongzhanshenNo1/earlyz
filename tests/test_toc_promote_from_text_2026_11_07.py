"""文本目录反推标题（2026-11-07）：技术文档「目录齐全、正文标题是大白话」。

背景：功能设计说明书这类技术文档，正文标题没有编号也没有标题样式，
`_toc_headings_for_generation` 一个都收不到，`insert_toc_if_missing` 只能
skipped=no_headings，产物没有 TOC 域（评分器 toc 项失败）。

做法：目录条目本身就是作者写好的提纲 → 用条目文本回填正文段的 outlineLvl。
本测试钉死四件事：
1. 条目文本能正确拆出「编号 / 标题 / 页码」（分隔符是 <w:tab/> 元素时也要对）；
2. 命中的正文段被写 outlineLvl，层级来自编号（1. → 0，1.1. → 1）；
3. 对不上就退回旧行为：保留原目录，不删不加；
4. 幂等：第二次运行 toc_exists。

⚠️ EZI-0038（2026-11-15 定案「目录只迁移不生成」）：这条「文本目录 → 域目录」
只在**显式 allow_generate=True**（交互式「生成目录」）时走。compile 链默认不传，
源无 TOC 域就保持原样（见 test_toc_generation.py 的
`test_pipeline_default_skips_when_source_has_no_toc_field`）。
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
  <w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="TOC2"><w:name w:val="toc 2"/></w:style>
</w:styles>"""


def _para(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _entry(number: str, title: str, page: str) -> str:
    """目录条目：编号 / 标题 / 页码 之间用 <w:tab/> 元素分隔（真实文档形态）。"""
    return ("<w:p><w:pPr><w:pStyle w:val=\"TOC1\"/></w:pPr>"
            f"<w:r><w:t>{number}</w:t><w:tab/><w:t xml:space=\"preserve\">{title}</w:t>"
            f"<w:tab/><w:t>{page}</w:t></w:r></w:p>")


def _make_docx(path: Path, paras: list[str]) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {DOC_NS}><w:body>{''.join(paras)}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _doc_with_text_toc(tmp_path: Path, with_body: bool = True) -> Path:
    paras = [_para("功能设计说明书"), _para("目  录"),
             _entry("1.", "文档介绍", "4"),
             _entry("1.1.", "编写目的", "4"),
             _entry("2.", "系统概述", "5")]
    if with_body:
        paras += [_para("文档介绍"), _para("说明文档的编写目的"),
                  _para("编写目的"), _para("本手册的适用范围"),
                  _para("系统概述"), _para("系统总体说明")]
    return _make_docx(tmp_path / "t.docx", paras)


PARAMS = {"enabled": True, "allow_generate": True,
          "toc": {"1": {"font_size_pt": 12}, "2": {"font_size_pt": 10.5}},
          "toc_title": {}}


def _outlines(path: Path) -> list[int]:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for p in root.iter(f"{W}p"):
        o = p.find(f"{W}pPr/{W}outlineLvl")
        if o is not None:
            out.append(int(o.get(f"{W}val")))
    return out


def test_promote_from_text_toc_sets_outline(tmp_path):
    doc = _doc_with_text_toc(tmp_path)
    res = NA.insert_toc_if_missing(str(doc), PARAMS)
    assert res["changed"] is True, res
    # 三个条目 → 三段正文被标成标题（1 级 2 个、2 级 1 个）
    lv = _outlines(doc)
    assert sorted(lv) == [0, 0, 1], lv


def test_promote_entry_with_tab_elements(tmp_path):
    """条目用 <w:tab/> 分隔时，编号/标题/页码必须拆得开（否则标题会带页码）。"""
    doc = _doc_with_text_toc(tmp_path)
    NA.insert_toc_if_missing(str(doc), PARAMS)
    with zipfile.ZipFile(doc) as z:
        raw = z.read("word/document.xml").decode("utf-8")
    assert "编写目的" in raw
    # 生成出来的目录条目里不该把页码粘进标题
    assert "编写目的4" not in raw and "文档介绍4" not in raw


def test_no_match_keeps_original_toc(tmp_path):
    """正文里对不上条目文本时退回旧行为：不删原目录、不硬造空目录。"""
    paras = [_para("目  录"), _entry("1.", "文档介绍", "4"), _entry("2.", "系统概述", "5"),
             _para("完全无关的正文一"), _para("完全无关的正文二")]
    doc = _make_docx(tmp_path / "t2.docx", paras)
    res = NA.insert_toc_if_missing(str(doc), PARAMS)
    assert res["changed"] is False
    assert res.get("skipped") == "no_headings", res
    with zipfile.ZipFile(doc) as z:
        raw = z.read("word/document.xml").decode("utf-8")
    assert "文档介绍" in raw and "系统概述" in raw  # 原目录还在


def test_promote_is_idempotent(tmp_path):
    doc = _doc_with_text_toc(tmp_path)
    assert NA.insert_toc_if_missing(str(doc), PARAMS)["changed"] is True
    again = NA.insert_toc_if_missing(str(doc), PARAMS)
    assert again["changed"] is False
    assert again.get("skipped") in ("toc_exists", "no_toc_entries")
