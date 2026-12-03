"""目录验收新口径（2026-11-08）：单测覆盖不依赖 Word 的判定成分。

Word 真机部分（更新域、页码探测）在 scripts/verify_toc_after_update.py 里跑，
不适合作为单测；这里锁住纯逻辑：
  · 目录行的标题归一（点线 + 阿拉伯/罗马页码都要剥干净）
  · 「应有条目」集合不能只取 outlineLvl=0（那正是被测属性）——后置章节按语义兜底
  · 没有 TOC 域的文档直接跳过（不开 Word）
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(text: str, outline: str | None = None, style: str | None = None) -> str:
    ppr = ""
    if style:
        ppr += f'<w:pStyle w:val="{style}"/>'
    if outline is not None:
        ppr += f'<w:outlineLvl w:val="{outline}"/>'
    body = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    return f"<w:p>{('<w:pPr>' + ppr + '</w:pPr>') if ppr else ''}{body}</w:p>"


def _docx(path: Path, body: str) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def test_norm_strips_arabic_and_roman_page_numbers():
    from earlyz.validation.toc_after_update import _norm
    assert _norm("第 1 章 引言\t5") == "第1章引言"
    assert _norm("摘 要\tI") == "摘要"
    assert _norm("参考文献 ........ 13") == "参考文献"
    assert _norm("附录 A\t15") == "附录A"


def test_expected_includes_back_matter_without_outline(tmp_path: Path):
    from earlyz.validation.toc_after_update import _expected_headings
    p = _docx(tmp_path / "a.docx", "".join([
        _p("第 1 章 引言", outline="0"),
        _p("1.1 研究背景", outline="1"),
        _p("参考文献"),          # 没有大纲级别也必须算「应有条目」
        _p("致谢"),
        _p("附录 A"),
    ]))
    got = _expected_headings(p)
    assert "第 1 章 引言" in got
    assert "参考文献" in got and "致谢" in got and "附录 A" in got
    assert "1.1 研究背景" not in got      # 二级不进一级集合


def test_verify_skips_document_without_toc(tmp_path: Path):
    from earlyz.validation.toc_after_update import verify
    p = _docx(tmp_path / "b.docx", _p("正文段落") + _p("参考文献"))
    res = verify(p)
    assert res["ok"] is True
    assert res.get("skipped") == "no_toc"


def test_roman_conversion():
    from earlyz.validation.toc_after_update import _roman_to_int
    assert _roman_to_int("I") == 1
    assert _roman_to_int("IV") == 4
    assert _roman_to_int("XIV") == 14


# ── 判据自己出错的三处（2026-11-08 实测假失败）────────────────────────────

def test_expected_skips_hand_typed_toc_lines(tmp_path: Path):
    """手打目录行（tab/省略号连页码）不是正文标题，不能进「应有条目」。"""
    from earlyz.validation.toc_after_update import _expected_headings
    p = _docx(tmp_path / "c.docx", "".join([
        _p("结 论\t12"),
        _p("附录……………………………………………………………16"),
        _p("20   年\t 月   日"),
        _p("第 1 章 引言", outline="0"),
        _p("参考文献"),
    ]))
    got = _expected_headings(p)
    assert got == ["第 1 章 引言", "参考文献"]


def test_toc_paragraph_detects_pageref_without_hyperlink(tmp_path: Path):
    """自己生成的目录用 PAGEREF 域、没有 hyperlink——必须仍被识别为目录段。"""
    from earlyz.validation.toc_after_update import _is_toc_paragraph
    from lxml import etree

    xml = (f'<w:document {NS}><w:body>'
           '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r></w:p>'
           '<w:p><w:r><w:instrText xml:space="preserve"> PAGEREF _Toc1 \\h </w:instrText></w:r>'
           '<w:r><w:t>3</w:t></w:r></w:p>'
           '</w:body></w:document>')
    root = etree.fromstring(xml.encode("utf-8"))
    paras = root.iter(W + "p")
    next(paras)                       # 第一个是域起始段
    assert _is_toc_paragraph(next(paras)) is True


def test_cached_page_takes_last_run_not_last_numeric_run(tmp_path: Path):
    """条目正文自带章号（「2 期刊中析出的文献」）时，页码必须是最后一个 run。"""
    from earlyz.validation.toc_after_update import _cached_page_of
    from lxml import etree

    def para(runs: list[tuple[str, bool]]) -> object:
        rs = ""
        for text, is_instr in runs:
            tag = "instrText" if is_instr else "t"
            rs += f'<w:r><w:{tag} xml:space="preserve">{text}</w:{tag}></w:r>'
        return etree.fromstring(f'<w:p {NS}>{rs}</w:p>'.encode("utf-8"))

    # 正文 "2 期刊中析出的文献" + 页码 "IV"（罗马数字 4）
    assert _cached_page_of(para([("2 期刊中析出的文献", False), ("IV", False)])) == 4
    # 正文带章号 2、页码 7 —— 不能取正文里的 2
    assert _cached_page_of(para([("2 ", False), ("期刊中析出的文献", False), ("7", False)])) == 7

