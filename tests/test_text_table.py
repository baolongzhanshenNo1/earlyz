# -*- coding: utf-8 -*-
"""纯文本表格转换回归（2026-10-08 用户拍板：先给行列方案过目、确认后落盘）。

- 候选检测：题注「表 N-M …」+ 连续短数据行；标题行（5.2 …）不被吃进数据块；
- 提案（apply=false）不改文件；未确认方案（无 cells/columns）apply 被拒；
- 确认列数落盘：数据行 → 表格（内容逐字），题注保留原位，后文标题不受影响。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions.text_table import (convert_text_table,
                                       scan_text_table_candidates,
                                       verify_text_table)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

_LINES = ["参数", "符号", "取值",
          "系统带宽", "B", "10 MHz",
          "任务数据量", "D_n", "0.5~2 MB",
          "本地算力", "f_n^loc", "1 GHz"]


def _mk_docx(path):
    body = ('<w:p><w:r><w:t>表 5-1 仿真参数</w:t></w:r></w:p>'
            + "".join(f'<w:p><w:r><w:t>{t}</w:t></w:r></w:p>' for t in _LINES)
            + '<w:p><w:r><w:t>5.2 收敛性分析</w:t></w:r></w:p>'
            + '<w:p><w:r><w:t>正文正文正文。</w:t></w:r></w:p>')
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + body + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode("utf-8"))
    return str(path)


def _tables(path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for tbl in root.iter(f"{W}tbl"):
        rows = []
        for tr in tbl.findall(f"{W}tr"):
            rows.append(["".join(t.text or "" for t in tc.iter(f"{W}t"))
                         for tc in tr.findall(f"{W}tc")])
        out.append(rows)
    return out


def _texts(path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{W}t"))
            for p in root.iter(f"{W}p")]


def _body_texts(path):
    """body 直接层（表格外）的段落文本——表格单元格里的 w:p 也会被 iter 抓到，须排除。"""
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = []
    for p in root.find(f"{W}body").iter(f"{W}p"):
        if any(a.tag == f"{W}tbl" for a in p.iterancestors()):
            continue
        out.append("".join(t.text or "" for t in p.iter(f"{W}t")))
    return out


def test_scan_finds_block_without_heading(tmp_path):
    p = _mk_docx(tmp_path / "t.docx")
    sc = scan_text_table_candidates(p)
    assert sc["count"] == 1, sc
    assert sc["first_caption"] == "表 5-1 仿真参数"
    assert sc["first_lines"] == len(_LINES), sc   # 「5.2 收敛性分析」不得计入


def test_propose_preview_does_not_touch_file(tmp_path):
    p = _mk_docx(tmp_path / "t2.docx")
    res = convert_text_table(p, {"apply": False})
    assert res["changed"] is False and res["applied"] is False
    assert res["count"] == 1
    cand = res["candidates"][0]
    assert cand["matrix"] is None           # 未给方案 → 不猜
    assert _tables(p) == []


def test_apply_without_confirmed_plan_rejected(tmp_path):
    p = _mk_docx(tmp_path / "t3.docx")
    res = convert_text_table(p, {"apply": True, "match": "表 5-1"})
    assert res["changed"] is False and res["reason"] == "need_plan", res
    res2 = convert_text_table(p, {"apply": True})
    assert res2["reason"] == "need_match", res2


def test_apply_with_columns_creates_table(tmp_path):
    p = _mk_docx(tmp_path / "t4.docx")
    res = convert_text_table(p, {"apply": True, "match": "表 5-1", "columns": 3})
    assert res["changed"] is True, res
    assert (res["rows"], res["cols"]) == (4, 3)
    assert res["verified"] is True
    tbls = _tables(p)
    assert len(tbls) == 1
    assert tbls[0][0] == ["参数", "符号", "取值"]
    assert tbls[0][2] == ["任务数据量", "D_n", "0.5~2 MB"]
    texts = _body_texts(p)
    assert "表 5-1 仿真参数" in texts            # 题注保留
    assert "5.2 收敛性分析" in texts            # 后文标题不受影响
    assert "系统带宽" not in texts              # 数据行已进表格（表格外不再有）
    # 幂等：转换完成的块不再成为候选
    assert scan_text_table_candidates(p)["count"] == 0


def test_apply_with_explicit_cells(tmp_path):
    """用户确认后的单元格（行列表）原样落盘——含跨行合并场景的文本并入。"""
    p = _mk_docx(tmp_path / "t5.docx")
    cells = [["参数", "符号", "取值"],
             ["系统带宽", "B", "10 MHz"],
             ["任务数据量", "D_n", "0.5~2 MB"],
             ["本地算力", "f_n^loc", "1 GHz"]]
    res = convert_text_table(p, {"apply": True, "match": "表 5-1", "cells": cells})
    assert res["changed"] is True, res
    assert _tables(p)[0] == cells
    assert verify_text_table(p, {"apply": True, "match": "表 5-1"}) is True


def test_apply_bad_plan_rejected(tmp_path):
    p = _mk_docx(tmp_path / "t6.docx")
    res = convert_text_table(p, {"apply": True, "match": "表 5-1", "columns": 5})
    assert res["changed"] is False and res["reason"] == "bad_plan", res
    assert _tables(p) == []
