"""T7 — RepairPlanner：确定性规划（3.2 §8.7，ADR-005/ADR-009）。"""

from earlyz.ir.models import DocumentIR, FormatProperties, ParagraphNode, StyleNode
from earlyz.lint.engine import Violation, lint_format
from earlyz.planner.models import RepairPlan, RepairAction
from earlyz.planner.planner import plan_format_repairs, PlanningPolicy
from earlyz.spec.models import FormatRule, FormatSpec, SpecProvenance


def _mk_ir(
    doc_defaults: dict | None = None,
    styles: list[StyleNode] | None = None,
    paras: list[ParagraphNode] | None = None,
) -> DocumentIR:
    ir = DocumentIR(document_id="doc:plan-test")
    ir.font_table = {"doc_defaults": doc_defaults or {"font_east_asia": "黑体", "font_size_pt": 12.0}}
    ir.styles = styles or []
    ir.paragraphs = paras or []
    ir.blocks = list(ir.paragraphs)
    return ir


def _mk_rule(**kw) -> FormatRule:
    base = dict(rule_id="rule:test", selector={}, expected={}, severity="error",
                auto_fix=True, provenance=SpecProvenance(source="template_ooxml", detail="t"))
    base.update(kw)
    return FormatRule(**base)


def _mk_spec(rules: list[FormatRule]) -> FormatSpec:
    return FormatSpec(spec_id="spec:plan", name="t", domain="general",
                      source_type="built_in_spec", rules=rules)


class TestRepairPlanModel:
    def test_counts(self):
        plan = RepairPlan(plan_id="plan:1", actions=[
            RepairAction(action="a1", params={}, risk="R1"),
            RepairAction(action="a2", params={}, risk="R2"),
            RepairAction(action="a3", params={}, risk="R3"),
        ])
        assert plan.safe_count == 1
        assert plan.structural_count == 1
        assert plan.destructive_count == 1

    def test_to_dict(self):
        plan = RepairPlan(plan_id="plan:1", actions=[RepairAction(action="a1", params={}, risk="R1")])
        d = plan.to_dict()
        assert d["plan_id"] == "plan:1"
        assert d["schema_version"] == "3.2"


