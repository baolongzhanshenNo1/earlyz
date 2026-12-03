"""P2 建议层种子（§22.1/ADR-015）：diff → 归因 → 提案 → 发布 全链路测试。"""

import json
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt

from earlyz.spec.models import FormatRule, FormatSpec, SpecProvenance
from earlyz.suggest import (
    attribute_diffs,
    confirm_proposal,
    create_proposal,
    diff_documents,
    load_overrides,
    merge_spec_overrides,
    publish_overrides,
    reject_proposal,
)
from earlyz.suggest.proposals import (
    _PROPOSALS_DIR,
    _RULES_DIR,
    load_proposal,
    save_proposal,
)


def _make_doc(path: Path, texts: list[str], size_pt: float = 12.0):
    doc = Document()
    for t in texts:
        p = doc.add_paragraph(t)
        p.runs[0].font.size = Pt(size_pt)
    doc.save(str(path))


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
                expected={"font_size_pt": 12.0},
                provenance=SpecProvenance(source="built_in_spec", detail="测试规则"),
            ),
        ],
    )


# ── diff 引擎 ────────────────────────────────────────────────

def test_diff_documents_finds_property_changes(tmp_path):
    base = tmp_path / "base.docx"
    edited = tmp_path / "edited.docx"
    _make_doc(base, ["正文一", "正文二"], size_pt=12.0)
    _make_doc(edited, ["正文一", "正文二"], size_pt=14.0)
    diffs = diff_documents(base, edited)
    assert len(diffs) == 2
    for d in diffs:
        assert "font_size_pt" in d.property_diffs
        assert d.property_diffs["font_size_pt"]["base"] == 12.0
        assert d.property_diffs["font_size_pt"]["edited"] == 14.0
        assert d.selector["text_hash"]  # 稳定定位（§4.4）


def test_diff_documents_skips_text_changes(tmp_path):
    base = tmp_path / "base.docx"
    edited = tmp_path / "edited.docx"
    _make_doc(base, ["原文", "同段"], size_pt=12.0)
    doc = Document(str(edited)) if Path(edited).exists() else None
    _make_doc(edited, ["改后文字", "同段"], size_pt=12.0)
    diffs = diff_documents(base, edited)
    # 文本变化段指纹不匹配 → 跳过（内容增删不进格式建议）
    assert all("正文" not in d.text for d in diffs)


def test_diff_documents_no_change_yields_empty(tmp_path):
    base = tmp_path / "base.docx"
    _make_doc(base, ["不变"], size_pt=12.0)
    edited = tmp_path / "edited.docx"
    _make_doc(edited, ["不变"], size_pt=12.0)
    assert diff_documents(base, edited) == []


# ── 归因 ─────────────────────────────────────────────────────

def test_attribute_diffs_engine_bug(tmp_path):
    """有规则且 edited==规则要求 → engine_bug（产物没做对，不生成提案）。"""
    base = tmp_path / "b.docx"
    edited = tmp_path / "e.docx"
    _make_doc(base, ["正文"], size_pt=14.0)
    _make_doc(edited, ["正文"], size_pt=12.0)  # 用户修回规则要求值
    diffs = diff_documents(base, edited)
    attrs = attribute_diffs(diffs, _spec())
    assert attrs
    assert attrs[0].classification == "engine_bug"
    assert attrs[0].matched_rule_id == "rule:body"
    assert attrs[0].rule_patch is None  # 引擎缺陷不作规则提案


def _spec_no_rules() -> FormatSpec:
    """无任何规则的 spec（新 domain / 未覆盖 role 场景）。"""
    return FormatSpec(
        spec_id="spec-test",
        name="测试规范",
        domain="thesis",
        source_type="built_in_spec",
        rules=[],
    )


def test_attribute_diffs_user_deliberate_new_rule(tmp_path):
    """无规则覆盖 → user_deliberate（新规则候选）。"""
    base = tmp_path / "b.docx"
    edited = tmp_path / "e.docx"
    _make_doc(base, ["正文"], size_pt=12.0)
    _make_doc(edited, ["正文"], size_pt=14.0)
    diffs = diff_documents(base, edited)
    attrs = attribute_diffs(diffs, _spec_no_rules())
    assert attrs[0].classification == "user_deliberate"
    assert attrs[0].rule_patch is not None
    assert attrs[0].rule_patch["expected"]["font_size_pt"] == 14.0


