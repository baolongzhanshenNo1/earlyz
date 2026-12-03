"""T5a — 包健康检查（3.2 §4.5 package / §11.1 Static Package Gate）。"""

import zipfile

import pytest

from earlyz.ir.package import (
    PackageHealth,
    inspect_package,
    content_text,
    content_hash,
)


def _mk_zip(entries: dict[str, bytes], rels: str | None = None) -> str:
    import tempfile, os

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    rels_xml = rels or (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels_xml)
        for name, data in entries.items():
            z.writestr(name, data)
    return path


DOC_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body><w:p><w:r><w:t>hello world</w:t></w:r></w:p></w:body>"
    "</w:document>"
)
STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "</w:styles>"
)


class TestPackageHealth:
    def test_healthy_package(self):
        path = _mk_zip({"word/document.xml": DOC_XML.encode(), "word/styles.xml": STYLES_XML.encode()})
        try:
            health = inspect_package(path)
            assert health.valid is True
            assert health.duplicate_entries == []
            assert health.missing_referenced_parts == []
        finally:
            import os
            os.unlink(path)

    def test_duplicate_entry_detected(self):
        path = _mk_zip({"word/document.xml": DOC_XML.encode(), "word/styles.xml": STYLES_XML.encode()})
        # 手动追加重复 entry
        import os
        try:
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("word/document.xml", DOC_XML.encode())
            health = inspect_package(path)
            assert any("document.xml" in e for e in health.duplicate_entries)
        finally:
            os.unlink(path)

    def test_missing_referenced_part_detected(self):
        """rels 引用 word/styles.xml 但包内缺失 → 报告。"""
        rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="word/styles.xml"/>'
            "</Relationships>"
        )
        path = _mk_zip({"word/document.xml": DOC_XML.encode()}, rels=rels)
        try:
            health = inspect_package(path)
            assert any("styles.xml" in p for p in health.missing_referenced_parts)
        finally:
            import os
            os.unlink(path)

    def test_not_a_zip(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".docx")
        os.write(fd, b"garbage")
        os.close(fd)
        try:
            with pytest.raises(ValueError):
                inspect_package(path)
        finally:
            os.unlink(path)


class TestContentHash:
    def test_text_extraction(self):
        text = content_text(DOC_XML)
        assert "hello world" in text

    def test_hash_stable(self):
        h1 = content_hash(DOC_XML)
        h2 = content_hash(DOC_XML)
        assert h1 == h2
        assert len(h1) == 40

    def test_hash_changes_on_text_change(self):
        doc2 = DOC_XML.replace("hello world", "goodbye world")
        assert content_hash(DOC_XML) != content_hash(doc2)
