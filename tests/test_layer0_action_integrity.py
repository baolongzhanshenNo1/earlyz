"""Layer 0 完整性层测试（2026-10-18）。

锁定真机事故暴露的三类问题：
1. `changed` 必须等于真实字节变化，而不是"没抛异常的动作条数"；
2. 破坏性动作（删页眉引用/分节）必须带后置断言，违反即回滚；
3. 参数键名写错必须被拒，不能静默无操作。
"""
from __future__ import annotations

import hashlib
import pathlib
import zipfile

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from earlyz.actions.integrity import check_guard, diff_parts, snapshot, validate_params


def _sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _add_bottom_border(paragraph) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "auto")
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def make_doc(path: pathlib.Path, sections: int = 3, header_text: str = "页眉") -> pathlib.Path:
    doc = Document()
    doc.add_paragraph("封面标题")
    for i in range(1, sections):
        doc.add_section(WD_SECTION.NEW_PAGE)
        doc.add_paragraph(f"正文第 {i} 节")
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        para = sec.header.paragraphs[0]
        para.text = header_text
        _add_bottom_border(para)
    doc.save(str(path))
    return path


# ── 1. 参数校验 ─────────────────────────────────────────────

def test_unknown_border_key_is_rejected():
    """`border:"none"` 这类不存在的键必须被拒，而不是静默无操作。"""
    errors = validate_params("format_headers", {"properties": {"border": "none"}})
    assert errors and "不支持" in errors[0]


def test_known_border_key_passes():
    assert validate_params("format_headers", {"properties": {"p_bdr_bottom": False}}) == []


def test_missing_required_param_is_rejected():
    errors = validate_params("clear_section_headers", {})
    assert errors and "section_index" in errors[0]


def test_unknown_top_level_key_is_rejected():
    errors = validate_params("clear_section_headers", {"section_index": 0, "sections": [0, 1]})
    assert errors and "未知参数" in errors[0]


# ── 2. 签名与差异 ───────────────────────────────────────────

def test_noop_has_empty_diff(tmp_path):
    p = make_doc(tmp_path / "a.docx")
    before = snapshot(p)
    after = snapshot(p)
    diff = diff_parts(before, after)
    assert diff["changed"] == [] and diff["added"] == [] and diff["removed"] == []


def test_header_edit_shows_in_diff(tmp_path):
    p = make_doc(tmp_path / "a.docx")
    before = snapshot(p)
    doc = Document(str(p))
    doc.sections[0].header.paragraphs[0].text = "新页眉"
    doc.save(str(p))
    after = snapshot(p)
    diff = diff_parts(before, after)
    assert any(name.startswith("word/header") for name in diff["changed"])


# ── 3. 守卫：单节文档不许把唯一一套页眉摘掉 ─────────────────

def test_guard_blocks_document_wide_header_removal(tmp_path):
    p = make_doc(tmp_path / "one.docx", sections=1)
    before = snapshot(p)
    from earlyz.engine.writer import apply_fixes
    apply_fixes([{"action": "clear_section_headers", "params": {"section_index": 0}}], p)
    after = snapshot(p)
    assert after.sects[0]["headers"] == [], "前置：确实把引用删了"
    problems = check_guard("clear_section_headers", before, after, {"section_index": 0})
    assert problems, "守卫必须拦下「单节文档清页眉」"
    assert any("allow_document_wide" in msg for msg in problems)


def test_guard_allows_targeted_clear_when_other_sections_remain(tmp_path):
    p = make_doc(tmp_path / "three.docx", sections=3)
    before = snapshot(p)
    from earlyz.engine.writer import apply_fixes
    apply_fixes([{"action": "clear_section_headers", "params": {"section_index": 0}}], p)
    after = snapshot(p)
    problems = check_guard("clear_section_headers", before, after, {"section_index": 0})
    assert problems == []


def test_guard_flags_other_sections_touched(tmp_path):
    p = make_doc(tmp_path / "three.docx", sections=3)
    before = snapshot(p)
    from earlyz.engine.writer import apply_fixes
    apply_fixes([{"action": "clear_section_headers", "params": {"section_index": 0}},
                 {"action": "clear_section_headers", "params": {"section_index": 1}}], p)
    after = snapshot(p)
    problems = check_guard("clear_section_headers", before, after, {"section_index": 0})
    assert any("第 1 节页眉引用被一并改动" in msg for msg in problems)


