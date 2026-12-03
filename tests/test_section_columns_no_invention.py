"""分栏动作不得发明模板里没有的版式。

线上事故：一份单节、单栏、A4 的期刊模板，排版产物变成「Letter 纸 + 单栏首页 +
双栏正文」两节，并带 5 个行内 MathType 对象 —— Word 双击打开直接闪退。
用户实测隔离结论：去掉公式对象不闪退、去掉那处多余分节不闪退，
**只有「自造的双栏分节 + 行内 OLE」同时存在才闪退**。

规则：模板 body_cols / front_cols 都是单栏时，apply_section_columns 必须不动节结构。
"""
from pathlib import Path

import pytest
from docx import Document


def _make_docx(path: Path) -> None:
    doc = Document()
    doc.add_paragraph("标题")
    for i in range(6):
        doc.add_paragraph(f"第 {i} 段正文内容，用来占位。" * 3)
    doc.save(str(path))


def _section_count(path: Path) -> int:
    import zipfile

    from lxml import etree

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return len(list(root.iter(f"{W}sectPr")))


def test_single_column_spec_keeps_single_section(tmp_path):
    from earlyz.actions.new_actions import apply_section_columns

    doc = tmp_path / "single.docx"
    _make_docx(doc)
    before = _section_count(doc)

    res = apply_section_columns(doc, {
        "body_cols": {"cols_num": 1, "cols_space": 425},
        "front_cols": {"cols_num": 1, "cols_space": 425},
    })

    assert _section_count(doc) == before, (
        "模板前后都是单栏时不得插入分节符——曾经因此造出「单栏首页+双栏正文」，"
        "配合行内 OLE 对象导致 Word 打开即闪退"
    )
    assert not res.get("inserted"), res

    import zipfile

    from lxml import etree

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(doc) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for cols in root.iter(f"{W}cols"):
        num = cols.get(f"{W}num")
        assert num in (None, "1"), f"不该出现多栏定义：cols num={num}"
