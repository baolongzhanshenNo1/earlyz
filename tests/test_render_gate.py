"""T32 — Word 渲染门禁（3.2 §11 铁律 8/9）：renderers + delivery 集成 + agent 接线。

全部 mock PowerShell/pdf_backend，不依赖真实 Word。
"""

import zipfile
from pathlib import Path
from unittest import mock

import pytest

from earlyz.validation import renderers
from earlyz.validation.delivery import (
    LEVEL_A_WORD_VERIFIED,
    LEVEL_B_FALLBACK_RENDERED,
    LEVEL_C_STATIC_ONLY,
    FAILED,
    validate_delivery,
)
from earlyz.validation.renderers import (
    RendererUnavailableError,
    RenderFailedError,
    render_with_word,
    word_render_available,
    build_word_render_callback,
)


pytestmark = pytest.mark.com


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>hello world</w:t></w:r></w:p></w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "</w:styles>"
    )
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
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


class _FakePage:
    rect = mock.MagicMock(width=595.0, height=842.0)

    def get_image_info(self, hashes=False, xrefs=False):
        return [
            {"bbox": (10.0, 10.0, 200.0, 100.0)},                     # 正常
            {"bbox": (500.0, 800.0, 700.0, 950.0)},                   # 越界（超出页面）
        ]

    def get_text(self, *a, **k):
        return [(10.0, 10.0, 300.0, 50.0, "ok", 0, 0, 0)]


class _FakeDoc:
    page_count = 2

    def __getitem__(self, i):
        return _FakePage()

    def close(self):
        pass


# ══════════ renderers 单元 ══════════

def test_word_render_available_skips_via_env(monkeypatch):
    monkeypatch.setenv("EARLYZ_SKIP_WORD_RENDER", "1")
    assert word_render_available() is False


def test_build_callback_none_when_unavailable(monkeypatch):
    monkeypatch.setenv("EARLYZ_SKIP_WORD_RENDER", "1")
    assert build_word_render_callback() is None


def test_render_with_word_ok(monkeypatch, tmp_path):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    monkeypatch.setattr(renderers, "word_render_available", lambda: True)

    def fake_ps(script, timeout=300):
        # 写入假 PDF
        (src.parent / f"{src.stem}.render.pdf").write_bytes(b"%PDF-1.4 fake")
        return "SECTIONS:18\nOK"

    monkeypatch.setattr(renderers, "_run_powershell", fake_ps)
    # PDFium 后端（pdf_backend.read_pages）：2 页 × 各一张越界图 + 一行正常文本
    from earlyz.validation import pdf_backend

    def fake_read_pages(path, **kw):
        return [
            pdf_backend.PageInfo(
                index=i, width=595.0, height=842.0,
                lines=[(10.0, 10.0, 300.0, 50.0, "ok")],
                images=[(10.0, 10.0, 200.0, 100.0), (500.0, 800.0, 700.0, 950.0)],
            )
            for i in range(2)
        ]

    monkeypatch.setattr(pdf_backend, "read_pages", fake_read_pages)

    info = render_with_word(str(src))
    assert info["renderer"] == "word"
    assert info["pages"] == 2
    assert info["sections"] == 18
    # 两页 × 各一张越界图 = 2
    assert len(info["bbox_overflow"]) == 2
    assert all(o["kind"] == "image" for o in info["bbox_overflow"])


def test_render_with_word_unavailable(monkeypatch, tmp_path):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))
    monkeypatch.setattr(renderers, "word_render_available", lambda: False)
    try:
        render_with_word(str(src))
        raise AssertionError("should raise RendererUnavailableError")
    except RendererUnavailableError:
        pass


def test_render_with_word_ps_failure(monkeypatch, tmp_path):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))
    monkeypatch.setattr(renderers, "word_render_available", lambda: True)

    def fake_ps_fail(script, timeout=300):
        raise RuntimeError("boom")

    monkeypatch.setattr(renderers, "_run_powershell", fake_ps_fail)
    try:
        render_with_word(str(src))
        raise AssertionError("should raise RenderFailedError")
    except RenderFailedError:
        pass


def test_render_with_word_no_pdf(monkeypatch, tmp_path):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))
    monkeypatch.setattr(renderers, "word_render_available", lambda: True)

    def fake_ps(script, timeout=300):
        return "OK"  # 不生成 PDF

    monkeypatch.setattr(renderers, "_run_powershell", fake_ps)
    try:
        render_with_word(str(src))
        raise AssertionError("should raise RenderFailedError")
    except RenderFailedError:
        pass


# ══════════ delivery 集成 ══════════

def test_delivery_unavailable_renderer_degrades_to_level_c(tmp_path, monkeypatch):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    def cb(path):
        raise RendererUnavailableError("no word")

    rep = validate_delivery(str(src), renderer="word_preferred", word_render_callback=cb)
    assert rep.level == LEVEL_C_STATIC_ONLY
    assert rep.passed is True
    assert any("word renderer unavailable" in w for w in rep.warnings)
    assert rep.hard_errors == []
    assert rep.certificate["word_pages"] is None


