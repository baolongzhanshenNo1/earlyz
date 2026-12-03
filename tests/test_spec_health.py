"""模板规范自检：采样退化必须显式化。"""
from earlyz.spec.health import spec_health_warnings
from earlyz.spec.models import FormatRule, FormatSpec, SpecProvenance


def _spec(n: int | None, expected=None):
    # FormatSpec 必填：spec_id/name/domain/source_type
    detail = "tpl.docx paragraph_cluster" + (f" n={n}" if n is not None else "")
    spec = FormatSpec(spec_id="t", name="t", domain="general",
                       source_type="uploaded_template_docx")
    spec.rules = [FormatRule(
        rule_id="rule:tpl.body",
        selector={"semantic_role": "body"},
        expected=expected if expected is not None else {"font_size_pt": 12.0, "font_east_asia": "宋体", "line": 360},
        provenance=SpecProvenance(source="template_ooxml", detail=detail),
    )]
    return spec


def test_healthy_spec_has_no_warning():
    assert spec_health_warnings(_spec(12)) == []


def test_zero_samples_warns():
    ws = spec_health_warnings(_spec(0))
    assert any("无模板样本" in w for w in ws)


def test_two_samples_warns():
    ws = spec_health_warnings(_spec(2))
    assert any("样本仅 2 条" in w for w in ws)


def test_missing_fields_warn():
    ws = spec_health_warnings(_spec(5, {"font_size_pt": 12.0}))
    assert any("缺字段" in w for w in ws)


def test_no_body_rule_warns():
    ws = spec_health_warnings(FormatSpec(spec_id="t", name="t", domain="general", source_type="uploaded_template_docx"))
    assert any("未解析出正文规则" in w for w in ws)
