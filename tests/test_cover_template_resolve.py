# -*- coding: utf-8 -*-
"""模板路径解析与会话模板兜底回归（2026-10-12 封面事故）。

用户报「没识别到封面」根因链：追问轮模板没随请求带来 → LLM 把模板包 id 的
残段（"user:"）当 template_path 传 → _resolve_template_path 解析不到 →
封面重建报「模板文件不存在」。本文件覆盖：
- user:<sha12> 形态直接解析到 packs_user 内的 docx（含中文显示名）；
- 建议层执行前的 template_path 兜底（解析不到 → 换会话模板）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

from earlyz.actions import cover as cover_mod


def _mk_docx(path: Path) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body>'
           '<w:p><w:r><w:t>封面示例：</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>题目：XXX</w:t></w:r></w:p>'
           '</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return path


def test_resolve_template_path_accepts_user_pack_id(tmp_path, monkeypatch):
    from earlyz.spec import packs as packs_mod
    packs_dir = tmp_path / "packs_user"
    packs_dir.mkdir()
    sha = "a04b572293de" + "0" * 28
    (packs_dir / f"{sha[:12]}.docx").write_bytes(b"PK\x03\x04")
    (packs_dir / f"{sha[:12]}.meta.json").write_text(
        '{"name": "本科论文模板", "sha1": "' + sha + '"}', encoding="utf-8")
    monkeypatch.setattr(packs_mod, "_USER_PACKS", packs_dir)

    tgt = _mk_docx(tmp_path / "t.docx")
    got = cover_mod._resolve_template_path(f"user:{sha[:12]}", tgt)
    assert got == packs_dir / f"{sha[:12]}.docx", got
    assert packs_mod.user_pack_name(f"user:{sha[:12]}") == "本科论文模板"


def test_resolve_template_path_broken_pack_id_stays_unresolved(tmp_path, monkeypatch):
    """残段 'user:'（无 sha）解析不到 → 返回原样，由调用方报「模板不存在」。"""
    from earlyz.spec import packs as packs_mod
    packs_dir = tmp_path / "packs_user"
    packs_dir.mkdir()
    monkeypatch.setattr(packs_mod, "_USER_PACKS", packs_dir)
    tgt = _mk_docx(tmp_path / "t2.docx")
    got = cover_mod._resolve_template_path("user:", tgt)
    assert not got.is_file()


def test_fill_template_paths_falls_back_to_session_spec(tmp_path):
    from api.agent_loop import _fill_template_paths
    tpl = _mk_docx(tmp_path / "会话模板.docx")
    target = _mk_docx(tmp_path / "目标.docx")
    ctx = SimpleNamespace(spec=tpl, spec_pack=None, conv_id=None)
    actions = [{"action": "build_cover_from_template",
                "params": {"template_path": "user:", "apply": False}}]
    notes = _fill_template_paths(actions, ctx, target)
    assert actions[0]["params"]["template_path"] == str(tpl), actions
    assert notes and "会话模板" in notes[0], notes


def test_fill_template_paths_keeps_valid_path(tmp_path):
    from api.agent_loop import _fill_template_paths
    tpl = _mk_docx(tmp_path / "模板.docx")
    target = _mk_docx(tmp_path / "目标2.docx")
    ctx = SimpleNamespace(spec=None, spec_pack=None, conv_id=None)
    actions = [{"action": "build_cover_from_template",
                "params": {"template_path": str(tpl), "apply": False}}]
    notes = _fill_template_paths(actions, ctx, target)
    assert actions[0]["params"]["template_path"] == str(tpl)
    assert notes == []


def test_fill_template_paths_drops_action_without_template(tmp_path):
    """会话无模板（无 spec/pack/记忆）→ 摘除动作并说明，不拿占位串去撞工具错误。

    2026-10-17 真机事故：LLM 编 "user:session-template" → 工具抛「模板文件不存在
    或不是 .docx」→ 用户看到「缺少模板文件路径」误判为产品故障。
    """
    from api.agent_loop import _fill_template_paths
    target = _mk_docx(tmp_path / "目标3.docx")
    ctx = SimpleNamespace(spec=None, spec_pack=None, conv_id=None)
    actions = [{"action": "build_cover_from_template",
                "params": {"template_path": "user:", "apply": False}}]
    notes = _fill_template_paths(actions, ctx, target)
    assert actions == [], actions
    assert notes and "已跳过" in notes[0] and "上传" in notes[0], notes


def test_fill_template_paths_ignores_unrelated_actions(tmp_path):
    from api.agent_loop import _fill_template_paths
    tpl = _mk_docx(tmp_path / "模板b.docx")
    target = _mk_docx(tmp_path / "目标4.docx")
    ctx = SimpleNamespace(spec=tpl, spec_pack=None, conv_id=None)
    actions = [{"action": "set_paragraph_alignment",
                "params": {"para_index": 1, "val": "center"}}]
    notes = _fill_template_paths(actions, ctx, target)
    assert "template_path" not in actions[0]["params"]
    assert notes == []
