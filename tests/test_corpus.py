"""T35 — 基准库 runner：种子异常样本 + manifest 预期比对（Phase 2 验收基建）。"""

import zipfile

from earlyz.corpus.corpus import run_corpus_check

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{NS}}}"


def _mk_docx(path, document_xml, extra_parts=None, include_styles=True):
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
        if include_styles:
            z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles xmlns:w="{NS}"></w:styles>')
        for name, data in (extra_parts or {}).items():
            z.writestr(name, data)
    return path


def _doc(paras):
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{NS}"><w:body>{"".join(paras)}</w:body></w:document>')


def _p(text, extra=""):
    return f"<w:p>{extra}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _seed_corpus(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()

    # 1. 正常文档 → pass
    _mk_docx(str(d / "ok_plain.docx"), _doc([_p("第一章 绪论"), _p("正文内容")]))

    # 2. 脚注引用缺失 → fail (footnote)
    _mk_docx(
        str(d / "fn_missing.docx"),
        _doc([_p("带脚注", '<w:r><w:footnoteReference w:id="9"/></w:r>')]),
        extra_parts={"word/footnotes.xml": (
            '<?xml version="1.0"?>'
            f'<w:footnotes xmlns:w="{NS}"><w:footnote w:type="separator" w:id="-1"/></w:footnotes>'
        )},
    )

    # 3. 修订标记 → pass（警告不阻断）
    _mk_docx(str(d / "tracked_rev.docx"), _doc([
        '<w:p><w:r><w:t>原文</w:t></w:r>'
        '<w:r><w:ins w:id="1" w:author="a" w:date="2026-08-13T00:00:00Z"><w:t>新增</w:t></w:ins></w:r></w:p>',
    ]))

    # 4. 书签未闭合 → pass（警告不阻断）
    _mk_docx(str(d / "broken_bookmark.docx"), _doc([
        '<w:p><w:bookmarkStart w:id="1" w:name="bm"/><w:r><w:t>内容</w:t></w:r></w:p>',
    ]))

    # 5. 缺 styles.xml → fail (package)
    _mk_docx(str(d / "missing_styles.docx"), _doc([_p("无样式表")]), include_styles=False)

    # 6. 重复 docPr → fail (duplicate docPr)
    _mk_docx(str(d / "dup_docpr.docx"),
             _doc(['<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
                   '<wp:docPr id="7"/></wp:inline></w:drawing></w:r></w:p>',
                   '<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
                   '<wp:docPr id="7"/></wp:inline></w:drawing></w:r></w:p>']))

    manifest = {
        "schema_version": "3.2",
        "docs": [
            {"file": "ok_plain.docx", "expect": "pass"},
            {"file": "fn_missing.docx", "expect": "fail", "expected_issue": "footnote"},
            {"file": "tracked_rev.docx", "expect": "pass"},
            {"file": "broken_bookmark.docx", "expect": "pass"},
            {"file": "missing_styles.docx", "expect": "fail", "expected_issue": "missing required part"},
            {"file": "dup_docpr.docx", "expect": "fail", "expected_issue": "docPr"},
        ],
    }
    import json
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def test_corpus_check_seed(tmp_path):
    d = _seed_corpus(tmp_path)
    report = run_corpus_check(d)

    assert report.total == 6
    assert report.passed == 3
    assert report.failed == 3
    assert report.unexpected == 0  # 全部与 manifest 预期一致

    by_file = {r.file: r for r in report.docs}
    assert by_file["ok_plain.docx"].status == "pass"
    assert by_file["fn_missing.docx"].status == "fail"
    assert any("footnote" in i for i in by_file["fn_missing.docx"].issues)
    assert by_file["missing_styles.docx"].status == "fail"
    assert by_file["dup_docpr.docx"].status == "fail"
    # 失败样本必须有结构化原因（不静默）
    for f in ["fn_missing.docx", "missing_styles.docx", "dup_docpr.docx"]:
        assert by_file[f].issues, f"{f} 失败但无原因"


def test_corpus_check_manifest_mismatch(tmp_path):
    d = _seed_corpus(tmp_path)
    import json
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    manifest["docs"][0]["expect"] = "fail"  # 人为把 ok_plain 标为 fail
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    report = run_corpus_check(d)
    assert report.unexpected >= 1


def test_corpus_check_without_manifest(tmp_path):
    d = tmp_path / "corpus2"
    d.mkdir()
    _mk_docx(str(d / "a.docx"), _doc([_p("文本")]))
    report = run_corpus_check(d)
    assert report.total == 1
    assert report.passed == 1
    assert report.unexpected == 0
