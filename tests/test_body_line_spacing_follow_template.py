"""EZI-0045：正文行距期望只能来自模板正文段落（``body_paragraphs`` 口径）。

修前实测（3 对重编译，判定层 ``正文行距(line/lineRule)`` 全 FAIL）：

============  ==========================  ====================
样本          模板期望（判定层）            修前产物
============  ==========================  ====================
矿大 3-3-1    360/auto（1.50 倍）80/146 段  300/auto（1.25 倍）
中南民族表格  360/exact 12/33 段           300/auto（1.25 倍）
计算机学报    280/atLeast 11/11 段         240/auto（1.00 倍）
============  ==========================  ====================

偏差是**双向**的（既有偏小 300/240，也有偏大 480/440）：不是"没设行距"，是**样本域
取错**。``spec/decompiler._template_body_line`` 的样本池只收「正文类角色 + 文本 >10 字
+ 封面区外」的段落，且只统计段落**直接**设值；判定层 ``body_paragraphs`` 收的是
「非表格 + 无 outlineLvl + 非 TOC 样式 + 有文字 + 非表单标签」的**全部**段落。

同一份矿大模板：判定层看到 80 段 ``360/auto``（标题/摘要/关键词这些非 body 角色段），
引擎只看到 40 段 ``300/auto``（封面表单段的直接设值）→ 产物整篇 1.25 倍。所以修复不是
改换算，而是把引擎侧的**期望值**锚到判定层同一口径（``compile_document`` 里
``_align_body_line_with_template``）。

本文件锁死五条机制：

* 期望值 = 模板正文段落实测众数（与判定层同一取样/取值函数，短行/非 body 角色照样
  参与投票）；
* ``auto`` / ``exact`` / ``atLeast`` 三种 lineRule 原样保留，不被改成 auto；
* ``auto`` 下 ``w:line`` 是 240 分之一英寸（240=单倍、300=1.25、360=1.5、480=2.0），
  ``exact``/``atLeast`` 下是 twip——两条写入口径各自按原值落；
* 模板双峰时取众数（不是最大值、不是第一个）；
* 幂等：同一文档重复执行，行距不变。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 正文段落文本必须 >10 字（decompiler 的正文样本池下限；短行在旧口径里被直接丢掉）
BODY_TEXT = "本合同经甲乙双方签字盖章后生效，双方应严格履行各自义务"


def _r(text: str) -> str:
    rpr = '<w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体"/><w:sz w:val="24"/></w:rPr>'
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, spacing: str | None = None, pstyle: str | None = None) -> str:
    ppr = ""
    if pstyle or spacing:
        ppr = ("<w:pPr>" + (f'<w:pStyle w:val="{pstyle}"/>' if pstyle else "")
               + (spacing or "") + "</w:pPr>")
    return f"<w:p>{ppr}{_r(text)}</w:p>"


def _docx(path: Path, body: str, normal_spacing: str | None = None,
          extra_styles: str = "") -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    style_ppr = f"<w:pPr>{normal_spacing}</w:pPr>" if normal_spacing else ""
    styles = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>'
        f'<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        f'<w:name w:val="Normal"/>{style_ppr}</w:style>{extra_styles}</w:styles>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _body_rule(tmp_path: Path, body: str, normal_spacing: str | None = None):
    """编译模板 spec → 跑 EZI-0045 锚定 → 返回 (info, body 规则 expected)。"""
    from earlyz.pipeline.format_compiler import _align_body_line_with_template
    from earlyz.spec.compilers import compile_format_spec

    tpl = _docx(tmp_path / "tpl.docx", body, normal_spacing)
    comp = compile_format_spec("uploaded_template_docx", str(tpl), "thesis")
    info = _align_body_line_with_template(comp.spec, str(tpl))
    rules = [r for r in comp.spec.rules if r.rule_id == "rule:tpl.body"]
    assert rules, "模板未产出 rule:tpl.body"
    return info, rules[0].expected


def _some(n: int, spacing: str, text: str = BODY_TEXT) -> str:
    return "".join(_p(text, spacing) for _ in range(n))


class TestExpectationFollowsTemplateBodyPool:
    """期望值 = 模板正文段落众数（判定层 ``body_paragraphs`` 同一口径）。"""

    def test_short_and_non_body_lines_count(self, tmp_path):
        """短行/非 body 角色段落照样参与投票（矿大形态）。

        修前：引擎只统计「>10 字 + 正文类角色」的直接设值 → 3 段长文的 300/auto
        当众数；判定层看到 5 段短行 360/auto + 3 段长文 300/auto → 360/auto。
        """
        body = _some(3, '<w:spacing w:line="300" w:lineRule="auto"/>')
        body += _some(8, '<w:spacing w:line="360" w:lineRule="auto"/>', "内容摘要")
        body += _some(1, '<w:spacing w:line="300" w:lineRule="auto"/>')
        info, exp = _body_rule(tmp_path, body)
        assert info["applied"] is True
        assert info["before"] == "300/auto"      # decompiler 旧口径抽出来的错值
        assert (exp.get("line"), exp.get("line_rule")) == (360, "auto")

    def test_exact_rule_preserved(self, tmp_path):
        """模板真写固定行距时照抄，lineRule 不得被改成 auto（中南民族形态）。"""
        body = _some(5, '<w:spacing w:line="360" w:lineRule="exact"/>')
        body += _some(2, '<w:spacing w:line="300" w:lineRule="auto"/>')
        _, exp = _body_rule(tmp_path, body)
        assert (exp.get("line"), exp.get("line_rule")) == (360, "exact")

    def test_at_least_rule_preserved(self, tmp_path):
        """atLeast 同样原样保留（计算机学报 280/atLeast 形态）。"""
        body = _some(5, '<w:spacing w:line="280" w:lineRule="atLeast"/>')
        body += _some(1, '<w:spacing w:line="240" w:lineRule="auto"/>')
        _, exp = _body_rule(tmp_path, body)
        assert (exp.get("line"), exp.get("line_rule")) == (280, "atLeast")

    def test_two_peaks_take_mode(self, tmp_path):
        """双峰取众数（不是最大值）：360×5 压过 480×3。"""
        body = _some(5, '<w:spacing w:line="360" w:lineRule="auto"/>')
        body += _some(3, '<w:spacing w:line="480" w:lineRule="auto"/>')
        _, exp = _body_rule(tmp_path, body)
        assert (exp.get("line"), exp.get("line_rule")) == (360, "auto")

    def test_default_paragraph_style_fallback(self, tmp_path):
        """正文段一个都没设 → 模板默认段落样式（判定层同一条兜底链）。"""
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        _, exp = _body_rule(tmp_path, body,
                            normal_spacing='<w:spacing w:line="480" w:lineRule="auto"/>')
        assert (exp.get("line"), exp.get("line_rule")) == (480, "auto")

    def test_no_line_anywhere_keeps_decompiler_fallback(self, tmp_path):
        """模板完全没有行距 → 不改 spec（判定层 N-A），保留 decompiler 的单倍兜底。"""
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        info, exp = _body_rule(tmp_path, body)
        assert info["applied"] is False
        assert (exp.get("line"), exp.get("line_rule")) == (240, "auto")


class TestLineUnitConversion:
    """写入口径：auto 用 240 分之一英寸，exact/atLeast 用 twip，均按原值落。"""

    @pytest.mark.parametrize("mult,expect", [(1.0, 240), (1.25, 300), (1.5, 360), (2.0, 480)])
    def test_multiple_spacing_to_240ths(self, tmp_path, mult, expect):
        """倍数 → ``w:line``（×240）+ ``lineRule=auto``。"""
        from lxml import etree

        from earlyz.actions.new_actions import set_paragraph_format

        target = _docx(tmp_path / f"m{mult}.docx", _p("标题") + _p(BODY_TEXT))
        res = set_paragraph_format(target, {
            "selector": {"paragraph_index": 1},
            "properties": {"line_spacing": mult},
        })
        assert res.get("ok") is not False
        root = etree.fromstring(zipfile.ZipFile(target).read("word/document.xml"))
        spacing = list(root.iter(f"{W}p"))[1].find(f"{W}pPr/{W}spacing")
        assert spacing.get(f"{W}line") == str(expect)
        assert spacing.get(f"{W}lineRule") == "auto"

    @pytest.mark.parametrize("line", [240, 300, 360, 480])
    @pytest.mark.parametrize("rule", ["exact", "atLeast", "auto"])
    def test_twips_written_verbatim(self, tmp_path, line, rule):
        """exact/atLeast 的 twip 与 auto 的 240 分之一英寸都原值写，不换算、不改规则。"""
        from lxml import etree

        from earlyz.actions.new_actions import set_paragraph_format

        target = _docx(tmp_path / f"l{line}_{rule}.docx", _p("标题") + _p(BODY_TEXT))
        res = set_paragraph_format(target, {
            "selector": {"paragraph_index": 1},
            "properties": {"line": line, "line_rule": rule},
        })
        assert res.get("ok") is not False
        root = etree.fromstring(zipfile.ZipFile(target).read("word/document.xml"))
        spacing = list(root.iter(f"{W}p"))[1].find(f"{W}pPr/{W}spacing")
        assert spacing.get(f"{W}line") == str(line)
        assert spacing.get(f"{W}lineRule") == rule

    def test_spec_value_survives_write(self, tmp_path):
        """模板给什么数就写什么数：spec 的 line/line_rule 写到产物段落上不变形。"""
        from lxml import etree

        from earlyz.actions.new_actions import set_paragraph_format
        from earlyz.validation.layout_fidelity import (
            _load_docx, body_paragraphs, document_paragraphs,
        )

        body = _some(4, '<w:spacing w:line="360" w:lineRule="exact"/>')
        _, exp = _body_rule(tmp_path, body)
        target = _docx(tmp_path / "apply.docx", _p("标题") + _some(3, ""))
        set_paragraph_format(target, {
            "selector": {"semantic_role": "body"},
            "properties": {"line": exp["line"], "line_rule": exp["line_rule"]},
        })
        # 直接读 XML 与判定层取样都必须是 360/exact
        root = etree.fromstring(zipfile.ZipFile(target).read("word/document.xml"))
        vals = {(sp.get(f"{W}line"), sp.get(f"{W}lineRule"))
                for p in root.iter(f"{W}p")
                for sp in p.iter(f"{W}spacing")}
        assert ("360", "exact") in vals
        props = body_paragraphs(document_paragraphs(_load_docx(target)))
        assert any(p["line"] == 360 and p["line_rule"] == "exact" for p in props)


class TestProductXmlAfterAlignment:
    """产物 XML 硬断言（EZI-0045 守卫）：锚定后写进去的是模板的 360/auto；
    用基线（decompiler）值 300/auto 写同一份产物，XML 就是 300/auto——摆回基线
    的产物形态。这条断言不依赖 helper 存在与否，直接看 ``w:spacing``。"""

    @staticmethod
    def _spacings(path) -> set[tuple[str, str]]:
        from lxml import etree

        root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
        return {(sp.get(f"{W}line"), sp.get(f"{W}lineRule"))
                for p in root.iter(f"{W}p")
                for sp in p.iter(f"{W}spacing")}

    @staticmethod
    def _apply(path, line, rule) -> None:
        from earlyz.actions.new_actions import set_paragraph_format

        set_paragraph_format(path, {
            "selector": {"semantic_role": "body"},
            "properties": {"line": line, "line_rule": rule},
        })

    def test_product_written_with_template_value(self, tmp_path):
        # 模板：5 段短行 360/auto（判定层算正文，decompiler 旧池不收）+ 3 段长文 300/auto
        body = _some(3, '<w:spacing w:line="300" w:lineRule="auto"/>')
        body += _some(8, '<w:spacing w:line="360" w:lineRule="auto"/>', "内容摘要")
        body += _some(1, '<w:spacing w:line="300" w:lineRule="auto"/>')
        tpl = _docx(tmp_path / "tpl.docx", body)

        # 基线取值（decompiler）：300/auto —— 产物被刷成 1.25 倍的来源
        from earlyz.spec.decompiler import decompile_template

        base = next(r for r in decompile_template(tpl).rules
                    if r.rule_id == "rule:tpl.body").expected
        assert (base["line"], base["line_rule"]) == (300, "auto")

        # 锚定后（判定层同口径）：360/auto
        _, exp = _body_rule(tmp_path, body)
        assert (exp["line"], exp["line_rule"]) == (360, "auto")

        # 正例：产物 XML 必须是 w:line=360 w:lineRule=auto
        prod = _docx(tmp_path / "prod.docx", _p("标题") + _some(4, ""))
        self._apply(prod, exp["line"], exp["line_rule"])
        assert self._spacings(prod) == {("360", "auto")}

        # 负例：同一份产物用基线值写 → 300/auto（摆回基线时门禁必须看见的红）
        prod_bad = _docx(tmp_path / "prod_bad.docx", _p("标题") + _some(4, ""))
        self._apply(prod_bad, base["line"], base["line_rule"])
        assert self._spacings(prod_bad) == {("300", "auto")}


class TestIdempotent:
    """幂等：同一文档跑两次，行距不得变化。"""

    def test_align_twice_same_value(self, tmp_path):
        from earlyz.pipeline.format_compiler import _align_body_line_with_template
        from earlyz.spec.compilers import compile_format_spec

        body = _some(5, '<w:spacing w:line="360" w:lineRule="auto"/>')
        body += _some(3, '<w:spacing w:line="300" w:lineRule="auto"/>', "内容摘要")
        tpl = _docx(tmp_path / "tpl.docx", body)
        comp = compile_format_spec("uploaded_template_docx", str(tpl), "thesis")
        first = _align_body_line_with_template(comp.spec, str(tpl))
        second = _align_body_line_with_template(comp.spec, str(tpl))
        assert first["after"] == second["after"] == "360/auto"
        # 第二次跑：before 已经是上一次写过的值，行距不再变化
        assert second["before"] == "360/auto"

    def test_reapply_writer_is_noop(self, tmp_path):
        """同一动作跑第二次：文档 XML 逐字节不变（`changed` 只是"处理过"的回报，
        不做值比较——幂等看的是产物，不是这个标志）。"""
        from earlyz.actions.new_actions import set_paragraph_format

        target = _docx(tmp_path / "twice.docx", _p("标题") + _some(3, ""))
        params = {"selector": {"semantic_role": "body"},
                  "properties": {"line": 360, "line_rule": "auto"}}
        set_paragraph_format(target, params)
        once = zipfile.ZipFile(target).read("word/document.xml")
        set_paragraph_format(target, params)
        twice = zipfile.ZipFile(target).read("word/document.xml")
        assert once == twice

    def test_judge_fact_unchanged_after_reapply(self, tmp_path):
        """判定层 fact 在重复写入后不变（幂等的验收口径）。"""
        from earlyz.actions.new_actions import set_paragraph_format
        from earlyz.validation.layout_fidelity import _load_docx, line_spacing_fact

        target = _docx(tmp_path / "fact.docx", _some(4, "") + _p("标题"))
        params = {"selector": {"semantic_role": "body"},
                  "properties": {"line": 360, "line_rule": "auto"}}
        set_paragraph_format(target, params)
        first = line_spacing_fact(_load_docx(target))
        set_paragraph_format(target, params)
        second = line_spacing_fact(_load_docx(target))
        # 「标题」短段同样是 body 角色 → 5 段全部带 360/auto；重复写入不再变化
        assert (first["line"], first["rule"], first["n"]) == \
               (second["line"], second["rule"], second["n"]) == (360, "auto", 5)
