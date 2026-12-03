"""T34 — Phase 2 复杂对象分析：脚注/尾注引用完整性、修订批注检测、书签配对（§7.2 / §11）。"""

import zipfile

from earlyz.ir.complex_objects import (
    analyze_complex_objects,
    complex_object_gate_errors,
    complex_object_gate_warnings,
)

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{NS}}}"


def _mk_docx(path: str, document_xml: str, extra_parts: dict | None = None) -> str:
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
        z.writestr("word/styles.xml",
                   '<?xml version="1.0"?><w:styles xmlns:w="' + NS + '"></w:styles>')
        for name, data in (extra_parts or {}).items():
            z.writestr(name, data)
    return path


def _p(text: str, extra: str = "") -> str:
    return f"<w:p>{extra}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _doc(paras: list[str]) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{NS}"><w:body>{"".join(paras)}</w:body></w:document>')


# ══════════ 脚注 ══════════

FOOTNOTES_OK = ('<?xml version="1.0"?>'
                f'<w:footnotes xmlns:w="{NS}">'
                '<w:footnote w:type="separator" w:id="-1"/><w:footnote w:type="continuationSeparator" w:id="0"/>'
                '<w:footnote w:id="2"><w:p><w:r><w:t>这是脚注内容</w:t></w:r></w:p></w:footnote>'
                '</w:footnotes>')

FOOTNOTES_MISSING = ('<?xml version="1.0"?>'
                     f'<w:footnotes xmlns:w="{NS}">'
                     '<w:footnote w:type="separator" w:id="-1"/>'
                     '</w:footnotes>')


def test_footnote_ok(tmp_path):
    doc = tmp_path / "f.docx"
    doc_xml = _doc([_p("正文文字",
                       '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                       '<w:footnoteReference w:id="2"/></w:r>')])
    _mk_docx(str(doc), doc_xml, {"word/footnotes.xml": FOOTNOTES_OK})

    info = analyze_complex_objects(str(doc))
    assert info["footnotes"]["part_exists"] is True
    assert info["footnotes"]["refs"] == 1
    assert info["footnotes"]["missing_refs"] == []
    assert info["issues"] == []
    assert complex_object_gate_errors(str(doc)) == []


def test_footnote_missing_ref_is_hard_error(tmp_path):
    doc = tmp_path / "f2.docx"
    doc_xml = _doc([_p("正文",
                       '<w:r><w:footnoteReference w:id="7"/></w:r>')])
    _mk_docx(str(doc), doc_xml, {"word/footnotes.xml": FOOTNOTES_MISSING})

    info = analyze_complex_objects(str(doc))
    assert info["footnotes"]["missing_refs"] == [7]
    errs = complex_object_gate_errors(str(doc))
    assert len(errs) == 1 and "footnote" in errs[0]


def test_endnote_missing_ref(tmp_path):
    doc = tmp_path / "e.docx"
    doc_xml = _doc([_p("尾注", '<w:r><w:endnoteReference w:id="3"/></w:r>')])
    endnotes = ('<?xml version="1.0"?>'
                f'<w:endnotes xmlns:w="{NS}"><w:endnote w:type="separator" w:id="-1"/></w:endnotes>')
    _mk_docx(str(doc), doc_xml, {"word/endnotes.xml": endnotes})

    errs = complex_object_gate_errors(str(doc))
    assert len(errs) == 1 and "endnote" in errs[0]


# ══════════ 修订与批注 ══════════

def test_tracked_changes_warning(tmp_path):
    doc = tmp_path / "rev.docx"
    doc_xml = _doc([
        '<w:p><w:r><w:t>原文</w:t></w:r>'
        '<w:r><w:del w:id="1" w:author="a" w:date="2026-08-13T00:00:00Z"><w:delText>删除的文字</w:delText></w:del></w:r>'
        '<w:r><w:ins w:id="2" w:author="a" w:date="2026-08-13T00:00:00Z"><w:t>新增文字</w:t></w:ins></w:r></w:p>',
    ])
    _mk_docx(str(doc), doc_xml)

    info = analyze_complex_objects(str(doc))
    assert info["revisions"]["has_tracked_changes"] is True
    assert info["revisions"]["tracked_changes"] == 2
    warn = complex_object_gate_warnings(str(doc))
    assert any("tracked changes" in w for w in warn)
    # 修订不阻断交付
    assert complex_object_gate_errors(str(doc)) == []


def test_comment_warning(tmp_path):
    doc = tmp_path / "com.docx"
    doc_xml = _doc([_p("带批注", '<w:r><w:commentReference w:id="0"/></w:r>')])
    _mk_docx(str(doc), doc_xml)

    info = analyze_complex_objects(str(doc))
    assert info["comments"]["has_comments"] is True
    warn = complex_object_gate_warnings(str(doc))
    assert any("comment" in w for w in warn)


# ══════════ 书签 ══════════

def test_bookmark_pair_ok_and_broken(tmp_path):
    doc = tmp_path / "bk.docx"
    ok = ('<w:bookmarkStart w:id="1" w:name="bm1"/>'
          '<w:r><w:t>内容</w:t></w:r>'
          '<w:bookmarkEnd w:id="1"/>')
    broken = ('<w:bookmarkStart w:id="2" w:name="bm_broken"/>'
              '<w:r><w:t>未闭合</w:t></w:r>')
    doc_xml = _doc([f"<w:p>{ok}</w:p>", f"<w:p>{broken}</w:p>"])
    _mk_docx(str(doc), doc_xml)

    info = analyze_complex_objects(str(doc))
    assert info["bookmarks"]["pairs"] == 2
    assert info["bookmarks"]["broken"] == ["bm_broken"]
    warn = complex_object_gate_warnings(str(doc))
    assert any("bookmark" in w for w in warn)


def test_no_complex_objects(tmp_path):
    doc = tmp_path / "plain.docx"
    _mk_docx(str(doc), _doc([_p("纯文本")]))

    info = analyze_complex_objects(str(doc))
    assert info["issues"] == []
    assert complex_object_gate_errors(str(doc)) == []
    assert complex_object_gate_warnings(str(doc)) == []
