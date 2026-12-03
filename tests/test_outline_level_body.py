"""outlineLvl 深层的语义：7 级以下当正文，不是标题。

Word 的「正文文本」是 outlineLvl=9，但源文档常误写成 8（劳动合同实测 107 段），
被判成 heading9 后不走正文规则 → 没有首行缩进。真标题不会到这么深。
"""
from lxml import etree

from earlyz.ir.analyzer import _heading_level

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _ppr(val):
    return etree.fromstring(
        f'<w:pPr xmlns:w="{W[1:-1]}"><w:outlineLvl w:val="{val}"/></w:pPr>'
    )


class TestDeepOutlineIsBody:
    def test_blank_text_level_9(self):
        assert _heading_level(_ppr(9), None) is None

    def test_mis_authored_level_8(self):
        assert _heading_level(_ppr(8), None) is None

    def test_level_6_is_body(self):
        assert _heading_level(_ppr(6), None) is None

    def test_real_headings_keep_level(self):
        assert _heading_level(_ppr(0), None) == 1
        assert _heading_level(_ppr(1), None) == 2
        assert _heading_level(_ppr(2), None) == 3
        assert _heading_level(_ppr(5), None) == 6

    def test_no_outline_no_style(self):
        assert _heading_level(None, None) is None
