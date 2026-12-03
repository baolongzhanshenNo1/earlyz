# -*- coding: utf-8 -*-
"""inspect_document 公式可见性测试（2026-09-27）。

症状：公式段在 LLM 视图里是空段（OMML 无 w:t、MathType 是 OLE 二进制），
模型无从判断公式是否居中/编号是否右对齐，也没法按段号下指令。
"""
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.agent_loop import inspect_document  # noqa: E402

_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
       'xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml"')
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

_OMATH = ('<m:oMath><m:sSubSup><m:e><m:r><m:t>T</m:t></m:r></m:e>'
          '<m:sub><m:r><m:t>n</m:t></m:r></m:sub>'
          '<m:sup><m:r><m:t>off</m:t></m:r></m:sup></m:sSubSup></m:oMath>')
_OLE = ('<w:r><w:object><v:shape id="s1" style="width:120pt"/>'
        '<o:OLEObject ProgID="Equation.DSMT4" ShapeID="s1" r:id="rId1"/></w:object></w:r>')


def _mk(path: Path):
    doc = (_DECL + f'<w:document {_NS}><w:body>'
           f'<w:p><w:r><w:t>正文一段。</w:t></w:r></w:p>'
           f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{_OMATH}</w:p>'
           f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{_OLE}</w:p>'
           f'<w:p><w:r><w:t>(1.1)</w:t></w:r></w:p>'
           f'<w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   _DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   _DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '</Relationships>')
        z.writestr("word/document.xml", doc)


def test_inspect_document_exposes_equations(tmp_path):
    p = tmp_path / "eq.docx"
    _mk(p)
    res = inspect_document(p)
    assert "error" not in res, res
    eqs = res.get("equations")
    assert eqs and len(eqs) == 2, eqs
    omml, ole = eqs
    assert omml["kind"] == "omml", omml
    assert "{T}_{n}^{off}" in (omml["latex"] or ""), omml   # 公式内容对模型可见
    assert ole["kind"] == "ole", ole
    assert ole["latex"] is None and ole["progid"] == "Equation.DSMT4", ole  # OLE 只能按段号定位
    assert all(isinstance(e["para_index"], int) for e in eqs), eqs
    assert "equations" in res.get("note", ""), "note 必须告诉模型怎么用 equations"


def test_inspect_document_no_equations(tmp_path):
    p = tmp_path / "plain.docx"
    doc = (_DECL + f'<w:document {_NS}><w:body>'
           f'<w:p><w:r><w:t>只有正文。</w:t></w:r></w:p><w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", _DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", doc)
    res = inspect_document(p)
    assert res.get("equations") == [], res.get("equations")
