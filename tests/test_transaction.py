"""T8 — TransactionExecutor：原子执行 + journal + 回滚（3.2 §8.9，ADR-008）。"""

import hashlib
import json
import os
import zipfile

import pytest

from earlyz.actions.registry import ActionRegistry, ActionSpec, RiskLevel
from earlyz.planner.models import RepairAction, RepairPlan
from earlyz.transaction.executor import (
    TransactionExecutor,
    TransactionResult,
    execute_plan,
    part_hash,
)


def _mk_docx(path: str, content: str = "hello world") -> None:
    """构造最小 docx（document.xml 内容可定制）。"""
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{content}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)


def _doc_content(path: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def _replace_text_handler(docx_path: str, params: dict) -> dict:
    """mock handler：替换 w:t 文本。"""
    old = _doc_content(docx_path)
    new = old.replace("hello world", params.get("text", "replaced"))
    with zipfile.ZipFile(docx_path, "w") as z:
        z.writestr("word/document.xml", new)
    return {"changed": True}


def _true_verifier(docx_path: str, params: dict) -> bool:
    return True


def _false_verifier(docx_path: str, params: dict) -> bool:
    return False


def _failing_handler(docx_path: str, params: dict) -> dict:
    raise RuntimeError("boom")


def _reg() -> ActionRegistry:
    reg = ActionRegistry()
    reg.register(
        ActionSpec(name="replace_text", version=1, category="test", scope="document",
                   risk=RiskLevel.R1, verifier="replace_text"),
        handler=_replace_text_handler, verifier=_true_verifier,
    )
    reg.register(
        ActionSpec(name="fail_action", version=1, category="test", scope="document",
                   risk=RiskLevel.R1, verifier="fail_action"),
        handler=_failing_handler, verifier=_true_verifier,
    )
    reg.register(
        ActionSpec(name="verify_fail", version=1, category="test", scope="document",
                   risk=RiskLevel.R1, verifier="verify_fail"),
        handler=_replace_text_handler, verifier=_false_verifier,
    )
    return reg


def _mk_plan(actions: list[tuple[str, dict]]) -> RepairPlan:
    return RepairPlan(plan_id="plan:tx", actions=[
        RepairAction(action=a, params=p, risk="R1") for a, p in actions
    ])


class TestPartHash:
    def test_part_hash_stable(self, tmp_path):
        p = tmp_path / "a.docx"
        _mk_docx(str(p))
        h1 = part_hash(str(p), "word/document.xml")
        h2 = part_hash(str(p), "word/document.xml")
        assert h1 == h2

    def test_part_hash_changes_on_edit(self, tmp_path):
        p = tmp_path / "a.docx"
        _mk_docx(str(p))
        before = part_hash(str(p), "word/document.xml")
        _replace_text_handler(str(p), {"text": "changed"})
        after = part_hash(str(p), "word/document.xml")
        assert before != after


class TestTransactionSuccess:
    def test_applied_with_journal(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([("replace_text", {"text": "第一条改好了"})])
        ex = TransactionExecutor(reg, workdir=str(tmp_path / "work"))
        res = ex.execute(plan, str(src))
        assert isinstance(res, TransactionResult)
        assert res.status == "applied"
        assert res.hard_error_count == 0
        assert len(res.action_results) == 1
        assert res.action_results[0]["action"] == "replace_text"
        assert res.action_results[0]["status"] == "ok"
        # journal 落盘且可读
        assert res.journal_path and os.path.exists(res.journal_path)
        journal = json.loads(open(res.journal_path, encoding="utf-8").read())
        assert journal["status"] == "applied"
        assert len(journal["actions"]) == 1
        assert journal["actions"][0]["before_hash"] != journal["actions"][0]["after_hash"]
        # 输出产物存在且内容已改
        assert res.output_path and os.path.exists(res.output_path)
        assert "第一条改好了" in _doc_content(res.output_path)

    def test_multi_action_applied(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([
            ("replace_text", {"text": "第一步"}),
            ("replace_text", {"text": "第二步"}),
        ])
        res = TransactionExecutor(reg, workdir=str(tmp_path / "work")).execute(plan, str(src))
        assert res.status == "applied"
        assert len(res.action_results) == 2


class TestTransactionRollback:
    def test_handler_failure_rolls_back(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        original_hash = part_hash(str(src), "word/document.xml")
        reg = _reg()
        plan = _mk_plan([
            ("replace_text", {"text": "第一步"}),
            ("fail_action", {}),
        ])
        ex = TransactionExecutor(reg, workdir=str(tmp_path / "work"))
        res = ex.execute(plan, str(src))
        assert res.status == "rolled_back"
        assert res.hard_error_count == 1
        # 原文件未被破坏（事务不修改原文件）且备份存在
        assert part_hash(str(src), "word/document.xml") == original_hash
        journal = json.loads(open(res.journal_path, encoding="utf-8").read())
        assert journal["actions"][1]["status"] == "failed"
        assert journal["rollback"]["restored"] is True

    def test_verifier_failure_rolls_back(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([
            ("replace_text", {"text": "第一步"}),
            ("verify_fail", {"text": "坏"}),
        ])
        res = TransactionExecutor(reg, workdir=str(tmp_path / "work")).execute(plan, str(src))
        assert res.status == "rolled_back"
        assert res.hard_error_count == 1

    def test_missing_handler_rolls_back(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([("replace_text", {"text": "x"}), ("not_registered", {})])
        res = TransactionExecutor(reg, workdir=str(tmp_path / "work")).execute(plan, str(src))
        assert res.status == "rolled_back"
        assert res.hard_error_count == 1

    def test_rollback_restores_candidate(self, tmp_path):
        """回滚后候选产物必须与执行前一致（§8.9：禁止交付半成品）。"""
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([
            ("replace_text", {"text": "第一步"}),
            ("fail_action", {}),
        ])
        ex = TransactionExecutor(reg, workdir=str(tmp_path / "work"))
        res = ex.execute(plan, str(src))
        # 回滚后 candidate 应与源文件内容一致
        assert part_hash(res.output_path, "word/document.xml") == part_hash(str(src), "word/document.xml")


class TestExecutePlanWrapper:
    def test_function_api(self, tmp_path):
        src = tmp_path / "in.docx"
        _mk_docx(str(src))
        reg = _reg()
        plan = _mk_plan([("replace_text", {"text": "包装调用"})])
        res = execute_plan(plan, reg, str(src), workdir=str(tmp_path / "work"))
        assert res.status == "applied"
        assert "包装调用" in _doc_content(res.output_path)
