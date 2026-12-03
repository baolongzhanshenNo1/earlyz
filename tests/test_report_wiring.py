"""检测报告接线（2026-10-07 事故修复）：报告槽定位 / 模板位守卫 / 会话记忆。

事故两处断线：①read_format_report 只认本条消息附件（=论文）→ 报告进不了修复
流程、静默降级整篇排版；②报告被 UI 静默存进模板位（packs_user）→ 编译拿报告
当模板，39 个部件被重排。本文件对修复的四项逐一回归：

1. 报告来源自动定位（报告槽 → 会话记忆 → 消息附件）；
2. 报告当模板被硬拒绝（server 侧上传纠偏 + agent 侧编译守卫）；
3. 报告会话记忆 remember/recall（绝不写模板记忆）；
4. 提示语引导（未找到报告时说清楚去哪传，不静默兜底）。
"""
import inspect
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "tests"))

import host.audit as audit  # noqa: E402
import agent_loop as al  # noqa: E402
from test_format_report import _make_report_docx  # noqa: E402

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _make_plain_docx(path) -> None:
    """最小普通 docx（无批注）——用于「不是报告」的反例。"""
    rels = (
        '<?xml version="1.0"?>'
        f'<Relationships xmlns="{RELS}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc = (
        '<?xml version="1.0"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>'
        "<w:p><w:r><w:t>普通文档正文</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            f'<?xml version="1.0"?><Types xmlns="{CT}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)


# ── 1. 报告来源自动定位 ──────────────────────────────────────────────

def test_resolve_report_path_prefers_report_slot(tmp_path):
    rep = tmp_path / "report.docx"
    _make_report_docx(rep)
    ctx = al._AgentCtx(None, None, report_path=rep)
    assert al._resolve_report_path(ctx) == rep


def test_resolve_report_path_attachment_fallback(tmp_path):
    """旧用法兼容：报告作为本条消息附件（无专用槽）。"""
    rep = tmp_path / "r.docx"
    _make_report_docx(rep)
    ctx = al._AgentCtx(rep, None)
    assert al._resolve_report_path(ctx) == rep


def test_resolve_report_path_missing_returns_none(tmp_path):
    doc = tmp_path / "plain.docx"
    _make_plain_docx(doc)
    ctx = al._AgentCtx(doc, None)
    assert al._resolve_report_path(ctx) is None


def test_report_missing_message_guides_to_report_slot():
    msg = al._REPORT_MISSING_MSG
    assert "检测报告" in msg
    assert "拖" in msg       # 明确告诉用户怎么传
    assert "模板" in msg     # 同时提醒报告不是模板
    assert "静默" in msg     # 硬约束：不许静默降级整篇排版


def test_direct_compile_blocked_by_report_intent(tmp_path):
    """直编快路径必须给报告修复让路（旧代码：命中「整篇…格式」直接编译吞掉修复）。"""
    doc = tmp_path / "p.docx"
    _make_plain_docx(doc)
    spec = tmp_path / "t.docx"
    _make_plain_docx(spec)
    rep = tmp_path / "r.docx"
    _make_report_docx(rep)
    msg = "按报告整篇修复一下格式"
    assert al._wants_full_format(msg) is True
    # 无报告意图 → 快路径照常可用（不误伤）
    assert al._should_direct_compile(al._AgentCtx(doc, spec), msg) is True
    # 报告槽有报告 → 让路
    assert al._should_direct_compile(al._AgentCtx(doc, spec, report_path=rep), msg) is False
    # 消息点名检测报告 → 让路
    assert al._should_direct_compile(al._AgentCtx(doc, spec), "按检测报告整篇修复格式") is False


def test_read_format_report_dispatch_uses_report_slot(tmp_path):
    """事故主线回归：报告在报告槽 → read_format_report 必须真解析（旧：只认附件 → 必败）。"""
    doc = tmp_path / "paper.docx"
    _make_plain_docx(doc)
    rep = tmp_path / "report.docx"
    _make_report_docx(rep)
    ctx = al._AgentCtx(doc, None, report_path=rep)
    out = al._dispatch_tool("read_format_report", {}, ctx)
    assert not out.get("error"), out.get("error")
    assert out["report"]["auto_fixable_ids"] == [1, 2]