def test_delivery_word_render_ok_gives_level_a(tmp_path, monkeypatch):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    def cb(path):
        return {"renderer": "word", "pages": 84, "sections": 18, "bbox_overflow": []}

    rep = validate_delivery(str(src), renderer="word_preferred", word_render_callback=cb)
    assert rep.level == LEVEL_A_WORD_VERIFIED
    assert rep.passed is True
    assert rep.certificate["word_pages"] == 84
    assert rep.certificate["word_sections"] == 18
    assert rep.certificate["bbox_overflow"] == 0


def test_delivery_render_failure_is_hard_error(tmp_path, monkeypatch):
    """Word 重试失败 + LibreOffice 兜底也失败 = 硬错误（2026-10-06 方案 B：
    单渲染器失败先重试一次→再 LibreOffice 兜底；双渲染器都失败才是文档损坏证据）。"""
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    def cb(path):
        raise RenderFailedError("word cannot open")

    from earlyz.validation import providers as providers_mod

    def _lo_fail(name, path):
        raise RenderFailedError("libreoffice cannot open")

    # LibreOffice 可得性置真：双渲染器都失败 → 硬拒（而非「无组件降级」）
    monkeypatch.setattr(providers_mod, "render_with_provider", _lo_fail)
    monkeypatch.setattr(providers_mod, "_lo_available", lambda: (True, "test"))

    rep = validate_delivery(str(src), renderer="word_preferred", word_render_callback=cb)
    assert rep.level == FAILED
    assert rep.passed is False
    assert any("render failed" in e for e in rep.hard_errors)


def test_delivery_word_fail_lo_fallback_gives_level_b(tmp_path, monkeypatch):
    """Word 重试仍失败 → LibreOffice 兜底渲染通过 = LEVEL_B 降档交付（方案 B）。"""
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    def cb(path):
        raise RenderFailedError("word cannot open")

    from earlyz.validation import providers as providers_mod

    class _R:
        renderer = "libreoffice"
        pages = 3
        sections = 1
        bbox_overflow = []
        pdf_path = None

    monkeypatch.setattr(providers_mod, "render_with_provider",
                        lambda name, path: _R())

    rep = validate_delivery(str(src), renderer="word_preferred", word_render_callback=cb)
    assert rep.level == LEVEL_B_FALLBACK_RENDERED
    assert rep.passed is True
    assert any("LibreOffice" in w for w in rep.warnings)


def test_delivery_bbox_overflow_is_hard_error(tmp_path, monkeypatch):
    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    def cb(path):
        return {"renderer": "word", "pages": 2, "bbox_overflow": [{"page": 1}]}

    rep = validate_delivery(str(src), renderer="word_preferred", word_render_callback=cb)
    assert rep.level == FAILED
    assert any("bbox overflow" in e for e in rep.hard_errors)


# ══════════ agent 接线 ══════════

def test_compile_format_tool_passes_callback(tmp_path, monkeypatch):
    import api.agent_loop as al

    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    captured = {}

    class _FakeValidation:
        hard_errors: list = []
        warnings: list = []
        content_preserved: bool = True
        certificate: dict = {"renderer_used": "word", "word_pages": 3, "word_sections": 1, "bbox_overflow": 0}

    class _FakeResult:
        validation = _FakeValidation()

        def to_dict(self):
            return {
                "passed": True, "lint_total": 0, "plan_actions": 1,
                "transaction_status": "applied", "validation_level": "LEVEL_A_WORD_VERIFIED",
                "artifacts": {"output_path": str(src), "print_output": None, "journal_path": None},
            }

    def fake_compile(*args, **kwargs):
        captured.update(kwargs)
        return _FakeResult()

    monkeypatch.setattr(
        "earlyz.pipeline.format_compiler.compile_document", fake_compile
    )

    r = al.compile_format_tool(
        Path(str(src)), spec_path="spec.json", spec_kind="built_in_spec", domain="thesis"
    )
    assert "word_render_callback" in captured
    assert r["validation_level"] == "LEVEL_A_WORD_VERIFIED"
    assert r["word_pages"] == 3
    assert r["renderer_used"] == "word"
    assert r["success"] is True


