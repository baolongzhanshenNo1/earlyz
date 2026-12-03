"""缺口 2 收尾（§4.4/§21.5）：稳定定位回归测试。

覆盖：
1. _freeze_paragraph_targets 泛化（所有带 selector 的段落级 action，
   不再只认 set_paragraph_format）
2. _locate_paragraphs 精确模式 AMBIGUOUS 门禁（多候选报错，role 批量不设门禁）
3. 旧路径 para_index 兼容层（_freeze_legacy_indexes 捕获 + _resolve_legacy_index
   执行期重映射——结构变化后仍指向原稳定目标）
"""

import hashlib
import shutil
from pathlib import Path

import pytest
from docx import Document

from earlyz.actions import new_actions
from earlyz.engine import writer
from earlyz.ir.selectors import AmbiguousSelectorError, normalize_text
from earlyz.planner.models import RepairAction, RepairPlan
from earlyz.transaction import executor


def _make_doc(path: Path, texts: list[str]) -> None:
    doc = Document()
    for t in texts:
        doc.add_paragraph(t)
    doc.save(str(path))


def _text_hash(text: str) -> str:
    norm = normalize_text(text)
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


# ── 1. 冻结泛化 ──────────────────────────────────────────────

def test_freeze_covers_all_selector_actions(tmp_path):
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["第一章 绪论", "正文第一段", "正文第二段"])
    plan = RepairPlan(plan_id="p1", actions=[
        RepairAction(action="set_paragraph_format",
                     params={"selector": {"semantic_role": "body"}, "properties": {}}),
        RepairAction(action="set_paragraph_tabs",
                     params={"selector": {"semantic_role": "body"}, "tabs": []}),
        RepairAction(action="set_run_format",
                     params={"selector": {"semantic_role": "body"}, "properties": {}}),
    ])
    executor._freeze_paragraph_targets(plan, docx)
    for a in plan.actions:
        # 全部带 selector 的 action 都被冻结（_resolved_paragraphs 已注入）
        assert a.params.get("_resolved_paragraphs"), f"{a.action} 未冻结"
        # 冻结内容是稳定指纹（fingerprint + occurrence），非裸索引
        # index 是可选兜底字段（无文字段落指纹重复时用），不属于主锚点
        assert {"fingerprint", "occurrence"} <= set(a.params["_resolved_paragraphs"][0].keys())
        assert set(a.params["_resolved_paragraphs"][0].keys()) <= {"fingerprint", "occurrence", "index"}


# ── 2. AMBIGUOUS 门禁 ────────────────────────────────────────

def test_locate_paragraphs_ambiguous_raises(tmp_path):
    """同文两段 + text_hash 精确模式（无 occurrence）→ AMBIGUOUS。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["重复文字", "重复文字", "第三段"])
    root = new_actions._read_part(docx, "word/document.xml")
    sel = {"node_type": "paragraph", "text_hash": _text_hash("重复文字")}
    with pytest.raises(AmbiguousSelectorError, match="AMBIGUOUS_SELECTOR"):
        new_actions._locate_paragraphs(root, sel)


def test_locate_paragraphs_ambiguous_resolved_by_occurrence(tmp_path):
    """带 occurrence → 不报错，取第 N 个候选。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["重复文字", "重复文字"])
    root = new_actions._read_part(docx, "word/document.xml")
    sel = {"node_type": "paragraph", "text_hash": _text_hash("重复文字"), "occurrence": 1}
    paras = new_actions._locate_paragraphs(root, sel)
    assert len(paras) == 1
    assert "重复文字" in "".join(t.text or "" for t in paras[0].iter(f"{new_actions.W}t"))


def test_locate_paragraphs_role_batch_no_gate(tmp_path):
    """role 批量语义（设计）：命中多段不报 AMBIGUOUS。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["第一段", "第二段", "第三段"])
    root = new_actions._read_part(docx, "word/document.xml")
    paras = new_actions._locate_paragraphs(root, {"semantic_role": "body"}, {})
    assert len(paras) == 3  # 无正文角色分类配置 → 空 styles map 下 3 段体段


# ── 3. 旧路径 para_index 兼容层 ──────────────────────────────

def test_freeze_legacy_indexes_captures(tmp_path):
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["A", "B", "C"])
    plan = [
        {"action": "format_paragraph", "params": {"para_index": 1, "bold": True}},
    ]
    writer._freeze_legacy_indexes(plan, Path(docx))
    assert plan[0]["_captured"]  # 已捕获稳定锚点
    assert plan[0]["_captured"][0]["fingerprint"]


def test_resolve_legacy_index_after_insertion(tmp_path):
    """前置插入段落后，锚点重映射仍指向原目标段（无漂移）。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["A", "B", "C", "D"])
    plan = [
        {"action": "format_paragraph", "params": {"para_index": 2, "bold": True}},  # 目标 "C"
    ]
    writer._freeze_legacy_indexes(plan, Path(docx))
    # 模拟前置 action 在段 0 前插入一段（文档变为 [X, A, B, C, D]）
    from lxml import etree
    from earlyz.engine import writer as w
    from earlyz.engine.writer import W
    data = w._read_zip_entry(Path(docx), "word/document.xml")
    root = etree.fromstring(data)
    body = root.iter(f"{{{W}}}body").__next__()
    new_p = etree.SubElement(body, f"{{{W}}}p")
    r = etree.SubElement(new_p, f"{{{W}}}r")
    t = etree.SubElement(r, f"{{{W}}}t")
    t.text = "X"
    body.insert(0, new_p)
    w._zip_replace(Path(docx), "word/document.xml", etree.tostring(root))
    # 重映射：原段 2（"C"）现在文档索引 3
    idx = writer._resolve_legacy_index(Path(docx), plan[0]["_captured"])
    assert idx == 3


def test_resolve_legacy_index_missing_returns_none(tmp_path):
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["A", "B"])
    plan = [{"action": "format_paragraph", "params": {"para_index": 0}}]
    writer._freeze_legacy_indexes(plan, Path(docx))
    from lxml import etree
    from earlyz.engine import writer as w
    from earlyz.engine.writer import W
    data = w._read_zip_entry(Path(docx), "word/document.xml")
    root = etree.fromstring(data)
    body = root.iter(f"{{{W}}}body").__next__()
    body.remove(body.find(f"{{{W}}}p"))  # 目标段被删
    w._zip_replace(Path(docx), "word/document.xml", etree.tostring(root))
    assert writer._resolve_legacy_index(Path(docx), plan[0]["_captured"]) is None


def test_apply_fixes_end_to_end_legacy_remap(tmp_path):
    """端到端：带 para_index 的 apply_fixes 正常执行且结果与直接索引一致。"""
    docx = tmp_path / "d.docx"
    _make_doc(docx, ["A", "B", "C"])
    plan = [{"action": "format_paragraph", "params": {"para_index": 1, "bold": True}}]
    logs = writer.apply_fixes(plan, str(docx))
    assert any(l.startswith("[OK #0]") for l in logs), logs
    # 验证段 B 的 run 确实被加粗
    from lxml import etree
    from earlyz.engine.writer import W
    root = etree.fromstring(writer._read_zip_entry(Path(docx), "word/document.xml"))
    paras = list(root.iter(f"{{{W}}}p"))
    run = paras[1].find(f".//{{{W}}}r")
    rpr = run.find(f"{{{W}}}rPr")
    assert rpr is not None and rpr.find(f"{{{W}}}b") is not None