class TestPlanDocumentDefaults:
    def test_default_font_violation_plans_set_doc_defaults(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体"})
        spec = _mk_spec([_mk_rule(
            rule_id="rule:default.font", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体"},
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert len(plan.actions) == 1
        a = plan.actions[0]
        assert a.action == "set_doc_defaults"
        assert a.params["font_east_asia"] == "宋体"

    def test_plan_deterministic(self):
        """同一 IR + Spec → 两次规划完全一致（可重放，ADR-009）。"""
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体", "font_size_pt": 12.0})
        spec = _mk_spec([_mk_rule(
            rule_id="rule:default.font", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体", "font_size_pt": 10.5},
        )])
        violations = lint_format(ir, spec).violations
        p1 = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        p2 = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert p1.to_dict() == p2.to_dict()


class TestPlanStyles:
    def test_style_violation_plans_set_style(self):
        st = StyleNode(node_id="style:1", style_id="1", name="heading 1",
                       style_format=FormatProperties(font_east_asia="黑体", bold=False))
        ir = _mk_ir(styles=[st])
        spec = _mk_spec([_mk_rule(
            rule_id="rule:style.1", selector={"style_id": "1"},
            expected={"font_east_asia": "宋体", "bold": True},
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert plan.actions[0].action == "create_or_update_style"
        assert plan.actions[0].params["style_id"] == "1"
        assert plan.actions[0].params["properties"] == {"font_east_asia": "宋体", "bold": True}


class TestPlanParagraphs:
    def test_paragraph_violation_uses_selector_not_index(self):
        """核心验收：role 规则输出批量 role selector（无 node_id/occurrence），禁止裸索引。"""
        paras = [
            ParagraphNode(node_id="p1", text="第一章", semantic_role="heading",
                          direct_format=FormatProperties(jc="left")),
        ]
        ir = _mk_ir(paras=paras)
        spec = _mk_spec([_mk_rule(
            rule_id="rule:heading.jc", selector={"semantic_role": "heading"},
            expected={"jc": "center"},
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert len(plan.actions) == 1
        a = plan.actions[0]
        sel = a.params["selector"]
        # role 规则 = 批量语义（该 role 全部段落），稳定定位不依赖裸索引
        assert sel == {"semantic_role": "heading"}
        assert "para_index" not in a.params
        assert "tbl_index" not in a.params

    def test_paragraph_grouped_by_rule(self):
        paras = [
            ParagraphNode(node_id="p1", text="第一章", semantic_role="heading",
                          direct_format=FormatProperties(jc="left")),
            ParagraphNode(node_id="p2", text="第二章", semantic_role="heading",
                          direct_format=FormatProperties(jc="left")),
        ]
        ir = _mk_ir(paras=paras)
        spec = _mk_spec([_mk_rule(
            rule_id="rule:heading.jc", selector={"semantic_role": "heading"},
            expected={"jc": "center"},
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        # 两个段落共享同一规则 → 一个批量 action（role 选择器）
        assert len(plan.actions) == 1
        assert plan.actions[0].params["selector"]["semantic_role"] == "heading"


class TestStructuralActionDeduplication:
    def test_shared_numbering_level_is_written_once(self):
        spec = _mk_spec([
            _mk_rule(
                rule_id="rule:numbering.heading2",
                selector={"scope": "numbering_role", "numbering_role": "heading2", "level": 1},
                expected={"num_fmt": "decimal"},
                provenance=SpecProvenance(source="template_ooxml", detail="heading2 evidence"),
            ),
            _mk_rule(
                rule_id="rule:numbering.refs",
                selector={"scope": "numbering_role", "numbering_role": "refs_heading", "level": 1},
                expected={"num_fmt": "decimal"},
                provenance=SpecProvenance(source="template_ooxml", detail="refs evidence"),
            ),
        ])
        violations = [
            Violation(
                violation_id="v:heading2", rule_id="rule:numbering.heading2",
                node_id="list_level:22:1",
                expected={"property": "num_fmt", "value": "decimal"},
                actual={"property": "num_fmt", "value": "bullet"}, source="template",
            ),
            Violation(
                violation_id="v:refs", rule_id="rule:numbering.refs",
                node_id="list_level:22:1",
                expected={"property": "num_fmt", "value": "decimal"},
                actual={"property": "num_fmt", "value": "bullet"}, source="template",
            ),
        ]
        plan = plan_format_repairs(_mk_ir(), spec, violations, PlanningPolicy(max_risk="R2"))
        assert len(plan.actions) == 1
        action = plan.actions[0]
        assert action.action == "set_list_level_format"
        assert action.params == {"abstract_num_id": 22, "ilvl": 1, "num_fmt": "decimal"}
        assert "v:heading2" in action.reason and "v:refs" in action.reason
        assert "heading2 evidence" in action.source and "refs evidence" in action.source


class TestRiskPolicy:
    def test_over_ceiling_skipped(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体"})
        spec = _mk_spec([_mk_rule(
            rule_id="r1", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体"}, risk_ceiling="R3",
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert plan.actions == []
        assert plan.skipped_risks == 1

    def test_preserve_content_invariants(self):
        ir = _mk_ir(doc_defaults={"font_east_asia": "黑体"})
        spec = _mk_spec([_mk_rule(
            rule_id="r1", selector={"scope": "document_default"},
            expected={"font_east_asia": "宋体"},
        )])
        violations = lint_format(ir, spec).violations
        plan = plan_format_repairs(ir, spec, violations,
                                   PlanningPolicy(max_risk="R2", preserve_content=True))
        assert "content_hash_preserved" in plan.invariants
