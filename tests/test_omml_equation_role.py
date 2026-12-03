# -*- coding: utf-8 -*-
"""动作侧公式段判定必须与 analyzer 的 IR 口径一致（2026-09-28 真 bug 回归）。

真机暴露（模板注入公式样本时）：段落 = 「OMML 公式 + 行尾编号」，`w:t` 里只有 `(1)`，
公式正文在 `m:t` 里。`_para_full_text` 只收 `w:t` → 动作侧看到的是「一行编号」→
被当成编号行、`equations_seen=0`，公式段整个漏掉。

修：`_equation_para_context` 的角色判定文本 = `m:t` 正文 + `w:t`（与 analyzer 一致）。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import normalize_equation_paragraphs

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')
_SECT = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
         '<w:pgMar w:left="1800" w:right="1800"/></w:sectPr>')

# 行间公式（m:oMathPara）+ 行尾编号（w:t 里只有编号，公式正文在 m:t）
_OMML_WITH_NUMBER = (
    '<w:p><m:oMathPara><m:oMath><m:r><m:t>E=mc</m:t></m:r>'
    '<m:sSup><m:e><m:r><m:t>c</m:t></m:r></m:e>'
    '<m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>'
    '</m:oMath></m:oMathPara>'
    '<w:r><w:t>(1)</w:t></w:r></w:p>')


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}{_SECT}</w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def test_omml_equation_with_number_is_seen(tmp_path):
    """公式正文在 m:t、w:t 只有编号 → 动作仍必须认成公式段（否则整段漏处理）。"""
    path = _mk(tmp_path, "a.docx", _OMML_WITH_NUMBER)
    res = normalize_equation_paragraphs(path, {})
    assert res["equations_seen"] == 1, res
    # 认出来还不够：编号必须被制表位顶到右缘（layout 真的跑了）
    assert res["tab_stops_fixed"] >= 1 and res["lead_tabs"] >= 1, res
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    ppr = root.find(f".//{_W}pPr")
    tabs = ppr.find(f"{_W}tabs") if ppr is not None else None
    assert tabs is not None and len(tabs) >= 1, "缺制表位"


def test_plain_text_equation_still_seen(tmp_path):
    """纯文本公式（无 OMML）：口径不能被改坏。"""
    body = ('<w:p><w:r><w:t>y = ax + b</w:t></w:r>'
            '<w:r><w:t>(2)</w:t></w:r></w:p>')
    path = _mk(tmp_path, "b.docx", body)
    res = normalize_equation_paragraphs(path, {})
    assert res["equations_seen"] == 1, res


def test_prose_paragraph_not_mistaken_for_equation(tmp_path):
    """正文里的 `(1)(2)(3)` 列举**不能**被当成公式段。"""
    body = ('<w:p><w:r><w:t>本文贡献：(1) 提出方法；(2) 给出实验；(3) 开源代码。</w:t>'
            '</w:r></w:p>')
    path = _mk(tmp_path, "c.docx", body)
    res = normalize_equation_paragraphs(path, {})
    assert res["equations_seen"] == 0, res
