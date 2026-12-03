"""P2 建议层对话流集成（§22.5/ADR-015）：agent 工具 dispatch 测试。"""

import sys
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from api.agent_loop import _AgentCtx, _dispatch_tool  # noqa: E402
import earlyz.suggest.proposals as proposals_mod  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(proposals_mod, "_RULES_DIR", tmp_path / "rules")
    monkeypatch.setattr(proposals_mod, "_PROPOSALS_DIR", tmp_path / "proposals")
    yield tmp_path


def _make_doc(path: Path, texts: list[str], size_pt: float = 12.0):
    doc = Document()
    for t in texts:
        p = doc.add_paragraph(t)
        p.runs[0].font.size = Pt(size_pt)
    doc.save(str(path))


def _ctx(tmp_path) -> _AgentCtx:
    base = tmp_path / "product.docx"
    _make_doc(base, ["正文一", "正文二"], size_pt=12.0)
    return _AgentCtx(input_path=base, spec=None, template_name=None,
                     conv_id=1, task_id="task-suggest-1")


def test_suggest_rule_proposal_dispatch(tmp_path):
    ctx = _ctx(tmp_path)
    corrected = tmp_path / "corrected.docx"
    _make_doc(corrected, ["正文一", "正文二"], size_pt=14.0)  # 用户改字号
    res = _dispatch_tool("suggest_rule_proposal",
                         {"corrected_path": str(corrected)}, ctx)
    assert res.get("proposals"), res
    p0 = res["proposals"][0]
    assert p0["proposal_id"]
    assert p0["classification"] in ("user_deliberate", "rule_override")
    assert p0["rule_patch"]["expected"]["font_size_pt"] == 14.0
    assert p0["evidence"]  # 证据链
    # 提案已落盘（pending）
    from earlyz.suggest import load_proposal
    assert load_proposal(p0["proposal_id"]).status == "pending"


def test_suggest_rule_proposal_missing_corrected(tmp_path):
    ctx = _ctx(tmp_path)
    res = _dispatch_tool("suggest_rule_proposal",
                         {"corrected_path": str(tmp_path / "nope.docx")}, ctx)
    assert res.get("error")


def test_confirm_rule_proposal_publish(tmp_path):
    ctx = _ctx(tmp_path)
    corrected = tmp_path / "corrected.docx"
    _make_doc(corrected, ["正文一", "正文二"], size_pt=14.0)
    res = _dispatch_tool("suggest_rule_proposal",
                         {"corrected_path": str(corrected)}, ctx)
    pid = res["proposals"][0]["proposal_id"]
    ok = _dispatch_tool("confirm_rule_proposal",
                        {"proposal_id": pid, "confirm": True}, ctx)
    assert ok["status"] == "confirmed"
    assert ok["published"] is True
    # overrides 已发布
    from earlyz.suggest import load_overrides
    rules = load_overrides("no-spec")
    assert rules and rules[0]["expected"]["font_size_pt"] == 14.0
    # 状态机：confirmed 后不能再确认
    again = _dispatch_tool("confirm_rule_proposal",
                           {"proposal_id": pid, "confirm": True}, ctx)
    assert again.get("error")


def test_confirm_rule_proposal_reject(tmp_path):
    ctx = _ctx(tmp_path)
    corrected = tmp_path / "corrected.docx"
    _make_doc(corrected, ["正文一", "正文二"], size_pt=14.0)
    res = _dispatch_tool("suggest_rule_proposal",
                         {"corrected_path": str(corrected)}, ctx)
    pid = res["proposals"][0]["proposal_id"]
    res2 = _dispatch_tool("confirm_rule_proposal",
                          {"proposal_id": pid, "confirm": False}, ctx)
    assert res2["status"] == "rejected"
    from earlyz.suggest import load_overrides
    assert load_overrides("no-spec") == []  # 拒绝不发布
    from earlyz.suggest import load_proposal
    assert load_proposal(pid).status == "rejected"


def test_confirm_unknown_proposal(tmp_path):
    ctx = _ctx(tmp_path)
    res = _dispatch_tool("confirm_rule_proposal",
                         {"proposal_id": "p_nonexistent", "confirm": True}, ctx)
    assert res.get("error")
