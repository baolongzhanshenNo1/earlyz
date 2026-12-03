# -*- coding: utf-8 -*-
"""公式段格式动作测试（2026-09-27）。

真机症状：`equation_display` 段继承正文首行缩进（firstLineChars=200 / 480 twips）
→ 公式整段被右推。本动作只归零段落级缩进，不碰对齐/行距/字体，不进 OLE/oMath 子树。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import normalize_equation_paragraphs, verify_equation_paragraphs

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
       'xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml"')

_IND_BODY = '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
_OLE_PARA = (f'<w:p><w:pPr>{_IND_BODY}<w:jc w:val="center"/></w:pPr>'
             f'<w:r><w:object><v:shape id="s1" style="width:120pt"/>'
             f'<o:OLEObject ProgID="Equation.DSMT4" ShapeID="s1" r:id="rId1"/></w:object></w:r></w:p>')
_MATH_PARA = (f'<w:p><w:pPr>{_IND_BODY}</w:pPr>'
              f'<m:oMathPara><m:oMath><m:r><m:t>x</m:t></m:r></m:oMath></m:oMathPara></w:p>')
_BODY_PARA = f'<w:p><w:pPr>{_IND_BODY}</w:pPr><w:r><w:t>正文段落</w:t></w:r></w:p>'


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}<w:sectPr/></w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def _inds(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    out = []
    for p in root.iter(f"{_W}p"):
        ind = p.find(f"{_W}pPr/{_W}ind")
        out.append({k: ind.get(f"{_W}{k}") for k in ("firstLine", "firstLineChars", "hanging")}
                   if ind is not None else None)
    return out


def test_equation_indent_cleared_body_untouched(tmp_path):
    p = _mk(tmp_path, "a.docx", _OLE_PARA + _MATH_PARA + _BODY_PARA)
    res = normalize_equation_paragraphs(p, {})
    assert res["equations_seen"] == 2, res
    assert res["indent_cleared"] == 2, res
    inds = _inds(p)
    assert inds[0] == {"firstLine": "0", "firstLineChars": "0", "hanging": None}, inds[0]
    assert inds[1] == {"firstLine": "0", "firstLineChars": "0", "hanging": None}, inds[1]
    # 正文段不动（仍是正文缩进）
    assert inds[2] == {"firstLine": "480", "firstLineChars": "200", "hanging": None}, inds[2]
    assert verify_equation_paragraphs(p, {}) is True


def test_equation_idempotent(tmp_path):
    p = _mk(tmp_path, "b.docx", _OLE_PARA)
    normalize_equation_paragraphs(p, {})
    second = normalize_equation_paragraphs(p, {})
    assert second["indent_cleared"] == 0 and second["changed"] is False, second


def test_equation_math_subtree_untouched(tmp_path):
    p = _mk(tmp_path, "c.docx", _MATH_PARA)
    with zipfile.ZipFile(p) as z:
        before = LET.tostring(LET.fromstring(z.read("word/document.xml")).find(f".//{_M}oMathPara"))
    normalize_equation_paragraphs(p, {})
    with zipfile.ZipFile(p) as z:
        after = LET.tostring(LET.fromstring(z.read("word/document.xml")).find(f".//{_M}oMathPara"))
    assert before == after
