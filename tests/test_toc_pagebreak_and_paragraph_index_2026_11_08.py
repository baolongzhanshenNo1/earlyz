"""目录条目不得带段前分页 + 段序号选择器（2026-11-08 用户实锤）。

两个缺陷合起来让用户看到「附录 A 被分到新页」且「改不了」：

1. ensure_section_page_breaks 只按文本匹配章节词表，目录条目（TOC1）的文本
   「附录 A11」也被当成章节标题补了 pageBreakBefore → 目录在附录处提前翻页，
   页尾一大片空白（用户截图）。目录条目永不带 pageBreakBefore，旧产物遗留的
   就地清掉。

2. 能清段前分页的动作 set_paragraph_format 只注册未暴露、params schema 为空，
   模型只能猜 {paragraph: 60, page_break_before: false} → 选择器为空 → 命中
   174 段 → AMBIGUOUS → 回滚 → 用户看到「属性动作执行异常」。补 paragraph_index
   选择器 + 空选择器明确报错 + 暴露该动作。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(text: str, ppr: str = "") -> str:
    body = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    return f"<w:p>{ppr}{body}</w:p>"


def _docx(path: Path, body: str) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _paras(path: Path):
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(W + "body")
    return [p for p in body.iter(W + "p") if p.getparent() is body]


def _pbb(p) -> bool:
    pr = p.find(W + "pPr")
    return pr is not None and pr.find(W + "pageBreakBefore") is not None


@pytest.fixture()
def toc_doc(tmp_path: Path) -> Path:
    body = (
        _p("目录", '<w:pPr><w:pStyle w:val="TOCHead"/></w:pPr>')
        + _p("致谢10", '<w:pPr><w:pStyle w:val="TOC1"/></w:pPr>')
        # 旧产物遗留：目录条目自带段前分页
        + _p("附录 A11", '<w:pPr><w:pStyle w:val="TOC1"/><w:pageBreakBefore/></w:pPr>')
        + _p("致谢")
        + _p("附录 A")
    )
    return _docx(tmp_path / "toc.docx", body)


class TestTocEntriesNeverPageBreak:
    def test_toc_entry_pbb_stripped_and_body_kept(self, toc_doc: Path):
        from earlyz.actions.new_actions import ensure_section_page_breaks
        ensure_section_page_breaks(
            toc_doc, {"section_break_words": ["致谢", "附录", "目录"]})
        ps = _paras(toc_doc)
        texts = ["".join(t.text or "" for t in p.iter(W + "t")) for p in ps]
        idx = {t: i for i, t in enumerate(texts)}
        assert not _pbb(ps[idx["附录 A11"]]), "目录条目不该带段前分页"
        assert _pbb(ps[idx["附录 A"]]), "正文附录标题仍应另起页"

    def test_idempotent(self, toc_doc: Path):
        from earlyz.actions.new_actions import ensure_section_page_breaks
        params = {"section_break_words": ["致谢", "附录", "目录"]}
        ensure_section_page_breaks(toc_doc, params)
        r2 = ensure_section_page_breaks(toc_doc, params)
        assert r2["changed"] is False


class TestParagraphIndexSelector:
    def test_index_picks_single_paragraph(self, tmp_path: Path):
        from earlyz.actions.new_actions import _locate_paragraphs
        from lxml import etree
        p = _docx(tmp_path / "a.docx", _p("一") + _p("二") + _p("三"))
        root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
        got = _locate_paragraphs(root, {"paragraph_index": 1})
        assert len(got) == 1
        assert "".join(t.text or "" for t in got[0].iter(W + "t")) == "二"

    def test_index_out_of_range_returns_empty(self, tmp_path: Path):
        from earlyz.actions.new_actions import _locate_paragraphs
        from lxml import etree
        p = _docx(tmp_path / "a.docx", _p("一"))
        root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
        assert _locate_paragraphs(root, {"paragraph_index": 9}) == []


class TestEmptySelectorIsExplicit:
    def test_empty_selector_reports_reason(self, tmp_path: Path):
        from earlyz.actions.new_actions import set_paragraph_format
        p = _docx(tmp_path / "a.docx", _p("一"))
        r = set_paragraph_format(p, {"properties": {"page_break_before": False}})
        assert r["ok"] is False
        assert "选择器为空" in r["error"]


def test_action_exposed_with_selector_schema():
    """动作必须在 agent schema 里出现，且选择器含 paragraph_index。"""
    from earlyz.actions.catalog import build_apply_operations_schema
    items = build_apply_operations_schema()["properties"]["operations"]["items"]["anyOf"]
    hit = [i for i in items
           if i["properties"]["action"]["enum"] == ["set_paragraph_format"]]
    assert hit, "set_paragraph_format 未暴露给 agent"
    sel = hit[0]["properties"]["params"]["properties"]["selector"]
    assert "paragraph_index" in sel["properties"]