# ── 4. 端到端：apply_operations 必须诚实 ────────────────────

def test_apply_operations_empty_section_headers_is_failure(tmp_path):
    from api.agent_loop import apply_operations
    p = make_doc(tmp_path / "a.docx")
    before_sha = _sha(p)
    res = apply_operations(p, [{"action": "create_section_headers",
                                "params": {"section_headers": []}}])
    assert res["ok"] is False
    assert res["changed"] == 0
    assert _sha(p) == before_sha, "失败必须回滚，文件不得被改动"


def test_apply_operations_single_section_clear_rolls_back(tmp_path):
    from api.agent_loop import apply_operations
    p = make_doc(tmp_path / "one.docx", sections=1)
    before_sha = _sha(p)
    res = apply_operations(p, [{"action": "clear_section_headers",
                                "params": {"section_index": 0}}])
    assert res["ok"] is False
    assert "clear_section_headers" in res["rolled_back"]
    assert _sha(p) == before_sha, "守卫触发后必须回滚到执行前"
    # 引用必须还在
    after = snapshot(p)
    assert after.sects[0]["headers"], "回滚后页眉引用不能丢"


def test_apply_operations_unknown_param_rejected_without_touching_file(tmp_path):
    from api.agent_loop import apply_operations
    p = make_doc(tmp_path / "a.docx")
    before_sha = _sha(p)
    res = apply_operations(p, [{"action": "format_headers",
                                "params": {"properties": {"border": "none"}}}])
    assert res["ok"] is False
    assert "不支持" in res["logs"][0]
    assert _sha(p) == before_sha


def test_apply_operations_border_removal_honest(tmp_path):
    """边框删除要么真做到，要么如实失败——不允许"报成功但没改"。"""
    from api.agent_loop import apply_operations
    p = make_doc(tmp_path / "a.docx", sections=1)
    res = apply_operations(p, [{"action": "format_headers",
                                "params": {"properties": {"p_bdr_bottom": False}}}])
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/header1.xml").decode("utf-8")
    assert res["ok"] is True, res["logs"]
    assert "<w:bottom" not in xml, "声称成功就必须真的删掉下边框"


def test_remove_border_on_empty_header_paragraph(tmp_path):
    """真机形态：页眉只有空段落 + 下边框。旧实现会跳过空段落。"""
    p = tmp_path / "empty_hdr.docx"
    doc = Document()
    doc.add_paragraph("正文")
    sec = doc.sections[0]
    sec.header.is_linked_to_previous = False
    para = sec.header.paragraphs[0]          # 不写文字，只加边框
    _add_bottom_border(para)
    doc.save(str(p))

    from api.agent_loop import apply_operations
    res = apply_operations(p, [{"action": "format_headers",
                                "params": {"properties": {"p_bdr_bottom": False}}}])
    assert res["ok"] is True, res["logs"]
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/header1.xml").decode("utf-8")
    assert "<w:pBdr" not in xml and "<w:bottom" not in xml


def test_add_border_is_idempotent(tmp_path):
    p = make_doc(tmp_path / "a.docx", sections=1)
    from api.agent_loop import apply_operations
    first = apply_operations(p, [{"action": "format_headers",
                                  "params": {"properties": {"p_bdr_bottom": True}}}])
    assert first["ok"] is True, first["logs"]
    second = apply_operations(p, [{"action": "format_headers",
                                   "params": {"properties": {"p_bdr_bottom": True}}}])
    assert second["ok"] is True, second["logs"]
    assert second["changed"] == 0, "第二次应如实报无变化"


def test_apply_operations_records_real_changed_parts(tmp_path):
    from api.agent_loop import apply_operations
    p = make_doc(tmp_path / "a.docx", sections=3)
    res = apply_operations(p, [{"action": "clear_section_headers",
                                "params": {"section_index": 0}}])
    assert res["ok"] is True, res["logs"]
    assert res["changed"] == 1
    assert "word/document.xml" in res["changed_parts"]["clear_section_headers"]
