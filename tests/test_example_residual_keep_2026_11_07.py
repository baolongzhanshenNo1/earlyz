"""模板示例清理的作者内容保护（2026-11-07）。

`remove_example_residuals` 的职责是删「从模板抄进来的示例文字」。但裸内容文档
本身就可能包含与模板示例同形的段落（软件编码说明书的 13 段代码样例
`<html lang="zh-CN">`、`{foreach $item_list as $item}`）——它们被当残留删掉，
评分器 content 项就判「丢字」。

本测试钉死：源文档里也有的段落不删；只在产物里出现的残留照删。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions import new_actions as NA
from earlyz.actions.new_actions import remove_example_residuals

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


def _docx(path: Path, paras: list[str]) -> Path:
    def esc(x: str) -> str:
        return (x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{esc(p)}</w:t></w:r></w:p>' for p in paras)
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _texts(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{W}t")).strip()
            for p in root.iter(f"{W}p")]


RESID = [NA._residual_norm(x) for x in
         ["示例文字：请在此填写", '<html lang="zh-CN">']]


def test_author_text_is_kept(tmp_path):
    doc = _docx(tmp_path / "t.docx", [
        "示例文字：请在此填写",        # 与模板示例同形，但源里也有 → 保留
        "正文第一段",
        "<html lang=\"zh-CN\">",      # 代码样例，源里也有 → 保留
    ])
    info = remove_example_residuals(str(doc), {
        "residuals": RESID,
        "keep_texts": ["示例文字:请在此填写", '<html lang="zh-CN">'],
    })
    assert info["removed"] == [], info
    assert _texts(doc) == ["示例文字：请在此填写", "正文第一段", "<html lang=\"zh-CN\">"]


def test_engine_copied_residual_is_removed(tmp_path):
    doc = _docx(tmp_path / "t2.docx", ["示例文字：请在此填写", "正文第一段"])
    info = remove_example_residuals(str(doc), {
        "residuals": RESID,
        "keep_texts": ["正文第一段"],        # 源里没有那句示例
    })
    assert info["changed"] is True
    assert _texts(doc) == ["正文第一段"]
    assert info["removed"] and "示例文字" in info["removed"][0]


def test_no_keep_texts_keeps_old_behavior(tmp_path):
    doc = _docx(tmp_path / "t3.docx", ["示例文字：请在此填写"])
    info = remove_example_residuals(str(doc), {"residuals": RESID})
    assert info["changed"] is True
    assert _texts(doc) == []
