"""会话文档指针：重新排版后追问不能被答「尚未上传文档」（2026-11-08 用户实锤）。

实测：14:04 交付「本科论文测试文档-1108-140348.docx」，15:48 用户问「为什么第六页是
空白页」，助手回「工具返回尚未上传文档，当前会话里没有可分析的 .docx」。

根因：ctx.input_path 是单轮参数，只有本轮带 file_path 才有值；重装/重开会话后前端
指针也没了（chatFilePath 只在内存）。但会话历史里明明有刚交付的产物。

修法：本轮无 file_path 时，从 zaoshu.db 回填会话文档指针（产物优先，其次上传副本，
文件必须仍然存在），并告知模型「沿用会话文档」，别索要上传。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


def _make_db(db: Path, rows: list[tuple]) -> None:
    conn = sqlite3.connect(db)
    conn.execute(
        "create table messages (id integer primary key autoincrement, conv_id int,"
        " role text, content text, file_name text, file_path text,"
        " result_filename text, timestamp int)")
    for conv_id, role, file_name, file_path, result_name in rows:
        conn.execute(
            "insert into messages (conv_id, role, content, file_name, file_path,"
            " result_filename, timestamp) values (?,?,?,?,?,?,?)",
            (conv_id, role, "", file_name, file_path, result_name, 0))
    conn.commit()
    conn.close()


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    import api.agent_loop as A

    data = tmp_path / "data"
    out = data / "output"
    up = data / "uploads"
    out.mkdir(parents=True)
    up.mkdir(parents=True)
    monkeypatch.setattr(A, "_DATA_DIR", data)
    monkeypatch.setattr(A, "OUTPUT", out)
    return A, data, out, up


def test_prefers_latest_product(env):
    A, data, out, up = env
    prod = out / "本科论文测试文档-1108-140348.docx"
    prod.write_bytes(b"PK")
    old = up / "orig.docx"
    old.write_bytes(b"PK")
    _make_db(data / "zaoshu.db", [
        (8, "user", "orig.docx", str(old), None),
        (8, "agent", None, None, prod.name),
    ])
    assert A._recall_conv_doc(8) == prod


def test_falls_back_to_upload_when_product_missing(env):
    A, data, out, up = env
    old = up / "orig.docx"
    old.write_bytes(b"PK")
    _make_db(data / "zaoshu.db", [
        (9, "user", "orig.docx", str(old), None),
        (9, "agent", None, None, "已经删掉的产物.docx"),
    ])
    assert A._recall_conv_doc(9) == old


def test_unknown_conversation_is_none(env):
    A, data, _out, _up = env
    _make_db(data / "zaoshu.db", [(1, "user", "a.docx", "C:/nope/a.docx", None)])
    assert A._recall_conv_doc(1) is None     # 文件不存在 → 不造幽灵路径
    assert A._recall_conv_doc(999) is None   # 没有会话


def test_resolve_prefers_explicit_upload(env):
    A, data, out, up = env
    prod = out / "p.docx"
    prod.write_bytes(b"PK")
    explicit = up / "new.docx"
    explicit.write_bytes(b"PK")
    _make_db(data / "zaoshu.db", [(8, "agent", None, None, prod.name)])
    # 返回 (文档, 是否会话记忆, 图片)；显式上传的 docx 不带图片位
    assert A._resolve_input_path(str(explicit), 8) == (explicit, False, None)
    assert A._resolve_input_path(str(up / "gone.docx"), 8) == (prod, True, None)
    assert A._resolve_input_path(None, 8) == (prod, True, None)
