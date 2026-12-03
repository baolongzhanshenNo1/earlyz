"""Phase 3 — Visual Diff / 学习闭环（§14/§15）。"""

import json
import zipfile

from earlyz.learning.diff import render_diff_preview
from earlyz.learning.correction import (
    propose_correction,
    confirm_correction,
    load_user_rules,
)


def _mk_docx(path: str, body_jc: str | None = None, body_text: str = "正文内容") -> str:
    jc = f'<w:pPr><w:jc w:val="{body_jc}"/></w:pPr>' if body_jc else ""
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章 绪论</w:t></w:r></w:p>'
        f"<w:p>{jc}<w:r><w:t>{body_text}</w:t></w:r></w:p>"
        '<w:sectPr/></w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                   "</w:styles>")
    return path


class TestRenderDiffPreview:
    def test_property_change_detected(self, tmp_path):
        src = _mk_docx(str(tmp_path / "src.docx"), body_jc=None)
        dst = _mk_docx(str(tmp_path / "dst.docx"), body_jc="both")
        report = render_diff_preview(src, dst)
        assert report.property_change_count >= 1
        jc_diff = [p for p in report.paragraphs if "jc" in p.property_changes]
        assert jc_diff and jc_diff[0].property_changes["jc"] == (None, "both")

    def test_text_change_flagged(self, tmp_path):
        src = _mk_docx(str(tmp_path / "src.docx"), body_text="原始内容")
        dst = _mk_docx(str(tmp_path / "dst.docx"), body_text="被篡改的内容")
        report = render_diff_preview(src, dst)
        assert report.text_change_count >= 1
        assert any(p.text_changed for p in report.paragraphs)

    def test_identical_docs_no_diff(self, tmp_path):
        src = _mk_docx(str(tmp_path / "a.docx"))
        dst = _mk_docx(str(tmp_path / "b.docx"))
        report = render_diff_preview(src, dst)
        assert report.property_change_count == 0
        assert report.text_change_count == 0
        assert report.paragraphs == []

    def test_to_dict_serializable(self, tmp_path):
        src = _mk_docx(str(tmp_path / "src.docx"))
        dst = _mk_docx(str(tmp_path / "dst.docx"), body_jc="both")
        report = render_diff_preview(src, dst)
        json.dumps(report.to_dict(), ensure_ascii=False)  # 可序列化


class TestLearnCorrection:
    def test_propose_from_role(self, tmp_path):
        doc = _mk_docx(str(tmp_path / "d.docx"), body_jc=None)
        prop = propose_correction(doc, {"semantic_role": "body"}, "jc", "both")
        assert prop.status == "pending"
        assert prop.actual_value is None          # 差异驱动：实际为 None
        assert prop.expected_value == "both"
        assert prop.rule["provenance"]["source"] == "user_confirmed"
        assert prop.rule["selector"] == {"semantic_role": "body"}

    def test_confirm_appends_rule(self, tmp_path):
        doc = _mk_docx(str(tmp_path / "d.docx"))
        spec = tmp_path / "user_spec.json"
        spec.write_text(json.dumps({"name": "用户规范", "rules": []}, ensure_ascii=False),
                        encoding="utf-8")
        prop = propose_correction(doc, {"semantic_role": "body"}, "jc", "both")
        confirm_correction(prop, str(spec))
        rules = load_user_rules(str(spec))
        assert len(rules) == 1
        assert rules[0]["rule_id"] == "rule:body.jc"

    def test_confirm_idempotent(self, tmp_path):
        doc = _mk_docx(str(tmp_path / "d.docx"))
        spec = tmp_path / "user_spec.json"
        spec.write_text(json.dumps({"name": "用户规范", "rules": []}, ensure_ascii=False),
                        encoding="utf-8")
        p1 = propose_correction(doc, {"semantic_role": "body"}, "jc", "both")
        confirm_correction(p1, str(spec))
        p2 = propose_correction(doc, {"semantic_role": "body"}, "jc", "both")
        confirm_correction(p2, str(spec))
        assert len(load_user_rules(str(spec))) == 1  # 同 rule_id 不重复追加

    def test_proposed_rule_fixes_document(self, tmp_path):
        """学习闭环端到端：纠正提案 → 确认 → 重新编译 → 文档达标。"""
        from earlyz.spec.compilers import compile_format_spec
        from earlyz.ir.analyzer import analyze_document
        from earlyz.lint.engine import lint_format

        doc = _mk_docx(str(tmp_path / "d.docx"), body_jc=None)
        spec = tmp_path / "user_spec.json"
        spec.write_text(json.dumps({"name": "用户规范", "rules": []}, ensure_ascii=False),
                        encoding="utf-8")
        prop = propose_correction(doc, {"semantic_role": "body"}, "jc", "both")
        confirm_correction(prop, str(spec))

        compiled = compile_format_spec("built_in_spec", str(spec), domain="thesis").spec
        ir = analyze_document(doc)
        violations = lint_format(ir, compiled).violations
        assert any(v.rule_id == "rule:body.jc" for v in violations)
