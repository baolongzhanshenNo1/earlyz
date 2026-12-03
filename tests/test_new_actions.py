"""T11 — 3.2 新 P0 action 测试（set_doc_defaults / set_paragraph_format）。"""

import zipfile
from xml.etree import ElementTree as StdET

import pytest

from earlyz.ir.ooxml_format import extract_extra_bundle, extract_structure_bundle

from earlyz.actions.new_actions import (
    set_doc_defaults,
    verify_doc_defaults,
    set_paragraph_format,
    verify_paragraph_format,
    translate_set_style_params,
    normalize_plan_actions,
    set_page_margins_all,
    verify_page_margins_all,
    set_table_alignment,
    verify_table_alignment,
    format_footers,
    verify_footers,
    normalize_footer_parts,
    format_caption_numbers,
    verify_caption_numbers,
    ensure_update_fields,
    verify_update_fields,
    refresh_page_fields,
    verify_page_fields_refreshed,
    verify_toc_entries_updated,
    update_toc_entries,
    format_references,
    verify_references,
)
from earlyz.actions.catalog import build_catalog_registry


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>第一章</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>正文一</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>正文二</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="21"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _read(path: str, part: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(part).decode("utf-8")


def test_caption_number_format_does_not_copy_drawing_text(tmp_path):
    """Text inside a Drawing is owned by that object, not its host run."""
    path = tmp_path / "drawing-caption.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:drawing>"
        "<w:t>图3.3 管理员用例图</w:t>"
        "</w:drawing></w:r></w:p><w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)

    before = _read(str(path), "word/document.xml").count("图3.3 管理员用例图")
    result = format_caption_numbers(path, {"caption": {"number_bold": True}})
    after = _read(str(path), "word/document.xml").count("图3.3 管理员用例图")

    assert result["changed"] is False
    assert after == before == 1
    assert verify_caption_numbers(path, {"caption": {"number_bold": True}}) is True


def test_caption_number_verifier_respects_template_not_bold(tmp_path):
    path = tmp_path / "caption-not-bold.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>图</w:t></w:r>"
        "<w:r><w:rPr><w:b/><w:bCs/></w:rPr><w:t>1 </w:t></w:r>"
        "<w:r><w:t>系统模型</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)

    params = {"caption": {"number_bold": False}}
    result = format_caption_numbers(path, params)

    assert result["changed"] is True
    assert verify_caption_numbers(path, params) is True


def test_missing_settings_is_already_free_of_update_fields(tmp_path):
    path = tmp_path / "no-settings.docx"
    _mk_docx(str(path))

    result = ensure_update_fields(path, {})

    assert result == {"changed": False, "update_fields": False}
    assert verify_update_fields(path, {}) is True


def test_no_pageref_is_already_refreshed_without_settings(tmp_path):
    path = tmp_path / "no-pageref.docx"
    _mk_docx(str(path))

    result = refresh_page_fields(path, {})

    assert result["changed"] is False
    assert result["applied"] == 0
    assert verify_page_fields_refreshed(path, {}) is True


def test_no_target_toc_is_valid_noop_for_toc_refresh(tmp_path):
    path = tmp_path / "no-toc.docx"
    _mk_docx(str(path))

    assert verify_toc_entries_updated(path, {}) is True


def test_references_heading_does_not_require_outline_level(tmp_path):
    path = tmp_path / "references.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>参考文献</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>作者. 文献题名</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>作者简介</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>张三，主要研究方向为文档处理。</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    params = {
        "refs": {
            "line": 360,
            "line_rule": "auto",
            "ind_first_line_chars": 0,
            "numbered": True,
        }
    }

    result = format_references(path, params)

    assert result["entries"] == 1
    assert result["numbered"] == 1
    xml = _read(str(path), "word/document.xml")
    assert "[1] 作者. 文献题名" in xml
    root = StdET.fromstring(xml)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    item = list(root.iter(f"{ns}p"))[1]
    assert list(item)[0].tag == f"{ns}pPr"
    assert verify_references(path, params) is True


def test_references_preserve_auto_numbering_and_process_final_sectpr_item(tmp_path):
    path = tmp_path / "auto-numbered-references.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>参考文献</w:t></w:r></w:p>"
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="10"/>'
        "</w:numPr></w:pPr><w:r><w:t>第一条文献</w:t></w:r></w:p>"
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="10"/>'
        "</w:numPr><w:sectPr/></w:pPr><w:r><w:t>第二条文献</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    params = {"refs": {"numbered": True}}

    result = format_references(path, params)

    xml = _read(str(path), "word/document.xml")
    assert result["entries"] == 2
    assert result["numbered"] == 2
    assert "[1]" not in xml and "[2]" not in xml
    assert verify_references(path, params) is True


