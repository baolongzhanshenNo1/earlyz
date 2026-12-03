"""目录页码必须等于页脚显示的页码（2026-11-08 用户「为什么还是没有解决」）。

历史：目录页码真源改成 Word 真机（先更新再改样式，顺序对了），但取的是
`wdActiveEndPageNumber`（物理页），再减 `offset = 首条目物理页 − 1` ——这个推算只在
「正文从第 1 页起算」的模板成立。从封面连续编号的模板（本次：封面 2 页 + 声明 +
摘要 I + Abstract 2 + 目录 3/4）里，物理页 7 的正文首页页脚显示 5，于是整份目录
系统性偏小 4：目录写 1/9/10/11，页脚是 5/13/14/15。

修法：取 `wdActiveEndAdjustedPageNumber`（显示页码）直接写目录，不再减 offset。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _toc_entry(title: str, bookmark: str, cached: int) -> str:
    return (
        "<w:p>"
        '<w:pPr><w:pStyle w:val="TOC1"/></w:pPr>'
        '<w:hyperlink w:anchor="%s"><w:r><w:t xml:space="preserve">%s</w:t></w:r>'
        "<w:r><w:tab/></w:r>"
        "<w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
        '<w:r><w:instrText xml:space="preserve"> PAGEREF %s \\h </w:instrText></w:r>'
        "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
        "<w:r><w:t>%d</w:t></w:r>"
        "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r></w:hyperlink>"
        "</w:p>" % (bookmark, title, bookmark, cached)
    )


def _doc(path: Path, body: str) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _entry_texts(path: Path) -> dict[str, str]:
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = {}
    for p in root.iter(W + "p"):
        t = "".join(x.text or "" for x in p.iter(W + "t")).strip()
        if t:
            out[t.rstrip("0123456789").strip()] = t
    return out


@pytest.fixture()
def toc_doc(tmp_path: Path) -> Path:
    body = (_toc_entry("第 1 章 引言", "_Toc1", 1)
            + _toc_entry("参考文献", "_Toc2", 9)
            + _toc_entry("附录 A", "_Toc3", 11))
    return _doc(tmp_path / "t.docx", body)


def test_offset_zero_writes_displayed_pages(toc_doc: Path):
    """显示页码直写：5/13/15（页脚值），不是 1/9/11（物理−6）。"""
    from earlyz.actions.new_actions import sync_toc_page_numbers
    r = sync_toc_page_numbers(toc_doc, {
        "page_map": {"_Toc1": 5, "_Toc2": 13, "_Toc3": 15}, "offset": 0})
    assert r["updated"] == 3
    texts = _entry_texts(toc_doc)
    assert texts["第 1 章 引言"] == "第 1 章 引言5"
    assert texts["参考文献"] == "参考文献13"
    assert texts["附录 A"] == "附录 A15"


def test_probe_reports_adjusted_pages(monkeypatch):
    """probe_bookmark_pages 必须解析 adj=（显示页码），物理页保留兼容。"""
    from earlyz.validation import renderers as R

    fake = "\n".join([
        "BM _Toc1 page=7 adj=5",
        "BM _Toc2 page=15 adj=13",
        "BM Other page=3 adj=3",
        "PAGES=17",
        "OK",
    ])
    monkeypatch.setattr(R.shutil, "which", lambda _x: "powershell")
    monkeypatch.setattr(R, "_run_powershell", lambda *a, **k: fake)
    pm = R.probe_bookmark_pages("whatever.docx")
    assert pm["toc_bookmarks"] == {"_Toc1": 7, "_Toc2": 15}
    assert pm["toc_bookmarks_adj"] == {"_Toc1": 5, "_Toc2": 13}
    assert pm["adjusted_bookmarks"]["Other"] == 3
    assert pm["pages"] == 17
