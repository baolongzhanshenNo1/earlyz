# -*- coding: utf-8 -*-
"""compile 流水线编号制表位测试（2026-10-10）。

用户报「公式序号不在最右、悬在行中」根因：模板带公式样本 → spec 学到
equation_display 规则 → normalize 步旧行为 detect_only（只统计不改）→
编号落位整体失管（spec 规则表达不了「编号右贴版心缘」的制表位机制，编号
停在源文档原处：全角空格粘公式尾）。修复 = spec 分支分权：取值类（jc/缩进/
字体/行距/缩字号）关、以模板为准；编号制表位照跑（通用机制、模板无关）。

本测试锁定：即使 spec 存在 equation_display 规则，编译产物中带行尾编号的
纯文本公式段仍落 [居中制表位]公式[右制表位]编号（编号前引 tab、段首引 tab）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml"')

_OLE_RUN = ('<w:r><w:object><v:shape id="s1" style="width:120pt"/>'
            '<o:OLEObject ProgID="Equation.DSMT4" ShapeID="s1" r:id="rId1"/></w:object></w:r>')

# 版心：12000 − 1440 − 1440 = 9120 twips → 目标制表位 center@4560 / right@9120
_SECT = ('<w:sectPr><w:pgSz w:w="12000" w:h="16000"/>'
         '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
         '</w:sectPr>')


def _mk_template(tmp_path: Path) -> Path:
    """模板：OLE 公式样本（居中、无缩进）→ 可学到 equation_display 规则。"""
    doc = (_DECL + f'<w:document {_NS}><w:body>'
           '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>' + _OLE_RUN + '</w:p>'
           '<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr>'
           '<w:r><w:t>正文样本段落。</w:t></w:r></w:p>'
           '</w:body></w:document>')
    styles = (_DECL + f'<w:styles {_NS}></w:styles>')
    path = tmp_path / "tpl_eq.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", styles.encode("utf-8"))
    return path


def _mk_target(tmp_path: Path) -> Path:
    """目标：正文段 + 纯文本公式段（全角空格粘编号、无制表位、无缩进的原文样式）。"""
    doc = (_DECL + f'<w:document {_NS}><w:body>'
           '<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr>'
           '<w:r><w:t>本文考虑一个边缘服务器系统，公式如下。</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>T = a + b\u3000\u3000(3-1)</w:t></w:r></w:p>'
           + _SECT + '</w:body></w:document>')
    styles = (_DECL + f'<w:styles {_NS}></w:styles>')
    path = tmp_path / "in.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", styles.encode("utf-8"))
    return path


def _eq_rules(spec):
    return [r for r in spec.rules
            if (getattr(r, "selector", None) or {}).get("semantic_role") == "equation_display"]


def test_pipeline_lays_number_tab_even_with_spec_rule(tmp_path):
    from earlyz.pipeline.format_compiler import compile_document
    from earlyz.spec.compilers import compile_format_spec

    tpl = _mk_template(tmp_path)
    # 前提断言：该模板确实学出 equation_display 规则（即旧代码会走 detect_only 分支）
    spec0 = compile_format_spec("uploaded_template_docx", str(tpl), "thesis").spec
    assert _eq_rules(spec0), "夹具失败：模板未学出 equation_display 规则"

    doc = _mk_target(tmp_path)
    res = compile_document(str(doc), "uploaded_template_docx", str(tpl),
                           domain="thesis", workdir=str(tmp_path / "work"),
                           word_render_callback=None)
    assert res.transaction.status == "applied", res.transaction.status
    assert _eq_rules(res.spec), "流水线 spec 丢失 equation_display 规则"

    out = Path(res.transaction.output_path)
    with zipfile.ZipFile(out) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    para = next(p for p in root.iter(f"{W}p")
                if "(3-1)" in "".join(t.text or "" for t in p.iter(f"{W}t")))

    tabs = [(t.get(f"{W}val"), t.get(f"{W}pos"))
            for ts in para.findall(f"{W}pPr/{W}tabs") for t in ts]
    assert tabs == [("center", "4560"), ("right", "9120")], tabs
    jc = para.find(f"{W}pPr/{W}jc")
    assert jc is not None and jc.get(f"{W}val") == "left", "带制表位的公式段应归左"

    kinds = []
    for r in para.findall(f"{W}r"):
        if r.find(f"{W}tab") is not None:
            kinds.append("tab")
        else:
            kinds.append("text:" + "".join(t.text or "" for t in r.iter(f"{W}t")))
    # 段首引 tab；编号前有 tab；编号与公式文本分离
    assert kinds[0] == "tab", kinds
    assert kinds[-1] == "text:(3-1)", kinds
    assert kinds[-2] == "tab", kinds
    body = "".join(k for k in kinds if k.startswith("text:"))
    assert "T = a + b" in body, kinds
