"""预览指针解析回归（2026-10-07）：工作副本类产物（uploads、带 uid 前缀名）必须能解析。

事故：报告修复/建议修复的产出走 _work_copy——工作副本落在原文件同目录（uploads/），
名形如 <uid>_<原名>-suggest-<ts>.docx。render-pages 旧解析只查 OUTPUT/<name> 精确 +
「_+name」后缀 → 前缀名两个都匹配不上 → 预览 400「文档不存在或格式不支持」
（下载却正常：_handle_download 会直查 UPLOADS 同名）。修复 = 同名匹配分支。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from server import Handler  # noqa: E402


def _mk(p: Path, data: bytes = b"x") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def _patch_dirs(monkeypatch, tmp_path) -> tuple[Path, Path]:
    up, out = tmp_path / "uploads", tmp_path / "output"
    up.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(server, "UPLOADS", up)
    monkeypatch.setattr(server, "OUTPUT", out)
    return up, out


def test_prefixed_work_copy_resolves_in_uploads(tmp_path, monkeypatch):
    """事故直接回归：改后指针（带 uid 前缀的结果名）必须命中 uploads 同名文件。"""
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "986b1f7c_论文.docx")
    _mk(up / "986b1f7c_论文-suggest-20261007-164447.docx")
    got = Handler._resolve_render_doc("986b1f7c_论文-suggest-20261007-164447.docx")
    assert got is not None and got.name == "986b1f7c_论文-suggest-20261007-164447.docx"


def test_pdf_product_resolves_exact_in_output(tmp_path, monkeypatch):
    """2026-10-08：导出 PDF 产物（.pdf 会话指针）同样要能被渲染解析——
    预览对 PDF 直出图（旧链路只认 docx，指针改 .pdf 后预览 400）。"""
    _, out = _patch_dirs(monkeypatch, tmp_path)
    _mk(out / "论文-224352.pdf")
    got = Handler._resolve_render_doc("论文-224352.pdf")
    assert got is not None and got.name == "论文-224352.pdf"


def test_bare_name_suffix_match_kept(tmp_path, monkeypatch):
    """老口径不能回归：裸名（无 uid 前缀）走「_+name」后缀匹配。"""
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "986b1f7c_论文.docx")
    got = Handler._resolve_render_doc("论文.docx")
    assert got is not None and got.name == "986b1f7c_论文.docx"


def test_output_exact_hit_preferred(tmp_path, monkeypatch):
    """优先 OUTPUT/<name> 精确命中（旧契约保持）。"""
    up, out = _patch_dirs(monkeypatch, tmp_path)
    _mk(out / "其他.docx")
    _mk(up / "aa11bb22_其他.docx")
    got = Handler._resolve_render_doc("其他.docx")
    assert got is not None and got.parent == out and got.name == "其他.docx"


def test_newest_copy_wins(tmp_path, monkeypatch):
    """同名多副本取最新 mtime（与旧后缀匹配同口径）。"""
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    old = _mk(up / "aa11bb22_文档.docx")
    new = _mk(up / "cc33dd44_文档.docx")
    os.utime(old, (1_700_000_000, 1_700_000_000))
    os.utime(new, (1_800_000_000, 1_800_000_000))
    got = Handler._resolve_render_doc("文档.docx")
    assert got is not None and got.name == "cc33dd44_文档.docx"


def test_missing_returns_none(tmp_path, monkeypatch):
    """找不到 → None（调用方落 400，不抛异常）。"""
    _patch_dirs(monkeypatch, tmp_path)
    assert Handler._resolve_render_doc("不存在.docx") is None
