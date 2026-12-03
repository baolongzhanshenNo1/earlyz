"""回归（2026-10-08 真机事故）：/api/download/<名> 必须回写完整响应体。

根因：提交 1b05788 重排下载端点时丢掉 _handle_download 尾部的
``self.wfile.write(data)``——响应头正常（含 Content-Length），正文 0 字节，
浏览器显示「无法完成下载」（客户端 IncompleteRead）。对照 _handle_download_package
（zip 打包）有 write、工作正常。

本测试起真实 HTTP 服务（ThreadingHTTPServer + api.server.Handler）走端到端：
GET /api/download/<中文名文件>，断言响应体长度 == Content-Length 且与磁盘字节一致。
丢掉 write 的版本在本测试必红（IncompleteRead / 断言失败）。
"""
from __future__ import annotations

import threading
import urllib.parse
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from io import BytesIO

import api.server as server_mod
from api.server import Handler

DOCX_BYTES = b"PK\x03\x04fake-docx-payload-\xe6\xb5\x8b\xe8\xaf\x95-1008"
PDF_BYTES = b"%PDF-1.4 fake-pdf-payload"


def _serve(monkeypatch, tmp_path):
    """起一次性 HTTP 服务：OUTPUT→tmp_path，UPLOADS→不存在的子目录（隔离）。"""
    monkeypatch.setattr(server_mod, "OUTPUT", tmp_path)
    monkeypatch.setattr(server_mod, "UPLOADS", tmp_path / "_no_uploads")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def test_download_endpoint_writes_full_body(tmp_path, monkeypatch):
    name = "回归产物-1008-000000.docx"
    (tmp_path / name).write_bytes(DOCX_BYTES)

    httpd = _serve(monkeypatch, tmp_path)
    try:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}/api/download/{urllib.parse.quote(name)}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            assert resp.status == 200
            content_length = resp.headers.get("Content-Length")
            body = resp.read()
        assert content_length is not None, "下载响应必须带 Content-Length"
        assert int(content_length) == len(DOCX_BYTES)
        assert body == DOCX_BYTES, (
            f"响应体不完整：期望 {len(DOCX_BYTES)} 字节，实收 {len(body)} 字节"
            "（_handle_download 丢了 wfile.write(data) 时会 0 字节断连）"
        )
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_download_package_endpoint_includes_both_formats(tmp_path, monkeypatch):
    """打包端点对照：Word+PDF 同主名 → zip 含两份（写路径的另一形态）。"""
    stem = "回归产物-1008-000000"
    (tmp_path / f"{stem}.docx").write_bytes(DOCX_BYTES)
    (tmp_path / f"{stem}.pdf").write_bytes(PDF_BYTES)

    httpd = _serve(monkeypatch, tmp_path)
    try:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}/api/download-package/{urllib.parse.quote(stem + '.docx')}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            assert resp.status == 200
            payload = resp.read()
        with zipfile.ZipFile(BytesIO(payload)) as z:
            names = set(z.namelist())
            assert z.read(f"{stem}.docx") == DOCX_BYTES
            assert z.read(f"{stem}.pdf") == PDF_BYTES
        assert names == {f"{stem}.docx", f"{stem}.pdf"}
    finally:
        httpd.shutdown()
        httpd.server_close()
