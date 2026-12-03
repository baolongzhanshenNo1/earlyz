"""图片附件不能进排版工具（2026-11-08 线上事故防回归）。

实测：用户把截图拖进对话问「为什么附录A会到下一页」，前端按「文档」上传，
模型于是调 compile_format，排版内核把 PNG 当 docx 解压 →
「处理中断：排版内核遇到无法恢复的错误。File is not a zip file」，问题本身没被回答。

口径：input_path 是图片时，所有需要真 Word 文档的工具一律软拒绝（返回 error 文本给模型），
不再进入内核；视觉理解与 scan_form_extract 不受影响。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from api.agent_loop import _attachment_is_image, _dispatch_tool, _AgentCtx


def _ctx(tmp_path: Path, name: str) -> _AgentCtx:
    f = tmp_path / name
    f.write_bytes(b"\x89PNG\r\n\x1a\n")   # 内容不重要，只看后缀
    return _AgentCtx(f, None)


def test_detects_image_suffix(tmp_path):
    assert _attachment_is_image(_ctx(tmp_path, "shot.PNG")) is True
    assert _attachment_is_image(_ctx(tmp_path, "doc.docx")) is False
    assert _attachment_is_image(_AgentCtx(None, None)) is False


@pytest.mark.parametrize("tool", ["compile_format", "format_document", "apply_operations",
                                  "inspect_document", "explain_format", "export_pdf"])
def test_doc_tools_refused_for_image(tmp_path, tool):
    res = _dispatch_tool(tool, {}, _ctx(tmp_path, "shot.png"))
    assert "error" in res, res
    assert "图片" in str(res["error"])


def test_other_tools_not_blocked_by_guard(tmp_path):
    # 未知工具不会命中守卫（守卫只拦文档类工具），应走正常分发路径
    res = _dispatch_tool("no_such_tool", {}, _ctx(tmp_path, "shot.png"))
    assert "当前附件是图片" not in str(res)