def test_compile_format_tool_no_word_callback_still_compiles(tmp_path, monkeypatch):
    import api.agent_loop as al

    src = tmp_path / "doc.docx"
    _mk_docx(str(src))

    captured = {}

    class _FakeValidation:
        hard_errors: list = []
        warnings: list = []
        content_preserved: bool = True
        certificate: dict = {}

    class _FakeResult:
        validation = _FakeValidation()

        def to_dict(self):
            return {
                "passed": True, "lint_total": 0, "plan_actions": 1,
                "transaction_status": "applied", "validation_level": "LEVEL_C_STATIC_ONLY",
                "artifacts": {"output_path": str(src), "print_output": None, "journal_path": None},
            }

    def fake_compile(*args, **kwargs):
        captured.update(kwargs)
        return _FakeResult()

    monkeypatch.setattr(
        "earlyz.pipeline.format_compiler.compile_document", fake_compile
    )
    monkeypatch.setattr("earlyz.validation.renderers.build_word_render_callback", lambda: None)

    r = al.compile_format_tool(
        Path(str(src)), spec_path="spec.json", spec_kind="built_in_spec", domain="thesis"
    )
    assert captured.get("word_render_callback") is None
    assert r["validation_level"] == "LEVEL_C_STATIC_ONLY"
    assert r["success"] is True


# ── Word COM 全局串行 + Quit 噪声容忍（2026-09-25 假失败根因）─────────────


class _PSResult:
    def __init__(self, rc, out=b"", err=b""):
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class _PSProc:
    """2026-11-06：_run_powershell 改用 Popen（为了拿 PID 供取消按树杀）。

    假进程要同时具备 communicate/pid/args/returncode。
    """

    def __init__(self, rc, out=b"", err=b""):
        self.returncode = rc
        self._out, self._err = out, err
        self.pid = 4321
        self.args = ["powershell"]

    def communicate(self, timeout=None):
        return self._out, self._err


def _popen_factory(rc, out, err):
    def _fake(argv, **kw):
        return _PSProc(rc, out, err)
    return _fake


def test_run_powershell_keeps_export_despite_quit_rpc_noise(monkeypatch):
    """退出码非零但输出里有 OK（Quit/RPC 阶段噪声）→ 不否掉已完成的导出。

    真机铁证：产物 .render.pdf 完整 14 页，却因 `$w.Quit()` 报
    `RPC 服务器不可用 0x800706BA` 被判 render failed → 交付 FAILED。
    """
    def fake_run(argv, **kw):
        script = " ".join(str(a) for a in argv)
        if "Get-Process WINWORD" in script:      # 孤儿清理调用
            return _PSResult(0)
        return _PSResult(
            1,
            "SECTIONS:18\nOK\n".encode(),
            'Exception calling "Quit" with "0" argument(s): '
            '"The RPC server is unavailable. (Exception from HRESULT: 0x800706BA)"'.encode(),
        )

    monkeypatch.setattr(renderers.subprocess, "run", fake_run)
    monkeypatch.setattr(renderers.subprocess, "Popen", _popen_factory(
        1, "SECTIONS:18\nOK\n".encode(),
        'Exception calling "Quit" with "0" argument(s): '
        '"The RPC server is unavailable. (Exception from HRESULT: 0x800706BA)"'.encode(),
    ))
    out = renderers._run_powershell("$w = New-Object -ComObject Word.Application", timeout=30)
    assert "OK" in out and "SECTIONS:18" in out


def test_run_powershell_raises_when_export_never_finished(monkeypatch):
    """输出里没有 OK（导出真失败）→ 仍必须是硬错误。"""
    monkeypatch.setattr(renderers.subprocess, "run",
                        lambda argv, **kw: _PSResult(0))
    monkeypatch.setattr(renderers.subprocess, "Popen",
                        _popen_factory(1, "ERR: 文档已损坏\n".encode(), b""))
    try:
        renderers._run_powershell("$w = New-Object -ComObject Word.Application", timeout=30)
        raise AssertionError("should raise RuntimeError")
    except RuntimeError as e:
        assert "损坏" in str(e)


def test_word_com_lock_serializes_concurrent_threads():
    """两处 Word COM 必须排队：进程内 RLock + 跨进程文件锁。"""
    import threading
    import time as _t

    inside = {"v": 0, "max": 0}
    order = []

    def worker(tag):
        with renderers._word_com_serialized(timeout=20):
            inside["v"] += 1
            inside["max"] = max(inside["max"], inside["v"])
            order.append(("in", tag))
            _t.sleep(0.2)
            order.append(("out", tag))
            inside["v"] -= 1

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert inside["max"] == 1, "Word COM 出现了并发"
    assert [o[0] for o in order] == ["in", "out"] * 3, "进入/退出未成对交替"
    # 跨进程锁文件真实落盘（其它进程（桌面端侧车/CLI）据此互斥）
    import tempfile
    assert (Path(tempfile.gettempdir()) / "earlyz-word-com.lock").exists()


def test_word_com_lock_releases_after_exception():
    """锁必须释放，异常路径不得死锁。"""
    for _ in range(2):
        try:
            with renderers._word_com_serialized(timeout=5):
                raise ValueError("boom")
        except ValueError:
            pass
    # 再来一次仍能拿到（未死锁）
    with renderers._word_com_serialized(timeout=5):
        assert True
