"""§19.5 P1 模板详情页：规则清单人话渲染测试。"""

import pytest

from earlyz.spec.describe import (
    describe_expected,
    describe_pack_rules,
    describe_spec_rules,
)
from earlyz.spec.models import FormatRule, FormatSpec, SpecProvenance


def _spec() -> FormatSpec:
    return FormatSpec(
        spec_id="spec-test",
        name="测试规范",
        domain="thesis",
        source_type="built_in_spec",
        rules=[
            FormatRule(
                rule_id="rule:body",
                selector={"semantic_role": "body"},
                expected={"font_size_pt": 12.0, "jc": "both",
                          "first_line_chars": 2.0, "bold": False},
                provenance=SpecProvenance(source="template_ooxml", detail="正文模板"),
            ),
            FormatRule(
                rule_id="rule:title",
                selector={"semantic_role": "title"},
                expected={"font_size_pt": 16.0, "bold": True},
                provenance=SpecProvenance(source="written_standard"),
            ),
        ],
    )


def test_describe_expected_human_text():
    h = describe_expected({"font_size_pt": 12.0, "jc": "both", "first_line_chars": 2.0})
    assert "字号 12 磅" in h
    assert "两端对齐" in h
    assert "首行缩进 2 字符" in h


def test_describe_expected_unknown_key_kept():
    h = describe_expected({"custom_prop": 7})
    assert "custom_prop 7" in h


def test_describe_spec_rules_with_provenance():
    rules = describe_spec_rules(_spec())
    assert len(rules) == 2
    body = rules[0]
    assert body["human_role"] == "正文"
    assert body["provenance_source"] == "模板导出"  # template_ooxml → 中文
    assert rules[1]["provenance_source"] == "书面标准"


def test_describe_pack_rules_system_pack(tmp_path, monkeypatch):
    import earlyz.suggest.proposals as pr
    monkeypatch.setattr(pr, "_RULES_DIR", tmp_path / "rules")
    # 内置规范包已下架（2026-09-21 用户拍板）：system pack 详情一律返回下架提示
    out = describe_pack_rules("thesis")
    assert "error" in out
    assert "下架" in out["error"]


def test_describe_pack_rules_unknown_pack():
    out = describe_pack_rules("no_such_pack_xyz")
    assert "error" in out
