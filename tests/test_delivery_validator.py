"""T9 — Delivery Validator：四层门禁 + 验证等级（3.2 §8.10 / §11）。"""

import os
import zipfile

import pytest

from earlyz.ir.analyzer import analyze_document
from earlyz.ir.package import inspect_package
from earlyz.validation.delivery import (
    DeliveryReport,
    validate_delivery,
    LEVEL_A_WORD_VERIFIED,
    LEVEL_B_FALLBACK_RENDERED,
    LEVEL_C_STATIC_ONLY,
    FAILED,
)


pytestmark = pytest.mark.com


def _mk_docx(path: str, document_xml: str | None = None, extra_entries: dict | None = None) -> str:
    doc = document_xml or (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>hello world</w:t></w:r></w:p></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        for name, data in (extra_entries or {}).items():
            z.writestr(name, data)
    return path


DUP_DOCPR_DOC = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
    "<w:body>"
    '<w:p><w:r><w:drawing><wp:inline><wp:docPr id="7"/></wp:inline></w:drawing></w:r></w:p>'
    '<w:p><w:r><w:drawing><wp:inline><wp:docPr id="7"/></wp:inline></w:drawing></w:r></w:p>'
    "</w:body></w:document>"
)

BROKEN_FIELD_DOC = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body>"
    '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r></w:p>'
    "</w:body></w:document>"
)


class TestDeliveryReport:
    def test_static_only_level(self, tmp_path):
        p = tmp_path / "ok.docx"
        _mk_docx(str(p))
        rep = validate_delivery(str(p), renderer="none")
        assert rep.level == LEVEL_C_STATIC_ONLY
        assert rep.passed is True
        assert rep.hard_error_count == 0

    def test_certificate_fields(self, tmp_path):
        p = tmp_path / "ok.docx"
        _mk_docx(str(p))
        rep = validate_delivery(str(p), renderer="none")
        cert = rep.certificate
        assert cert["validation_level"] == LEVEL_C_STATIC_ONLY
        assert "input_hash" in cert
        assert "paragraphs" in cert
        assert cert["tables"] == 0
        assert cert["figures"] == 0


class TestStaticGate:
    def test_duplicate_entry_fails(self, tmp_path):
        p = tmp_path / "dup.docx"
        _mk_docx(str(p))
        with zipfile.ZipFile(p, "a") as z:
            z.writestr("word/document.xml", "<x/>")
        rep = validate_delivery(str(p), renderer="none")
        assert rep.passed is False
        assert rep.level == FAILED

    def test_not_a_zip_fails(self, tmp_path):
        p = tmp_path / "bad.docx"
        p.write_bytes(b"garbage")
        rep = validate_delivery(str(p), renderer="none")
        assert rep.passed is False
        assert rep.level == FAILED


class TestOoxmlInvariantGate:
    def test_duplicate_docpr_fails(self, tmp_path):
        p = tmp_path / "dupdocpr.docx"
        _mk_docx(str(p), document_xml=DUP_DOCPR_DOC)
        rep = validate_delivery(str(p), renderer="none")
        assert rep.passed is False
        assert any("docPr" in e for e in rep.hard_errors)

    def test_broken_field_fails(self, tmp_path):
        p = tmp_path / "brokenfield.docx"
        _mk_docx(str(p), document_xml=BROKEN_FIELD_DOC)
        rep = validate_delivery(str(p), renderer="none")
        assert rep.passed is False
        assert any("field" in e.lower() for e in rep.hard_errors)


class TestContentPreservation:
    def test_content_unchanged_passes(self, tmp_path):
        src = tmp_path / "src.docx"
        out = tmp_path / "out.docx"
        _mk_docx(str(src))
        _mk_docx(str(out))
        rep = validate_delivery(str(out), source_path=str(src), renderer="none")
        assert rep.passed is True
        assert rep.content_preserved is True

    def test_content_changed_fails(self, tmp_path):
        src = tmp_path / "src.docx"
        out = tmp_path / "out.docx"
        _mk_docx(str(src))
        changed = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>text has changed</w:t></w:r></w:p></w:body></w:document>"
        )
        _mk_docx(str(out), document_xml=changed)
        rep = validate_delivery(str(out), source_path=str(src), renderer="none")
        assert rep.passed is False
        assert rep.content_preserved is False


class TestCounts:
    def test_paragraph_figure_field_counts(self, tmp_path):
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>one</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>two</w:t></w:r></w:p></w:body></w:document>"
        )
        p = tmp_path / "counts.docx"
        _mk_docx(str(p), document_xml=doc)
        rep = validate_delivery(str(p), renderer="none")
        assert rep.certificate["paragraphs"] == 2


TABLE_DOC = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>hello world</w:t></w:r></w:p>"
    "</w:tc></w:tr></w:tbl></w:body></w:document>"
)


