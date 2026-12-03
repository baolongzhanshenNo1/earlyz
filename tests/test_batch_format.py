"""Phase 2 — batch_format：多文档批量排版（企业场景）。"""

import json
import zipfile

import pytest

from earlyz.pipeline.batch import run_batch_format, BatchResult


def _mk_docx(path: str, body_text: str = "正文内容") -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        f'<w:p><w:r><w:t>{body_text}</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml",
                   '<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"></w:styles>')
    return path


def _mk_spec(tmp_path) -> str:
    spec = {
        "name": "批量规范", "domain": "thesis",
        "rules": [
            {"rule_id": "rule:body.jc",
             "selector": {"semantic_role": "body"},
             "expected": {"jc": "both"},
             "severity": "error", "auto_fix": True,
             "provenance": {"source": "user_confirmed", "detail": "规范"},
             "confidence": 1.0},
        ],
    }
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return str(p)


class TestBatchFormat:
    def test_batch_all_success(self, tmp_path):
        docs = [tmp_path / f"d{i}.docx" for i in range(3)]
        for d in docs:
            _mk_docx(str(d))
        spec = _mk_spec(tmp_path)
        work = tmp_path / "batch"

        res = run_batch_format([str(d) for d in docs], "built_in_spec", spec,
                               domain="thesis", workdir=str(work))
        assert res.total == 3
        assert res.applied == 3
        assert res.failed == 0
        # 每个产物可再分析
        for item in res.items:
            assert item.output_path and zipfile.is_zipfile(item.output_path)
            assert item.validation_level == "LEVEL_C_STATIC_ONLY"
            assert item.plan_actions >= 1

    def test_batch_single_failure_does_not_block(self, tmp_path):
        """单文档失败不阻断其他文档（企业批量关键语义）。"""
        good = tmp_path / "good.docx"
        _mk_docx(str(good))
        bad = tmp_path / "bad.docx"
        bad.write_bytes(b"this is not a zip file at all")
        spec = _mk_spec(tmp_path)
        work = tmp_path / "batch"

        res = run_batch_format([str(good), str(bad)], "built_in_spec", spec,
                               domain="thesis", workdir=str(work))
        assert res.total == 2
        assert res.applied == 1
        assert res.failed == 1
        failed_item = res.items[1]
        assert failed_item.status == "failed"
        assert failed_item.error  # 错误信息可解释

    def test_report_json_written(self, tmp_path):
        docs = [tmp_path / "d1.docx", tmp_path / "d2.docx"]
        for d in docs:
            _mk_docx(str(d))
        spec = _mk_spec(tmp_path)
        work = tmp_path / "batch"

        res = run_batch_format([str(d) for d in docs], "built_in_spec", spec,
                               domain="thesis", workdir=str(work))
        assert res.report_path and __import__("pathlib").Path(res.report_path).exists()
        report = json.loads(__import__("pathlib").Path(res.report_path).read_text(encoding="utf-8"))
        assert report["total"] == 2
        assert report["applied"] == 2
        assert len(report["items"]) == 2
        assert "output_path" in report["items"][0]
        assert "validation_level" in report["items"][0]

    def test_empty_input_rejected(self, tmp_path):
        spec = _mk_spec(tmp_path)
        with pytest.raises(ValueError):
            run_batch_format([], "built_in_spec", spec, domain="thesis",
                             workdir=str(tmp_path / "batch"))

    def test_same_doc_twice_produces_two_outputs(self, tmp_path):
        """同一文档在批次中出现两次 → 独立产物（无覆盖）。"""
        doc = tmp_path / "d.docx"
        _mk_docx(str(doc))
        spec = _mk_spec(tmp_path)
        work = tmp_path / "batch"

        res = run_batch_format([str(doc), str(doc)], "built_in_spec", spec,
                               domain="thesis", workdir=str(work))
        assert res.total == 2
        assert res.items[0].output_path != res.items[1].output_path
