# -*- coding: utf-8 -*-
"""模板公式样本路径测试（2026-09-27）。

模板真带公式样本段（OLE，文本为空）时，decompiler 必须：
  ① 学到 `equation_display` 规则（空文本不得被 _exclude_from_stats 挡掉）；
  ② 缩进一律归零（模板样本没写缩进就是没有——否则目标文档继承的正文缩进右推公式）；
  ③ 行距固定（exact）必须丢弃（分数/积分会被裁）。
"""
from __future__ import annotations

import zipfile

from earlyz.spec.compilers import compile_format_spec

_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml"')
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _mk_template(tmp_path, name, *, para_ppr, runs="", styles_extra="", extra_paras=""):
    doc = (_DECL + f'<w:document {_NS}><w:body>'
           f'<w:p><w:pPr>{para_ppr}</w:pPr>{runs}</w:p>'
           f'{extra_paras}'
           f'<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr>'
           f'<w:r><w:t>正文样本段落，用于让 body 规则成立，避免只测一个角色。</w:t></w:r></w:p>'
           f'<w:sectPr/></w:body></w:document>')
    styles = (_DECL + f'<w:styles {_NS}>{styles_extra}</w:styles>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", styles.encode("utf-8"))
    return path


_OLE_RUN = ('<w:r><w:object><v:shape id="s1" style="width:120pt"/>'
            '<o:OLEObject ProgID="Equation.DSMT4" ShapeID="s1" r:id="rId1"/></w:object></w:r>')


def _eq_rules(spec):
    return [r for r in spec.rules
            if (getattr(r, "selector", None) or {}).get("semantic_role") == "equation_display"]


def test_template_equation_sample_learned_with_zero_indent(tmp_path):
    """模板公式样本（居中、无缩进）→ 规则存在且缩进归零、jc 取样本值。"""
    tpl = _mk_template(tmp_path, "tpl_eq.docx",
                       para_ppr='<w:jc w:val="center"/>', runs=_OLE_RUN)
    spec = compile_format_spec("uploaded_template_docx", str(tpl), "general").spec
    rules = _eq_rules(spec)
    assert rules, "equation_display 规则缺失（空文本样本被挡掉？）"
    exp = rules[0].expected
    assert exp.get("jc") == "center", exp
    assert exp.get("ind_first_line_chars") == 0, exp
    assert exp.get("ind_first_line") == 0, exp
    assert exp.get("ind_hanging") == 0, exp


def test_template_number_line_not_learned(tmp_path):
    """公式**编号行**（纯文本 "(1.2)"，带首行缩进 + 固定行距）不得污染公式规则。

    西安理工模板实测：编号行 ind_first_line_chars=250 / ind_first_line=375 /
    line=300 exact——学进来会把公式推得更右，并带来固定行距（会裁公式）。
    """
    number_line = ('<w:p><w:pPr><w:ind w:firstLineChars="250" w:firstLine="375"/>'
                   '<w:spacing w:line="300" w:lineRule="exact"/></w:pPr>'
                   '<w:r><w:t xml:space="preserve">                     (1.2)</w:t></w:r></w:p>')
    tpl = _mk_template(tmp_path, "tpl_eq3.docx",
                       para_ppr='<w:jc w:val="center"/>', runs=_OLE_RUN,
                       extra_paras=number_line)
    spec = compile_format_spec("uploaded_template_docx", str(tpl), "general").spec
    rules = _eq_rules(spec)
    assert rules, "equation_display 规则缺失"
    exp = rules[0].expected
    assert exp.get("jc") == "center", exp            # 取真公式样本的对齐
    assert exp.get("ind_first_line_chars") == 0, exp  # 编号行的缩进不得进来
    assert exp.get("ind_first_line") == 0, exp
    assert "line" not in exp and "line_rule" not in exp, exp


def test_template_equation_sample_exact_line_dropped(tmp_path):
    """行距禁固定：模板样本 lineRule=exact → 规则里不得携带 line/line_rule。"""
    tpl = _mk_template(tmp_path, "tpl_eq2.docx",
                       para_ppr='<w:jc w:val="center"/>'
                                '<w:spacing w:line="240" w:lineRule="exact"/>',
                       runs=_OLE_RUN)
    spec = compile_format_spec("uploaded_template_docx", str(tpl), "general").spec
    rules = _eq_rules(spec)
    assert rules, "equation_display 规则缺失"
    exp = rules[0].expected
    assert "line" not in exp and "line_rule" not in exp, exp