def test_reference_verifier_rejects_literal_prefix_on_auto_numbering(tmp_path):
    path = tmp_path / "duplicate-reference-number.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>参考文献</w:t></w:r></w:p>"
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="10"/>'
        "</w:numPr></w:pPr><w:r><w:t>[1] 第一条文献</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)

    assert verify_references(path, {"refs": {"numbered": True}}) is False


class TestSetDocDefaults:
    def test_font_changed(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_doc_defaults(p, {"font_east_asia": "黑体", "font_size_pt": 14.0})
        xml = _read(str(p), "word/styles.xml")
        assert 'w:eastAsia="黑体"' in xml
        assert 'w:val="28"' in xml  # 14pt → 28 half-points

    def test_verifier_true_after_change(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_doc_defaults(p, {"font_east_asia": "黑体"})
        assert verify_doc_defaults(p, {"font_east_asia": "黑体"}) is True

    def test_verifier_false_without_change(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        assert verify_doc_defaults(p, {"font_east_asia": "楷体"}) is False


class TestSetParagraphFormat:
    def test_single_paragraph_by_role_occurrence(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_paragraph_format(p, {
            "selector": {"semantic_role": "body", "occurrence": 1},
            "properties": {"jc": "center"},
        })
        xml = _read(str(p), "word/document.xml")
        # 只应有一个段落带 jc=center（正文二，occurrence=1）
        assert xml.count('w:jc w:val="center"') == 1

    def test_abstract_label_split_does_not_fail_verifier(self, tmp_path):
        """源稿「摘要：正文」同一 run：拆标签后 verifier 不得因标签黑体回滚。"""
        p = tmp_path / "abs.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            "<w:p><w:r><w:t>摘要：针对移动边缘计算的卸载问题</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>1 引言</w:t></w:r></w:p>"
            "<w:sectPr/></w:body></w:document>"
        )
        styles = (
            '<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "</w:styles>"
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)
        params = {
            "selector": {"semantic_role": "abstract"},
            "properties": {
                "font_east_asia": "宋体",
                "font_size_pt": 9.0,
                "label_font_east_asia": "黑体",
                "label_font_ascii": "黑体",
            },
        }
        set_paragraph_format(p, params)
        assert verify_paragraph_format(p, params) is True
        xml = _read(str(p), "word/document.xml")
        assert "摘要" in xml
        assert 'w:eastAsia="黑体"' in xml
        assert 'w:eastAsia="宋体"' in xml

    def test_template_label_text_never_translates_target_content(self, tmp_path):
        """Template label text is a formatting anchor, not replacement content."""
        p = tmp_path / "cross_language_abstract.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            "<w:p><w:r><w:t>摘要：</w:t></w:r><w:r><w:t>中文摘要正文</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>1 引言</w:t></w:r></w:p>"
            "<w:sectPr/></w:body></w:document>"
        )
        styles = (
            '<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "</w:styles>"
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)
        params = {
            "selector": {"semantic_role": "abstract"},
            "properties": {
                "font_ascii": "Times New Roman",
                "font_east_asia": "Times New Roman",
                "font_size_pt": 9.0,
                "label_font_ascii": "Times New Roman",
                "label_font_east_asia": "Times New Roman",
                "label_font_size_pt": 9.0,
                "label_bold": True,
                "label_italic": True,
                "label_text": "Abstract",
            },
        }

        set_paragraph_format(p, params)

        xml = _read(str(p), "word/document.xml")
        assert "摘要" in xml
        assert "Abstract" not in xml
        assert verify_paragraph_format(p, params) is True

    def test_template_label_normalizes_spacing_and_punctuation(self, tmp_path):
        """模板有就加、没有就减（用户 2026-08-21 拍板）：源稿「摘要：」
        对齐模板「摘  要」——标点与空格均以模板为准，视为用户笔误。"""
        p = tmp_path / "abstract-punctuation.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>摘要：</w:t></w:r>"
            "<w:r><w:t>中文摘要正文</w:t></w:r></w:p><w:sectPr/></w:body></w:document>"
        )
        styles = (
            '<?xml version="1.0"?><w:styles '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)
        params = {
            "selector": {"semantic_role": "abstract"},
            "properties": {
                "label_text": "摘  要",
                "label_font_east_asia": "黑体",
                "label_bold": True,
            },
        }

        set_paragraph_format(p, params)

        xml = _read(str(p), "word/document.xml")
        assert "摘  要" in xml
        assert "摘要：" not in xml

    def test_label_after_tab_inserted(self, tmp_path):
        """模板 label_after_tab=True → 标签 run 后插入 <w:tab/> 并清掉空白 run。

        2026-08-22 用户裁决「关键词与关键词正文之间是有一个 tab（一个箭头）」；
        源稿「关键词 内容」的空格 run 让位于 tab（模板无则减）。
        """
        p = tmp_path / "label-tab.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>关键词</w:t></w:r>"
            "<w:r><w:t> </w:t></w:r><w:r><w:t>移动边缘计算；任务卸载</w:t></w:r>"
            "</w:p><w:sectPr/></w:body></w:document>"
        )
        styles = (
            '<?xml version="1.0"?><w:styles '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)
        params = {
            "selector": {"semantic_role": "keywords"},
            "properties": {
                "label_text": "关键词",
                "label_after_tab": True,
            },
        }
        set_paragraph_format(p, params)
        xml = _read(str(p), "word/document.xml")
        import re as _re
        assert "<w:tab/>" in xml, "tab run should be inserted after label"
        assert 'w:t xml:space="preserve"> </w:t>' not in xml, (
            "source blank run should be removed (template=label+tab+content, no space)"
        )
        assert "移动边缘计算；任务卸载" in xml
        assert "关键词" in xml

    def test_label_after_tab_multirun_abstract(self, tmp_path):
        """源稿「摘」/“ ”/「要」拆 3 run 时，标签合并为模板「摘  要」+ tab。"""
        p = tmp_path / "abstract-multirun.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>摘</w:t></w:r>"
            "<w:r><w:t> </w:t></w:r><w:r><w:t>要</w:t></w:r>"
            "<w:r><w:t> </w:t></w:r><w:r><w:t>针对移动边缘计算</w:t></w:r>"
            "</w:p><w:sectPr/></w:body></w:document>"
        )
        styles = (
            '<?xml version="1.0"?><w:styles '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)
        params = {
            "selector": {"semantic_role": "abstract"},
            "properties": {
                "label_text": "摘  要",
                "label_after_tab": True,
            },
        }
        set_paragraph_format(p, params)
        xml = _read(str(p), "word/document.xml")
        assert "摘  要" in xml
        assert "<w:tab/>" in xml

    def test_batch_by_role(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_paragraph_format(p, {
            "selector": {"semantic_role": "body"},
            "properties": {"jc": "both"},
        })
        xml = _read(str(p), "word/document.xml")
        assert xml.count('w:jc w:val="both"') == 2

    def test_keep_next_bool(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_paragraph_format(p, {
            "selector": {"semantic_role": "heading1"},
            "properties": {"keep_next": True, "keep_lines": True},
        })
        xml = _read(str(p), "word/document.xml")
        assert "w:keepNext" in xml
        assert "w:keepLines" in xml

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"selector": {"semantic_role": "body", "occurrence": 0}, "properties": {"jc": "center"}}
        assert verify_paragraph_format(p, params) is False
        set_paragraph_format(p, params)
        assert verify_paragraph_format(p, params) is True

    def test_keyword_content_is_not_misclassified_as_label(self):
        from lxml import etree
        from earlyz.actions.new_actions import _set_keywords_run_properties
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        p = etree.fromstring(
            '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体"/></w:rPr>'
            '<w:t>Key words</w:t></w:r>'
            '<w:r><w:t xml:space="preserve"> Keyword 1</w:t></w:r></w:p>'
        )
        _set_keywords_run_properties(
            p, {"font_ascii": "Times New Roman", "font_east_asia": "宋体"}
        )
        label, content = p.findall(f"{w}r")
        lf = label.find(f"{w}rPr/{w}rFonts")
        cf = content.find(f"{w}rPr/{w}rFonts")
        assert lf.get(f"{w}eastAsia") == "黑体"
        assert cf.get(f"{w}eastAsia") == "宋体"
        assert cf.get(f"{w}ascii") == "Times New Roman"

    def test_line_unit_diff_preserves_existing_twips(self, tmp_path):
        p = tmp_path / "line_unit.docx"
        _mk_docx(str(p))
        selector = {"semantic_role": "body", "occurrence": 0}
        set_paragraph_format(p, {"selector": selector, "properties": {"spacing_before": 78}})
        params = {"selector": selector, "properties": {"spacing_before_lines": 0.25}}
        set_paragraph_format(p, params)
        assert verify_paragraph_format(p, params) is True
        xml = _read(str(p), "word/document.xml")
        assert 'w:before="78"' in xml
        assert 'w:beforeLines="25"' in xml

    def test_verifier_uses_stable_fingerprint_when_role_changes(self, tmp_path):
        p = tmp_path / "role_drift.docx"
        _mk_docx(str(p))
        params = {
            "selector": {"semantic_role": "body", "occurrence": 0},
            "properties": {"outline_lvl": 0},
        }
        set_paragraph_format(p, params)
        # 写 outlineLvl 后原正文会被重新分类成 heading1；仍应验证原命中段。
        assert verify_paragraph_format(p, params) is True
        assert params.get("_resolved_paragraphs")

    def test_lossless_ooxml_extras_roundtrip(self, tmp_path):
        """模型无专门字段的格式也必须抽取、写回并由 verifier 精确确认。"""
        p = tmp_path / "extras.docx"
        _mk_docx(str(p))
        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        ppr_src = StdET.fromstring(
            f'<w:pPr {ns}><w:autoSpaceDE w:val="0"/>'
            '<w:ind w:rightChars="241"/><w:tabs>'
            '<w:tab w:val="right" w:leader="dot" w:pos="4320"/>'
            '</w:tabs><w:shd w:val="clear" w:color="auto" w:fill="E7E6E6"/></w:pPr>'
        )
        rpr_src = StdET.fromstring(
            f'<w:rPr {ns}><w:rFonts w:hAnsi="Times New Roman" w:cs="Arial" '
            'w:hint="eastAsia"/><w:kern w:val="28"/><w:szCs w:val="20"/>'
            '<w:iCs/><w:lang w:val="en-US" w:eastAsia="zh-CN"/></w:rPr>'
        )
        params = {
            "selector": {"semantic_role": "body", "occurrence": 0},
            "properties": {
                "snap_to_grid": False,
                "bold": False,
                "ppr_extra_xml": extract_extra_bundle(ppr_src, "pPr"),
                "rpr_extra_xml": extract_extra_bundle(rpr_src, "rPr"),
            },
        }
        assert verify_paragraph_format(p, params) is False
        set_paragraph_format(p, params)
        assert verify_paragraph_format(p, params) is True
        xml = _read(str(p), "word/document.xml")
        for needle in (
            'w:autoSpaceDE w:val="0"', 'w:rightChars="241"',
            'w:leader="dot"', 'w:fill="E7E6E6"',
            'w:hAnsi="Times New Roman"', 'w:cs="Arial"',
            'w:kern w:val="28"', 'w:szCs w:val="20"',
            'w:lang w:eastAsia="zh-CN" w:val="en-US"', 'w:snapToGrid w:val="0"',
            'w:b w:val="0"',
        ):
            assert needle in xml

    def test_no_match_skips_instead_of_raising(self, tmp_path):
        """源文档没有该角色 → 跳过并记录，不再整份回滚。

        2026-10-20 实测：模板要求 affiliation（单位署名）而源文没有 → 回滚，
        跨模板组合直接失败；排版动作对「内容缺失」应当是软跳过。
        """
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        res = set_paragraph_format(p, {
            "selector": {"semantic_role": "caption"},
            "properties": {"jc": "center"},
        })
        assert res["changed"] is False
        assert "no paragraph matched selector" in res["skipped"]


class TestStructuralLosslessBundles:
    def test_section_bundle_preserves_semantic_structure(self, tmp_path):
        p = tmp_path / "section.docx"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>x</w:t></w:r></w:p><w:sectPr>'
            '<w:type w:val="continuous"/><w:pgSz w:w="10000" w:h="16000"/>'
            '<w:pgMar w:top="1000" w:left="1200"/><w:pgNumType w:start="7"/>'
            '<w:cols w:num="2" w:space="300"/><w:docGrid w:linePitch="312"/>'
            '<w:pgBorders><w:top w:val="single" w:sz="4"/></w:pgBorders>'
            '</w:sectPr></w:body></w:document>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        source = StdET.fromstring(
            f'<w:sectPr {ns}><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:docGrid w:type="lines" w:linePitch="360"/></w:sectPr>'
        )
        params = {"properties": {
            "section_extra_xml": extract_structure_bundle(source, "sectPr")
        }}
        assert verify_page_margins_all(p, params) is False
        set_page_margins_all(p, params)
        assert verify_page_margins_all(p, params) is True
        xml = _read(str(p), "word/document.xml")
        assert 'w:type w:val="continuous"' in xml
        assert 'w:cols w:num="2" w:space="300"' in xml
        assert 'w:pgNumType w:start="7"' in xml
        assert 'w:pgSz w:h="16838" w:w="11906"' in xml
        assert 'w:docGrid w:linePitch="360" w:type="lines"' in xml
        assert "<w:pgBorders>" in xml
        assert 'w:top w:val="single" w:sz="4"' in xml

    def test_table_bundle_preserves_width_and_grid(self, tmp_path):
        p = tmp_path / "table.docx"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:tbl><w:tblPr><w:tblW w:type="dxa" w:w="5000"/>'
            '<w:jc w:val="left"/><w:tblBorders><w:top w:val="single"/></w:tblBorders>'
            '<w:tblLayout w:type="autofit"/><w:shd w:fill="AAAAAA"/></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="3000"/></w:tblGrid>'
            '<w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc></w:tr>'
            '</w:tbl><w:sectPr/></w:body></w:document>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        source = StdET.fromstring(
            f'<w:tblPr {ns}><w:tblBorders><w:top w:val="double" w:sz="8"/>'
            '</w:tblBorders><w:tblLayout w:type="fixed"/>'
            '<w:tblLook w:firstRow="1" w:noVBand="1"/></w:tblPr>'
        )
        params = {"properties": {
            "tblpr_extra_xml": extract_structure_bundle(source, "tblPr")
        }}
        assert verify_table_alignment(p, params) is False
        set_table_alignment(p, params)
        assert verify_table_alignment(p, params) is True
        xml = _read(str(p), "word/document.xml")
        assert 'w:tblW w:type="dxa" w:w="5000"' in xml
        assert 'w:gridCol w:w="2000"' in xml
        assert 'w:gridCol w:w="3000"' in xml
        assert 'w:top w:sz="8" w:val="double"' in xml
        assert 'w:tblLayout w:type="fixed"' in xml
        assert 'w:shd w:fill="AAAAAA"' in xml

    def test_footer_format_preserves_text_and_page_field(self, tmp_path):
        p = tmp_path / "footer.docx"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:sectPr/></w:body></w:document>'
        )
        footer = (
            '<?xml version="1.0"?><w:ftr '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:p><w:r><w:t>第</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            '<w:r><w:t>页</w:t></w:r></w:p></w:ftr>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/footer1.xml", footer)
        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        ppr = StdET.fromstring(
            f'<w:pPr {ns}><w:tabs><w:tab w:val="center" w:pos="4320"/></w:tabs></w:pPr>'
        )
        rpr = StdET.fromstring(
            f'<w:rPr {ns}><w:kern w:val="28"/><w:szCs w:val="18"/></w:rPr>'
        )
        params = {"properties": {
            "font_ascii": "Times New Roman",
            "font_size_pt": 9.0,
            "ppr_extra_xml": extract_extra_bundle(ppr, "pPr"),
            "rpr_extra_xml": extract_extra_bundle(rpr, "rPr"),
        }}
        assert verify_footers(p, params) is False
        format_footers(p, params)
        assert verify_footers(p, params) is True
        xml = _read(str(p), "word/footer1.xml")
        assert "第" in xml and "页" in xml and " PAGE " in xml
        assert xml.count("<w:fldChar ") == 2
        assert 'w:pos="4320"' in xml
        assert 'w:kern w:val="28"' in xml

    def test_normalize_footer_preserves_content_footer(self, tmp_path):
        """内容页脚（收稿日期/基金/作者简介，无 PAGE 域、多段）不清空。

        2026-08-22 用户裁决「页脚支持为零」：normalize_footer_parts 曾把
        源稿 footer2（收稿日期+基金+作者简介）整 part 重建为空段——内容
        页脚与页码页脚必须区分，文档内容（非格式）绝不可丢。
        """
        p = tmp_path / "footer-content.docx"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:sectPr><w:footerReference w:type=\"default\" r:id=\"rId1\"/>"
            "</w:sectPr></w:body></w:document>"
        )
        footer = (
            '<?xml version="1.0"?><w:ftr '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:p><w:pPr><w:jc w:val="left"/></w:pPr>'
            '<w:r><w:t>收稿日期：年-月-日；最终修改稿收到日期：年-月-日</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>本课题得到国家自然科学基金(No.62072455)资助</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>张三</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>李四</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>手机号</w:t></w:r></w:p>'
            '</w:ftr>'
        )
        rels = (
            '<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" '
            'Target="footer1.xml"/></Relationships>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/footer1.xml", footer)
            z.writestr("word/_rels/document.xml.rels", rels)
        normalize_footer_parts(p, {})
        xml = _read(str(p), "word/footer1.xml")
        assert "收稿日期" in xml, "content footer must be preserved"
        assert "国家自然科学基金" in xml
        assert "张三" in xml
        assert xml.count("<w:p>") >= 4, "content footer paragraphs must stay"

    def test_normalize_footer_single_line_page_field_kept(self, tmp_path):
        """多段空页脚（仅 PAGE 域页码的多段）仍单行化（回归 2026-08-16）。"""
        p = tmp_path / "footer-page.docx"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:sectPr/></w:body></w:document>'
        )
        footer = (
            '<?xml version="1.0"?><w:ftr '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
            '<w:p/><w:p/><w:p/></w:ftr>'
        )
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/footer1.xml", footer)
        normalize_footer_parts(p, {})
        xml = _read(str(p), "word/footer1.xml")
        assert xml.count("<w:p>") == 1, "page-number footer should collapse to a single paragraph"
        assert " PAGE " in xml