# ── 2. 模板位守卫 ──────────────────────────────────────────────────

def test_detect_report_file_true_for_report(tmp_path):
    rep = tmp_path / "report.docx"
    _make_report_docx(rep)
    assert al._detect_report_file(rep) is True


def test_detect_report_file_false_for_normal_docx(tmp_path):
    doc = tmp_path / "plain.docx"
    _make_plain_docx(doc)
    assert al._detect_report_file(doc) is False


def test_detect_report_file_false_for_missing_or_non_docx(tmp_path):
    assert al._detect_report_file(tmp_path / "nope.docx") is False
    txt = tmp_path / "a.txt"
    txt.write_text("x")
    assert al._detect_report_file(txt) is False


# ── 3. 报告会话记忆 ────────────────────────────────────────────────

def test_report_memory_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    assert audit.recall_report(5) is None
    audit.remember_report(5, "D:/x/报告.docx")
    assert audit.recall_report(5) == {"path": "D:/x/报告.docx"}
    audit.remember_report(5, "D:/y/新报告.docx")
    assert audit.recall_report(5)["path"] == "D:/y/新报告.docx"
    assert audit.recall_report(6) is None


def test_report_memory_tolerates_bad_input(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    audit.remember_report(None, "D:/x.docx")  # conv_id 缺失 → 静默
    audit.remember_report(9, "")              # 空路径 → 静默
    assert audit.recall_report(9) is None


def test_report_memory_is_separate_from_template_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    audit.remember_report(5, "D:/x/报告.docx")
    assert audit.recall_template(5) is None


# ── 4. 契约面 ──────────────────────────────────────────────────────

def test_run_agent_stream_accepts_report_path():
    assert "report_path" in inspect.signature(al.run_agent_stream).parameters


def test_server_spec_upload_redirects_report_to_report_slot(tmp_path, monkeypatch):
    """误把报告传成模板 → 服务端纠偏进报告通道，且绝不入「我的模板」。"""
    import server

    rep = tmp_path / "格式批注.docx"
    _make_report_docx(rep)
    monkeypatch.setattr(server, "UPLOADS", tmp_path)

    boundary = "----earlyz-wire-boundary"
    raw = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="message"\r\n\r\n'
        "按检测报告修复\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="spec"; filename="格式批注.docx"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + rep.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

    handler = object.__new__(server.Handler)
    handler.headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    (
        message, _history, _file_path, spec_path, _template_name, _model, _effort, report_path,
    ) = handler._parse_agent_request(raw, handler.headers["Content-Type"])

    assert message == "按检测报告修复"
    assert spec_path is None, "报告不得留在模板位"
    assert report_path is not None and Path(report_path).exists()
    assert Path(report_path).read_bytes() == rep.read_bytes()


def test_server_spec_upload_keeps_normal_template(tmp_path, monkeypatch):
    """普通模板照常进模板位（守卫不误伤）。"""
    import server

    doc = tmp_path / "普通模板.docx"
    _make_plain_docx(doc)
    monkeypatch.setattr(server, "UPLOADS", tmp_path)
    saved = []
    # save_user_pack 在函数体内 import 自 earlyz.spec.packs；桩住源头模块
    import earlyz.spec.packs as packs
    monkeypatch.setattr(packs, "save_user_pack", lambda *_a, **_k: saved.append(1))

    boundary = "----earlyz-wire-boundary2"
    raw = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="message"\r\n\r\n'
        "排版\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="spec"; filename="普通模板.docx"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + doc.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")

    handler = object.__new__(server.Handler)
    handler.headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    (_m, _h, _fp, spec_path, _t, _mo, _e, report_path) = handler._parse_agent_request(
        raw, handler.headers["Content-Type"]
    )

    assert spec_path is not None and Path(spec_path).exists()
    assert report_path is None
    assert saved == [1], "普通模板应继续入「我的模板」"
