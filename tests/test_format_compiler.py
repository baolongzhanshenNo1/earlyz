"""T11 — Format Compiler 全链路：Analyze→Lint→Plan→Apply→Validate + 幂等。"""

import json
import zipfile
from pathlib import Path

from earlyz.pipeline.format_compiler import (
    compile_document,
    compile_document_idempotent_check,
)


def _mk_docx(path: str) -> str:
    """文档：docDefaults=黑体14pt；heading 1 段 + 2 个 body 段（无 jc）。"""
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
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="黑体"/><w:sz w:val="28"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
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
        "name": "测试规范",
        "domain": "thesis",
        "rules": [
            {"rule_id": "rule:default.font",
             "selector": {"scope": "document_default"},
             "expected": {"font_east_asia": "宋体", "font_size_pt": 12.0},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
            {"rule_id": "rule:body.jc",
             "selector": {"semantic_role": "body"},
             "expected": {"jc": "both"},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
            {"rule_id": "rule:heading.jc",
             "selector": {"semantic_role": "heading1"},
             "expected": {"jc": "center"},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
        ],
    }
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return str(p)


class TestFullPipeline:
    def test_complete_cycle(self, tmp_path):
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        work = tmp_path / "work"

        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis", workdir=str(work))
        d = res.to_dict()
        # lint 发现 4 处（2 默认字体 + 2 body jc + 1 heading jc = 5；body 是 2 段各 1）
        assert d["lint_total"] >= 4
        # plan 生成 action（默认字体 + body 批量 + heading）
        assert d["plan_actions"] == 3
        # 事务 applied
        assert d["transaction_status"] == "applied"
        # 验证 LEVEL_C（无 Word renderer）
        assert d["validation_level"] == "LEVEL_C_STATIC_ONLY"
        assert d["passed"] is True

    def test_content_preserved(self, tmp_path):
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        assert res.validation.content_preserved is True
        # 文本未被修改
        with zipfile.ZipFile(res.transaction.output_path) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert "第一章" in xml and "正文一" in xml and "正文二" in xml

    def test_absent_template_structures_do_not_schedule_noop_actions(self, tmp_path):
        """No TOC/refs requirement means no TOC/refs structural action."""
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(
            str(doc), "built_in_spec", spec, domain="thesis",
            workdir=str(tmp_path / "work"),
        )

        journal = json.loads(Path(res.transaction.journal_path).read_text(encoding="utf-8"))
        actions = [row["action"] for row in journal["actions"]]
        assert "update_toc_entries" not in actions
        assert "format_references" not in actions

    def test_structural_verifier_disagreement_degrades_to_warning(self, tmp_path, monkeypatch):
        """verifier 异议 ≠ 产物损坏（2026-10-14 政策变更，复现事故 root）。

        事故：normalize_cjk_punctuation 的 verifier 假失败经「structural_failures
        一票否决」拦掉整次交付（用户 10-13 真机无产物）。现口径：verifier 判失败
        时动作改动已保留、内容/结构另有交付门普查 → 降为 warning + 证书明细；
        handler 异常（真损坏风险）仍硬拦（见下一条测试）。
        """
        from earlyz.actions.catalog import build_catalog_registry

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec_path = _mk_spec(tmp_path)
        registry = build_catalog_registry()
        registry._verifiers["ensure_heading_outline"] = lambda path, params: False
        monkeypatch.setattr(
            "earlyz.pipeline.format_compiler.build_catalog_registry",
            lambda: registry,
        )

        res = compile_document(
            str(doc), "built_in_spec", spec_path, domain="thesis",
            workdir=str(tmp_path / "work"),
        )

        assert res.passed is True
        assert res.validation.level != "FAILED"
        assert not any("ensure_heading_outline" in error
                       for error in res.validation.hard_errors)
        assert any("ensure_heading_outline" in warning and "未通过复检" in warning
                   for warning in res.validation.warnings)
        assert any(row.get("action") == "ensure_heading_outline"
                   for row in res.artifacts.get("verifier_disagreements") or [])

    def test_structural_handler_crash_still_blocks_delivery(self, tmp_path, monkeypatch):
        """handler 异常（动作中途出错，状态未知）→ 真损坏风险 → 仍硬拦。"""
        from earlyz.actions.catalog import build_catalog_registry

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec_path = _mk_spec(tmp_path)
        registry = build_catalog_registry()

        def _boom(path, params):
            raise RuntimeError("boom-in-action")

        registry._handlers["ensure_heading_outline"] = _boom
        monkeypatch.setattr(
            "earlyz.pipeline.format_compiler.build_catalog_registry",
            lambda: registry,
        )

        res = compile_document(
            str(doc), "built_in_spec", spec_path, domain="thesis",
            workdir=str(tmp_path / "work"),
        )

        assert res.passed is False
        assert any("ensure_heading_outline" in error
                   for error in res.validation.hard_errors)

    def test_idempotent_second_run_zero_actions(self, tmp_path):
        """Phase 1 验收：同一文档同一 spec 第二次运行有效 action 为 0。"""
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        assert compile_document_idempotent_check(res, "built_in_spec", spec) is True

    def test_output_docx_valid_and_format_applied(self, tmp_path):
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        with zipfile.ZipFile(res.transaction.output_path) as z:
            styles = z.read("word/styles.xml").decode("utf-8")
            docxml = z.read("word/document.xml").decode("utf-8")
        assert 'w:eastAsia="宋体"' in styles
        assert 'w:val="24"' in styles  # 12pt
        assert docxml.count('w:jc w:val="both"') == 2
        assert docxml.count('w:jc w:val="center"') == 1

    def test_transaction_journal_artifact(self, tmp_path):
        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        res = compile_document(str(doc), "built_in_spec", spec, domain="thesis",
                               workdir=str(tmp_path / "work"))
        assert res.transaction.journal_path is not None
        import os
        assert os.path.exists(res.transaction.journal_path)
