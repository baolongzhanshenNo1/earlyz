"""正文结构拆分归一测试（2026-10-09 用户定案两项）。

- 行内序号列表化：引导句/各项/尾句独立成段；标点原样保留；编号后空白删除；
  守卫（无冒号引导、非连续编号、受保护区、含制表符）一律不动。
- 附录标题行内正文拆分：「附录 A 描述…」→ 「附录 A」+ 正文段。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"')


def _r(text: str, spaces: str = "") -> str:
    return f"<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r>"


def _p(*runs: str) -> str:
    return "<w:p>" + "".join(runs) + "</w:p>"


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return path


def _paras(path: Path) -> list[str]:
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return ["".join(t.text or "" for t in p.iter(f"{W}t"))
            for p in root.iter(f"{W}p")]


SEQ_HALF = ("本文主要工作包括：(1) 建立时延与能耗联合优化模型；"
            "(2) 提出基于 Double DQN 的自适应卸载方法；"
            "(3) 通过仿真实验验证方法有效性。全文共六章，第 2 章介绍理论基础，"
            "第 3 章建立系统模型，第 4 章提出方法，第 5 章给出仿真分析，"
            "第 6 章总结全文。")
SEQ_EXPECT = [
    "第 1 章 引言",
    "1.3 本文主要工作与论文结构",
    "本文主要工作包括：",
    "(1)建立时延与能耗联合优化模型；",
    "(2)提出基于 Double DQN 的自适应卸载方法；",
    "(3)通过仿真实验验证方法有效性。",
    "全文共六章，第 2 章介绍理论基础，第 3 章建立系统模型，第 4 章提出方法，"
    "第 5 章给出仿真分析，第 6 章总结全文。",
    "第 2 章 相关技术",
]


class TestEnumerationSplit:
    def test_halfwidth_markers_split_with_punct_preserved(self, tmp_path):
        """主场景：半角 (1)/(2)/(3) → 逐行成列；标点原样；尾句另起。"""
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "a.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("1.3 本文主要工作与论文结构"))
            + _p(_r(SEQ_HALF))
            + _p(_r("第 2 章 相关技术"))))
        stats = normalize_text_structure_in_docx(p)
        assert stats["changed"] is True
        assert stats["enumerations"]["split"] == 1
        assert stats["enumerations"]["items"] == 3
        assert _paras(p) == SEQ_EXPECT

    def test_fullwidth_markers(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "b.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("本文工作包括：（1） 建立模型；（2） 提出方法。尾句在此。"))))
        stats = normalize_text_structure_in_docx(p)
        assert stats["enumerations"]["split"] == 1
        assert _paras(p) == [
            "第 1 章 引言",
            "本文工作包括：",
            "（1）建立模型；",
            "（2）提出方法。",
            "尾句在此。",
        ]

    def test_split_across_runs_keeps_rpr(self, tmp_path):
        """编号跨 run 分布：各拆出段落保留 run 属性。"""
        import re
        from lxml import etree
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "c.docx", (
            _p(_r("第 1 章 引言"))
            + _p('<w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">本文工作包括：(1) 建立模型；</w:t></w:r>',
                 '<w:r><w:t xml:space="preserve">(2) 提出方法。收尾句。</w:t></w:r>')))
        stats = normalize_text_structure_in_docx(p)
        assert stats["enumerations"]["split"] == 1
        texts = _paras(p)
        assert "(2)提出方法。" in texts
        root = etree.fromstring(zipfile.ZipFile(p).read("word/document.xml"))
        for para in root.iter(f"{W}p"):
            t = "".join(x.text or "" for x in para.iter(f"{W}t"))
            if t.startswith("(1)"):
                rpr = para.find(f"{W}r/{W}rPr")
                assert rpr is not None and rpr.find(f"{W}b") is not None

    def test_idempotent(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "d.docx", (
            _p(_r("第 1 章 引言")) + _p(_r(SEQ_HALF))))
        normalize_text_structure_in_docx(p)
        again = normalize_text_structure_in_docx(p)
        assert again["changed"] is False

    def test_guard_no_colon_lead(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "e.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("本文工作包括(1) 建立模型；(2) 提出方法。"))))
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_guard_non_consecutive_numbers(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "f.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("本文工作包括：(1) 建立模型；(3) 提出方法。"))))
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_guard_before_first_chapter(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "g.docx", _p(_r(SEQ_HALF)))
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_guard_after_references(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "h.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("参考文献"))
            + _p(_r("[1] 某文献。(2) 另一样式。(3) 第三项。"))
            + _p(_r("本文工作包括：(1) 建立模型；(2) 提出方法。"))))
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_guard_tabs(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "i.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("本文工作包括：(1) 建立模型；\t(2) 提出方法。"))))
        assert normalize_text_structure_in_docx(p)["changed"] is False


class TestAppendixSplit:
    def test_appendix_heading_inline_body_split(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "ap.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("致谢"))
            + _p(_r("感谢师长与同学。"))
            + _p(_r("附录 A 公式(3-5) 的 NP-hard 性证明（详细证明置于此处，正文从略）"))))
        stats = normalize_text_structure_in_docx(p)
        assert stats["appendix"]["split"] == 1
        assert _paras(p)[-2:] == [
            "附录 A",
            "公式(3-5) 的 NP-hard 性证明（详细证明置于此处，正文从略）",
        ]

    def test_appendix_alone_unchanged(self, tmp_path):
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        p = _docx(tmp_path / "ap2.docx", (
            _p(_r("第 1 章 引言"))
            + _p(_r("致谢"))
            + _p(_r("附录 A"))
            + _p(_r("附录"))
            + _p(_r("附录 B：说明"))))
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_zone_guard_mid_body_sentence(self, tmp_path):
        """正文中部以「附录 A …」开头的句子不拆（末尾 15 段外 / 无后部标题）。"""
        from earlyz.pipeline.text_split import normalize_text_structure_in_docx
        body = _p(_r("第 1 章 引言")) + _p(_r("附录 A 给出了补充说明。"))
        body += "".join(_p(_r(f"第 {i} 段正文内容较长用于占位。")) for i in range(20))
        p = _docx(tmp_path / "ap3.docx", body)
        assert normalize_text_structure_in_docx(p)["changed"] is False

    def test_copied_workfile_in_place(self, tmp_path):
        """normalize_text_structure_in_copy：上游已复制 → 就地处理不外移。"""
        import shutil
        from earlyz.pipeline.text_split import normalize_text_structure_in_copy
        work = tmp_path / "work"
        work.mkdir()
        src = _docx(work / "x.docx", (
            _p(_r("第 1 章 引言")) + _p(_r(SEQ_HALF))))
        out, stats = normalize_text_structure_in_copy(src, work)
        assert stats["changed"] is True
        assert Path(out) == src
        assert not (work / "x.textsplit.tmp").exists()
