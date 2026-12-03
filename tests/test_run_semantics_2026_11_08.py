"""run 级语义（上标/隐藏/rtl）不得被段级格式写入抹掉（2026-11-08）。

事故：作者行「张 三1)李 四2)」的 1) 2) 上标在流水线中段消失
（上标数 2 → 0），产物里作者角标变回正文。
根因面：段级格式动作（模板 extras 回放 + run 属性重写）会重建 run / 重写 rPr，
        run 级的 vertAlign 无处存身。

这里锁住两件事：
  · 快照-还原能把被抹掉的 vertAlign 按 run 文字还原（含「文字被并进更长 run」的兜底）；
  · superscript_front_marks 跑完后 verify_superscript_front_marks 为真。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(path: Path, body: str, styles: str = "") -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}>{styles}</w:styles>')
    return path


def _p(runs: list[str], with_sup: set[int] | None = None) -> str:
    with_sup = with_sup or set()
    out = []
    for i, t in enumerate(runs):
        rpr = ('<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if i in with_sup else "")
        out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{t}</w:t></w:r>')
    return "<w:p>" + "".join(out) + "</w:p>"


def test_snapshot_restore_reattaches_vertalign():
    """rPr 被外部清空后，还原能把 vertAlign 挂回去。"""
    from lxml import etree

    from earlyz.actions.new_actions import _restore_run_semantics, _snapshot_run_semantics

    root = etree.fromstring(f"<w:body {NS}>{_p(['张', '三', '1)'], {2})}</w:body>".encode())
    p = root.find(f"{W}p")
    snap = _snapshot_run_semantics(p)
    assert snap and snap[0][0] == "1)", "快照没取到 1) 的上标"

    # 模拟段级格式写入：整段 rPr 被清空
    for r in p.iter(f"{W}r"):
        for rpr in list(r.findall(f"{W}rPr")):
            r.remove(rpr)
    assert not list(p.iter(f"{W}vertAlign"))

    _restore_run_semantics(p, snap)
    assert len(list(p.iter(f"{W}vertAlign"))) == 1


def test_restore_splits_when_text_merged_into_longer_run():
    """目标文字被并进更长的 run 时，切出来再挂上标（不能静默丢掉）。"""
    from lxml import etree

    from earlyz.actions.new_actions import _restore_run_semantics

    root = etree.fromstring(f"<w:body {NS}>{_p(['张 三1)李 四2)'])}</w:body>".encode())
    p = root.find(f"{W}p")
    vert = etree.Element(f"{W}vertAlign")
    vert.set(f"{W}val", "superscript")
    _restore_run_semantics(p, [("1)", [vert])])

    sups = ["".join(t.text or "" for t in r.iter(f"{W}t"))
            for r in p.iter(f"{W}r") if r.find(f"{W}rPr/{W}vertAlign") is not None]
    assert sups == ["1)"], f"没切出来：{sups}"
    assert "".join(t.text or "" for t in p.iter(f"{W}t")) == "张 三1)李 四2)", "文字被改动"
