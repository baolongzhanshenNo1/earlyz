"""T33 — explain_format 格式级联调试器（3.2 §8.6 / §4.7）。"""

import zipfile

import pytest

from earlyz.ir.format_cascade import (
    _PROPERTY_ALIASES,
    _resolve_fields,
    explain_paragraph_format,
)


def _mk_docx(path: str, document_xml: str, styles_xml: str) -> str:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", document_xml)
        z.writestr("word/styles.xml", styles_xml)
    return path


STYLES = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault><w:rPr>
      <w:rFonts w:ascii="Calibri" w:eastAsia="宋体"/>
      <w:sz w:val="24"/><w:szCs w:val="24"/>
    </w:rPr></w:rPrDefault>
    <w:pPrDefault><w:pPr>
      <w:spacing w:after="160" w:line="240" w:lineRule="auto"/>
    </w:pPr></w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:styleId="Normal">
    <w:name w:val="正文"/>
    <w:pPr><w:spacing w:after="120" w:line="360" w:lineRule="auto"/></w:pPr>
    <w:rPr><w:sz w:val="21"/><w:szCs w:val="21"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="240" w:after="0"/><w:jc w:val="center"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr>
  </w:style>
</w:styles>'''

DOC = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
  <w:p>
    <w:pPr><w:pStyle w:val="Heading1"/><w:spacing w:before="480" w:line="480" w:lineRule="exact"/></w:pPr>
    <w:r><w:rPr><w:sz w:val="36"/><w:szCs w:val="36"/></w:rPr><w:t>第一章 绪论</w:t></w:r>
  </w:p>
  <w:p>
    <w:pPr><w:pStyle w:val="Normal"/></w:pPr>
    <w:r><w:t>正文段落内容</w:t></w:r>
  </w:p>
</w:body>
</w:document>'''


def test_resolve_fields_alias():
    assert _resolve_fields(["size"]) == ["font_size_pt"]
    assert "font_east_asia" in _resolve_fields(["font"])
    with pytest.raises(ValueError):
        _resolve_fields(["nonsense_prop"])


def test_explain_heading_direct_override(tmp_path):
    doc = tmp_path / "t.docx"
    _mk_docx(str(doc), DOC, STYLES)

    r = explain_paragraph_format(str(doc), paragraph=1, properties=["size", "line_spacing", "jc"])

    # 字号链：direct rPr sz=36 胜 → style Heading1 sz=32 被覆盖 → Normal 21 → docDefaults 24
    size_chain = r["chains"]["font_size_pt"]
    assert [c["level"] for c in size_chain] == ["direct", "style", "style_chain", "doc_defaults"]
    assert size_chain[0]["wins"] is True and size_chain[0]["value"] == 18.0
    assert size_chain[1]["wins"] is False and size_chain[1]["value"] == 16.0
    assert size_chain[1]["note"] == "被上层「direct」覆盖"
    assert r["winner"]["font_size_pt"] == "direct"
    assert r["effective"]["font_size_pt"] == 18.0

    # 行距链：direct pPr line=480 exact 胜
    assert r["winner"]["line"] == "direct"
    assert r["effective"]["line"] == 480

    # 对齐：Heading1 样式链 jc=center（无 direct 覆盖）→ 样式胜
    jc_chain = r["chains"]["jc"]
    assert jc_chain[0]["wins"] is True
    assert jc_chain[0]["value"] == "center"
    assert jc_chain[0]["level"] == "style"
    assert jc_chain[0]["style_id"] == "Heading1"


def test_explain_normal_inherits_doc_defaults(tmp_path):
    doc = tmp_path / "t.docx"
    _mk_docx(str(doc), DOC, STYLES)

    r = explain_paragraph_format(str(doc), paragraph=2, properties=["size"])

    # 第 2 段 Normal：样式 21 → docDefaults 24（无 direct）
    size_chain = r["chains"]["font_size_pt"]
    assert size_chain[0]["level"] == "style"
    assert size_chain[0]["wins"] is True and size_chain[0]["value"] == 10.5
    assert r["effective"]["font_size_pt"] == 10.5
    assert r["p_style_id"] == "Normal"


def test_explain_locate_by_text(tmp_path):
    doc = tmp_path / "t.docx"
    _mk_docx(str(doc), DOC, STYLES)

    r = explain_paragraph_format(str(doc), paragraph="正文段落", properties=["size"])
    assert r["p_index"] == 2
    assert r["p_style_id"] == "Normal"


def test_explain_out_of_range(tmp_path):
    doc = tmp_path / "t.docx"
    _mk_docx(str(doc), DOC, STYLES)

    with pytest.raises(ValueError):
        explain_paragraph_format(str(doc), paragraph=99)


def test_explain_missing_text(tmp_path):
    doc = tmp_path / "t.docx"
    _mk_docx(str(doc), DOC, STYLES)

    with pytest.raises(ValueError):
        explain_paragraph_format(str(doc), paragraph="不存在的文本片段")


def test_style_chain_cycle_guard(tmp_path):
    styles = STYLES.replace(
        '<w:basedOn w:val="Normal"/>',
        '<w:basedOn w:val="Heading1"/>',  # 自环
    )
    doc = tmp_path / "cyc.docx"
    _mk_docx(str(doc), DOC, styles)

    r = explain_paragraph_format(str(doc), paragraph=1, properties=["size"])
    # 循环保护：链不会无限递归
    assert len(r["chains"]["font_size_pt"]) <= 6
    assert r["effective"]["font_size_pt"] == 18.0  # direct 仍胜
