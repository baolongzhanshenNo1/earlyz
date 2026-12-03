"""User-template save API: validate DOCX, dedupe by content SHA.

R1（2026-10-13）起该端点要求登录会话：测试经 tests/_auth_harness.py
起签名 auth mock + 带测试密钥的引擎，请求携带 Authorization。
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._auth_harness import AUTH_HEADERS, AuthMock, free_port, spawn_engine, wait_ready  # noqa: E402

SERVER = ROOT / "api" / "server.py"


def _docx_bytes(path: Path) -> bytes:
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>模板</w:t></w:r></w:p></w:body></w:document>",
        )
    return path.read_bytes()


def _multipart_spec(data: bytes, filename: str) -> tuple[bytes, str]:
    boundary = "----earlyz-template-test"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="spec"; filename="{filename}"\r\n'
        "Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("ascii")
    return body, f"multipart/form-data; boundary={boundary}"


def _post_template(
    port: int, data: bytes, filename: str, with_auth: bool = True
) -> tuple[int, dict]:
    body, content_type = _multipart_spec(data, filename)
    headers = {"Content-Type": content_type}
    if with_auth:
        headers.update(AUTH_HEADERS)
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/templates/save",
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_template_save_endpoint_reports_created_then_duplicate(tmp_path):
    mock = AuthMock().start()
    port = free_port()
    process = spawn_engine(port, tmp_path, f"http://127.0.0.1:{mock.port}")
    try:
        wait_ready(port, process)

        data = _docx_bytes(tmp_path / "template.docx")

        # R1：无会话必须被拒（跨用户面关闭——报告 F1）
        anon_status, anon = _post_template(port, data, "匿名.docx", with_auth=False)
        assert anon_status == 401 and anon.get("need_login") is True

        first_status, first = _post_template(port, data, "我的模板.docx")
        dup_status, duplicate = _post_template(port, data, "同内容不同名称.docx")

        assert first_status == 200 and first["success"] is True and first["created"] is True
        assert dup_status == 200 and duplicate["success"] is True and duplicate["created"] is False
        assert first["pack"]["id"] == duplicate["pack"]["id"]
        assert len(list((tmp_path / "packs_user").glob("*.docx"))) == 1
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()
        mock.stop()
