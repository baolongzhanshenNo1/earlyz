# -*- coding: utf-8 -*-
"""前部角标上标动作测试（2026-09-28 夜班）。

真机症状：产物里英文作者行 `ZHANG San1)LISi2)` 的编号是上标，中文作者行
`张 三1)李 四2)` 的编号却是普通文字 —— 而模板作者行 / 单位行样本的编号 run
**全都带 `w:vertAlign="superscript"`**。vertAlign 是「run 级且行内选择性」属性，
段落级 extras 回放搬不过来，故单列动作。

两条真机反例（都写进断言）：
  ① `张 三1)李 四2)` —— 第一个角标的 `)` 若计入括号深度，第二个角标会被漏掉；
  ② 单位行 `1)（XX大学 北京 100084）` —— 邮编在括号内，不能被当成角标 `100084）`；
  ③ 产物英文单位行常常是**一整个 run**（`1)(School of…`），必须先切分 run。
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import lxml.etree as LET

from earlyz.actions import new_actions
from earlyz.actions.new_actions import (
    _accepted_mark_spans,
    front_mark_groups,
    front_mark_roles_in_document,
    superscript_front_marks,
    verify_superscript_front_marks,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}<w:sectPr/></w:body></w:document>')
    path = Path(tmp_path) / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def _all_paras(root, selector=None, styles=None):
    """替身：不分角色，直接返回该 root 里所有段落（保留真实读写路径）。"""
    return root.findall(f".//{_W}p")


def _para(xml_body):
    return LET.fromstring(f'<w:p {_NS}>{xml_body}</w:p>')


def _run(text, vert=None):
    rpr = f'<w:rPr><w:vertAlign w:val="{vert}"/></w:rPr>' if vert else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _doc_text(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    return "".join(t.text or "" for t in root.iter(f"{_W}t"))


def _para_runs(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    out = []
    for r in root.iter(f"{_W}r"):
        rpr = r.find(f"{_W}rPr")
        va = rpr.find(f"{_W}vertAlign") if rpr is not None else None
        out.append(("".join(t.text or "" for t in r.iter(f"{_W}t")),
                    va.get(f"{_W}val") if va is not None else None))
    return out


# ── ① 文本级：角标识别（含两条真机反例） ─────────────────────────────────────

def test_spans_keep_both_marks():
    """`张 三1)李 四2)` —— 两个角标都要认出来（第一个的 `)` 不计入深度）。"""
    assert _accepted_mark_spans("张 三1)李 四2)") == [(3, 5), (8, 10)]
    assert _accepted_mark_spans("作者名1)  作者名2),3)") == [(3, 5), (10, 15)]


def test_spans_skip_postcode_inside_parens():
    """单位行邮编在括号内 → 绝不能被当成角标 `100084）`。"""
    spans = _accepted_mark_spans("1)（XX大学 计算机科学与技术学院 北京 100084）")
    assert spans == [(0, 2)], spans
    assert _accepted_mark_spans("（北京 100084）") == []


def test_spans_skip_digit_prefixed_runs():
    """数字串里不截角标（`100084` 这类）：1-2 位编号正则 + 前字符非数字双层挡。"""
    assert _accepted_mark_spans("邮编100084)") == []
    assert _accepted_mark_spans("100084)") == []
    assert _accepted_mark_spans("3)") == [(0, 2)]


def test_front_mark_groups_reports_covering_runs():
    """front_mark_groups 返回覆盖角标的 run（模板闸门 / verifier 用这个口径）。"""
    p = _para(_run("张 三") + _run("1)", "superscript") + _run("李 四")
             + _run("2)"))
    groups = front_mark_groups(p)
    assert [g[1] for g in groups] == ["1)", "2)"]
    assert len(groups[0][0]) == 1 and len(groups[1][0]) == 1


# ── ② 动作：切分 run + 打上标 ────────────────────────────────────────────────

def test_action_splits_single_run_and_marks(tmp_path, monkeypatch):
    """英文单位行常常是**一整个 run** → 动作须按角标边界切分再打上标。"""
    body = ('<w:p><w:r><w:t xml:space="preserve">'
            '1)(School of Computer Science, XX University, Beijing 100084, China)'
            '</w:t></w:r></w:p>')
    path = _mk(tmp_path, "en-addr.docx", body)
    before = _doc_text(path)
    monkeypatch.setattr(new_actions, "_locate_paragraphs", _all_paras)

    res = superscript_front_marks(path, {"roles": ["affiliation"]})
    assert res["changed"] is True
    assert res["marks_marked"] == 1
    assert res["runs_split"] == 1   # 切在 0（run 起点）不算切，只切一次
    runs = _para_runs(path)
    assert [r[0] for r in runs] == ["1)",
                                    "(School of Computer Science, XX University,"
                                    " Beijing 100084, China)"]
    assert runs[0][1] == "superscript"
    assert runs[1][1] is None
    # 文本一字不改
    assert _doc_text(path) == before


def test_action_marks_chinese_author_line(tmp_path, monkeypatch):
    body = (_run("张 三") + _run("1)") + _run("李 四") + _run("2)"))
    path = _mk(tmp_path, "zh-authors.docx",
               f"<w:p>{body}</w:p>")
    monkeypatch.setattr(new_actions, "_locate_paragraphs", _all_paras)
    res = superscript_front_marks(path, {"roles": ["authors"]})
    assert res["marks_marked"] == 2
    assert [r[1] for r in _para_runs(path)] == \
        [None, "superscript", None, "superscript"]
    assert verify_superscript_front_marks(path, {"roles": ["authors"]}) is True


def test_action_idempotent(tmp_path, monkeypatch):
    body = _run("张 三") + _run("1)", "superscript")
    path = _mk(tmp_path, "idem.docx", f"<w:p>{body}</w:p>")
    monkeypatch.setattr(new_actions, "_locate_paragraphs", _all_paras)
    res = superscript_front_marks(path, {"roles": ["authors"]})
    assert res["changed"] is False
    assert res["marks_marked"] == 0 and res["runs_split"] == 0


def test_verifier_flags_missing_superscript(tmp_path, monkeypatch):
    body = _run("张 三") + _run("1)")
    path = _mk(tmp_path, "miss.docx", f"<w:p>{body}</w:p>")
    monkeypatch.setattr(new_actions, "_locate_paragraphs", _all_paras)
    assert verify_superscript_front_marks(path, {"roles": ["authors"]}) is False


# ── ③ 模板侧闸门（模板没这条规矩就不动） ────────────────────────────────────

def test_template_gate_requires_superscript_sample(tmp_path, monkeypatch):
    """模板样本编号带 vertAlign → 放行；不带 → 返回空（不调度，模板没写就不发明）。"""
    monkeypatch.setattr(new_actions, "_locate_paragraphs", _all_paras)
    sup = _mk(tmp_path, "tpl-sup.docx",
              f"<w:p>{_run('作者名')}{_run('1)', 'superscript')}</w:p>")
    plain = _mk(tmp_path, "tpl-plain.docx",
                f"<w:p>{_run('作者名')}{_run('1)')}</w:p>")
    # 中英文成对启用（模板原文：中英文单位名称、作者姓名须一致）
    assert set(front_mark_roles_in_document(sup)) == {
        "authors", "authors_en", "affiliation", "affiliation_en"}
    assert front_mark_roles_in_document(plain) == []


def test_template_gate_missing_file_is_silent(tmp_path):
    """模板读不了 → 空列表（保守），不抛异常。"""
    assert front_mark_roles_in_document(tmp_path / "nope.docx") == []


# ── ④ 结构性守卫：同名函数不得被重复定义覆盖（踩过的坑） ─────────────────────

def test_no_duplicate_top_level_defs_in_new_actions():
    """new_actions.py 里同名顶层函数只允许定义一次。

    真机教训（2026-09-28）：新版 `superscript_front_marks` 先落盘，旧版还留在
    文件后面 → Python 取**后定义**的那份 → 磁盘上是新代码、跑的是旧代码，
    现象是「改了没生效」，极难定位。
    """
    # 2026-09-28 用户判决「删除」后已清零：
    #   · _clone_footer_part（两版死代码，零调用点）→ 全删
    #   · verify_toc_entries（旧版遮蔽新版）→ 删旧留新 + 补封面守卫
    # 现在任何重复定义一律报错。
    known: set[str] = set()
    src = Path(new_actions.__file__).read_text(encoding="utf-8")
    names = re.findall(r"^def ([A-Za-z_][A-Za-z0-9_]*)", src, flags=re.M)
    dupes = sorted({n for n in names if names.count(n) > 1} - known)
    assert dupes == [], f"重复定义（后者会覆盖前者）: {dupes}"
