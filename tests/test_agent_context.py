"""上下文扩容测试（2026-08-26）：历史全量携带 + 预算截断。"""


def test_build_msgs_history_full_carry():
    """原 `[-8:]` 只留 8 条——长对话失忆；改为预算制全量携带。"""
    from api.agent_loop import _build_msgs

    history = [{"role": "user", "content": f"第{i}条消息内容"} for i in range(12)]
    msgs = _build_msgs("本轮消息", None, history)
    contents = [m["content"] for m in msgs if m.get("content") and m["content"].startswith("第")]
    assert len(contents) == 12  # 12 条全量携带（原 [-8:] 只留 4 条）
    assert "本轮消息" == msgs[-1]["content"]


def test_build_msgs_history_budget_truncation():
    """超预算：保留最近的（从最近往回），最早的历史被丢弃。"""
    from api.agent_loop import _build_msgs

    big = "长" * 20_000  # 单条 2 万字符
    history = [{"role": "user", "content": f"第{i}条{big}"} for i in range(20)]
    msgs = _build_msgs("本轮", None, history)
    contents = [m["content"] for m in msgs if m["content"].startswith("第")]
    # 预算 240k 字符：20 条 × 2 万 = 40 万 → 保留最后 12 条（24 万零超即停）
    assert len(contents) == 12
    assert contents[-1].startswith("第19条")  # 最近的全保留


# ── 2026-10-12 封面事故：追问轮模板通告必须带绝对路径 ────────────
def test_build_msgs_template_notice_from_memory(tmp_path, monkeypatch):
    """追问轮本轮没带模板 → 从会话记忆回填，通告里给绝对路径。"""
    from api.agent_loop import _build_msgs
    import api.host as _host  # noqa: F401  （确保 host 包已可导入）
    try:
        import host.audit as audit
    except ImportError:  # pragma: no cover
        from api import host as _hpkg
        audit = _hpkg.audit
    tpl = tmp_path / "本科论文模板.docx"
    tpl.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr(audit, "recall_template",
                        lambda cid: {"path": str(tpl), "name": "本科论文模板"})
    msgs = _build_msgs("重建封面", None, [], conv_id=1)
    notice = [m["content"] for m in msgs
              if str(m.get("content") or "").startswith("[模板已就绪]")]
    assert notice, "缺 [模板已就绪] 通告"
    assert str(tpl) in notice[0], notice[0]


def test_build_msgs_template_notice_from_spec_pack(tmp_path, monkeypatch):
    """本轮回传的是模板包 id（user:<sha12>）→ 通告里解析成绝对路径。"""
    from api.agent_loop import _build_msgs
    try:
        from earlyz.spec import packs as packs_mod
    except ImportError:  # pragma: no cover
        import earlyz.spec.packs as packs_mod
    packs_dir = tmp_path / "packs_user"
    packs_dir.mkdir()
    sha12 = "a04b572293de"
    (packs_dir / f"{sha12}.docx").write_bytes(b"PK\x03\x04")
    monkeypatch.setattr(packs_mod, "_USER_PACKS", packs_dir)
    msgs = _build_msgs("重建封面", None, [], conv_id=None, spec_pack=f"user:{sha12}")
    notice = [m["content"] for m in msgs
              if str(m.get("content") or "").startswith("[模板已就绪]")]
    assert notice, "缺 [模板已就绪] 通告"
    assert f"{sha12}.docx" in notice[0], notice[0]
