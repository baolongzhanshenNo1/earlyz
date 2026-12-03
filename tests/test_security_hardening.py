"""安全审查（2026-10-01）回归：本地引擎来源闸门、KEY 外发、PowerShell 注入、路径越界。

起真 server 子进程测 HTTP 层（与 test_template_save_api 同一方式），其余单元测。
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT))

from host import origin_guard as og  # noqa: E402
from tests._auth_harness import AUTH_HEADERS, AuthMock, free_port, spawn_engine, wait_ready  # noqa: E402


class _H(dict):
    """大小写不敏感 headers（与 http.server 的 Message.get 行为一致）。"""

    def get(self, k, d=None):
        for kk, v in self.items():
            if kk.lower() == k.lower():
                return v
        return d


# ── origin_guard 单元 ──────────────────────────────────────────────

@pytest.mark.parametrize("headers,method,path,ok", [
    ({"Host": "127.0.0.1:8765", "Origin": "http://tauri.localhost"}, "POST", "/api/llm-config", True),
    ({"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:1421"}, "POST", "/api/agent", True),
    ({"Host": "127.0.0.1:8765"}, "POST", "/api/llm-config", True),            # 非浏览器客户端
    ({"Host": "127.0.0.1:8765", "Origin": "https://evil.example"}, "POST", "/api/llm-test", False),
    ({"Host": "127.0.0.1:8765", "Origin": "null"}, "POST", "/api/llm-config", False),
    ({"Host": "evil.example:8765"}, "GET", "/api/llm-config", False),          # DNS rebinding
    ({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"}, "GET", "/api/templates/delete/x", False),
    ({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"}, "GET", "/api/render-pages?doc=a", False),
    ({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"}, "GET", "/api/render-page/0123456789abcdef/1", True),
    ({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"},
     "GET", "/api/download/a.docx", True),
    ({"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"},
     "GET", "/api/download/a.docx", False),
    ({"Host": "localhost:8765", "Sec-Fetch-Site": "none"}, "GET", "/api/download/a.docx", True),
])
def test_origin_guard_matrix(headers, method, path, ok):
    assert (og.reject_reason(method, path, _H(headers), 8765) is None) is ok


def test_content_length_cap():
    assert og.parse_content_length("10") == 10
    assert og.parse_content_length(None) == 0
    assert og.parse_content_length("-1") is None
    assert og.parse_content_length("abc") is None
    assert og.parse_content_length(str(og.MAX_BODY_BYTES + 1)) is None


# ── 已存 KEY 不外发（C1）────────────────────────────────────────────

def test_stored_key_only_for_same_base_url(monkeypatch):
    import config_store
    monkeypatch.setattr(config_store, "get_active_config",
                        lambda: {"api_key": "sk-stored", "base_url": "https://api.deepseek.com/v1"})
    assert config_store.stored_key_for("https://api.deepseek.com/v1/") == "sk-stored"
    assert config_store.stored_key_for("HTTPS://API.DEEPSEEK.COM/v1") == "sk-stored"
    assert config_store.stored_key_for("https://evil.example/v1") == ""
    assert config_store.stored_key_for("") == ""


def test_fetch_models_never_sends_stored_key_to_foreign_host(monkeypatch):
    import config_store
    import llm_client
    monkeypatch.setattr(config_store, "get_active_config",
                        lambda: {"api_key": "sk-stored", "base_url": "https://api.deepseek.com/v1"})
    sent = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: sent.append(a) or (_ for _ in ()).throw(OSError()))
    r = llm_client.fetch_models_for({"base_url": "https://evil.example/v1"})
    assert r["ok"] is False and not sent


# ── PowerShell 单引号注入（H1）────────────────────────────────────────

def test_render_with_word_escapes_single_quote(monkeypatch, tmp_path):
    from earlyz.validation import renderers
    doc = tmp_path / "x';Start-Process calc;'.docx"
    doc.write_bytes(b"PK")
    seen = {}
    monkeypatch.setattr(renderers, "word_render_available", lambda: True)

    def fake_ps(script, timeout):
        seen["s"] = script
        raise renderers.RenderFailedError("stop")
    monkeypatch.setattr(renderers, "_run_powershell", fake_ps)
    with pytest.raises(Exception):
        renderers.render_with_word(doc)
    line = next(l for l in seen["s"].splitlines() if "Documents.Open(" in l)
    inner = line.split("Open('", 1)[1].rsplit("', $false", 1)[0]
    # 去掉成对的 '' 后不应残留裸单引号 → 整个路径仍在一个字符串字面量里
    assert "'" not in inner.replace("''", "")
    assert "x'';Start-Process calc;''.docx" in inner


# ── LaTeX \input 越界（M4）────────────────────────────────────────────

def test_latex_input_cannot_escape_project_root(tmp_path):
    from earlyz.latex.project import open_project, select_main
    secret = tmp_path / "secret.tex"
    secret.write_text("\\title{TOPSECRET}", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.tex").write_text(
        "\\documentclass{article}\n"
        f"\\input{{{secret.as_posix()}}}\n\\input{{../secret}}\n"
        "\\begin{document}x\\end{document}\n",
        encoding="utf-8")
    ana = select_main(open_project(proj, tmp_path / "wd"))
    dumped = json.dumps(ana.to_dict(), ensure_ascii=False, default=str)
    assert "TOPSECRET" not in dumped
    assert not any("secret" in x for x in ana.included)
    assert {m["name"] for m in ana.missing if m["kind"] == "tex"} >= {"../secret"}


# ── HTTP 层：真 server ────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    # R1（2026-10-13）：引擎带测试密钥 + 签名 auth mock——受闸门保护的端点
    # 在本文件内的请求需携带 AUTH_HEADERS（见 tests/_auth_harness.py）
    mock = AuthMock().start()
    port = free_port()
    data = tmp_path_factory.mktemp("engine-data")
    proc = spawn_engine(port, data, f"http://127.0.0.1:{mock.port}")
    try:
        wait_ready(port, proc, timeout=30)
    except RuntimeError as exc:
        proc.kill()
        mock.stop()
        pytest.fail(f"engine did not start: {exc}")
    try:
        yield port, data
    finally:
        proc.kill()
        proc.wait(timeout=10)
        mock.stop()


def _req(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


def test_http_foreign_origin_rejected_and_no_wildcard_cors(engine):
    port, _ = engine
    st, h, _ = _req(port, "POST", "/api/llm-config",
                    {"Origin": "https://evil.example", "Content-Type": "text/plain"},
                    json.dumps({"base_url": "https://evil.example"}))
    assert st == 403
    st, h, _ = _req(port, "GET", "/api/llm-providers", {"Origin": "http://tauri.localhost"})
    assert st == 200 and h.get("Access-Control-Allow-Origin") == "http://tauri.localhost"
    st, h, _ = _req(port, "GET", "/api/llm-providers")
    assert "Access-Control-Allow-Origin" not in h


def test_http_rebinding_host_rejected(engine):
    port, _ = engine
    st, _, _ = _req(port, "GET", "/api/llm-config", {"Host": f"evil.example:{port}"})
    assert st == 403


def test_http_render_pages_rejects_path_outside_data_dir(engine, tmp_path):
    port, _ = engine
    outside = tmp_path / "salary.docx"
    outside.write_bytes(b"PK")
    from urllib.parse import quote
    st, _, body = _req(port, "GET", "/api/render-pages?doc=" + quote(str(outside)))
    assert st == 400 and json.loads(body)["success"] is False


def test_http_template_delete_requires_post(engine):
    port, _ = engine
    st, _, _ = _req(port, "GET", "/api/templates/delete/nope")
    assert st == 404
    st, _, body = _req(port, "POST", "/api/templates/delete/nope",
                       {"Content-Length": "0", **AUTH_HEADERS})
    assert st == 200 and json.loads(body)["success"] is False


def test_http_oversized_body_rejected_before_read(engine):
    port, _ = engine
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(f"POST /api/llm-test HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
              f"Content-Length: {og.MAX_BODY_BYTES + 1}\r\n\r\n".encode())
    resp = s.recv(200).decode("latin-1")
    s.close()
    assert " 413 " in resp.split("\r\n", 1)[0]

@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_http_llm_config_ciphertext_error_is_json_and_recoverable(engine):
    port, data = engine
    key = "fixture-http-byok-7890"
    headers = {"Content-Type": "application/json", "Origin": "http://tauri.localhost", **AUTH_HEADERS}
    st, _, body = _req(port, "POST", "/api/llm-config", headers,
                       json.dumps({"api_key": key, "model": "fixture-model"}))
    assert st == 200 and key.encode() not in body
    settings = data / "config" / "settings.json"
    assert key not in settings.read_text(encoding="utf-8")
    encrypted_file = data / "config" / ".secure" / "llm_api_key.dat"
    encrypted = bytearray(encrypted_file.read_bytes())
    encrypted[len(encrypted) // 2] ^= 0xFF
    encrypted_file.write_bytes(encrypted)
    st, response_headers, body = _req(port, "GET", "/api/llm-config", headers)
    assert st == 500
    assert response_headers.get("Access-Control-Allow-Origin") == "http://tauri.localhost"
    assert json.loads(body)["error"]
    assert key.encode() not in body and b"Traceback" not in body
    assert encrypted_file.read_bytes() == bytes(encrypted)
    st, _, _ = _req(port, "POST", "/api/llm-config", headers,
                    json.dumps({"api_key": "fixture-recovered-7890"}))
    assert st == 200
    st, _, body = _req(port, "GET", "/api/llm-config", headers)
    assert st == 200 and json.loads(body)["has_key"] is True
    st, _, body = _req(port, "POST", "/api/llm-config", headers, json.dumps({"api_key": ""}))
    assert st == 200 and json.loads(body)["config"]["has_key"] is False
    assert not encrypted_file.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_http_empty_ciphertext_is_an_explicit_error(engine):
    port, data = engine
    encrypted_file = data / "config" / ".secure" / "llm_api_key.dat"
    encrypted_file.parent.mkdir(parents=True, exist_ok=True)
    encrypted_file.write_bytes(b"")
    try:
        st, _, body = _req(port, "GET", "/api/llm-config", dict(AUTH_HEADERS))
        assert st == 500 and json.loads(body)["error"]
        assert encrypted_file.exists() and encrypted_file.read_bytes() == b""
    finally:
        encrypted_file.unlink(missing_ok=True)

