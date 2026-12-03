"""源文档说明文字检测（只提示、不删）。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from earlyz.validation.source_hygiene import detect_instruction_paragraphs


def _ir(texts):
    return SimpleNamespace(paragraphs=[
        SimpleNamespace(text=t, semantic_role="body") for t in texts
    ])


class TestDetection:
    def test_finds_template_instructions(self):
        ir = _ir([
            "均质充量压缩着火（HCCI）燃烧是一种高效低污染的燃烧方式，本文研究其数值模拟方法。",
            "三号黑体居中，上下各空一行。",
            "空一行空一行",
            "摘要正文五号宋体，首行缩进二个字符，单倍行距。300-500字。",
        ])
        res = detect_instruction_paragraphs(ir)
        assert res["count"] == 3
        assert any("三号黑体" in s for s in res["samples"])
        assert res["note"]

    def test_clean_document_no_hits(self):
        ir = _ir([
            "本文提出一种新的燃烧模型。",
            "实验结果表明该模型在中低负荷下误差小于 5%。",
            "参考文献按 GB/T 7714 格式著录。",
        ])
        assert detect_instruction_paragraphs(ir)["count"] == 0

    def test_limit_and_truncation(self):
        ir = _ir(["宋体五号，首行缩进两个字符"] * 5)
        res = detect_instruction_paragraphs(ir, limit=2)
        assert res["count"] == 2
        assert all(len(i["text"]) <= 160 for i in res["items"])


@pytest.mark.skipif(
    not Path(r"<corpus-root>/_裸内容/本科-各校/上海交通大学本科生毕业设计（论文）中文.docx").exists(),
    reason="交大源文档 fixture 缺失",
)
def test_jiaotong_source_has_instructions():
    from earlyz.ir.analyzer import analyze_document

    ir = analyze_document(r"<corpus-root>/_裸内容/本科-各校/上海交通大学本科生毕业设计（论文）中文.docx")
    res = detect_instruction_paragraphs(ir)
    assert res["count"] >= 10
