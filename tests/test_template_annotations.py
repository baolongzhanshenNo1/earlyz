"""模板注解层解析测试（2026-10-27 交大本科回归）。

背景：交大本科模板把版式要求写在 106 个文本框里，引擎把说明句当正文/标题
样例统计，导致 body 丢缩进、heading1 被认成五号宋体，产物版式全错。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from earlyz.spec.annotations import (
    annotation_summary,
    extract_annotations,
    is_instruction,
    merge_annotations,
    parse_annotation,
)
from earlyz.spec.compilers import compile_format_spec

JD_TPL = Path(r"<corpus-root>/本科-各校/上海交通大学本科生毕业设计（论文）模板--中文模板.docx")
CJC_TPL_CANDIDATES = [
    Path(r"<attachments>/CJC-Templet_Word2003.docx"),
    Path(r"<journal-corpus-root>/计算机学报/CJC-Templet_Word2003.docx"),
]


class TestInstructionDetection:
    @pytest.mark.parametrize("text", [
        "一级标题三号黑体居中加粗，上下各空一行。",
        "正文: 中文为五号宋体，英文为五号Times New Roman，首行缩进二个字符",
        "四号黑体居中",
        "摘要正文五号宋体，首行缩进二个字符，单倍行距。300-500字。",
    ])
    def test_instruction_like(self, text):
        assert is_instruction(text) is True

    @pytest.mark.parametrize("text", [
        "1 引言（黑体4号）",          # 真标题带行内注记，不能排除
        "1.1 研究背景",
        "第二章 系统设计（黑体三号）",
        "关键词：排版；格式",         # 真关键词行
        "均质充量压缩着火（HCCI）燃烧，作为一种能有效实现高效低污染的燃烧方式",
    ])
    def test_real_content(self, text):
        assert is_instruction(text) is False


class TestParseAnnotation:
    def test_heading_size_font_bold_center(self):
        a = parse_annotation("一级标题三号黑体居中加粗，上下各空一行。")
        assert a is not None
        assert a.role == "heading1"
        assert a.size_pt == 16.0
        assert a.font_ea == "黑体"
        assert a.bold is True
        assert a.jc == "center"

    def test_body_indent_and_single_line(self):
        a = parse_annotation("正文: 中文为五号宋体，英文为五号Times New Roman，首行缩进二个字符，单倍行距")
        assert a is not None
        assert a.role == "body"
        assert a.size_pt == 10.5
        assert a.indent2 is True
        assert a.line == 240

    def test_title_subject_not_stolen_by_abstract(self):
        a = parse_annotation("英文论文大摘要题目，三号Times New Roman居中加黑，一律用大写字母")
        assert a is not None
        assert a.role == "title_en"

    def test_leveled_heading_not_title(self):
        a = parse_annotation("二级标题序数，二级标题为黑体四号，单倍行距，首行缩进2字符。")
        assert a is not None
        assert a.role == "heading2"


@pytest.mark.skipif(not JD_TPL.exists(), reason="交大本科模板 fixture 缺失")
class TestJiaoTongTemplate:
    def test_annotations_extracted(self):
        anns = extract_annotations(JD_TPL)
        roles = annotation_summary(anns)["by_role"]
        assert roles.get("heading1", 0) >= 1
        assert roles.get("body", 0) >= 1

    def test_spec_overridden_by_annotations(self):
        spec = compile_format_spec("uploaded_template_docx", str(JD_TPL), "thesis").spec
        by = {r.rule_id.split(".")[-1]: (r.expected or {}) for r in spec.rules}
        h1 = by.get("heading1") or {}
        body = by.get("body") or {}
        assert h1.get("font_size_pt") == 16.0
        assert h1.get("font_east_asia") == "黑体"
        assert h1.get("bold") is True
        assert h1.get("jc") == "center"
        assert body.get("ind_first_line_chars") == 200
        assert body.get("font_size_pt") == 10.5

    def test_body_never_bold_from_minority_samples(self):
        """封面字段段混进 body 池时，不能把整篇正文刷成粗体。"""
        spec = compile_format_spec("uploaded_template_docx", str(JD_TPL), "thesis").spec
        body = next(r.expected for r in spec.rules if r.rule_id.endswith(".body"))
        assert not body.get("bold")

    def test_applied_list_recorded(self):
        """注解层要么真正改了规则，要么规则本来就对——两者都要求结果正确。

        2026-10-28：body 缩进改成样例也能取到 200 后，body 不再出现在 applied 里
        （没有变化就没有应用记录），断言要从「记录」改成「结果」。
        """
        spec = compile_format_spec("uploaded_template_docx", str(JD_TPL), "thesis").spec
        applied = (spec.structure or {}).get("annotation_applied") or []
        assert applied, "注解层应至少应用一条规则"
        assert any(a["role"] == "heading1" for a in applied)
        body = next(r.expected for r in spec.rules if r.rule_id.endswith(".body"))
        assert body.get("ind_first_line_chars") == 200


class TestMergePolicy:
    def test_majority_vote_not_last_wins(self):
        from earlyz.spec.models import FormatRule, FormatSpec

        spec = FormatSpec(spec_id="t", name="t", domain="thesis", source_type="uploaded_template_docx")
        spec.rules = [
            # 正文 12pt、标题 10.5pt —— 标题比正文还小，属「引擎取值不合理」，
            # 这种才允许被注解覆盖（覆盖策略见 merge_annotations）。
            FormatRule(rule_id="rule:tpl.body", selector={}, expected={"font_size_pt": 12.0}),
            FormatRule(rule_id="rule:tpl.heading1", selector={}, expected={"font_size_pt": 10.5}),
        ]
        anns = [parse_annotation("一级标题三号黑体居中加粗") for _ in range(3)]
        anns.append(parse_annotation("一级标题四号黑体居中"))
        applied = merge_annotations(spec, anns)
        assert applied
        h1 = next(r for r in spec.rules if r.rule_id.endswith(".heading1"))
        assert h1.expected["font_size_pt"] == 16.0  # 三号 3 票 > 四号 1 票

    def test_body_existing_font_not_overridden(self):
        """公文模板实测：正文仿宋不能被注解里的「宋体」改掉（只补缺，不覆盖）。"""
        from earlyz.spec.models import FormatRule, FormatSpec

        spec = FormatSpec(spec_id="t", name="t", domain="thesis", source_type="uploaded_template_docx")
        spec.rules = [
            FormatRule(rule_id="rule:tpl.body", selector={},
                       expected={"font_east_asia": "仿宋_GB2312", "font_size_pt": 16.0}),
            FormatRule(rule_id="rule:tpl.heading1", selector={}, expected={"font_size_pt": 16.0}),
        ]
        merge_annotations(spec, [parse_annotation("正文用宋体，首行缩进2字符")])
        body = next(r for r in spec.rules if r.rule_id.endswith(".body"))
        assert body.expected["font_east_asia"] == "仿宋_GB2312"
        assert body.expected["ind_first_line_chars"] == 200  # 缺的属性仍然补
