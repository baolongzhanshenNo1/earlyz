"""T11b — 打印版新链路：IR 语义章节识别（1 绪论 / 第X章）+ 参数化回归。"""

import zipfile

from earlyz.pipeline.print_layout import (
    apply_print_layout,
    find_body_start_section,
    _looks_like_chapter,
)
from pipeline.print_finalizer import _normalize_print_page_numbering


def _mk_multi_section_docx(path: str, body_title: str = "1 绪论") -> str:
    """4 节文档：封面 / 摘要(含页眉) / 目录 / 正文（body_title 为正文起始段）。"""
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:r><w:t>毕业设计（论文）</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:sectPr><w:type w:val="nextPage"/>'
        '<w:headerReference w:type="default"/></w:sectPr></w:pPr>'
        '<w:r><w:t>摘 要</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:sectPr><w:type w:val="nextPage"/></w:sectPr></w:pPr>'
        '<w:r><w:t>目 录</w:t></w:r></w:p>'
        f'<w:p><w:pPr><w:outlineLvl w:val="0"/><w:sectPr><w:type w:val="nextPage"/>'
        '<w:pgNumType w:fmt="decimal" w:start="1"/></w:sectPr></w:pPr>'
        f"<w:r><w:t>{body_title}</w:t></w:r></w:p>"
        '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>'
        '<w:sectPr><w:pgNumType w:fmt="decimal" w:start="1"/></w:sectPr>'
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return path


def _sectpr_fmts(path: str) -> list[str | None]:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    import re
    return re.findall(r'w:fmt="([^"]+)"', xml)


class TestChapterRecognition:
    def test_numeric_title_matches(self):
        assert _looks_like_chapter("1 绪论") is True
        assert _looks_like_chapter("1.1 研究背景") is True
        assert _looks_like_chapter("第1章绪论") is True
        assert _looks_like_chapter("第一章 绪论") is True

    def test_non_chapter_rejected(self):
        assert _looks_like_chapter("摘 要") is False
        assert _looks_like_chapter("目 录") is False
        assert _looks_like_chapter("正文内容") is False
        assert _looks_like_chapter("致 谢") is False


class TestFindBodyStart:
    def test_numeric_title_format(self, tmp_path):
        """真实场景：`1 绪论` 格式（旧正则找不到，新链路必须找到）。"""
        p = tmp_path / "numeric.docx"
        _mk_multi_section_docx(str(p), body_title="1 绪论")
        idx = find_body_start_section(str(p))
        # 节映射：starts=[封面, 目录, 绪论, 正文内容] → 绪论段是 section 2 起始段
        assert idx == 2

    def test_chinese_chapter_format(self, tmp_path):
        """`第1章绪论` 格式（旧正则兼容）。"""
        p = tmp_path / "chapter.docx"
        _mk_multi_section_docx(str(p), body_title="第1章绪论")
        idx = find_body_start_section(str(p))
        assert idx == 2

    def test_no_chapter_returns_none(self, tmp_path):
        p = tmp_path / "nochapter.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            '<w:p><w:r><w:t>只有正文</w:t></w:r></w:p>'
            '<w:sectPr/></w:body></w:document>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
        assert find_body_start_section(str(p)) is None


class TestNumberingWithBodyStart:
    def test_explicit_body_start_sets_roman_then_decimal(self, tmp_path):
        """参数化回归：传入 body_start=2 → 前置 2 节 upperRoman、正文 decimal。"""
        p = tmp_path / "t.docx"
        _mk_multi_section_docx(str(p))
        _normalize_print_page_numbering(p, body_start=2)
        fmts = _sectpr_fmts(str(p))
        # 2 个前置节 upperRoman；正文节 pgNumType 被移除（回落 Word 默认 decimal）
        assert fmts.count("upperRoman") == 2
        assert "decimal" not in fmts

    def test_default_regex_still_works_for_chapter_format(self, tmp_path):
        """默认行为（body_start=None）对第X章文档仍然工作（T12 基线不回归）。"""
        p = tmp_path / "t.docx"
        _mk_multi_section_docx(str(p), body_title="第1章绪论")
        _normalize_print_page_numbering(p)
        fmts = _sectpr_fmts(str(p))
        assert fmts.count("upperRoman") == 2

    def test_default_regex_fails_for_numeric_format(self, tmp_path):
        """旧行为：`1 绪论` 文档默认正则找不到 → 拒绝（证明缺陷存在且被新链路解决）。"""
        import pytest
        from pipeline.print_finalizer import _find_body_start_by_regex

        p = tmp_path / "t.docx"
        _mk_multi_section_docx(str(p), body_title="1 绪论")
        with zipfile.ZipFile(p) as z:
            root = __import__("lxml").etree.fromstring(z.read("word/document.xml"))
        starts = _find_body_start_by_regex(
            __import__("pipeline.print_finalizer", fromlist=["_section_start_paragraphs"])._section_start_paragraphs(root),
            list(root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}sectPr")),
        )
        assert starts is None