class TestParamTranslation:
    def test_set_style_flat_params(self):
        out = translate_set_style_params({
            "style_id": "1",
            "properties": {"font_east_asia": "黑体", "font_size_pt": 16.0, "bold": True, "jc": "center"},
        })
        assert out == {
            "style_id": "1",
            "font_eastAsia": "黑体",
            "font_size_pt": 16.0,
            "bold": True,
            "alignment": "center",
        }

    def test_normalize_plan_actions(self):
        actions = [{"action": "set_style", "params": {"style_id": "1", "properties": {"bold": True}}}]
        out = normalize_plan_actions(actions)
        assert out[0]["params"] == {"style_id": "1", "bold": True}

    def test_other_actions_untouched(self):
        actions = [{"action": "set_paragraph_format", "params": {"selector": {}, "properties": {}}}]
        assert normalize_plan_actions(actions) == actions


class TestCatalogIntegration:
    def test_new_actions_in_registry(self):
        reg = build_catalog_registry()
        assert reg.get("set_doc_defaults") is not None
        assert reg.get("set_paragraph_format") is not None
        assert reg.consistency_report().consistent is True

    def test_new_actions_execute_through_registry(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        reg.handler("set_doc_defaults")(str(p), {"font_east_asia": "黑体"})
        assert reg.verifier("set_doc_defaults")(str(p), {"font_east_asia": "黑体"}) is True


def test_apply_drop_cap_splits_first_letter(tmp_path):
    from lxml import etree
    from earlyz.actions.new_actions import apply_drop_cap, verify_drop_cap
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    p = tmp_path / "t.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>I. INTRODUCTION</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:jc w:val="both"/><w:ind w:firstLine="202"/>'
        '<w:spacing w:line="252" w:lineRule="auto"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman"/><w:sz w:val="20"/></w:rPr>'
        '<w:t>The proliferation of apps</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:docDefaults></w:docDefaults></w:styles>"
    )
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    info = apply_drop_cap(p, {
        "drop_cap": "drop",
        "drop_cap_lines": 3,
        "font_size_pt": 48.5,
        "small_caps": True,
        "line": 724,
        "line_rule": "exact",
        "jc": "both",
    })
    assert info.get("applied") == 1
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    paras = list(root.find(f"{W}body").iter(f"{W}p"))
    drop, rest = paras[1], paras[2]
    assert drop.find(f".//{W}framePr").get(f"{W}dropCap") == "drop"
    sp = drop.find(f"{W}pPr/{W}spacing")
    assert sp is not None
    assert sp.get(f"{W}line") == "724"
    assert sp.get(f"{W}after") == "0"
    assert sp.get(f"{W}before") == "0"
    assert "".join(x.text or "" for x in drop.iter(f"{W}t")) == "T"
    rest_text = "".join(x.text or "" for x in rest.iter(f"{W}t"))
    assert rest_text.startswith("he")
    ind = rest.find(f"{W}pPr/{W}ind")
    assert ind is None or ind.get(f"{W}firstLine") is None
    runs = rest.findall(f"{W}r")
    assert any(r.find(f"{W}rPr/{W}sz") is not None for r in runs)
    assert verify_drop_cap(p, {"drop_cap": "drop", "font_size_pt": 48.5}) is True


