"""Phase 2 — batch_format API 接线：multipart 多文件解析 + 批量端点逻辑。"""

import json
import zipfile
from pathlib import Path

from api.server import parse_multipart, Handler
from earlyz.pipeline.batch import run_batch_format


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
    return path


def _mk_spec_docx(path: str) -> str:
    """规范模板：docDefaults 期望宋体（目标文档无 styles.xml → 默认字体规则触发）。"""
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>规范</w:t></w:r></w:p><w:sectPr/></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="24"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _build_multipart(files: list[tuple[str, bytes]], spec: bytes | None) -> tuple[str, bytes]:
    boundary = "----earlyzbatch123"
    parts = []
    for name, payload in files:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="files"; filename="{name}"\r\n'
            "Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n"
        .encode() + payload + b"\r\n")
    if spec is not None:
        parts.append(
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="spec"; filename="spec.docx"\r\n'
            "Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n"
        .encode() + spec + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class TestParseMultipartMultiFile:
    def test_multiple_files_collected(self, tmp_path):
        d1 = tmp_path / "a.docx"
        _mk_docx(str(d1))
        d2 = tmp_path / "b.docx"
        _mk_docx(str(d2))
        ct, raw = _build_multipart(
            [("a.docx", d1.read_bytes()), ("b.docx", d2.read_bytes())],
            spec=None,
        )
        fields = parse_multipart({"Content-Type": ct}, raw)
        files = fields["files"]
        assert isinstance(files, list) and len(files) == 2
        names = fields["files__filename"]
        assert isinstance(names, list)
        assert names == ["a.docx", "b.docx"]

    def test_single_file_still_scalar(self, tmp_path):
        d1 = tmp_path / "a.docx"
        _mk_docx(str(d1))
        ct, raw = _build_multipart([("a.docx", d1.read_bytes())], spec=None)
        fields = parse_multipart({"Content-Type": ct}, raw)
        assert isinstance(fields["files"], bytes)  # 向后兼容：单文件仍是 bytes

    def test_spec_extracted(self, tmp_path):
        s = tmp_path / "s.docx"
        _mk_spec_docx(str(s))
        d1 = tmp_path / "a.docx"
        _mk_docx(str(d1))
        ct, raw = _build_multipart([("a.docx", d1.read_bytes())], spec=s.read_bytes())
        fields = parse_multipart({"Content-Type": ct}, raw)
        assert isinstance(fields["spec"], bytes)
        assert fields["spec"] == s.read_bytes()


class TestRunBatchMethod:
    def _handler(self):
        h = object.__new__(Handler)
        return h

    def test_run_batch_success(self, tmp_path):
        doc = tmp_path / "d.docx"
        _mk_docx(str(doc))
        spec = tmp_path / "s.docx"
        _mk_spec_docx(str(spec))
        h = self._handler()
        # 用 mock OUTPUT 指向 tmp
        import api.server as server
        old_out = server.OUTPUT
        server.OUTPUT = tmp_path / "out"
        server.OUTPUT.mkdir(exist_ok=True)
        try:
            result = h._run_batch([doc], spec)
        finally:
            server.OUTPUT = old_out
        assert result["success"] is True
        assert result["total"] == 1
        assert result["applied"] == 1
        assert result["items"][0]["output"] is not None
        assert (tmp_path / "out" / result["items"][0]["output"]).exists()

    def test_run_batch_partial_failure(self, tmp_path):
        good = tmp_path / "good.docx"
        _mk_docx(str(good))
        bad = tmp_path / "bad.docx"
        bad.write_bytes(b"not a zip")
        spec = tmp_path / "s.docx"
        _mk_spec_docx(str(spec))
        h = self._handler()
        import api.server as server
        old_out = server.OUTPUT
        server.OUTPUT = tmp_path / "out2"
        server.OUTPUT.mkdir(exist_ok=True)
        try:
            result = h._run_batch([good, bad], spec)
        finally:
            server.OUTPUT = old_out
        assert result["success"] is False  # 有失败
        assert result["applied"] == 1
        assert result["failed"] == 1
        assert result["items"][1]["error"]  # 失败原因可解释

    def test_run_batch_requires_spec(self, tmp_path):
        doc = tmp_path / "d.docx"
        _mk_docx(str(doc))
        h = self._handler()
        result = h._run_batch([doc], None)
        assert result.get("need_spec") is True
