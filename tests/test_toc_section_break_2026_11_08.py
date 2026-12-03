"""目录与正文必须分节（2026-11-08 用户实锤：目录和正文排在同一页）。

为什么不能只靠 pageBreakBefore：正文首章的 PBB 会被 Word「更新目录」重写掉
（实测 F9 之后该段 PBB 消失，目录与正文又接排）。sectPr 是段落属性，更新域只
重写域结果文本，不会动它 → 分节符挂在目录末条之后的空段上最稳。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(text: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    run = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    return f"<w:p>{ppr}{run}</w:p>"


def _docx(path: Path, body: str, sect: str = '<w:sectPr/>') -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}{sect}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _paras(path: Path):
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(W + "body")
    return body, [p for p in body.iter(W + "p") if p.getparent() is body]


def _texts(ps) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(W + "t")).strip() for p in ps]


def _has_sectpr(p) -> bool:
    pr = p.find(W + "pPr")
    return pr is not None and pr.find(W + "sectPr") is not None


@pytest.fixture()
def toc_doc(tmp_path: Path) -> Path:
    body = (
        _p("目  录")
        + _p("第 1 章 引言5", "TOC1")
        + _p("1.1 研究背景5", "TOC2")
        + _p("第 1 章 引言")
        + _p("正文")
    )
    return _docx(tmp_path / "t.docx", body)


def test_inserts_section_break_after_last_toc_entry(toc_doc: Path):
    from earlyz.actions.new_actions import ensure_toc_section_break
    r = ensure_toc_section_break(toc_doc, {})
    assert r["changed"] is True
    _body, ps = _paras(toc_doc)
    texts = _texts(ps)
    idx = texts.index("1.1 研究背景5")
    assert texts[idx + 1] == "", "目录末条后应插入空段承载分节符"
    assert _has_sectpr(ps[idx + 1])
    # 分节符是 nextPage
    from lxml import etree
    sp = ps[idx + 1].find(W + "pPr").find(W + "sectPr")
    ty = sp.find(W + "type")
    assert ty is not None and ty.get(W + "val") == "nextPage"


def test_idempotent(toc_doc: Path):
    from earlyz.actions.new_actions import ensure_toc_section_break
    ensure_toc_section_break(toc_doc, {})
    r2 = ensure_toc_section_break(toc_doc, {})
    assert r2["changed"] is False
    assert r2["skipped"] == "already_sectioned"


def test_no_toc_is_noop(tmp_path: Path):
    from earlyz.actions.new_actions import ensure_toc_section_break
    p = _docx(tmp_path / "n.docx", _p("正文段落"))
    r = ensure_toc_section_break(p, {})
    assert r["changed"] is False and r["skipped"] == "no_toc"
