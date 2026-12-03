"""officecli 逐页截图链的取消清理回归（2026-11-06，P1 第三件）。

钉死：渲染中途失败/取消时，缓存目录不能留半套 page_*.png（否则前端把残缺图当完整预览）。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from earlyz.validation import preview


@pytest.fixture(autouse=True)
def _no_real_binary(monkeypatch):
    monkeypatch.setattr(preview, "officecli_bin", lambda: "officecli")


def test_partial_pages_are_removed_on_failure(tmp_path, monkeypatch):
    doc = tmp_path / "doc.docx"
    doc.write_text("x", encoding="utf-8")
    out = tmp_path / "cache"

    def fake_run(args, timeout=180):
        # 模拟：第 1、2 页成功落图，第 3 页超时
        if args[0] == "view":
            page = int(args[args.index("--page") + 1])
            target = Path(args[args.index("-o") + 1])
            if page <= 2:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"png" + bytes([page]))
                return None
            raise subprocess.TimeoutExpired(args, timeout)
        return None  # close

    monkeypatch.setattr(preview, "_run_officecli", fake_run)
    with pytest.raises(subprocess.TimeoutExpired):
        preview.render_pages_officecli(doc, out, timeout=5)
    assert list(out.glob("page_*.png")) == []


def test_success_keeps_pages_and_closes(tmp_path, monkeypatch):
    doc = tmp_path / "doc.docx"
    doc.write_text("x", encoding="utf-8")
    out = tmp_path / "cache"
    closed: list[str] = []

    def fake_run(args, timeout=180):
        if args[0] == "close":
            closed.append(args[1])
            return None
        page = int(args[args.index("--page") + 1])
        target = Path(args[args.index("-o") + 1])
        target.parent.mkdir(parents=True, exist_ok=True)
        # 第 1 页与第 3 页同哈希 → 第 3 页是回绕，链在此结束
        target.write_bytes(b"png" + (b"A" if page in (1, 3) else b"B"))
        return None

    monkeypatch.setattr(preview, "_run_officecli", fake_run)
    n = preview.render_pages_officecli(doc, out, timeout=5)
    assert n == 2
    assert sorted(p.name for p in out.glob("page_*.png")) == ["page_1.png", "page_2.png"]
    assert closed == [str(doc)]
