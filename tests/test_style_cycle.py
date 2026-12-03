"""Phase 2 — 样式系统全链路：Lint 缺失样式 → Planner 创建 → 幂等。"""

import json
import zipfile

from earlyz.pipeline.format_compiler import compile_document


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:styleId="Heading1" w:type="paragraph"><w:name w:val="标题1"/>'
        '<w:rPr><w:rFonts w:eastAsia="黑体"/><w:sz w:val="36"/></w:rPr></w:style>'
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
    return path


def _mk_spec(tmp_path) -> str:
    spec = {
        "name": "样式规范", "domain": "thesis",
        "rules": [
            # 文档缺失的样式 → 应创建
            {"rule_id": "rule:style.bodytext",
             "selector": {"style_id": "BodyText"},
             "expected": {"font_east_asia": "宋体", "font_size_pt": 12.0},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
            # 已有样式属性不匹配 → 应更新
            {"rule_id": "rule:style.heading1",
             "selector": {"style_id": "Heading1"},
             "expected": {"font_east_asia": "黑体", "font_size_pt": 16.0},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
        ],
    }
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return str(p)


class TestStyleFullCycle:
    def test_missing_style_created_and_existing_updated(self, tmp_path):
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)

        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        d = res.to_dict()
        assert d["transaction_status"] == "applied"
        assert d["passed"] is True
        assert d["plan_actions"] == 2  # create BodyText + update Heading1

        with zipfile.ZipFile(res.transaction.output_path) as z:
            styles = z.read("word/styles.xml").decode("utf-8")
        assert 'w:styleId="BodyText"' in styles
        assert 'w:eastAsia="宋体"' in styles
        assert 'w:val="24"' in styles  # 12pt
        assert 'w:val="32"' in styles  # Heading1 16pt（32 半磅）

    def test_style_cycle_idempotent(self, tmp_path):
        """Phase 1 验收扩展到样式：第二次运行有效 action 为 0。"""
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        from earlyz.pipeline.format_compiler import compile_document_idempotent_check
        assert compile_document_idempotent_check(res, "built_in_spec", spec) is True

    def test_lint_detects_missing_style(self, tmp_path):
        from earlyz.ir.analyzer import analyze_document
        from earlyz.spec.compilers import compile_format_spec
        from earlyz.lint.engine import lint_format

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        ir = analyze_document(str(doc))
        comp = compile_format_spec("built_in_spec", spec, "thesis")
        lint = lint_format(ir, comp.spec)
        # BodyText 缺失 → 2 属性 violation + Heading1 字号不匹配 → 1 violation
        node_ids = {v.node_id for v in lint.violations}
        assert "style:BodyText" in node_ids
        assert any(v.rule_id == "rule:style.heading1"
                   and v.expected.get("value") == 16.0 for v in lint.violations)
