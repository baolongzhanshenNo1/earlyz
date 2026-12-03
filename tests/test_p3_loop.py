"""P3 全自动循环（§22.6）：DIAGNOSE 契约 / 熔断 / R3 拦截 / 全链测试。"""

import json
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt

from earlyz.actions.catalog import build_catalog_registry
from earlyz.tools import p3_loop
from earlyz.tools.p3_loop import (
    P3Config,
    _extract_json,
    run_p3_loop,
    validate_findings,
)


@pytest.fixture(scope="module")
def registry():
    reg = build_catalog_registry()
    assert reg.consistency_report().consistent
    return reg


def _make_doc(path: Path, texts: list[str], size_pt: float = 12.0):
    doc = Document()
    for t in texts:
        p = doc.add_paragraph(t)
        p.runs[0].font.size = Pt(size_pt)
    doc.save(str(path))


# ── DIAGNOSE 输出契约校验 ─────────────────────────────────────

def test_validate_findings_passes_r2_with_selector(registry):
    findings = [{
        "classification": "template_mismatch",
        "evidence": ["font_size_pt: 12.0 → 14.0"],
        "confidence": 0.9,
        "actions": [{"action": "set_paragraph_format",
                     "params": {"selector": {"semantic_role": "body"},
                                "properties": {"font_size_pt": 14.0}}}],
    }]
    ok, rejected = validate_findings(findings, registry)
    assert len(ok) == 1 and rejected == []
    assert ok[0].actions[0]["action"] == "set_paragraph_format"


def test_validate_findings_unknown_action_rejected(registry):
    findings = [{
        "classification": "user_doc", "evidence": [], "confidence": 0.5,
        "actions": [{"action": "llm_invented_action", "params": {}}],
    }]
    ok, rejected = validate_findings(findings, registry)
    assert ok[0].actions == []
    assert any(r["reason"] == "unknown_action" for r in rejected)


def test_validate_findings_naked_para_index_rejected(registry):
    findings = [{
        "classification": "user_doc", "evidence": [], "confidence": 0.5,
        "actions": [{"action": "set_paragraph_format",
                     "params": {"para_index": 3, "properties": {}}}],
    }]
    ok, rejected = validate_findings(findings, registry)
    assert ok[0].actions == []
    assert any(r["reason"] == "naked_para_index" for r in rejected)


def test_validate_findings_r3_rejected(registry):
    findings = [{
        "classification": "user_doc", "evidence": [], "confidence": 0.5,
        "actions": [{"action": "clean_heading_text", "params": {}}],  # R3
    }]
    ok, rejected = validate_findings(findings, registry)
    assert ok[0].actions == []
    assert any(r["reason"] == "risk_exceeds_ceiling" for r in rejected)


def test_validate_findings_bad_classification(registry):
    findings = [{"classification": "make_it_up", "evidence": [], "actions": []}]
    ok, rejected = validate_findings(findings, registry)
    assert ok == []
    assert rejected


# ── 全链 ──────────────────────────────────────────────────────

def _fake_llm(good: dict):
    def _call(sys_prompt: str, user_prompt: str) -> str:
        return json.dumps(good, ensure_ascii=False)
    return _call


def test_run_p3_loop_ok(tmp_path, registry):
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A", "正文B"], size_pt=14.0)
    payload = {"doc": docx.name, "fingerprint": "fake"}
    good = {
        "findings": [{
            "classification": "template_mismatch",
            "evidence": ["font_size_pt: 14.0（模板 12.0）"],
            "confidence": 0.9,
            "actions": [{"action": "set_paragraph_format",
                         "params": {"selector": {"semantic_role": "body"},
                                    "properties": {"font_size_pt": 12.0}}}],
        }]
    }
    res = run_p3_loop(docx, payload, registry, llm_call=_fake_llm(good),
                      workdir=tmp_path)
    assert res.status == "ok", res.to_dict()
    assert res.fixed_count >= 1
    assert res.verified_ok
    assert res.llm_calls <= 4
    assert res.report_text  # REPORT 产出（不静默）
    # 2026-08-26 task_events 粒度：Step 轨迹（diagnose/fix/verify/report × iter）
    phases = [s["phase"] for s in res.steps]
    assert phases[0] == "diagnose"
    assert "fix" in phases and "verify" in phases
    assert phases[-1] == "report"
    assert all(s["iter"] >= 0 for s in res.steps)


def test_run_p3_loop_no_findings(tmp_path, registry):
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A"], size_pt=12.0)
    res = run_p3_loop(docx, {"doc": docx.name}, registry,
                      llm_call=_fake_llm({"findings": []}), workdir=tmp_path)
    assert res.status == "no_findings"
    assert "未发现" in res.report_text


