"""T4 — FormatSpec 模型与三源编译器（3.2 §5）。"""

import zipfile

import pytest

from earlyz.spec.models import FormatSpec, FormatRule, SpecProvenance, SourcePriority
from earlyz.spec.compilers import (
    compile_format_spec,
    CompilationResult,
    SpecSourceConflictError,
)


def _minimal_docx(styles_xml: str) -> str:
    """构造最小合法 docx（styles.xml 可定制）。"""
    import tempfile, os
    from pathlib import Path

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>hello</w:t></w:r></w:p>"
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc_xml)
        z.writestr("word/styles.xml", styles_xml)
    return path


STYLES_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    '<w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
    '<w:sz w:val="21"/><w:szCs w:val="21"/>'
    "</w:rPr></w:rPrDefault></w:docDefaults>"
    '<w:style w:type="paragraph" w:styleId="1">'
    "<w:name w:val=\"heading 1\"/>"
    "<w:pPr><w:jc w:val=\"center\"/></w:pPr>"
    "<w:rPr><w:rFonts w:eastAsia=\"黑体\"/><w:b/><w:sz w:val=\"32\"/></w:rPr>"
    "</w:style>"
    "</w:styles>"
)


class TestFormatSpecModel:
    def test_spec_has_version_and_provenance(self):
        spec = FormatSpec(
            spec_id="spec:thesis-2026",
            name="毕业论文规范",
            domain="thesis",
            source_type="built_in_spec",
            rules=[],
        )
        assert spec.schema_version == "3.2"
        assert spec.spec_id == "spec:thesis-2026"

    def test_rule_priority_and_confidence(self):
        r = FormatRule(
            rule_id="rule:heading.font",
            selector={"semantic_role": "chapter_title"},
            expected={"font_east_asia": "黑体"},
            severity="error",
            auto_fix=True,
            provenance=SpecProvenance(source="template_ooxml", detail="styles.xml styleId=1"),
            confidence=1.0,
        )
        assert r.confidence == 1.0
        assert r.provenance.source == "template_ooxml"

    def test_inferred_rule_low_confidence(self):
        r = FormatRule(
            rule_id="rule:inferred",
            selector={},
            expected={},
            provenance=SpecProvenance(source="inferred", detail="推断"),
            confidence=0.4,
        )
        assert r.confidence < 1.0


class TestCompileFromBuiltIn:
    def test_built_in_spec_compiles(self, tmp_path):
        import json
        spec_file = tmp_path / "thesis_spec.json"
        spec_file.write_text(json.dumps({
            "name": "毕业论文规范",
            "domain": "thesis",
            "rules": [
                {"rule_id": "r1", "selector": {"semantic_role": "body"},
                 "expected": {"font_east_asia": "宋体", "font_size_pt": 12.0},
                 "severity": "error", "auto_fix": True,
                 "provenance": {"source": "user_confirmed", "detail": "学校规范"},
                 "confidence": 1.0}
            ],
        }), encoding="utf-8")
        res = compile_format_spec("built_in_spec", str(spec_file), domain="thesis")
        assert isinstance(res, CompilationResult)
        assert res.spec is not None
        assert res.rule_count == 1
        assert res.conflicts == []
        assert res.spec.rules[0].expected["font_size_pt"] == 12.0

    def test_missing_built_in_file(self):
        with pytest.raises(FileNotFoundError):
            compile_format_spec("built_in_spec", "/nonexistent/spec.json", domain="thesis")


class TestCompileFromDocx:
    def test_template_docx_extracts_rules(self):
        path = _minimal_docx(STYLES_TEMPLATE)
        try:
            res = compile_format_spec("uploaded_template_docx", path, domain="thesis")
            assert res.spec is not None
            assert res.rule_count > 0
            # 从 docDefaults 提取默认字体
            assert res.spec.rules[0].expected["font_east_asia"] == "宋体"
        finally:
            import os
            os.unlink(path)

    def test_specification_docx_extracts_rules(self):
        path = _minimal_docx(STYLES_TEMPLATE)
        try:
            res = compile_format_spec("specification_docx", path, domain="thesis")
            assert res.spec is not None
            assert res.rule_count > 0
        finally:
            import os
            os.unlink(path)

    def test_invalid_docx_raises(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".docx")
        os.write(fd, b"not a zip")
        os.close(fd)
        try:
            with pytest.raises(Exception):
                compile_format_spec("uploaded_template_docx", path, domain="thesis")
        finally:
            os.unlink(path)


class TestSourceMutualExclusion:
    def test_two_sources_rejected(self):
        """运行时规范源互斥（铁律 2）：一次只能一个权威源。"""
        with pytest.raises(SpecSourceConflictError):
            compile_format_spec(
                "uploaded_template_docx",
                "whatever.docx",
                domain="thesis",
                secondary_source="built_in_spec",
            )

    def test_unknown_source_type_rejected(self):
        with pytest.raises(ValueError):
            compile_format_spec("llm_guessed", "x", domain="thesis")


class TestProvenance:
    def test_provenance_priority(self):
        """规则来源优先级：user_confirmed > 文字规范 > 模板 OOXML > 推断。"""
        p_user = SourcePriority.user_confirmed
        p_infer = SourcePriority.inferred
        assert p_user.value > p_infer.value

    def test_provenance_carries_detail(self):
        prov = SpecProvenance(source="template_ooxml", detail="styles.xml styleId=1")
        assert "styleId=1" in prov.detail