def test_apply_drop_cap_preserves_template_layout_bundle(tmp_path):
    from lxml import etree
    from earlyz.actions.new_actions import apply_drop_cap
    from earlyz.spec.structure import extract_template_structure
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    tpl = __import__('pathlib').Path(
        r"<attachments>\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-5.docx"
    )
    if not tpl.exists():
        pytest.skip("IEEE fixture missing")
    p = tmp_path / "drop.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>I. INTRODUCTION</w:t></w:r></w:p>'
        '<w:p><w:r><w:rPr><w:rFonts w:ascii="Times New Roman"/><w:sz w:val="20"/></w:rPr><w:t>The body</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    styles = '<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    layout = (extract_template_structure(tpl).get("drop_cap_layout") or {})
    assert layout.get("ppr_rpr_xml") and layout.get("run_rpr_xml") and layout.get("pbdr_xml")
    apply_drop_cap(p, {"properties": {
        "drop_cap": "drop", "drop_cap_lines": 3, "font_size_pt": 48.5,
        "small_caps": True, "line": 724, "line_rule": "exact", "jc": "both",
        "spacing_before": 0, "spacing_after": 0,
    }, "layout": layout})
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    drop = next(x for x in root.iter(f"{W}p") if x.find(f"{W}pPr/{W}framePr") is not None)
    assert drop.find(f"{W}pPr/{W}rPr/{W}position").get(f"{W}val") == "-9"
    assert drop.find(f"{W}r/{W}rPr/{W}position").get(f"{W}val") == "-9"
    assert drop.find(f"{W}pPr/{W}pBdr") is not None
    assert drop.find(f"{W}pPr/{W}textAlignment").get(f"{W}val") == "baseline"