def test_attribute_diffs_rule_override(tmp_path):
    """规则存在但 edited 新值 ≠ 规则要求 → rule_override（现有规则修正候选）。"""
    base = tmp_path / "b.docx"
    edited = tmp_path / "e.docx"
    _make_doc(base, ["正文"], size_pt=12.0)
    _make_doc(edited, ["正文"], size_pt=13.0)  # 用户覆盖规则（12 → 13）
    diffs = diff_documents(base, edited)
    attrs = attribute_diffs(diffs, _spec())
    assert attrs[0].classification == "rule_override"
    assert attrs[0].rule_patch["rule_id"] == "rule:body"
    assert attrs[0].rule_patch["expected"]["font_size_pt"] == 13.0


# ── 提案生命周期（ADR-015） ──────────────────────────────────

def test_proposal_lifecycle_confirm_publish(tmp_path, monkeypatch):
    import earlyz.suggest.proposals as pr
    monkeypatch.setattr(pr, "_RULES_DIR", tmp_path / "rules")
    monkeypatch.setattr(pr, "_PROPOSALS_DIR", tmp_path / "proposals")
    p = create_proposal(
        spec_id="spec-test",
        rule_patch={"rule_id": "rule:body", "selector": {"semantic_role": "body"},
                    "expected": {"font_size_pt": 13.0}},
        evidence=["font_size_pt: 12.0 → 13.0"],
        classification="rule_override",
    )
    path = save_proposal(p)
    assert path is not None
    # 确认 → 发布 overrides
    out = confirm_proposal(p)
    assert out is not None
    assert p.status == "confirmed"
    rules = load_overrides("spec-test")
    assert rules and rules[0]["rule_id"] == "rule:body"
    assert rules[0]["expected"]["font_size_pt"] == 13.0
    # 重载后状态保持
    reloaded = load_proposal(p.proposal_id)
    assert reloaded.status == "confirmed"


def test_proposal_reject(tmp_path, monkeypatch):
    import earlyz.suggest.proposals as pr
    monkeypatch.setattr(pr, "_PROPOSALS_DIR", tmp_path / "proposals")
    p = create_proposal("spec-test", {"rule_id": "rule:x"}, evidence=[])
    save_proposal(p)
    reject_proposal(p)
    reloaded = load_proposal(p.proposal_id)
    assert reloaded.status == "rejected"
    # 拒绝后 cannot confirm
    assert confirm_proposal(p) is None


def test_publish_overrides_upsert_semantics(tmp_path, monkeypatch):
    import earlyz.suggest.proposals as pr
    monkeypatch.setattr(pr, "_RULES_DIR", tmp_path / "rules")
    publish_overrides("spec-x", {"rule_id": "r1", "expected": {"a": 1}})
    publish_overrides("spec-x", {"rule_id": "r1", "expected": {"a": 2}})  # upsert
    publish_overrides("spec-x", {"rule_id": "r2", "expected": {"b": 3}})  # 追加
    rules = load_overrides("spec-x")
    ids = [r["rule_id"] for r in rules]
    assert ids == ["r1", "r2"]
    assert rules[0]["expected"] == {"a": 2}


def test_compile_merge_overrides_into_spec(tmp_path, monkeypatch):
    import earlyz.suggest.proposals as pr
    monkeypatch.setattr(pr, "_RULES_DIR", tmp_path / "rules")
    publish_overrides("spec-test", {
        "rule_id": "rule:body",
        "selector": {"semantic_role": "body"},
        "expected": {"font_size_pt": 13.0},
    })
    spec = _spec()
    out = merge_spec_overrides(spec)
    assert out is not None
    assert out.rule_by_id("rule:body").expected["font_size_pt"] == 13.0
    assert len(out.rules) == 1  # upsert，不重复
