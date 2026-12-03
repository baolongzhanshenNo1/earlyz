"""表格题注编号样式（2026-10-17）：罗马数字 / 阿拉伯数字。

用户要求：IEEE 模板「Tables should be numbered with Roman numerals」要能真的排出来。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(text: str) -> str:
    return (f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


def _docx(path: Path, texts) -> Path:
    body = "".join(_p(t) for t in texts)
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _texts(path: Path):
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p")]


class TestRomanNumbering:
    def _doc(self, tmp_path):
        return _docx(tmp_path / "a.docx", [
            "表 1 仿真参数",
            "图 1 系统结构",
            "TABLE I",
            "This is a Sample of a Table Title",
            "表 1 所示结果为仿真结果",
        ])

    def test_roman_and_idempotent(self, tmp_path):
        doc = self._doc(tmp_path)
        from earlyz.actions.new_actions import (
            set_table_caption_numbering, verify_table_caption_numbering,
        )
        r = set_table_caption_numbering(doc, {"style": "roman"})
        assert r["changed"] is True and r["total"] == 2, r
        texts = _texts(doc)
        assert texts[0] == "表 I 仿真参数", texts
        assert texts[2] == "TABLE II", texts
        assert texts[1] == "图 1 系统结构", texts          # 图题不动
        # C（2026-10-17）：正文引用跟着改号（表 1 → 表 II，因为它是第 2 个表题）
        assert texts[4] == "表 II 所示结果为仿真结果", texts
        assert r["reference_hits"] >= 1
        assert verify_table_caption_numbering(doc, {"style": "roman"}) is True

        r2 = set_table_caption_numbering(doc, {"style": "roman"})
        assert r2["changed"] is False, r2

    def test_back_to_arabic(self, tmp_path):
        doc = self._doc(tmp_path)
        from earlyz.actions.new_actions import set_table_caption_numbering
        set_table_caption_numbering(doc, {"style": "roman"})
        r = set_table_caption_numbering(doc, {"style": "arabic"})
        assert r["changed"] is True
        texts = _texts(doc)
        assert texts[0] == "表 1 仿真参数", texts
        assert texts[2] == "TABLE 2", texts

    def test_follow_references_can_be_disabled(self, tmp_path):
        doc = self._doc(tmp_path)
        from earlyz.actions.new_actions import set_table_caption_numbering
        set_table_caption_numbering(doc, {"style": "roman", "follow_references": False})
        texts = _texts(doc)
        assert texts[0] == "表 I 仿真参数", texts
        assert texts[4] == "表 1 所示结果为仿真结果", texts

    def test_invalid_style(self, tmp_path):
        doc = self._doc(tmp_path)
        from earlyz.actions.new_actions import set_table_caption_numbering
        r = set_table_caption_numbering(doc, {"style": "chinese"})
        assert r["changed"] is False and "error" in r

    def test_template_prose_sets_style(self, tmp_path):
        from tests.test_spec_structure_extras import _BODY_PPR, _p as _tp
        p = tmp_path / "tpl.docx"
        body = _tp("正文示例。", _BODY_PPR) + _tp("Tables should be numbered with Roman numerals.")
        _docx(p, [])  # 先建骨架
        # 用带格式的 body 重建
        doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(p)
        assert (st.get("caption") or {}).get("table_number_style") == "roman"
