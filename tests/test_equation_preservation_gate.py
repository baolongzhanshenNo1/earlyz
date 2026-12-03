# -*- coding: utf-8 -*-
"""公式/上标保全门测试（2026-09-27）。

必须拦下的真机事故：模板 extras 回放把作者语义（w:vertAlign）清空 →
真论文 139 处引用上标 + 作者角标 139→0；MathType OLE 被改动；OMML 被改动。
允许：上标/下标**增加**（LaTeX 归一动作会新增）。
"""
from __future__ import annotations

import zipfile

from earlyz.validation.delivery import _equation_preservation_errors

_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_MNS = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_VNS = 'xmlns:v="urn:schemas-microsoft-com:vml"'
_OLE = ('<w:object><v:shape id="s1" style="width:120pt;height:18pt"/></w:object>')


def _mk(tmp_path, name, *, sups=0, subs=0, ole_bytes=b"OLE-PAYLOAD-1", math=None, object_xml=None):
    runs = "".join(f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>{i})</w:t></w:r>'
                   for i in range(sups))
    runs += "".join(f'<w:r><w:rPr><w:vertAlign w:val="subscript"/></w:rPr><w:t>n</w:t></w:r>'
                    for _ in range(subs))
    body = runs + (math or "") + (object_xml or "")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_WNS} {_MNS} {_RNS} {_VNS}><w:body><w:p>{body}</w:p>'
           f'<w:sectPr/></w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        if ole_bytes is not None:
            z.writestr("word/embeddings/oleObject1.bin", ole_bytes)
    return path


def test_gate_catches_wiped_superscripts(tmp_path):
    """真机事故复现：上标被清空必须硬报错。"""
    src = _mk(tmp_path, "src.docx", sups=139, subs=2)
    out = _mk(tmp_path, "out.docx", sups=0, subs=0)
    errs = _equation_preservation_errors(str(src), str(out))
    assert any("上标被清" in e and "139" in e for e in errs), errs
    assert any("下标被清" in e for e in errs), errs


def test_gate_passes_clean_pair(tmp_path):
    src = _mk(tmp_path, "src2.docx", sups=3, subs=1)
    out = _mk(tmp_path, "out2.docx", sups=3, subs=1)
    assert _equation_preservation_errors(str(src), str(out)) == []


def test_gate_allows_added_superscripts(tmp_path):
    """归一动作会新增上标（`$^{1)}$` → 真上标）——增加不是错误。"""
    src = _mk(tmp_path, "src3.docx", sups=0)
    out = _mk(tmp_path, "out3.docx", sups=9)
    assert _equation_preservation_errors(str(src), str(out)) == []


def test_gate_catches_ole_payload_change(tmp_path):
    src = _mk(tmp_path, "src4.docx", sups=1, ole_bytes=b"PAYLOAD-A")
    out = _mk(tmp_path, "out4.docx", sups=1, ole_bytes=b"PAYLOAD-B")
    errs = _equation_preservation_errors(str(src), str(out))
    assert any("OLE 部件被改动" in e and "changed=" in e for e in errs), errs


def test_gate_catches_ole_part_dropped(tmp_path):
    src = _mk(tmp_path, "src5.docx", sups=1, ole_bytes=b"PAYLOAD-A")
    out = _mk(tmp_path, "out5.docx", sups=1, ole_bytes=None)
    errs = _equation_preservation_errors(str(src), str(out))
    assert any("OLE 部件被改动" in e and "missing=" in e for e in errs), errs


def test_gate_allows_object_resize(tmp_path):
    """外框尺寸变化（120pt→90pt）属媒体缩放，不是篡改，必须放行。

    2026-10-19 期刊事故：439.2pt 的老式 VML 对象塞在 252pt 栏里导致页面溢出，
    修复方式是把它压到栏宽——若这道门把外框变化判成篡改，合法修复就交付不了。
    """
    src = _mk(tmp_path, "src6.docx", sups=1, object_xml=_OLE)
    out = _mk(tmp_path, "out6.docx", sups=1, object_xml=_OLE.replace("120pt", "90pt"))
    errs = _equation_preservation_errors(str(src), str(out))
    assert errs == [], errs


def test_gate_catches_object_content_change(tmp_path):
    """对象内部内容改变（引用的图片关系变了）仍必须硬报错。"""
    src = _mk(tmp_path, "src6b.docx", sups=1, object_xml=_OLE)
    out = _mk(tmp_path, "out6b.docx", sups=1,
              object_xml=_OLE.replace("<v:shape", '<v:imagedata r:id="rIdX"/><v:shape'))
    errs = _equation_preservation_errors(str(src), str(out))
    assert any("w:object 子树不一致" in e for e in errs), errs


def test_gate_catches_omml_change(tmp_path):
    src = _mk(tmp_path, "src7.docx", sups=1, math="<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>")
    out = _mk(tmp_path, "out7.docx", sups=1, math="<m:oMath><m:r><m:t>y</m:t></m:r></m:oMath>")
    errs = _equation_preservation_errors(str(src), str(out))
    assert any("OMML 子树不一致" in e for e in errs), errs


def test_gate_ignores_zip_directory_entries(tmp_path):
    """源包里的 `word/embeddings/` 目录条目不算 OLE 部件。

    2026-10-19 南航模板实测：重打包不写目录项 → 被误判「OLE 部件被改动
    （missing=['word/embeddings/']）」，合法产物交付失败。
    """
    src = _mk(tmp_path, "src8.docx", sups=1, ole_bytes=None)
    out = _mk(tmp_path, "out8.docx", sups=1, ole_bytes=None)
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("word/embeddings/", b"")
    errs = _equation_preservation_errors(str(src), str(out))
    assert errs == [], errs