def test_run_p3_loop_degrades_after_3_iters(tmp_path, registry, monkeypatch):
    """VERIFY 永远失败 → 3 次迭代后 degraded（熔断），不静默。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A"], size_pt=12.0)
    monkeypatch.setattr(p3_loop, "_verify_static",
                        lambda p: ["always_fails"])
    good = {
        "findings": [{
            "classification": "user_doc", "evidence": ["x"],
            "confidence": 0.5,
            "actions": [{"action": "set_paragraph_format",
                         "params": {"selector": {"semantic_role": "body"},
                                    "properties": {"bold": True}}}],
        }]
    }
    res = run_p3_loop(docx, {"doc": docx.name}, registry,
                      llm_call=_fake_llm(good), workdir=tmp_path,
                      config=P3Config(max_llm_calls=6))
    assert res.status == "degraded"
    assert res.iterations == 3
    assert "P2" in res.degraded_reason


def test_run_p3_loop_llm_budget_exhausted(tmp_path, registry):
    """LLM 预算：DIAGNOSE+REPORT 合计 ≤4（max_llm_calls=4 时再诊断被熔断）。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A"], size_pt=12.0)

    def _bad_llm(sys_prompt: str, user_prompt: str) -> str:
        return "not json at all"

    res = run_p3_loop(docx, {"doc": docx.name}, registry,
                      llm_call=_bad_llm, workdir=tmp_path,
                      config=P3Config(max_llm_calls=4))
    # unparseable → no_findings（首次即无发现），REPORT 回退文案
    assert res.status == "no_findings"
    assert res.llm_calls <= 4
    assert res.report_text


# ── JSON 提取 ────────────────────────────────────────────────

def test_extract_json_with_fence():
    text = "```json\n{\"a\": 1}\n```"
    assert _extract_json(text) == {"a": 1}


def test_extract_json_invalid():
    assert _extract_json("no json here") is None


# ── agent_loop 接线（_maybe_run_p3） ──────────────────────────

def test_maybe_run_p3_no_trigger(tmp_path):
    from api.agent_loop import _AgentCtx, _maybe_run_p3
    ctx = _AgentCtx(tmp_path / "nope.docx", None, None, task_id="t0")
    # 无 hard_errors → 不触发
    assert _maybe_run_p3(ctx, {"success": True, "hard_errors": []}) is None
    # fatal 环境错误 → 不触发
    assert _maybe_run_p3(ctx, {"hard_errors": ["x"], "fatal": True}) is None
    # 无目标文件 → 不触发
    assert _maybe_run_p3(ctx, {"hard_errors": ["broken field: f1"]}) is None


def test_maybe_run_p3_trigger(tmp_path, monkeypatch):
    from api.agent_loop import _AgentCtx, _maybe_run_p3
    from earlyz.tools import p3_loop
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A", "正文B"], size_pt=12.0)
    ctx = _AgentCtx(docx, None, None, task_id="t1")
    calls = {}

    def _fake_run(*a, **kw):
        calls["called"] = True
        r = p3_loop.P3Result(status="degraded", degraded_reason="测试降级")
        r.report_text = "测试报告"
        return r

    monkeypatch.setattr(p3_loop, "run_p3_loop", _fake_run)
    out = _maybe_run_p3(ctx, {"hard_errors": ["broken field: f1"]})
    assert out is not None
    assert out["status"] == "degraded"
    assert calls["called"]


def test_maybe_run_p3_force_without_hard_errors(tmp_path, monkeypatch):
    """force=True（细意图入口）：无 hard_errors 也运行。"""
    from api.agent_loop import _AgentCtx, _maybe_run_p3
    from earlyz.tools import p3_loop
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["正文A"], size_pt=12.0)
    ctx = _AgentCtx(docx, None, None, task_id="t2")
    calls = {}

    def _fake_run(*a, **kw):
        calls["called"] = True
        return p3_loop.P3Result(status="no_findings")

    monkeypatch.setattr(p3_loop, "run_p3_loop", _fake_run)
    out = _maybe_run_p3(ctx, {"success": False}, force=True)
    assert out is not None and out["status"] == "no_findings"
    assert calls["called"]
    # 非 force 且无 hard_errors → 仍不触发
    calls.clear()
    assert _maybe_run_p3(ctx, {"success": False}) is None
    assert "called" not in calls


# ── 细排版意图检测 ────────────────────────────────────────────

def test_is_p3_fine_intent_matches():
    from api.agent_loop import _is_p3_fine_intent
    assert _is_p3_fine_intent("参考文献=2")
    assert _is_p3_fine_intent("目录里参考文献显示 2")
    assert _is_p3_fine_intent("图1.2没居中")
    assert _is_p3_fine_intent("第3页空白")
    assert _is_p3_fine_intent("页码错乱了")
    assert _is_p3_fine_intent("页眉跑到第二行了")
    assert _is_p3_fine_intent("第3章居中")  # 2026-08-27 真机触发②补全
    assert _is_p3_fine_intent("第2章标题居中")
    assert _is_p3_fine_intent("表3-1没有对齐")


def test_is_p3_fine_intent_no_match():
    from api.agent_loop import _is_p3_fine_intent
    assert not _is_p3_fine_intent("帮我整篇按模板排版")
    assert not _is_p3_fine_intent("把表格列宽调一下")
    assert not _is_p3_fine_intent("参考文献格式是黑体吗")
    assert not _is_p3_fine_intent("今天天气不错")
    # 视觉类问题（图片/字号/段落对齐）指纹无证据——留给 LLM 智能层（2026-08-25
    # 真机实证：诊断指纹 v3.1 无段落级对齐签名，P3 诊断会瞎猜；LLM 链 3 轮解决）
    assert not _is_p3_fine_intent("图片没居中")
    assert not _is_p3_fine_intent("图片不居中")
    assert not _is_p3_fine_intent("标题字体大小不对")
