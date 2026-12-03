"""P2：图表题注交叉引用（2026-10-18）。

此前引擎只在 _next_steps 里提示「可做交叉引用」，从不真的做。
"""
from __future__ import annotations

import zipfile

from docx import Document
from lxml import etree

from earlyz.actions.new_actions import create_caption_cross_refs

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _doc(path):
    d = Document()
    d.add_paragraph("如图 3-1 所示，模型分三层。")
    d.add_paragraph("图 3-1 系统模型")
    d.save(str(path))
    return path


def test_creates_bookmark_and_ref(tmp_path):
    p = _doc(tmp_path / "x.docx")
    res = create_caption_cross_refs(p, {})
    assert res["ok"] and res["changed"]
    root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
    names = [b.get(f"{W}name") for b in root.iter(f"{W}bookmarkStart")]
    assert "_RefFig_3_1" in names
    instr = [(i.text or "").strip() for i in root.iter(f"{W}instrText")]
    assert any("REF _RefFig_3_1" in x for x in instr)


def test_sentence_tail_preserved(tmp_path):
    p = _doc(tmp_path / "x.docx")
    create_caption_cross_refs(p, {})
    root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
    texts = ["".join(t.text or "" for t in x.iter(f"{W}t")) for x in root.iter(f"{W}p")]
    assert any("所示，模型分三层。" in t for t in texts)


def test_sentence_head_preserved(tmp_path):
    """前缀文字不能被吃掉（2026-10-26 实证：整句被吞，只剩域结果）。

    「如图 3-1 所示…」在产物里变成「3-1 所示…」→ 交付门判
    content preservation FAILED，东南硕士/哈医大两份整篇拒绝交付。
    """
    p = _doc(tmp_path / "x.docx")
    create_caption_cross_refs(p, {})
    root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
    texts = ["".join(t.text or "" for t in x.iter(f"{W}t")) for x in root.iter(f"{W}p")]
    assert any("如图" in t and "3-1" in t for t in texts), texts


def test_idempotent(tmp_path):
    p = _doc(tmp_path / "x.docx")
    create_caption_cross_refs(p, {})
    assert not create_caption_cross_refs(p, {})["changed"]