def test_apply_table_borders_three_line_from_params(tmp_path):
    from lxml import etree
    from earlyz.actions.new_actions import apply_table_borders, verify_table_borders
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    p = tmp_path / "t.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:tbl><w:tblPr><w:tblStyle w:val=\"a4\"/></w:tblPr>"
        "<w:tr><w:tc><w:p><w:r><w:t>H</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl><w:sectPr/></w:body></w:document>"
    )
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc)
    info = apply_table_borders(p, {"table_borders": {
        "style": "three_line", "top_sz": "12", "bottom_sz": "12",
        "header_sz": "6", "color": "000000",
    }})
    assert info.get("tables") == 1
    assert verify_table_borders(p, {"table_borders": {
        "style": "three_line", "top_sz": "12",
    }}) is True
    with zipfile.ZipFile(p) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    borders = root.find(f".//{W}tblBorders")
    assert borders.find(f"{W}top").get(f"{W}sz") == "12"
    assert borders.find(f"{W}left").get(f"{W}val") == "none"
    tcb = root.find(f".//{W}tcBorders")
    assert tcb is not None
    assert tcb.find(f"{W}bottom").get(f"{W}sz") == "6"


def _mk_toc_docx(
    path: str,
    titles: list[str],
    toc_entries: list[str],
    back_headings: list[str] | None = None,
    toc_title: bool = True,
) -> str:
    """构造 正文标题(带outlineLvl) + TOC域缓存条目(TOC1样式+hyperlink)。

    真实场景迷你复刻（2026-08-22 单栏文档）：目录缓存条目数与正文标题
    数不必相等——缓存可能多出「结论与展望」等孤儿条目。back_headings
    为无 outlineLvl 的 back 标题（refs_heading/ack_heading，如「参考
    文献」——TOC 缓存里的它们应保留而非孤儿删除）。"""
    body = ["<w:body>"]
    if toc_title:
        body.append(
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            "<w:r><w:t>目录</w:t></w:r></w:p>"
        )
    for t in titles:
        body.append(
            f'<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            f"<w:r><w:t>{t}</w:t></w:r></w:p>"
        )
    for t in back_headings or []:
        body.append(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>")
    for i, t in enumerate(toc_entries):
        body.append(
            '<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr>'
            f'<w:hyperlink w:anchor="_Toc{i}">'
            f"<w:r><w:t>{t}</w:t></w:r><w:tab/>"
            f"<w:r><w:t>{i}</w:t></w:r></w:hyperlink></w:p>"
        )
    body.append("<w:sectPr/></w:body>")
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + "".join(body)
        + "</w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="21"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def test_toc_verify_extra_cache_entries_do_not_fail(tmp_path):
    """目录缓存比正文标题多（尾部真孤儿条目）→ 静默删除，不判失败。

    2026-08-22 单栏文档：body_titles=39 vs toc_paras=41（多出「结论与
    展望59」「参考文献60」），旧 verify 的 len 相等假设直接 False——
    用户被误报「文字内容保护检查」。
    用户拍板（2026-08-22）：生成结果目录即正确，不需要用户 F9（F9
    会覆盖 earlyz 打的格式）——真孤儿（正文无对应章节）静默删除。"""
    path = _mk_toc_docx(
        str(tmp_path / "toc-extra.docx"),
        titles=["第一章", "第二章"],
        toc_entries=["第一章", "第二章", "结论与展望"],
    )
    result = update_toc_entries(path, {})
    assert result["changed"] is True  # 孤儿已删除
    assert result["orphans_removed"] == 1
    xml = _read(str(path), "word/document.xml")
    assert "结论与展望" not in xml  # 真孤儿条目已移除，目录与正文对齐
    assert verify_toc_entries_updated(path, {}) is True


def test_toc_keeps_refs_entry_when_section_exists(tmp_path):
    """「参考文献」条目保留：正文有参考文献章节（refs_heading 无
    outlineLvl）→ 目录缓存里的它属有效条目，不因未配对被删除。"""
    path = _mk_toc_docx(
        str(tmp_path / "toc-refs.docx"),
        titles=["第一章", "第二章"],
        back_headings=["参考文献"],
        toc_entries=["第一章", "第二章", "参考文献"],
    )
    result = update_toc_entries(path, {})
    assert result["changed"] is False  # 无需改动（参考文献在正文标题全集内）
    assert result["orphans_removed"] == 0
    xml = _read(str(path), "word/document.xml")
    assert ">参考文献</w:t>" in xml
    assert verify_toc_entries_updated(path, {}) is True


def test_toc_no_structure_never_deletes(tmp_path):
    """防御：文档无标题结构（裸格式源稿，outlineLvl 未打）→ 不删除任何
    目录条目（回放发现：update_toc_entries 在 ensure_heading_outline 之
    前单独跑会把全部条目误判孤儿删光——39 条灾难）。"""
    path = _mk_toc_docx(
        str(tmp_path / "toc-nostruct.docx"),
        titles=[],  # 无 outlineLvl 标题
        toc_entries=["第一章", "第二章", "结论与展望"],
    )
    result = update_toc_entries(path, {})
    assert result["changed"] is False
    assert result["orphans_removed"] == 0
    xml = _read(str(path), "word/document.xml")
    assert "结论与展望" in xml  # 全部保留（正文标题全集为空 → 不删）
    assert verify_toc_entries_updated(path, {}) is True


def test_toc_update_replaces_renamed_entry(tmp_path):
    """改名场景（08-18 拍板：缓存「结论与展望」vs 正文「结  论」）→
    位置对应回填，条目文本对齐正文标题；验证通过。"""
    path = _mk_toc_docx(
        str(tmp_path / "toc-rename.docx"),
        titles=["第一章", "研究背景", "结  论"],
        toc_entries=["第一章", "研究背景", "结论与展望"],
    )
    result = update_toc_entries(path, {})
    assert result["changed"] is True
    assert result["entries_updated"] == 1
    xml = _read(str(path), "word/document.xml")
    assert "结论与展望" not in xml  # 已按位置回填为正文标题（norm：无空格）
    assert ">结论</w:t>" in xml
    assert verify_toc_entries_updated(path, {}) is True


def test_toc_verify_rejects_mismatched_paired_entry(tmp_path):
    """已配对条目文本不一致（真实缓存错误）→ 仍然拦截（保留失败语义）。"""
    path = _mk_toc_docx(
        str(tmp_path / "toc-mismatch.docx"),
        titles=["第一章", "第二章"],
        toc_entries=["第一章", "错误的标题"],
    )
    assert verify_toc_entries_updated(path, {}) is False


def test_clone_part_renumbers_docpr_ids(tmp_path):
    """克隆带 wp:docPr 的 part 必须重编 docPr id（包级唯一）。

    2026-08-22 单栏文档实锤：源文档页脚页码文本框（docPr id=11/12）被
    克隆到多节时 id 重复 → Word 打开报「文件可能已经损坏」。"""
    from earlyz.actions.new_actions import _create_cloned_part
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
    path = tmp_path / "clone-docpr.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>正文</w:t></w:r></w:p><w:sectPr/></w:body></w:document>"
    )
    ftr = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
        "<w:p><w:r><w:drawing><wp:inline><wp:docPr id=\"11\" name=\"文本框 11\"/>"
        "</wp:inline></w:drawing></w:r></w:p></w:ftr>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/footer2.xml", ftr)
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')

    new_part = _create_cloned_part(path, ftr.encode("utf-8"), "footer")
    assert new_part == "word/footer3.xml"
    with zipfile.ZipFile(path) as z:
        clone = StdET.fromstring(z.read(new_part))
        original = StdET.fromstring(z.read("word/footer2.xml"))
    ids = sorted(int(d.get("id")) for d in clone.iter(f"{WP}docPr"))
    orig_id = int(next(d.get("id") for d in original.iter(f"{WP}docPr")))
    assert ids == [orig_id + 1]  # 重编为包级 max+1，与原件不同
    names = [d.get("name") for d in clone.iter(f"{WP}docPr")]
    assert "文本框 11-12" in names  # name 加后缀防重名
    # 全部 part 的 docPr id 保持唯一
    all_ids = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.startswith("word/") and n.endswith(".xml") and "_rels" not in n:
                try:
                    r = StdET.fromstring(z.read(n))
                except Exception:
                    continue
                all_ids += [d.get("id") for d in r.iter(f"{WP}docPr")]
    assert len(all_ids) == len(set(all_ids))


def test_references_verifier_vacuous_pass_without_refs(tmp_path):
    """文档无参考文献节 → 动作 entries=0 → verifier 空过（2026-09-25 修复）。

    模板要求参考文献格式、而目标文档没有参考文献时（张鑫佳报告实锤），
    verifier 不得判 False——否则交付被误拦。
    """
    path = tmp_path / "no-refs.docx"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>一、导言</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>正文内容。</w:t></w:r></w:p>"
        "<w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0"?><w:styles '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    params = {"refs": {"line": 360, "line_rule": "auto",
                       "ind_first_line_chars": 0, "numbered": True}}

    result = format_references(path, params)

    assert result["entries"] == 0
    assert result["changed"] is False
    assert verify_references(path, params) is True
