"""earlyz/spec/packs.py Template Pack 资产化（§19 A 批）：发现与版本戳。"""

from pathlib import Path

import pytest

from earlyz.spec.packs import (
    _BUILTIN_PACK_IDS,
    list_packs,
    list_packs_dict,
    pack_stamp,
)

PACKS_DIR = Path(__file__).resolve().parent.parent.parent / "earlyz" / "spec" / "packs"


def test_list_packs_all_builtins_healthy():
    """5 个内置 pack 全部健康：rule_count>0、broken=None、trust=system。"""
    packs = {p.id: p for p in list_packs()}
    assert set(packs) >= set(_BUILTIN_PACK_IDS)
    for pid in _BUILTIN_PACK_IDS:
        meta = packs[pid]
        assert meta.broken is None, f"{pid} 不应损坏: {meta.broken}"
        assert meta.rule_count > 0
        assert meta.trust == "system"
        assert meta.name and meta.description


def test_list_packs_sidecar_meta_overrides_json(tmp_path, monkeypatch):
    """侧车 meta.yml 覆盖 JSON 头部显示字段；生效内容不变。"""
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_PACKS_DIR", tmp_path)
    (tmp_path / "demo_pack.json").write_text(
        '{"name": "json名", "description": "json描述", "rules": [{"rule_id": "r1"}]}',
        encoding="utf-8",
    )
    (tmp_path / "demo_pack.meta.yml").write_text(
        "name: meta名\ndescription: meta描述\norder: 3\n", encoding="utf-8"
    )
    metas = list_packs()
    assert len(metas) == 1
    m = metas[0]
    assert m.id == "demo"
    assert m.name == "meta名"
    assert m.description == "meta描述"
    assert m.order == 3
    assert m.rule_count == 1
    assert m.trust == "system"  # ADR-017：信任由根目录决定（system 根=system），非按 id 猜测
    assert m.broken is None


def test_list_packs_broken_kept_with_reason(tmp_path, monkeypatch):
    """解析失败的 pack 不消失：留在列表并给 broken 原因。"""
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_PACKS_DIR", tmp_path)
    (tmp_path / "bad_pack.json").write_text("{not json", encoding="utf-8")
    metas = list_packs()
    assert len(metas) == 1
    assert metas[0].id == "bad"
    assert metas[0].broken is not None
    assert metas[0].rule_count == 0


def test_list_packs_missing_dir_returns_empty(tmp_path, monkeypatch):
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_PACKS_DIR", tmp_path / "nope")
    assert list_packs() == []


def test_list_packs_dict_sorted_and_serializable():
    rows = list_packs_dict()
    assert len(rows) >= 5
    ids = [r["id"] for r in rows]
    assert ids == sorted(ids)
    for row in rows:
        assert set(row) <= {"id", "name", "description", "domain", "rule_count", "trust", "order", "broken", "file"}


def test_pack_stamp_stable_and_consistent():
    """版本戳含 mtime_ms/size/sha1；内容不变时 sha1 稳定。"""
    stamp = pack_stamp("thesis")
    assert stamp["mtime_ms"] > 0
    assert stamp["size"] > 0
    assert len(stamp["sha1"]) == 40
    assert stamp == pack_stamp("thesis")


def test_pack_stamp_unknown_raises():
    with pytest.raises(FileNotFoundError):
        pack_stamp("no_such_pack_xyz")


# ── C3：用户模板资产化 ──

def test_user_pack_save_dedupe_and_list(tmp_path, monkeypatch):
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_USER_PACKS", tmp_path)
    meta1 = packs_mod.save_user_pack(b"fake-docx-bytes", "我的规范.docx")
    meta2 = packs_mod.save_user_pack(b"fake-docx-bytes", "我的规范.docx")  # 同内容 → 去重
    assert meta1 and meta2 and meta1["id"] == meta2["id"]
    assert meta1["created"] is True
    assert meta2["created"] is False
    packs = packs_mod.list_user_packs()
    assert len(packs) == 1
    assert packs[0].trust == "user"
    assert packs[0].name == "我的规范"


def test_user_pack_find_and_delete(tmp_path, monkeypatch):
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_USER_PACKS", tmp_path)
    meta = packs_mod.save_user_pack(b"abc", "规范A.docx")
    pid = meta["id"]
    assert packs_mod.find_user_pack_file(pid) is not None
    assert packs_mod.find_user_pack_file("user:../evil.docx") is None  # 防路径注入
    assert packs_mod.find_user_pack_file("thesis") is None  # system id 不误判
    assert packs_mod.delete_user_pack(pid) is True
    assert packs_mod.find_user_pack_file(pid) is None
    assert packs_mod.delete_user_pack("thesis") is False  # system 不可删（ADR-017）


def test_user_pack_delete_removes_sidecar(tmp_path, monkeypatch):
    """删除连 sidecar 元数据一起清（交换/替换模板不留残迹）。"""
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_USER_PACKS", tmp_path)
    meta = packs_mod.save_user_pack(b"abc", "规范A.docx")
    docx = packs_mod.find_user_pack_file(meta["id"])
    assert docx is not None and docx.exists()
    sidecar = docx.with_suffix(".meta.json")
    assert sidecar.exists()

    assert packs_mod.delete_user_pack(meta["id"]) is True
    assert not docx.exists()
    assert not sidecar.exists()
    assert packs_mod.list_user_packs() == []
    # 删除后可重新入库（同一文件再上传 → created=True）
    again = packs_mod.save_user_pack(b"abc", "规范A.docx")
    assert again["created"] is True


def test_swap_semantics_replaces_old_user_pack(tmp_path, monkeypatch):
    """交换语义（前端 swapDocSpec 的服务端半边）：新模板入库 + 旧模板出库。

    用户反馈（2026-09-25）：「模板槽上传文件后点交换，「我的模板」里保存的
    旧模板应该删掉换成交换后的」。前端按内容 sha1 定位旧包 → 调 delete。
    """
    import earlyz.spec.packs as packs_mod

    monkeypatch.setattr(packs_mod, "_USER_PACKS", tmp_path)
    old_tpl = packs_mod.save_user_pack(b"OLD-TEMPLATE", "论文模板.docx")
    report = packs_mod.save_user_pack(b"REPORT-DOC", "调查报告.docx")

    # 交换：报告升为模板（入库）、论文模板降为文档（出库）
    assert packs_mod.delete_user_pack(old_tpl["id"]) is True

    left = packs_mod.list_user_packs()
    assert [p.name for p in left] == ["调查报告"]
    assert left[0].id == report["id"]
    assert packs_mod.find_user_pack_file(old_tpl["id"]) is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
