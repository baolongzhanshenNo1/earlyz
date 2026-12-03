"""标题字号池冲突时的取值规则（_heading_size）。

规则（2026-10-31 实测校准）：**保留最大值，除非最大值本身是离群值**——
最大值占比 <15% 时改取「占比 ≥25% 的最大值」；没有达标候选则仍取最大值。

两个真实反例必须同时成立：
- 交大三级标题：真标题 12pt + 杂样 10.5pt 打平 → 必须取 12（旧口径 max 的初衷）；
- 浙江政采：`{15.5:23, 12:23, 17.5:2, 15:3, 16:1}` → 旧口径取 17.5（4%），
  整篇条款级标题被套成章级字号；正确应为 15.5。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_D_PATH = Path(__file__).resolve().parents[1] / "earlyz" / "spec" / "decompiler.py"
_spec = importlib.util.spec_from_file_location("decompiler_under_test", _D_PATH)
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)

heading_size = D._heading_size


def test_tie_takes_larger_value():
    """交大反例：12 与 10.5 各一例 → 取 12（标题不会比正文小）。"""
    assert heading_size([12.0, 10.5]) == 12.0


def test_large_pool_keeps_max_when_max_has_support():
    """最大值本身有足够样本（≥15%）时维持旧口径，不被众数拉低。"""
    assert heading_size([16.0, 16.0, 16.0, 15.5, 15.5, 12.0]) == 16.0


def test_outlier_max_is_replaced_by_solid_value():
    """浙江反例：17.5 只占 2/52（4%）→ 不能胜出。"""
    sizes = [15.5] * 23 + [12.0] * 23 + [17.5] * 2 + [15.0] * 3 + [16.0]
    assert heading_size(sizes) == 15.5


def test_outlier_without_solid_candidate_keeps_max():
    """样本全散（没有 ≥25% 的值）时仍取最大值——比乱猜一个中位数安全。"""
    assert heading_size([22.0, 18.0, 14.0, 11.0]) == 22.0


def test_empty_pool_returns_zero():
    assert heading_size([]) == 0.0


@pytest.mark.parametrize("sizes,expected", [
    ([20.0, 16.0, 16.0, 16.0, 16.0], 20.0),      # max 占 20% ≥15% → 保持
    ([20.0] + [16.0] * 9, 16.0),                  # max 占 10% <15% → 落到 16
])
def test_threshold_boundary(sizes, expected):
    assert heading_size(sizes) == expected
