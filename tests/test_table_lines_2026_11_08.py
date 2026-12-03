"""表格线检测：结构线 vs 噪声线（2026-11-08 用户实锤，请假条表单）。

症状：请假条被识别成 33 列、列宽 0.3cm → 选项逐字换行、表格撑到两页，
用户看到「5 行的表只剩 3 行」；合并格也被判错（姓名右侧填写格被 vMerge 到下一行）。

根因：
  ① build_cell_topology 把区域内**每一段竖线**都当列边界——复选框 □ 的两条
     竖边也被算成列；
  ② detect_merged_cells 的分离线判定要求「一条线段完整覆盖」，真实表格的横线
     常被文字/复选框打断成多段 → 判不出分隔线 → 整行被误并成大格；
  ③ 整行合并行（表内没有内部竖线）参与纵向合并，把上一行的小格吞进去。

这里用合成线段锁住三条规则，不依赖图片。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))

import table_detect as td  # noqa: E402


def _h(y: int, x1: int, x2: int) -> tuple[int, int, int, int]:
    return (x1, y, x2, y)


def _v(x: int, y1: int, y2: int) -> tuple[int, int, int, int]:
    return (x, y1, x, y2)


def _grid(rows: int, cols: int, *, x0=100, y0=100, cw=60, rh=40):
    """规则网格的横竖线段（无合并）。"""
    h = [_h(y0 + r * rh, x0, x0 + cols * cw) for r in range(rows + 1)]
    v = [_v(x0 + c * cw, y0, y0 + rows * rh) for c in range(cols + 1)]
    return h, v


def test_checkbox_strokes_do_not_create_columns():
    """复选框的小竖线（只覆盖 12px）不能变成列边界。"""
    h, v = _grid(3, 4)
    # 在行带 1 里塞两条 12px 高的短竖线（模拟 □ 的两条边）
    y = 100 + 40
    v = v + [_v(130, y + 6, y + 18), _v(150, y + 6, y + 18)]
    topo = td.build_cell_topology(h, v, (95, 95, 100 + 4 * 60 + 5, 100 + 3 * 40 + 5))
    assert topo["cols"] == 4, f"复选笔画被当成列：{topo['cols']} 列"
    assert topo["rows"] == 3


def test_broken_horizontal_line_still_separates_rows():
    """被文字打断的横线（拆成两段）仍应算作行分隔线。"""
    h, v = _grid(2, 2)
    # 把中间那条横线拆成两段，中间留 20px 缺口
    y_mid = 100 + 40
    h = [seg for seg in h if seg[1] != y_mid]
    # 缺口 5px（真实表格被文字/复选框打断的典型幅度）
    h += [_h(y_mid, 100, 138), _h(y_mid, 143, 220)]
    topo = td.build_cell_topology(h, v, (95, 95, 225, 185))
    merged = td.detect_merged_cells(topo, h, v)
    assert not any(m["span_rows"] > 1 for m in merged), f"断线被误判成纵向合并：{merged}"


def test_full_width_row_not_merged_upwards():
    """整行合并行不能把上一行的小格吞进来。"""
    # 2 行 2 列：第 0 行有中间竖线，第 1 行没有（整行合并）
    h = [_h(100, 100, 220), _h(140, 100, 220), _h(180, 100, 220)]
    v = [_v(100, 100, 180), _v(160, 100, 140), _v(220, 100, 180)]
    topo = td.build_cell_topology(h, v, (95, 95, 225, 185))
    merged = td.detect_merged_cells(topo, h, v)
    spans_up = [m for m in merged if m["row"] == 0 and m["span_rows"] > 1]
    assert not spans_up, f"上一行被并到整行合并行里：{spans_up}"
    assert any(m["row"] == 1 and m["span_cols"] >= 2 for m in merged), f"整行合并没检出：{merged}"
