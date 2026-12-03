"""字体名归一：替代字体映射与去重。"""
from __future__ import annotations

import pytest

from earlyz.tools.fonts import normalize_font, normalize_font_field, normalize_font_fields


class TestSingleFont:
    @pytest.mark.parametrize("src,expected", [
        ("Liberation Serif", "Times New Roman"),
        ("liberation sans", "Arial"),
        ("Noto Serif SC", "宋体"),
        ("Noto Serif CJK SC", "宋体"),
        ("Noto Sans SC", "黑体"),
        ("Source Han Serif SC", "宋体"),
        ("宋体", "宋体"),
        ("黑体", "黑体"),
        ("Times New Roman", "Times New Roman"),
        ("方正小标宋简体", "方正小标宋简体"),   # 未知字体原样保留
        ("", ""),
    ])
    def test_map(self, src, expected):
        assert normalize_font(src) == expected


class TestFontField:
    def test_semicolon_list_dedup(self):
        # 宋体 与 SimSun 是同一字体，归一后只留一个
        assert normalize_font_field("宋体;SimSun") == "宋体"

    def test_substitute_in_list(self):
        assert normalize_font_field("Noto Serif SC;宋体") == "宋体"

    def test_ascii_kept(self):
        assert normalize_font_field("Times New Roman") == "Times New Roman"

    def test_unknown_list_kept(self):
        assert normalize_font_field("方正小标宋简体;FZXBSJW") == "方正小标宋简体;FZXBSJW"


class TestNormalizeFields:
    def test_mutates_expected(self):
        exp = {"font_east_asia": "Noto Serif SC", "font_ascii": "Liberation Serif",
               "font_size_pt": 10.5}
        assert normalize_font_fields(exp) is True
        assert exp["font_east_asia"] == "宋体"
        assert exp["font_ascii"] == "Times New Roman"
        assert exp["font_size_pt"] == 10.5

    def test_no_change_returns_false(self):
        exp = {"font_east_asia": "宋体", "font_ascii": "Times New Roman"}
        assert normalize_font_fields(exp) is False
