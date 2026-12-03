"""整行合并标签格填值不得重复标签（2026-11-09 用户实锤「每行重复一次」）。

真实产物（扫描表单-1109-204052.docx）：
  行1 请假类别：□事假…□其他请假类别：□事假  ☑病假  …
  行3 请假事由：请假事由：因感冒发烧…
预览里看起来就是整行重复了一遍。

规则：
  · value 自带的重复标签先剥掉；只剩标签无内容 → 不动；
  · 勾选项 / 时间句式 → 整行替换；
  · 长文本（事由）→ 插到签名段之前，不重复标签。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "api")):
    if p not in sys.path:
        sys.path.insert(0, p)

from form_generate import _merge_label_cell  # noqa: E402


def test_checkbox_row_replaces_not_appends():
    orig = "请假类别：□事假□病假□婚假□丧假□工伤□产假□护理假□其他"
    val = "请假类别：□事假  ☑病假  □婚假  □丧假  □工伤  □产假  □护理假  □其他"
    got = _merge_label_cell(orig, val, "请假类别")
    assert got.count("请假类别") == 1, f"标签重复：{got}"
    assert "☑病假" in got
    assert got.count("□事假") == 1


def test_time_row_replaces_placeholder():
    orig = "请假时间：自年月日至年月日共计天。"
    val = "请假时间：自 2026 年 3 月 9 日 至 2026 年 3 月 10 日 共计 2 天。"
    got = _merge_label_cell(orig, val, "请假时间")
    assert got.count("请假时间") == 1, f"标签重复：{got}"
    assert "2026 年 3 月 9 日" in got
    assert "年月日" not in got


def test_reason_inserts_body_without_duplicating_label():
    orig = "请假事由："
    val = "请假事由：因感冒发烧已于昨日就医，医生建议卧床休息两天。"
    got = _merge_label_cell(orig, val, "请假事由")
    assert got.count("请假事由") == 1, f"标签重复：{got}"
    assert "因感冒发烧" in got


def test_label_only_value_leaves_cell_untouched():
    orig = "批准领导（签字）："
    got = _merge_label_cell(orig, "批准领导（签字）：", "批准领导")
    assert got == orig, f"空内容不该改动：{got}"


def test_value_without_label_still_works():
    orig = "请假事由："
    got = _merge_label_cell(orig, "家里有事需要处理。", "请假事由")
    assert got.count("请假事由") == 1
    assert "家里有事需要处理。" in got


def test_newlines_in_value_are_flattened():
    """模型给的值带换行 → 必须压成一行，否则单元格会逐字换行（竖排）。"""
    from form_generate import _flatten_value

    raw = "请假时间：自\n2025\n年\n3\n月\n10\n日"
    flat = _flatten_value(raw)
    assert "\n" not in flat
    assert flat == "请假时间：自 2025 年 3 月 10 日"

    raw2 = "请假类别：☑事假\n\n☐病假\n\n☐婚假"
    flat2 = _flatten_value(raw2)
    assert "\n" not in flat2 and "☑事假 ☐病假 ☐婚假" in flat2


def test_time_row_stays_single_paragraph(tmp_path):
    """带空格的时间行不能被「按空格拆段落」拆开（否则预览逐字竖排）。"""
    import zipfile

    from lxml import etree

    from form_generate import generate_form_docx

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    topo = {"rows": 2, "cols": 1, "cells": [],
            "h_lines_y": [0, 40, 90], "v_lines_x": [0, 100]}
    merged = [{"row": 1, "col": 0, "span_rows": 1, "span_cols": 1}]
    texts = [["标题"], ["请假时间：自  年  月  日  共计  天。"]]
    types = [["text"], ["text"]]
    fields = [{"key": "请假时间", "value": "请假时间：自 2025 年 3 月 10 日 共计 3 天。"}]

    out = generate_form_docx(topo, texts, types, merged, tmp_path / "t.docx",
                             title="请假条", flat_fields=fields)
    root = etree.fromstring(zipfile.ZipFile(out).read("word/document.xml"))
    tbl = next(root.iter(f"{W}tbl"))
    cell = tbl.findall(f"{W}tr")[1].findall(f"{W}tc")[0]
    non_empty = ["".join(t.text or "" for t in p.iter(f"{W}t"))
                 for p in cell.findall(f"{W}p")]
    non_empty = [t for t in non_empty if t.strip()]
    assert len(non_empty) == 1, f"被拆成多段了：{non_empty}"
    assert non_empty[0].startswith("请假时间：自 2025 年 3 月 10 日")
