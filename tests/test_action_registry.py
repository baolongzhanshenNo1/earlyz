"""T3 — ActionSpec 与 ActionRegistry（3.2 §6）。"""

import pytest

from earlyz.actions.registry import (
    ActionSpec,
    ActionRegistry,
    RiskLevel,
    RegistryConsistencyReport,
)


def _sample_spec(**overrides) -> ActionSpec:
    base = dict(
        name="set_paragraph_alignment",
        version=1,
        category="paragraph",
        scope="paragraph",
        risk=RiskLevel.R1,
        exposed_to_agent=True,
        idempotent=True,
        selector_schema={"node_type": "paragraph"},
        params_schema={
            "type": "object",
            "properties": {"jc": {"type": "string"}},
            "required": ["jc"],
        },
        preconditions=[],
        mutates_parts=["word/document.xml"],
        invariants=["content_hash_preserved"],
        verifier="verify_paragraph_alignment",
        rollback_strategy="restore_part",
    )
    base.update(overrides)
    return ActionSpec(**base)


class TestActionSpec:
    def test_fields(self):
        s = _sample_spec()
        assert s.name == "set_paragraph_alignment"
        assert s.risk == RiskLevel.R1
        assert s.exposed_to_agent is True
        assert s.deprecated_by is None

    def test_deprecated(self):
        s = _sample_spec(name="split_merged_cells", deprecated_by="inspect_merged_cells")
        assert s.deprecated_by == "inspect_merged_cells"


class TestRegistryConsistency:
    def test_consistent_registration(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        rep = reg.consistency_report()
        assert rep.missing_handler == []
        assert rep.missing_verifier == []
        assert rep.consistent is True

    def test_missing_handler_reported(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=None, verifier=lambda: None)
        rep = reg.consistency_report()
        assert rep.missing_handler == ["set_paragraph_alignment"]
        assert rep.consistent is False

    def test_missing_verifier_reported(self):
        """mutation 必须可验证：无 verifier 的 action 不得注册通过。"""
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=None)
        rep = reg.consistency_report()
        assert rep.missing_verifier == ["set_paragraph_alignment"]
        assert rep.consistent is False

    def test_duplicate_name_rejected(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        with pytest.raises(ValueError):
            reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)


class TestAgentExposure:
    def test_unexposed_hidden_from_agent(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        reg.register(
            _sample_spec(name="freeze_numbering_as_text", risk=RiskLevel.R3, exposed_to_agent=False),
            handler=lambda: None, verifier=lambda: None,
        )
        exposed = reg.exposed()
        names = [s.name for s in exposed]
        assert "set_paragraph_alignment" in names
        assert "freeze_numbering_as_text" not in names

    def test_agent_schema_generated_from_registry(self):
        """Agent JSON Schema 完全由注册表生成（ADR-006）。"""
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        schema = reg.agent_schema()
        assert schema["name"] == "apply_format_plan"
        assert "properties" in schema
        assert "set_paragraph_alignment" in schema["properties"]["actions"]["items"]["anyOf"][0]["properties"]["action"]["enum"]

    def test_schema_reflects_params(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        schema = reg.agent_schema()
        action_schemas = schema["properties"]["actions"]["items"]["anyOf"]
        for a in action_schemas:
            if a["properties"]["action"]["enum"] == ["set_paragraph_alignment"]:
                assert a["properties"]["params"]["required"] == ["jc"]
                break
        else:
            pytest.fail("action schema not found")


class TestRiskPolicy:
    def test_r3_default_denied(self):
        reg = ActionRegistry()
        reg.register(
            _sample_spec(name="freeze_numbering_as_text", risk=RiskLevel.R3, exposed_to_agent=False),
            handler=lambda: None, verifier=lambda: None,
        )
        ok, reason = reg.policy_check("freeze_numbering_as_text", max_risk=RiskLevel.R2)
        assert ok is False
        assert "R3" in reason

    def test_r1_allowed_within_r2_policy(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        ok, reason = reg.policy_check("set_paragraph_alignment", max_risk=RiskLevel.R2)
        assert ok is True

    def test_unknown_action_denied(self):
        reg = ActionRegistry()
        ok, reason = reg.policy_check("does_not_exist", max_risk=RiskLevel.R2)
        assert ok is False


class TestPlanValidation:
    def test_valid_plan_passes(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        plan = [{"action": "set_paragraph_alignment", "params": {"jc": "center"}}]
        errors = reg.validate_plan(plan, max_risk=RiskLevel.R2)
        assert errors == []

    def test_missing_required_param_reported(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        plan = [{"action": "set_paragraph_alignment", "params": {}}]
        errors = reg.validate_plan(plan, max_risk=RiskLevel.R2)
        assert any("jc" in e for e in errors)

    def test_r3_in_plan_reported(self):
        reg = ActionRegistry()
        reg.register(
            _sample_spec(name="freeze_numbering_as_text", risk=RiskLevel.R3),
            handler=lambda: None, verifier=lambda: None,
        )
        plan = [{"action": "freeze_numbering_as_text", "params": {}}]
        errors = reg.validate_plan(plan, max_risk=RiskLevel.R2)
        assert any("R3" in e for e in errors)


class TestDocumentation:
    def test_markdown_doc_generated(self):
        reg = ActionRegistry()
        reg.register(_sample_spec(), handler=lambda: None, verifier=lambda: None)
        doc = reg.document()
        assert "set_paragraph_alignment" in doc
        assert "R1" in doc
