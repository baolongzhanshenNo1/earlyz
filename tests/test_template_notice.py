# -*- coding: utf-8 -*-
"""模板上下文通告与会话模板记忆回归（2026-10-17「缺少模板文件路径」事故）。

真机链路（conv 53）：
1. 首条消息带模板文件 → 直编成功（format_history 有 spec 版本戳），但请求的
   X-Conv-ID 为空（建会话与发送赛跑）→ 服务端 conv_id=None → remember_template
   整条被跳过；
2. 追问轮「重建封面」不再带模板文件 → 本轮 spec/pack/记忆三源全空 →
   LLM 编出 template_path="user:session-template" → 工具报「模板文件不存在」→
   用户看到「缺少模板文件路径」。

本文件钉死修复后的语义：
- 有模板文件（本轮或会话记忆）→ 通告给出**绝对路径**，并允许封面重建；
- 只有内置模板名（无 .docx）→ 通告必须明说「没有 template_path / 禁调用封面重建」；
- 完全无模板 → 不注入「模板已就绪」的假通告；
- 直编判定能吃会话记忆（与 compile_format 的模板来源同源）。
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "api"))

import host.audit as audit  # noqa: E402


def _notice_text(msgs: list[dict]) -> str:
    """只取本轮注入的模板通告（基础 SYSTEM_PROMPT 里也有「模板已就绪」字样，不能整段扫）。"""
    return "\n".join(
        m.get("content") or ""
        for m in msgs
        if m.get("role") == "system"
        and ("用户已上传规范模板" in (m.get("content") or "")
             or (m.get("content") or "").startswith("[模板说明]")
             or (m.get("content") or "").startswith("[模板状态]"))
    )


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    return tmp_path


def test_notice_with_uploaded_spec_has_absolute_path(tmp_path):
    from api.agent_loop import _build_msgs
    spec = tmp_path / "学校模板.docx"
    spec.write_bytes(b"PK\x03\x04")
    msgs = _build_msgs("帮我按模板排版", None, [], spec_path=spec)
    text = _notice_text(msgs)
    assert "模板已就绪" in text
    assert str(spec) in text, "通告必须给出模板的完整绝对路径"
    assert "user:session-template" in text, "必须点名禁止占位串"


def test_notice_builtin_template_has_no_path(tmp_path, mem):
    """只有内置模板名 → 绝不能宣称模板已就绪、不能暗示有 template_path。"""
    from api.agent_loop import _build_msgs
    msgs = _build_msgs("帮我排版", None, [], template_name="论文")
    text = _notice_text(msgs)
    assert "模板说明" in text
    assert "没有 template_path" in text
    assert "模板已就绪" not in text
    assert "禁调用" in text
    # 内置模板场景允许（并要求）引导用户上传模板
    assert "request_file_upload" in text


def test_notice_without_template_has_no_ready_notice(tmp_path, mem):
    from api.agent_loop import _build_msgs
    msgs = _build_msgs("帮我排版", None, [])
    text = _notice_text(msgs)
    assert text == "", text


def test_notice_uses_conversation_memory(tmp_path, mem):
    """追问轮不带模板 → 会话记忆回填进通告（修复前这里是空的）。"""
    from api.agent_loop import _build_msgs
    tpl = tmp_path / "会话模板.docx"
    tpl.write_bytes(b"PK\x03\x04")
    audit.remember_template(53, str(tpl), "会话模板.docx")
    msgs = _build_msgs("重建封面", None, [], conv_id=53)
    text = _notice_text(msgs)
    assert "模板已就绪" in text
    assert str(tpl) in text


def test_can_direct_compile_uses_conversation_memory(monkeypatch, tmp_path):
    """直编判定与 compile_format 同源：记忆里有模板 → 允许直编。"""
    from api import agent_loop

    doc = tmp_path / "论文.docx"
    doc.write_bytes(b"PK\x03\x04")
    ctx = SimpleNamespace(input_path=doc, spec=None, spec_pack=None)

    monkeypatch.setattr(agent_loop, "_conversation_template_file", lambda _c: None)
    assert agent_loop._can_direct_compile(ctx) is False

    tpl = tmp_path / "模板.docx"
    monkeypatch.setattr(agent_loop, "_conversation_template_file", lambda _c: tpl)
    assert agent_loop._can_direct_compile(ctx) is True


def test_notice_no_template_with_document_states_unavailable(tmp_path, mem):
    """有文档、无模板 → 明确「模板缺失、封面重建不可用」，避免 LLM 编路径去撞工具。"""
    from api.agent_loop import _build_msgs
    doc = tmp_path / "论文.docx"
    doc.write_bytes(b"PK")
    msgs = _build_msgs("帮我排版", doc, [])
    text = _notice_text(msgs)
    assert "当前会话没有模板文件" in text
    assert "禁调用" in text
    assert "request_file_upload" in text