class TestStructureCensus:
    """结构普查（2026-09-25）：输入→产物表格/图片计数对比。
    表格丢失=内容丢失 → 硬错误拦截（08-28 用户拍板「必须报警而非静默」）。"""

    def test_table_loss_blocks_delivery(self, tmp_path):
        src = _mk_docx(str(tmp_path / "struct-src.docx"), TABLE_DOC)
        out = _mk_docx(str(tmp_path / "struct-out.docx"))  # 无表
        rep = validate_delivery(out, source_path=src, renderer="none")
        assert rep.level == FAILED
        assert any("structure loss: tables" in e for e in rep.hard_errors)
        assert rep.certificate["source_tables"] == 1

    def test_structure_preserved_passes(self, tmp_path):
        src = _mk_docx(str(tmp_path / "struct-src2.docx"), TABLE_DOC)
        out = _mk_docx(str(tmp_path / "struct-out2.docx"), TABLE_DOC)
        rep = validate_delivery(out, source_path=src, renderer="none")
        assert not any("structure loss" in e for e in rep.hard_errors)
        assert rep.certificate["source_tables"] == 1
        assert rep.certificate["tables"] == 1


class _FakeLO:
    renderer = "libreoffice"
    pages = 3
    sections = 1
    bbox_overflow: list = []
    pdf_path = ""
    reason = ""
    image_dir = ""


class TestRenderRetryFallback:
    """2026-10-06 方案 B（用户拍板）：Word 渲染失败 → 重试一次 → LibreOffice 兜底
    → 双渲染器都失败才硬拒（tx_8a938def065b 事件：好文档被瞬时 COM 故障误拦）。"""

    @staticmethod
    def _ok_info():
        return {"renderer": "word", "pages": 2, "sections": 1,
                "bbox_overflow": [], "pdf_path": ""}

    def test_retry_success_passes_level_a(self, tmp_path):
        p = tmp_path / "ok.docx"
        _mk_docx(str(p))
        calls = {"n": 0}

        def cb(_path):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("COM busy")
            return self._ok_info()

        rep = validate_delivery(str(p), renderer="word", word_render_callback=cb)
        assert rep.passed is True
        assert rep.level == LEVEL_A_WORD_VERIFIED
        assert calls["n"] == 2
        assert any("重试后通过" in w for w in rep.warnings)

    def test_lo_fallback_passes_level_b(self, tmp_path, monkeypatch):
        import earlyz.validation.providers as prov

        p = tmp_path / "ok.docx"
        _mk_docx(str(p))

        def cb(_path):
            raise RuntimeError("COM dead")

        monkeypatch.setattr(prov, "render_with_provider",
                            lambda provider, path, timeout=300: _FakeLO())
        monkeypatch.setattr(prov, "_lo_available", lambda: (True, ""))
        rep = validate_delivery(str(p), renderer="word", word_render_callback=cb)
        assert rep.passed is True
        assert rep.level == LEVEL_B_FALLBACK_RENDERED
        assert any("LibreOffice" in w for w in rep.warnings)

    def test_both_fail_hard_rejects(self, tmp_path, monkeypatch):
        import earlyz.validation.providers as prov

        p = tmp_path / "ok.docx"
        _mk_docx(str(p))

        def cb(_path):
            raise RuntimeError("COM dead")

        def boom(provider, path, timeout=300):
            raise RuntimeError("LO dead")

        monkeypatch.setattr(prov, "render_with_provider", boom)
        monkeypatch.setattr(prov, "_lo_available", lambda: (True, ""))
        rep = validate_delivery(str(p), renderer="word", word_render_callback=cb)
        assert rep.passed is False
        assert rep.level == FAILED
        assert any(e.startswith("render failed") for e in rep.hard_errors)

    def test_lo_unavailable_degrades_not_blocks(self, tmp_path, monkeypatch):
        """本机无 LibreOffice 可复核 = 环境无法复核 → 降级交付（LEVEL_C），不硬拒。"""
        import earlyz.validation.providers as prov

        p = tmp_path / "ok.docx"
        _mk_docx(str(p))

        def cb(_path):
            raise RuntimeError("COM dead")

        def boom(provider, path, timeout=300):
            raise RuntimeError("LO missing")

        monkeypatch.setattr(prov, "render_with_provider", boom)
        monkeypatch.setattr(prov, "_lo_available", lambda: (False, "soffice 未安装"))
        rep = validate_delivery(str(p), renderer="word", word_render_callback=cb)
        assert rep.passed is True
        assert rep.level == LEVEL_C_STATIC_ONLY
        assert any("降级交付" in w for w in rep.warnings)

    def test_missing_component_degrades_not_blocks(self, tmp_path, monkeypatch):
        """渲染复核组件缺失（ModuleNotFoundError）= 环境问题 → 降级交付，不判文档损坏。

        2026-10-06 实测事故：托管 venv 缺 pypdfium2，Word/LO 两条路同点
        ModuleNotFoundError，曾被误判为「双渲染器失败=文档可能已损坏」。
        """
        import earlyz.validation.providers as prov

        p = tmp_path / "ok.docx"
        _mk_docx(str(p))

        def cb(_path):
            raise ModuleNotFoundError("No module named 'pypdfium2'")

        def boom(provider, path, timeout=300):
            raise ModuleNotFoundError("No module named 'pypdfium2'")

        monkeypatch.setattr(prov, "render_with_provider", boom)
        monkeypatch.setattr(prov, "_lo_available", lambda: (True, ""))
        rep = validate_delivery(str(p), renderer="word", word_render_callback=cb)
        assert rep.passed is True
        assert rep.level == LEVEL_C_STATIC_ONLY
        assert any("复核组件缺失" in w for w in rep.warnings)
