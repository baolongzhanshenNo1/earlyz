"""期刊题名区的页眉不许当封面清空（2026-11-10 中文期刊实锤）。

现象：`strip_cover_header_text` 无条件清空「前两节」的页眉文字。中文期刊的
首节页眉是期刊 masthead（第47卷第5期 计算机学报 … 2025年5月），第二节是
期次 running head（5期 张三, 李四：论文题目 + 页码）——这两个都是**用户内容**。
清掉之后：首页没有页眉、正文页只剩一个页码，用户看到的就是「页眉全丢」。
学位论文的封面/声明节确实必须无页眉，所以判据不能删，只能收紧：
封面区是期刊题名区（`zone_is_article_head`）→ 本动作不动。
"""
from __future__ import annotations

import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _make_docx(path, header_text: str = "第 47 卷 第 5 期 计 算 机 学 报"):
    """两节文档，两节的 header/default 都引用同一个 header1 part（带文字）。"""
    sect = ('<w:sectPr><w:headerReference w:type="default" r:id="rId9"/>'
            '<w:pgSz w:w="11906" w:h="16838"/></w:sectPr>')
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS} {R_NS}><w:body>"
           f"<w:p><w:pPr>{sect}</w:pPr><w:r><w:t>题名</w:t></w:r></w:p>"
           f"<w:p><w:r><w:t>正文</w:t></w:r></w:p>{sect}</w:body></w:document>")
    ct = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
          "</Types>")
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
            "</Relationships>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", rels)
        z.writestr("word/header1.xml",
                   f'<?xml version="1.0"?><w:hdr {NS}><w:p><w:r><w:t>{header_text}</w:t></w:r></w:p></w:hdr>')
    return path


def _header_text(doc) -> str:
    with zipfile.ZipFile(doc) as z:
        return "".join(t.text or "" for t in
                       etree.fromstring(z.read("word/header1.xml")).iter(f"{W}t"))


class _FakePara:
    def __init__(self, role: str, text: str = "x"):
        self.semantic_role = role
        self.text = text


class _FakeIR:
    def __init__(self, roles):
        self.paragraphs = [_FakePara(r) for r in roles]


def _patch_analysis(monkeypatch, roles, cover_end: int):
    import earlyz.ir.analyzer as an
    import earlyz.spec.decompiler as dc

    monkeypatch.setattr(an, "analyze_document", lambda path: _FakeIR(roles))
    monkeypatch.setattr(dc, "find_cover_end", lambda ir: cover_end)


JOURNAL_ROLES = ["article_title", "authors", "affiliation", "abstract", "keywords"]
THESIS_ROLES = ["body", "body", "article_title", "authors", "body"]


def test_article_head_headers_are_preserved(tmp_path, monkeypatch):
    """期刊题名区：前两节页眉文字是用户内容，清空 = 丢失 masthead/running head。"""
    from earlyz.actions.new_actions import strip_cover_header_text

    _patch_analysis(monkeypatch, JOURNAL_ROLES, cover_end=5)
    doc = _make_docx(tmp_path / "journal.docx")
    info = strip_cover_header_text(doc, {})
    assert info.get("skipped") == "article_head", info
    assert info.get("changed") is False
    assert "计 算 机 学 报" in _header_text(doc), "期刊页眉文字被清掉了"


def test_thesis_cover_headers_still_cleared(tmp_path, monkeypatch):
    """学位论文封面（封面区里出现 body/日期行）：仍然按封面清空页眉文字。"""
    from earlyz.actions.new_actions import strip_cover_header_text

    _patch_analysis(monkeypatch, THESIS_ROLES, cover_end=5)
    doc = _make_docx(tmp_path / "thesis.docx", header_text="某某大学本科毕业论文")
    info = strip_cover_header_text(doc, {})
    assert info.get("changed") is True, info
    assert _header_text(doc) == ""


def test_verifier_accepts_article_head(tmp_path, monkeypatch):
    """verifier 必须与动作同一谓词，否则动作被判失败（假阴性）。"""
    from earlyz.actions.new_actions import verify_cover_header_clean

    _patch_analysis(monkeypatch, JOURNAL_ROLES, cover_end=5)
    doc = _make_docx(tmp_path / "journal2.docx")
    assert verify_cover_header_clean(doc, {}) is True


def test_verifier_still_flags_polluted_thesis_cover(tmp_path, monkeypatch):
    from earlyz.actions.new_actions import verify_cover_header_clean

    _patch_analysis(monkeypatch, THESIS_ROLES, cover_end=5)
    doc = _make_docx(tmp_path / "thesis2.docx", header_text="某某大学")
    assert verify_cover_header_clean(doc, {}) is False
