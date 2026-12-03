"""图片附件必须能被 scan_form_extract 读到（2026-11-09 用户实锤）。

症状：对话里附了 R-C.jpg，助手回「尚未上传图片」，任务直接 fatal 结束。
根因：图片附件走的是 ctx.image_path 槽（input_path 只放 Word/PDF），
      而 scan_form_extract 只检查 ctx.input_path → 判成没上传。

这里锁住三条：
  · 只有图片时，分派能走到 OCR（不再返回「尚未上传图片」）；
  · 传给 OCR 的路径就是图片路径；
  · 两槽都空时才允许报「尚未上传图片」。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "api")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest


class _FakeClient:
    """占位 LLM 客户端（分派只检查非 None）。"""


@pytest.fixture()
def al(monkeypatch):
    import agent_loop as mod
    import scan_form as sf
    import scan_form_v3 as v3

    seen: dict = {}

    def fake_scan(img, client, config=None):
        seen["img"] = img
        return {"success": True, "fields": [], "topology": {}, "cell_texts": [],
                "cell_types": [], "merged_cells": []}

    monkeypatch.setattr(v3, "scan_form", fake_scan)
    monkeypatch.setattr(sf, "models_ready", lambda: True)
    monkeypatch.setattr(sf, "missing_models", lambda: [])
    mod.scan_form_v3 = v3
    return mod, seen


def test_image_only_reaches_ocr(al, tmp_path):
    mod, seen = al
    img = tmp_path / "form.jpg"
    img.write_bytes(b"\xff\xd8\xff\xd9")

    ctx = mod._AgentCtx(None, None)
    ctx.image_path = img

    res = mod._dispatch_tool("scan_form_extract", {}, ctx, client=_FakeClient())
    assert res.get("error") != "尚未上传图片", f"图片附件仍被判成没上传：{res}"
    assert seen.get("img") == str(img), f"传给 OCR 的不是图片路径：{seen.get('img')}"


def test_no_attachment_still_errors(al):
    mod, seen = al
    ctx = mod._AgentCtx(None, None)
    res = mod._dispatch_tool("scan_form_extract", {}, ctx, client=_FakeClient())
    assert res == {"error": "尚未上传图片", "fatal": True}
    assert not seen

def test_recalled_doc_does_not_hijack_image(al, tmp_path):
    """会话记忆回填的旧 docx 不能让「附图提问」去 OCR 那个 docx。"""
    mod, seen = al
    img = tmp_path / "form.jpg"
    img.write_bytes(bytes([0xFF, 0xD8, 0xFF, 0xD9]))
    stale = tmp_path / "old.docx"
    stale.write_bytes(b"PK")

    ctx = mod._AgentCtx(stale, None)          # input_path = 上一轮产物（回填）
    ctx.input_recalled = True
    ctx.image_path = img

    res = mod._dispatch_tool("scan_form_extract", {}, ctx, client=_FakeClient())
    assert seen.get("img") == str(img), f"仍拿旧文档去 OCR：{seen.get('img')}"
    assert res.get("error") != "尚未上传图片"
