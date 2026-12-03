"""EZI-0017：正文行距必须随模板（lineRule 类型 + 数值），不该凭空造值。

修前实测（`result14_ezi15.json`，逐份读 document.xml）：

| 模板 | 模板正文行距 | 修前产物 |
|---|---|---|
| 合同/中介合同 | 未设 ×85、360/auto ×5、520/exact ×1 | 560/exact ×91（全篇） |
| 合同/保管合同 | 未设 ×76、240/auto ×4、360/auto ×3 | 560/exact ×84（全篇） |
| 本科-各校/交大中期 | 400/atLeast ×6、未设 ×2 | 500/exact ×8（全篇） |
| 本科/本科论文 | 360/auto（1.5 倍） | 460/exact |

三个独立缺陷叠在一起（都不是硬编码，全是"把不该算的行距算成模板的行距"）：

1. **文档默认样式被当成正文行距**：中介/保管模板的 `Normal` 样式是 `560/exact`，
   正文段落本身一段都没直接设；`decompiler._collect_samples` 的 `_eff()` 把继承值
   折进 body 样本池 → 众数 560/exact → `set_paragraph_format` 给全篇写直接
   `560/exact`。
2. **表单标签/短行/示例行被当正文样本**：交大中期的 body 池 7 条里 4 条是
   「学生姓名:/专    业:」这类表单标签（`500/exact`），真正文 6 段（`400/atLeast`）
   是 `list_item` 角色、根本没进池。
3. **模板注记覆盖样例**：本科论文模板注记「正文行间距固定为23磅」把 body 池刷成
   `460/exact`，而模板正文 33 段是 `360/auto`。

本文件的用例锁死四条机制：
* `lineRule=auto / atLeast / exact` 三种规则都随模板（A5）；
* 文档默认样式（Normal / docDefaults）不参与正文行距众数；
* 模板注记只补缺、不覆盖正文段落的实际取值；
* 正文段一段都没取值时才走默认样式 / 单倍兜底，不凭空造别的值。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 正文段落文本必须 >10 字（与 EZI-0017 实测口径一致：短行是表单标签/签名栏）
BODY_TEXT = "本合同经甲乙双方签字盖章后生效，双方应严格履行各自义务"


def _r(text: str) -> str:
    rpr = '<w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体"/><w:sz w:val="24"/></w:rPr>'
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, spacing: str | None = None, pstyle: str | None = None) -> str:
    ppr = ""
    if pstyle or spacing:
        ppr = "<w:pPr>" + (f'<w:pStyle w:val="{pstyle}"/>' if pstyle else "") + (spacing or "") + "</w:pPr>"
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


def _body_rule(path: Path):
    from earlyz.spec.decompiler import decompile_template

    spec = decompile_template(path, domain="thesis")
    body = [r for r in spec.rules if r.rule_id.endswith(".body")]
    assert body, "模板未产出 body 规则"
    return spec, (body[0].expected or {})


class TestBodyLineFollowsTemplate:
    """A5：auto / atLeast / exact 三种 lineRule 都随模板。"""

    def test_auto_not_style_inherited_560(self, tmp_path):
        """中介/保管形态：Normal=560/exact，正文 5 段 360/auto、1 段 520/exact。

        继承值不得成为正文行距（修前 560/exact 全篇），取直接设值众数 360/auto。
        """
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        body += "".join(_p(BODY_TEXT, '<w:spacing w:line="360" w:lineRule="auto"/>')
                        for _ in range(5))
        body += _p(BODY_TEXT, '<w:spacing w:line="520" w:lineRule="exact"/>')
        tpl = _docx(tmp_path / "auto.docx", body,
                    normal_spacing='<w:spacing w:line="560" w:lineRule="exact"/>')
        spec, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (360, "auto")
        assert spec.structure["body_line_source"]["paragraphs"]["dist"] == {
            "360/auto": 5, "520/exact": 1}

    def test_at_least_follows_template(self, tmp_path):
        """交大中期形态：正文 6 段 400/atLeast（短表单标签 500/exact 不算正文）。"""
        body = "".join(_p(BODY_TEXT, '<w:spacing w:line="400" w:lineRule="atLeast"/>')
                       for _ in range(6))
        body += _p("学生姓名:", '<w:spacing w:line="500" w:lineRule="exact"/>')
        body += _p("填表说明", '<w:spacing w:line="500" w:lineRule="exact"/>')
        tpl = _docx(tmp_path / "atleast.docx", body)
        _, exp = _body_rule(tpl)
        assert exp.get("line") == 400
        assert exp.get("line_rule") == "atLeast"

    def test_exact_follows_template(self, tmp_path):
        """模板真写固定值时照抄（exact 也要随模板，不能一律改成 auto）。"""
        body = "".join(_p(BODY_TEXT, '<w:spacing w:line="460" w:lineRule="exact"/>')
                       for _ in range(3))
        body += _p(BODY_TEXT, '<w:spacing w:line="300" w:lineRule="exact"/>')
        tpl = _docx(tmp_path / "exact.docx", body)
        _, exp = _body_rule(tpl)
        assert exp.get("line") == 460
        assert exp.get("line_rule") == "exact"

    def test_explicit_paragraph_style_counts(self, tmp_path):
        """正文段显式挂 pStyle（期刊形态）→ 该样式链的行距算数（IEEE 240/exact）。"""
        extra = ('<w:style w:type="paragraph" w:styleId="PARA"><w:name w:val="PARA"/>'
                 '<w:basedOn w:val="Normal"/><w:pPr>'
                 '<w:spacing w:line="240" w:lineRule="exact"/></w:pPr></w:style>')
        body = "".join(_p(BODY_TEXT, pstyle="PARA") for _ in range(4))
        tpl = _docx(tmp_path / "pstyle.docx", body, extra_styles=extra)
        _, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (240, "exact")


class TestBodyLineFallback:
    """正文段完全没有取值 → 默认样式 / 单倍兜底，不凭空造别的值。"""

    def test_default_style_used_when_body_sets_nothing(self, tmp_path):
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        tpl = _docx(tmp_path / "style_only.docx", body,
                    normal_spacing='<w:spacing w:line="560" w:lineRule="exact"/>')
        spec, exp = _body_rule(tpl)
        # 正文段一个值都没有 → 默认段落样式兜底（判定层同口径），不是 240 也不是别的
        assert (exp.get("line"), exp.get("line_rule")) == (560, "exact")
        assert spec.structure["body_line_source"]["paragraphs"] is None

    def test_no_line_anywhere_falls_back_to_single_spacing(self, tmp_path):
        """CJC 形态：模板完全没有行距设置 → 单倍行距 240/auto（旧口径保留）。"""
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        tpl = _docx(tmp_path / "none.docx", body)
        _, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (240, "auto")

    def test_reference_example_lines_not_body_line(self, tmp_path):
        """参考文献格式示例行（「[编号] 作者. 题目…」）不是正文，不能定正文行距。"""
        body = "".join(
            _p("[编号]  作者(外国人姓在前). 文章题目(英文题目首字母大写). 期刊名, 年, 卷(期): 页码",
               '<w:spacing w:line="280" w:lineRule="atLeast"/>') for _ in range(6))
        body += "".join(_p(BODY_TEXT) for _ in range(4))
        tpl = _docx(tmp_path / "refs_example.docx", body)
        _, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (240, "auto")


class TestAnnotationIsFillOnly:
    """注记只补缺不覆盖（与 spec/annotations 的正文策略一致）。"""

    ANNOT = "（宋体小4，正文行间距固定为23磅，字符间距为标准）"

    def test_annotation_does_not_override_direct(self, tmp_path):
        """本科论文形态：注记说 23 磅，模板正文是 360/auto → 取 360/auto。"""
        body = "".join(_p(BODY_TEXT, '<w:spacing w:line="360" w:lineRule="auto"/>')
                       for _ in range(3))
        body += _p(self.ANNOT)
        tpl = _docx(tmp_path / "ann_direct.docx", body)
        spec, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (360, "auto")
        assert spec.structure["body_line_source"]["annotation"] == {
            "line": 460, "line_rule": "exact"}

    def test_annotation_used_when_no_direct(self, tmp_path):
        """模板正文一段都没直接设 → 注记的全局声明才是唯一有据来源。"""
        body = "".join(_p(BODY_TEXT) for _ in range(3)) + _p(self.ANNOT)
        tpl = _docx(tmp_path / "ann_only.docx", body)
        _, exp = _body_rule(tpl)
        assert (exp.get("line"), exp.get("line_rule")) == (460, "exact")


class TestLineRuleWrittenVerbatim:
    """写入口径：lineRule 三种取值原样写进 w:spacing，不被改写。"""

    @pytest.mark.parametrize("rule", ["auto", "atLeast", "exact"])
    def test_set_paragraph_format_keeps_line_rule(self, tmp_path, rule):
        from lxml import etree

        from earlyz.actions.new_actions import set_paragraph_format

        target = _docx(tmp_path / f"t_{rule}.docx",
                       _p("标题") + _p(BODY_TEXT))
        res = set_paragraph_format(target, {
            "selector": {"paragraph_index": 1},
            "properties": {"line": 400, "line_rule": rule},
        })
        assert res.get("ok") is not False
        root = etree.fromstring(zipfile.ZipFile(target).read("word/document.xml"))
        paras = list(root.iter(f"{W}p"))
        spacing = paras[1].find(f"{W}pPr/{W}spacing")
        assert spacing is not None
        assert spacing.get(f"{W}line") == "400"
        assert spacing.get(f"{W}lineRule") == rule
