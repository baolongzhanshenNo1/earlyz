"""Layer 2：131 个动作的能力矩阵（2026-10-18）。

对每个动作在固定夹具上跑「空参数 + 连续两次」，断言四件事：
1. 全覆盖：catalog 里每个动作都真的跑到了，不许漏测；
2. 诚实：返回成功时，要么真有字节变化，要么日志明确写「无需改动」；
3. 幂等：第一次真改了文档的动作，第二次不得再改（第二次要么 no-op，要么明确失败）；
4. 可回滚：失败的动作必须把文件恢复到执行前（字节级）。

空参数跑不动是正常的（缺必填参数）——但必须给出 [FAIL] 原因，不能静默。
"""
from __future__ import annotations

import hashlib
import pathlib

import pytest
from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from earlyz.actions.catalog import build_catalog_registry


def _sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_fixture(path: pathlib.Path) -> pathlib.Path:
    """小而全的夹具：3 节 + 页眉页脚 + 表格 + 标题 + 目录样式的段落。"""
    doc = Document()
    doc.add_paragraph("封面标题")
    doc.add_paragraph("原创性声明")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("摘要")
    doc.add_paragraph("本文研究了……")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_heading("第一章 绪论", level=1)
    doc.add_paragraph("正文内容。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "参数"
    table.cell(0, 1).text = "取值"
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        p = sec.header.paragraphs[0]
        p.text = "页眉"
        ppr = p._p.get_or_add_pPr()
        bdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bdr.append(bottom)
        ppr.append(bdr)
        sec.footer.is_linked_to_previous = False
        fld = OxmlElement("w:fldSimple")
        fld.set(qn("w:instr"), " PAGE ")
        sec.footer.paragraphs[0]._p.append(fld)
    doc.save(str(path))
    return path


@pytest.fixture(scope="module")
def matrix_results(tmp_path_factory):
    from api.agent_loop import apply_operations

    reg = build_catalog_registry()
    names = [s.name for s in reg.all()]
    base_dir = tmp_path_factory.mktemp("matrix")
    template = make_fixture(base_dir / "fixture.docx")
    template_bytes = template.read_bytes()

    results = []
    for name in names:
        p = base_dir / "work.docx"
        p.write_bytes(template_bytes)
        before = _sha(p)
        first = apply_operations(p, [{"action": name, "params": {}}])
        after_first = _sha(p)
        second = apply_operations(p, [{"action": name, "params": {}}])
        after_second = _sha(p)
        results.append({
            "name": name,
            "ok1": first["ok"], "changed1": first["changed"], "logs1": first["logs"],
            "ok2": second["ok"], "changed2": second["changed"], "logs2": second["logs"],
            "before": before, "after_first": after_first, "after_second": after_second,
        })
    return names, results


def test_matrix_covers_every_action(matrix_results):
    names, results = matrix_results
    assert len(results) == len(names)
    assert {r["name"] for r in results} == set(names)


def test_matrix_is_honest(matrix_results):
    """成功必须有真实变化，或明确写「无需改动」。"""
    _, results = matrix_results
    bad = []
    for r in results:
        if not r["ok1"]:
            continue
        real_change = r["after_first"] != r["before"]
        honest_noop = any("无需改动" in line for line in r["logs1"])
        if not real_change and not honest_noop:
            bad.append((r["name"], r["logs1"]))
    assert not bad, f"{len(bad)} 个动作报成功却既没改也没说明：{bad[:5]}"


def test_failures_roll_back(matrix_results):
    """失败的动作必须字节级恢复。"""
    _, results = matrix_results
    bad = [r["name"] for r in results
           if not r["ok1"] and r["after_first"] != r["before"]]
    assert not bad, f"{len(bad)} 个动作失败后没有回滚：{bad[:8]}"


def test_idempotent_second_run(matrix_results):
    """第一次真改了的动作，第二次不得再改（除非明确失败）。"""
    _, results = matrix_results
    bad = []
    for r in results:
        if r["ok1"] and r["after_first"] != r["before"]:
            if r["ok2"] and r["changed2"]:
                bad.append((r["name"], r["logs1"][:1], r["logs2"][:1]))
    assert not bad, f"{len(bad)} 个动作非幂等：{bad[:5]}"
