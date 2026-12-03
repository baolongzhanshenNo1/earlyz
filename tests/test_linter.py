"""T6 — Format Linter 与 Violation 模型（3.2 §8.5）。"""

from earlyz.ir.models import DocumentIR, FormatProperties, ParagraphNode, StyleNode
from earlyz.lint.engine import Violation, LintResult, lint_format
from earlyz.spec.models import FormatRule, FormatSpec, SpecProvenance


def _mk_ir(
    doc_defaults: dict | None = None,
    styles: list[StyleNode] | None = None,
    paras: list[ParagraphNode] | None = None,
) -> DocumentIR:
    ir = DocumentIR(document_id="doc:lint-test")
    ir.font_table = {"doc_defaults": doc_defaults or {"font_east_asia": "宋体", "font_size_pt": 10.5}}
    ir.styles = styles or []
    ir.paragraphs = paras or []
    ir.blocks = list(ir.paragraphs)
    return ir


def _mk_rule(**kw) -> FormatRule:
    base = dict(
        rule_id="rule:test",
        selector={},
        expected={},
        severity="error",
        auto_fix=True,
        provenance=SpecProvenance(source="template_ooxml", detail="test"),
    )
    base.update(kw)
    return FormatRule(**base)


def _mk_spec(rules: list[FormatRule]) -> FormatSpec:
    return FormatSpec(spec_id="spec:test", name="test", domain="general", source_type="built_in_spec", rules=rules)


class TestViolationModel:
    def test_fields(self):
        v = Violation(
            violation_id="v:1", rule_id="rule:default.font", node_id="doc",
            expected={"font_east_asia": "宋体"}, actual={"font_east_asia": "黑体"},
            source="styles.xml docDefaults", severity="error", auto_fixable=True, risk="R2",
        )
        assert v.page is None
        assert v.to_dict()["severity"] == "error"

    def test_severity_order(self):
        assert Violation.SEVERITY_ORDER["error"] > Violation.SEVERITY_ORDER["warning"]
        assert Violation.SEVERITY_ORDER["warning"] > Violation.SEVERITY_ORDER["info"]


class TestLintDocumentDefaults:
    def test_matching_defaults_no_violation(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "宋体", "font_size_pt": 10.5})
        spec = _mk_spec([_mk_rule(
            rule_id="rule:default.font", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体", "font_size_pt": 10.5},
        )])
        res = lint_format(ir, spec)
        assert res.violations == []

    def test_mismatch_produces_violation(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体", "font_size_pt": 12.0})
        spec = _mk_spec([_mk_rule(
            rule_id="rule:default.font", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体", "font_size_pt": 10.5},
        )])
        res = lint_format(ir, spec)
        assert len(res.violations) == 2
        by_prop = {v.expected["property"]: v for v in res.violations}
        assert by_prop["font_east_asia"].actual["value"] == "黑体"
        assert by_prop["font_size_pt"].actual["value"] == 12.0
        assert by_prop["font_east_asia"].auto_fixable is True
        assert res.counts["error"] == 2


class TestLintStyleRules:
    def test_style_match(self):
        st = StyleNode(node_id="style:1", style_id="1", name="heading 1",
                       style_format=FormatProperties(font_east_asia="黑体", font_size_pt=16.0, bold=True, jc="center"))
        ir = _mk_ir(styles=[st])
        spec = _mk_spec([_mk_rule(
            rule_id="rule:style.1", selector={"style_id": "1"},
            expected={"font_east_asia": "黑体", "bold": True},
        )])
        res = lint_format(ir, spec)
        assert res.violations == []

    def test_style_mismatch_reports_node(self):
        st = StyleNode(node_id="style:1", style_id="1", name="heading 1",
                       style_format=FormatProperties(font_east_asia="黑体", bold=False))
        ir = _mk_ir(styles=[st])
        spec = _mk_spec([_mk_rule(
            rule_id="rule:style.1", selector={"style_id": "1"},
            expected={"font_east_asia": "宋体", "bold": True},
        )])
        res = lint_format(ir, spec)
        assert len(res.violations) == 2
        assert all(v.node_id == "style:1" for v in res.violations)


class TestLintSemanticRole:
    def test_paragraph_direct_format_mismatch(self):
        p = ParagraphNode(
            node_id="paragraph:1", text="正文", semantic_role="body",
            direct_format=FormatProperties(font_size_pt=14.0),
        )
        ir = _mk_ir(paras=[p])
        spec = _mk_spec([_mk_rule(
            rule_id="rule:body.font", selector={"semantic_role": "body"},
            expected={"font_size_pt": 12.0},
        )])
        res = lint_format(ir, spec)
        assert len(res.violations) == 1
        assert res.violations[0].node_id == "paragraph:1"

    def test_heading_roles_linted(self):
        paras = [
            ParagraphNode(node_id="p1", text="第一章", semantic_role="heading",
                          direct_format=FormatProperties(jc="center")),
            ParagraphNode(node_id="p2", text="第二章", semantic_role="heading",
                          direct_format=FormatProperties(jc="left")),
        ]
        ir = _mk_ir(paras=paras)
        spec = _mk_spec([_mk_rule(
            rule_id="rule:heading.jc", selector={"semantic_role": "heading"},
            expected={"jc": "center"},
        )])
        res = lint_format(ir, spec)
        assert len(res.violations) == 1
        assert res.violations[0].node_id == "p2"


class TestSeverityAndFilter:
    def test_severity_floor_filters(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体"})
        spec = _mk_spec([
            _mk_rule(rule_id="r_error", selector={"scope": "document_default"},
                     expected={"font_east_asia": "宋体"}, severity="error"),
            _mk_rule(rule_id="r_info", selector={"scope": "document_default"},
                     expected={"font_east_asia": "宋体"}, severity="info"),
        ])
        res = lint_format(ir, spec, severity_floor="warning")
        assert all(v.severity != "info" for v in res.violations)

    def test_counts_summary(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体", "font_ascii": "Arial"})
        spec = _mk_spec([_mk_rule(
            rule_id="r1", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体"}, severity="error"),
        ])
        res = lint_format(ir, spec)
        assert res.counts["error"] >= 1
        assert res.to_dict()["total"] == len(res.violations)

    def test_auto_fix_risk_ceiling(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体"})
        spec = _mk_spec([_mk_rule(
            rule_id="r1", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体"}, risk_ceiling="R3",
        )])
        res = lint_format(ir, spec)
        assert len(res.violations) == 1
        assert res.violations[0].auto_fixable is False
