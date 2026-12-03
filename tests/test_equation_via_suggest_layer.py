# -*- coding: utf-8 -*-
"""编辑公式走建议层全链路（2026-09-28 夜班）。

链路：LLM 工具名 `apply_suggested_fixes` → `_dispatch_tool` → `execute_suggested_fixes`
→ 动作 `set_equation_from_latex`。这条链是「用户说『把这个公式改成 …』就能生效」的
唯一通路，所以必须**真跑一遍**（不 monkeypatch 执行器），否则白名单/参数透传里
任何一环断了都看不出来。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET
import pytest

from docx import Document

from api.agent_loop import _AgentCtx, _dispatch_tool

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def _mk_plain_formula_docx(path):
    """造一个「纯文本公式段」文档（无 OMML/OLE，行尾带编号）。"""
    doc = Document()
    doc.add_paragraph("正文段落。")
    doc.add_paragraph("Enoff = pn Dn / Rn (3)")
    doc.save(str(path))
    return path


def test_equation_action_reachable_via_dispatch(tmp_path):
    docx = _mk_plain_formula_docx(tmp_path / "eq.docx")
    ctx = _AgentCtx(docx, None, None, task_id="t-eq-suggest")
    out = _dispatch_tool(
        "apply_suggested_fixes",
        {"actions": [{
            "action": "set_equation_from_latex",
            "params": {"match_text": "Enoff = pn Dn / Rn",
                       "latex": r"E_n^{off} = \frac{p_n D_n}{R_n}"},
        }]},
        ctx, client=None)
    applied = out.get("applied") or []
    assert applied, f"建议层没执行任何动作: {out}"
    assert applied[0].get("status") == "ok", applied[0]
    assert out.get("rejected") in ([], None), out.get("rejected")

    # 产物里该段必须真的是 OMML 公式了，且编号保留
    result = ctx.working
    with zipfile.ZipFile(result) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    hit = [p for p in root.iter(f"{_W}p") if p.find(f".//{_M}oMath") is not None]
    assert hit, "产物里没有 OMML 公式（动作没生效？）"
    txt = "".join(t.text or "" for t in hit[0].iter(f"{_W}t")).strip()
    assert txt == "(3)", f"编号没保留: {txt!r}"


def test_unsupported_latex_surfaces_error(tmp_path):
    """不支持的 LaTeX 必须显式报错，不能静默降级成纯文本。"""
    docx = _mk_plain_formula_docx(tmp_path / "eq2.docx")
    ctx = _AgentCtx(docx, None, None, task_id="t-eq-bad")
    out = _dispatch_tool(
        "apply_suggested_fixes",
        {"actions": [{
            "action": "set_equation_from_latex",
            "params": {"match_text": "Enoff = pn Dn / Rn",
                       "latex": r"\begin{matrix} a & b \end{matrix}"},
        }]},
        ctx, client=None)
    text = str(out)
    assert ("LatexUnsupported" in text or "不支持" in text
            or (out.get("rejected") or [])), f"未显式报错: {out}"


def test_convert_empty_params_rejected_with_hint(tmp_path):
    """2026-10-07 真机事故复现：LLM 调 apply_suggested_fixes +
    convert_text_equations 传空 params → 旧行为静默空转 changed=false
    （被转述成「无公式被匹配」）。现须 rejected=missing_params 且附
    参数要点（hint），引导 LLM 补参重试（规则 17③）。"""
    docx = _mk_plain_formula_docx(tmp_path / "eq-empty.docx")
    ctx = _AgentCtx(docx, None, None, task_id="t-eq-empty")
    out = _dispatch_tool(
        "apply_suggested_fixes",
        {"actions": [{"action": "convert_text_equations", "params": {}}]},
        ctx, client=None)
    assert (out.get("applied") or []) == [], out
    rej = out.get("rejected") or []
    assert rej and rej[0]["reason"] == "missing_params", out
    assert "conversions" in (rej[0].get("hint") or ""), rej[0]
