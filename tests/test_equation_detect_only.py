# -*- coding: utf-8 -*-
"""纯文本公式检测解耦回归（2026-10-08 真机）。

背景：模板有公式样本时编译链整体跳过 `normalize_equation_paragraphs` →
连「识别到 N 条纯文本公式」的通报源头都被卡死（用户从未收到「公式转对象」
入口提示）。修复：检测与定型解耦，detect_only 只统计、不改文档。
"""
from __future__ import annotations

import hashlib
import zipfile

from earlyz.actions.new_actions import normalize_equation_paragraphs

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

_PLAIN_FORMULA = "R_n = B log₂(1 + p_n h_n / (N₀ B)) (1)"


def _mk_docx(path):
    body = (
        '<w:p><w:r><w:t>正文一句正文一句正文一句。</w:t></w:r></w:p>'
        f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        f'<w:r><w:t xml:space="preserve">{_PLAIN_FORMULA}</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>又一句正文。</w:t></w:r></w:p>'
    )
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + body + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode("utf-8"))
    return str(path)


def test_detect_only_counts_without_touching_file(tmp_path):
    p = _mk_docx(tmp_path / "eq.docx")
    h0 = hashlib.sha256(open(p, "rb").read()).hexdigest()
    res = normalize_equation_paragraphs(p, {"detect_only": True})
    h1 = hashlib.sha256(open(p, "rb").read()).hexdigest()
    assert res["changed"] is False
    assert res["detect_only"] is True
    assert res["equations_seen"] >= 1, res
    assert res["plain_seen"] >= 1, res
    assert h0 == h1, "detect_only 不得改动文档"


def test_full_mode_still_normalizes(tmp_path):
    p = _mk_docx(tmp_path / "eq2.docx")
    res = normalize_equation_paragraphs(p, {})
    assert res["changed"] is True, res
    assert res["plain_seen"] >= 1, res
