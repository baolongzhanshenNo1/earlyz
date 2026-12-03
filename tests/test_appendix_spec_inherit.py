"""附录内容规则：占位/注记样本剔除 + 正文继承（2026-10-09 用户定案）。

模板附录区常只有版式注记（「正文部分…（宋体小4…）」）与空白占位段——
其 jc=center 是模板展示效果，不得学成内容规则；无真实内容样本时
appendix_body/bio_body 规则继承正文（「附录A是章标题，其余内容属于正文」）。
有真实内容样本的模板保留自己的取值。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"')


def _r(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, ppr: str = "") -> str:
    body = _r(text) if text else ""
    return f"<w:p>{ppr}{body}</w:p>"


_BODY_PPR = (f'<w:pPr><w:spacing w:line="460" w:lineRule="exact"/>'
             f'<w:ind w:firstLineChars="200" w:firstLine="480"/>'
             f'<w:jc w:val="both"/>'
             f'<w:rPr><w:rFonts w:eastAsia="宋体" w:ascii="Times New Roman"/>'
             f'<w:sz w:val="24"/></w:rPr></w:pPr>')
_CENTER_PPR = (f'<w:pPr><w:jc w:val="center"/>'
               f'<w:rPr><w:rFonts w:eastAsia="黑体"/>'
               f'<w:b/><w:sz w:val="36"/></w:rPr></w:pPr>')


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    styles = f'<?xml version="1.0"?><w:styles {NS}/>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _rules(tpl: Path) -> dict:
    from earlyz.spec.compilers import compile_format_spec
    comp = compile_format_spec("uploaded_template_docx", str(tpl), "thesis")
    out = {}
    for r in comp.spec.rules:
        sel = getattr(r, "selector", None) or {}
        if sel.get("semantic_role"):
            out[sel["semantic_role"]] = r.expected
    return out


class TestAppendixBodyRule:
    def test_annotation_only_zone_inherits_body(self, tmp_path):
        """附录区只有注记+空白占位 → 继承正文（jc both + 首行缩进 200）。"""
        tpl = _docx(tmp_path / "tpl.docx", (
            _p("本文研究移动边缘计算场景下的任务卸载问题。", _BODY_PPR)
            + _p("仿真结果表明所提方法收敛稳定且性能优越。", _BODY_PPR)
            + _p("附录", _CENTER_PPR)
            + _p("(黑体小2加粗)", _CENTER_PPR)
            + _p("正文部分....（宋体小4，正文行间距固定为23磅，字符间距为标准）",
                 _CENTER_PPR)
            + _p("", _CENTER_PPR)))
        rules = _rules(tpl)
        ap = rules.get("appendix_body")
        assert ap is not None, "appendix_body 规则应存在（继承正文生成）"
        assert ap.get("jc") == "both"
        assert ap.get("ind_first_line_chars") == 200
        b = rules.get("body")
        assert b is not None and b.get("jc") == "both"

    def test_real_content_sample_kept(self, tmp_path):
        """附录区有真实内容样本（无注记）→ 保留样本取值，不被正文覆盖。"""
        left_ppr = ('<w:pPr><w:jc w:val="left"/>'
                    '<w:rPr><w:rFonts w:eastAsia="楷体"/></w:rPr></w:pPr>')
        tpl = _docx(tmp_path / "tpl2.docx", (
            _p("本文研究移动边缘计算场景下的任务卸载问题。", _BODY_PPR)
            + _p("仿真结果表明所提方法收敛稳定且性能优越。", _BODY_PPR)
            + _p("附录", _CENTER_PPR)
            + _p("附录补充了完整的实验参数与推导过程说明。", left_ppr)))
        rules = _rules(tpl)
        ap = rules.get("appendix_body")
        assert ap is not None
        assert ap.get("jc") == "left"

    def test_annotation_overrides_inherited_body(self, tmp_path):
        """模板写明附录正文字号（「附录内容…小5号宋体」）→ 以注记覆盖继承的正文取值。

        2026-10-17 CJC 实测：注记写小5（9pt），旧逻辑一律继承正文（10.5pt），
        附录正文会大一号。
        """
        tpl = _docx(tmp_path / "tpl3.docx", (
            _p("本文研究移动边缘计算场景下的任务卸载问题。", _BODY_PPR)
            + _p("仿真结果表明所提方法收敛稳定且性能优越。", _BODY_PPR)
            + _p("附录", _CENTER_PPR)
            + _p("附录内容置于此处，字体为小5号宋体。", _CENTER_PPR)))
        rules = _rules(tpl)
        ap = rules.get("appendix_body")
        assert ap is not None
        assert ap.get("font_size_pt") == 9.0
        assert ap.get("font_east_asia") == "宋体"
        # 版式沿用正文（注记段不是内容样本，不能把说明段的居中带进来）
        assert ap.get("jc") == "both"
        # 正文规则不受影响
        assert rules.get("body") is not None
