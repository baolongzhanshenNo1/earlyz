"""EZI-0026：正文主字号必须随模板（正文段落自己的设值众数），默认样式不得开口。

修前实测（IEEE-Access，判定器自己的 ``document_paragraphs`` + ``body_text_paragraphs``）：

| | 正文段落 | 字号分布（pt） |
|---|---:|---|
| 模板 | 222 | **10.0×123**、8.0×46、9.0×45 |
| 产物 | 217 | **12.0×103**、10.0×74、9.0×34 |

12pt 不是硬编码，也不是"整体放大"——病根和 `EZI-0017` 的行距同源：

1. 模板正文段落（`PARA` 样式）是 10pt，但 `Normal` 样式声明 `sz=24`（12pt）；
2. 正文样本池里 10pt 只占 40.6%，两次占比门槛（`_expected_from` 60%、
   "正文取 ≥45% 众数"补丁）都过不去 → 字号整键丢掉；
3. 规则组装阶段的 `style_samples["body"]` 兜底把 `Normal` 的 12pt 补进
   `rule:tpl.body` → 产物 103 段正文被写成直接 12pt，另一半源稿的 10/9pt 原样
   保留 → 产物内部混排 12/10/9。

本文件的用例锁死五条机制：

* 正文主字号 = **正文段落自己的**设值众数（直接格式 > 显式 pStyle 链）；
* 文档默认样式（`Normal` / docDefaults）**不进众数**，只在正文段一个字号都没写时兜底；
* **不设占比门槛**：40% 的众数照样采信（门槛正是 12pt 上位的直接原因）；
* 但要求**过半正文段自己写字号**：覆盖率不足说明字号是继承来的，不采少数派
  直接值（IEEE Transactions 模板 44/110 段写 8pt，正文实为继承的 10pt）；
* 短行（表单标签）、目录条目、注记行、参考文献示例行、封面大标题不参与众数；
* 众数并列时直接格式优先；荒谬字号（>20pt / <5pt）不参与众数。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 正文段落文本必须 >10 字（与 EZI-0017/EZI-0026 实测口径一致：短行是表单标签/签名栏）
BODY_TEXT = "The manuscript should be prepared in a double column single spaced format"


def _r(text: str, size_half: int | None = None) -> str:
    rpr = ""
    if size_half is not None:
        rpr = f'<w:rPr><w:sz w:val="{size_half}"/></w:rPr>'
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, size_half: int | None = None, pstyle: str | None = None,
       spacing: str | None = None) -> str:
    ppr = ""
    if pstyle or spacing:
        ppr = ("<w:pPr>"
               + (f'<w:pStyle w:val="{pstyle}"/>' if pstyle else "")
               + (spacing or "") + "</w:pPr>")
    return f"<w:p>{ppr}{_r(text, size_half)}</w:p>"


def _style(style_id: str, size_half: int | None = None, default: bool = False,
           based_on: str | None = None, spacing: str | None = None) -> str:
    attrs = f'w:type="paragraph" w:styleId="{style_id}"'
    if default:
        attrs += ' w:default="1"'
    parts = [f'<w:name w:val="{style_id}"/>']
    if based_on:
        parts.append(f'<w:basedOn w:val="{based_on}"/>')
    if spacing:
        parts.append(f"<w:pPr>{spacing}</w:pPr>")
    if size_half is not None:
        parts.append(f'<w:rPr><w:sz w:val="{size_half}"/></w:rPr>')
    return f"<w:style {attrs}>{''.join(parts)}</w:style>"


def _docx(path: Path, body: str, normal_size_half: int | None = None,
          extra_styles: str = "", doc_default_size_half: int | None = None) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    dd = ""
    if doc_default_size_half is not None:
        dd = ('<w:docDefaults><w:rPrDefault><w:rPr>'
              f'<w:sz w:val="{doc_default_size_half}"/></w:rPr></w:rPrDefault>'
              '</w:docDefaults>')
    styles = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>'
        f"{dd}{_style('Normal', normal_size_half, default=True)}{extra_styles}</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _body(path: Path):
    from earlyz.spec.decompiler import decompile_template

    spec = decompile_template(path, domain="thesis")
    body = [r for r in spec.rules if r.rule_id.endswith(".body")]
    assert body, "模板未产出 body 规则"
    return spec, (body[0].expected or {})


class TestBodySizeFollowsTemplate:
    """A1/A2：正文主字号随模板正文段落，默认样式不进众数。"""

    def test_ieee_normal_12pt_does_not_leak(self, tmp_path):
        """IEEE 形态：Normal=24(12pt)，正文段挂 PARA=20(10pt) → 取 10pt，不得 12pt。

        修前这里取到 12pt：10pt 只占 40.6%，60%/45% 两道门槛都过不去，字号整键
        丢掉后由 `style_samples["body"]` 的 Normal 补上。
        """
        extra = _style("PARA", size_half=20, based_on="Normal",
                       spacing='<w:spacing w:line="240" w:lineRule="exact"/>')
        body = "".join(_p(BODY_TEXT, pstyle="PARA") for _ in range(6))
        tpl = _docx(tmp_path / "ieee.docx", body, normal_size_half=24, extra_styles=extra)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        src = spec.structure["body_size_source"]
        assert src["applied"] == 10.0
        assert src["paragraphs"]["dist"] == {"10.0pt": 6}

    def test_mode_without_share_threshold(self, tmp_path):
        """无占比门槛：10pt 只有 4/10（40%）也是正文主字号。

        这正是 IEEE 的数字（10pt 54/133=40.6%）——旧实现两次门槛都过不去，
        字号被丢掉后由 Normal 的 12pt 补上。
        """
        body = "".join(_p(BODY_TEXT, size_half=20) for _ in range(4))
        body += "".join(_p(BODY_TEXT, size_half=18) for _ in range(3))
        body += "".join(_p(BODY_TEXT, size_half=16) for _ in range(3))
        tpl = _docx(tmp_path / "nothreshold.docx", body, normal_size_half=24)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        assert spec.structure["body_size_source"]["paragraphs"]["dist"] == {
            "10.0pt": 4, "9.0pt": 3, "8.0pt": 3}

    def test_pstyle_size_counts_when_no_direct(self, tmp_path):
        """段落没写直接字号时才看显式 pStyle 链（正文样式多数 14pt）。"""
        extra = _style("BodyCN", size_half=28, based_on="Normal")
        body = "".join(_p(BODY_TEXT, pstyle="BodyCN") for _ in range(5))
        body += _p(BODY_TEXT, size_half=20)
        tpl = _docx(tmp_path / "pstyle.docx", body, normal_size_half=24,
                    extra_styles=extra)
        _, exp = _body(tpl)
        assert exp.get("font_size_pt") == 14.0

    def test_direct_beats_style(self, tmp_path):
        """并列时直接格式优先：4 段直接 11pt 与 4 段样式链 10pt 打平 → 取 11pt。"""
        extra = _style("BodyCN", size_half=20, based_on="Normal")
        body = "".join(_p(BODY_TEXT, size_half=22) for _ in range(4))
        body += "".join(_p(BODY_TEXT, pstyle="BodyCN") for _ in range(4))
        tpl = _docx(tmp_path / "direct.docx", body, normal_size_half=24,
                    extra_styles=extra)
        _, exp = _body(tpl)
        assert exp.get("font_size_pt") == 11.0

    def test_short_form_labels_ignored(self, tmp_path):
        """表单标签（「学生姓名:」，16pt）不是正文，不能定正文主字号。"""
        body = "".join(_p(BODY_TEXT, size_half=20) for _ in range(4))
        body += "".join(_p("学生姓名:", size_half=32) for _ in range(6))
        tpl = _docx(tmp_path / "form.docx", body, normal_size_half=24)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        assert spec.structure["body_size_source"]["paragraphs"]["dist"] == {"10.0pt": 4}

    def test_outlier_size_excluded(self, tmp_path):
        """荒谬字号不参与众数：22pt 封面大标题 ×5 不得压过正文 10pt ×3。"""
        body = "".join(_p(BODY_TEXT, size_half=44) for _ in range(5))
        body += "".join(_p(BODY_TEXT, size_half=20) for _ in range(3))
        tpl = _docx(tmp_path / "outlier.docx", body, normal_size_half=24)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        assert spec.structure["body_size_source"]["paragraphs"]["dist"] == {
            "22.0pt": 5, "10.0pt": 3}

    def test_annotation_and_toc_and_ref_example_ignored(self, tmp_path):
        """注记行 / 目录条目 / 参考文献示例行都不参与（同 EZI-0017 取样判据）。"""
        body = "".join(_p(BODY_TEXT, size_half=20) for _ in range(4))
        body += _p("（正文用五号宋体，行间距固定为23磅，字符间距为标准）", size_half=30)
        body += _p("第一章  绪论………………………………………1", size_half=30)
        body += _p("[编号]  作者. 文章题目. 期刊名, 年, 卷(期): 页码", size_half=30)
        tpl = _docx(tmp_path / "noise.docx", body, normal_size_half=24)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        assert spec.structure["body_size_source"]["paragraphs"]["dist"] == {"10.0pt": 4}


class TestBodySizeFallback:
    """正文段一个字号都没写 → 注记 / 默认样式 / Word 默认 10pt，逐级兜底。"""

    def test_default_style_used_when_body_sets_nothing(self, tmp_path):
        """正文段都没写字号 → 默认段落样式兜底（且 provenance 记 None）。"""
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        tpl = _docx(tmp_path / "style_only.docx", body, normal_size_half=28)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 14.0
        assert spec.structure["body_size_source"]["paragraphs"] is None

    def test_doc_defaults_used_when_normal_silent(self, tmp_path):
        """Normal 也没写 → docDefaults（Word 有效默认）兜底。"""
        body = "".join(_p(BODY_TEXT) for _ in range(6))
        tpl = _docx(tmp_path / "dd_only.docx", body, doc_default_size_half=21)
        _, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.5

    def test_no_size_anywhere_defaults_to_10pt(self, tmp_path):
        """哪都没有字号 → Word 默认 10pt（旧口径保留，不凭空造值）。"""
        body = "".join(_p(BODY_TEXT, spacing='<w:jc w:val="both"/>') for _ in range(6))
        tpl = _docx(tmp_path / "none.docx", body)
        _, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0

    def test_low_coverage_falls_back_to_default_style(self, tmp_path):
        """正文段过半数没写字号 → 不采少数派直接值（IEEE Transactions 形态）。

        模板 10 段正文里只有 4 段写 8pt（说明性小字），其余 6 段没写（继承 Normal
        10pt）——正文主字号是继承来的 10pt，不是 8pt。
        """
        body = "".join(_p(BODY_TEXT, size_half=16) for _ in range(4))
        body += "".join(_p(BODY_TEXT) for _ in range(6))
        tpl = _docx(tmp_path / "lowcov.docx", body, normal_size_half=20)
        spec, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0
        src = spec.structure["body_size_source"]["paragraphs"]
        assert src["size"] is None
        assert src["coverage"] == 0.4
        assert "继承" in src["reason"]

    def test_annotation_does_not_override_measured(self, tmp_path):
        """正文段实测 10pt，注记写「小4」→ 仍取 10pt（注记不覆盖实测）。"""
        body = "".join(_p(BODY_TEXT, size_half=20) for _ in range(4))
        body += _p("（正文用小4号宋体）")
        tpl = _docx(tmp_path / "ann_direct.docx", body, normal_size_half=24)
        _, exp = _body(tpl)
        assert exp.get("font_size_pt") == 10.0


class TestRealTemplateIeee:
    """真模板回归（本机有语料时跑；缺失时跳过，不伪造结论）。"""

    IEEE_TPL = Path(r"<corpus-root>\期刊-Word\IEEE-Access-Word-template.docx")

    @pytest.mark.skipif(not IEEE_TPL.exists(), reason="本机无语料模板")
    def test_ieee_body_is_10pt(self):
        from earlyz.spec.decompiler import decompile_template

        spec = decompile_template(self.IEEE_TPL, domain="thesis")
        rule = next(r for r in spec.rules if r.rule_id == "rule:tpl.body")
        assert rule.expected.get("font_size_pt") == 10.0
        src = spec.structure["body_size_source"]["paragraphs"]
        assert src["size"] == 10.0
        # 10pt 只占 40.6%：没有门槛过滤也照样采信（模板正文主体）
        assert src["dist"]["10.0pt"] >= 50
