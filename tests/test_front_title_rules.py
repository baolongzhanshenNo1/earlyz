"""前置页标题同名取值（2026-09-29）。

真论文 × CJC 期刊模板：声明/授权书/摘要/ABSTRACT/目录全判 heading1，被套期刊一级标题
取值（居中→左对齐 14pt）。换成学校模板也错：声明 22pt 与摘要/章标题 18pt 被合成一条
heading1 规则（多数票 18pt）。

口径（分类层只分组，取值全部出自当前模板）：
- 不带编号的章级标题按标题名单独成规则（`rule:tpl.heading1.title.<名>`），只作用于同名标题；
- 普通 heading1 规则不作用于前置页标题（模板没有同名段 = 保持原稿），
  结论/引言等章级标题模板无同名段时仍走普通规则；
- 模板没有任何编号章标题样本时，有 heading 样式的同名标题仍回填普通规则（旧行为不变）。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.pipeline.format_compiler import compile_document
from earlyz.spec.decompiler import decompile_template

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_STYLES_DEFAULT = (
    '<?xml version="1.0"?>'
    f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
    '</w:rPr></w:rPrDefault></w:docDefaults></w:styles>'
)
_STYLES_WITH_H1 = (
    '<?xml version="1.0"?>'
    f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
    '</w:rPr></w:rPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/>'
    '<w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>'
)


def _pkg(path, body: str, styles: str = _STYLES_DEFAULT) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {NS}><w:body>{body}'
        '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" '
        'w:left="1800" w:header="851" w:footer="992"/></w:sectPr>'
        '</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return str(path)


def _p(text: str, ppr: str = "", rpr: str = "") -> str:
    r = f"<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space=\"preserve\">{text}</w:t></w:r>"
    return f"<w:p><w:pPr>{ppr}</w:pPr>{r}</w:p>"


def _rpr(ea: str, sz: int, bold: bool = True) -> str:
    return (f'<w:rFonts w:ascii="Times New Roman" w:eastAsia="{ea}"/>'
            + ("<w:b/>" if bold else "") + f'<w:sz w:val="{sz}"/>')


_BODY_PPR = '<w:jc w:val="both"/><w:ind w:firstLineChars="200" w:firstLine="480"/>'
_BODY_RPR = '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="24"/>'
_CHAP_PPR = '<w:jc w:val="left"/><w:outlineLvl w:val="0"/>'


def _body_rows() -> str:
    return "".join(_p(f"正文示例{i}正文示例正文示例正文示例。", _BODY_PPR, _BODY_RPR)
                   for i in range(4))


def _mk_thesis_template(path) -> str:
    """学校模板形态：声明 22pt 宋体居中、摘要 18pt 黑体居中、编号章标题 16pt 黑体左对齐。"""
    body = (
        _p("毕业设计（论文）", '<w:jc w:val="center"/>', _rpr("黑体", 52))
        + _p("学位论文原创性声明", '<w:jc w:val="center"/>', _rpr("宋体", 44))
        + _p("本人郑重声明：所呈交的论文是本人独立完成的成果。", _BODY_PPR, _BODY_RPR)
        + _p("摘  要", '<w:jc w:val="center"/>', _rpr("黑体", 36))
        + _body_rows()
        + _p("1 绪论", _CHAP_PPR, _rpr("黑体", 32))
        + _body_rows()
        + _p("2 技术", _CHAP_PPR, _rpr("黑体", 32))
        + _body_rows()
    )
    return _pkg(path, body)


def _mk_journal_template(path) -> str:
    """期刊模板形态：只有编号章标题（14pt 黑体左对齐），没有任何前置页标题样本。"""
    body = (
        _p("1 引言", _CHAP_PPR, _rpr("黑体", 28, bold=False))
        + _body_rows()
        + _p("2 方法", _CHAP_PPR, _rpr("黑体", 28, bold=False))
        + _body_rows()
    )
    return _pkg(path, body)


def _mk_thesis_target(path) -> str:
    """学位论文目标：前置页标题居中（原稿），章标题/结论格式偏离模板。"""
    center = '<w:jc w:val="center"/>'
    body = (
        _p("学位论文原创性声明", '<w:jc w:val="left"/>', _rpr("宋体", 28, bold=False))
        + _p("本人郑重声明：所呈交的论文是本人在导师指导下独立完成的研究成果。")
        + _p("摘  要", center, _rpr("黑体", 30))
        + _p("本文设计并实现了一个赛事管理系统，给出了完整的实现与测试。")
        + _p("目  录", center, _rpr("黑体", 36))
        + _p("1 绪论", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>')
        + _p("研究背景研究背景研究背景研究背景。")
        + _p("2 系统设计", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>')
        + _p("系统设计系统设计系统设计系统设计。")
        + _p("结  论", center, '<w:sz w:val="28"/>')
        + _p("本文完成了系统的设计与实现。")
    )
    return _pkg(path, body)


def _para_fmt(docx_path: str) -> dict[str, tuple]:
    """规范化文本 → (jc, 首个 run 的 sz)。"""
    with zipfile.ZipFile(docx_path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    out = {}
    for p in root.iter(f"{W}p"):
        t = "".join(x.text or "" for x in p.iter(f"{W}t"))
        n = "".join(t.split())
        if not n:
            continue
        ppr = p.find(f"{W}pPr")
        jc = ppr.find(f"{W}jc") if ppr is not None else None
        sz = next((e.get(f"{W}val") for e in p.iter(f"{W}sz")), None)
        out[n] = (jc.get(f"{W}val") if jc is not None else None, sz)
    return out


def _h1_rules(spec) -> dict[str, dict]:
    return {r.rule_id: r for r in spec.rules
            if (r.selector or {}).get("semantic_role") == "heading1"}


class TestSameNameTitleRules:
    def test_thesis_template_splits_front_titles_from_chapter_rule(self, tmp_path):
        spec = decompile_template(_mk_thesis_template(tmp_path / "tpl.docx"))
        rules = _h1_rules(spec)
        # 同名规则各取模板同名段的值（声明 22pt ≠ 摘要 18pt，不再多数票合成）
        decl = rules["rule:tpl.heading1.title.声明"]
        assert decl.selector["title_key"] == "声明"
        assert decl.expected["font_size_pt"] == 22.0
        assert decl.expected["jc"] == "center"
        abst = rules["rule:tpl.heading1.title.摘要"]
        assert abst.expected["font_size_pt"] == 18.0
        assert abst.expected["jc"] == "center"
        # 普通一级标题规则只取编号章标题，且显式跳过有同名规则的标题
        gen = rules["rule:tpl.heading1"]
        assert gen.expected["font_size_pt"] == 16.0
        assert gen.expected["jc"] == "left"
        assert set(gen.selector["skip_title_keys"]) == {"声明", "摘要"}

    def test_thesis_template_applies_same_name_values(self, tmp_path):
        tpl = _mk_thesis_template(tmp_path / "tpl.docx")
        doc = _mk_thesis_target(tmp_path / "in.docx")
        res = compile_document(doc, "uploaded_template_docx", tpl,
                               domain="thesis", workdir=str(tmp_path / "work"))
        assert res.to_dict()["passed"] is True
        f = _para_fmt(res.transaction.output_path)
        assert f["学位论文原创性声明"] == ("center", "44")   # 模板同名段 22pt 居中
        assert f["摘要"] == ("center", "36")                 # 模板同名段 18pt 居中
        assert f["1绪论"] == ("left", "32")                   # 编号章标题走普通规则
        assert f["结论"] == ("left", "32")                    # 模板无同名段的章级标题仍走普通规则
        assert f["目录"] == ("center", "36")                  # 模板无同名段的前置页标题保持原稿

    def test_journal_template_keeps_front_titles(self, tmp_path):
        """期刊模板（无前置页标题样本）× 学位论文：前置页标题保持原稿，不被套期刊章标题。"""
        tpl = _mk_journal_template(tmp_path / "tpl.docx")
        doc = _mk_thesis_target(tmp_path / "in.docx")
        res = compile_document(doc, "uploaded_template_docx", tpl,
                               domain="thesis", workdir=str(tmp_path / "work"))
        assert res.to_dict()["passed"] is True
        f = _para_fmt(res.transaction.output_path)
        assert f["摘要"] == ("center", "30")
        assert f["目录"] == ("center", "36")
        assert f["学位论文原创性声明"] == ("left", "28")
        assert f["1绪论"] == ("left", "28")                   # 期刊章标题取值照常
        assert f["结论"] == ("left", "28")

    def test_verifier_normalizes_ppr_rpr_theme_like_writer(self, tmp_path):
        """机制层：写入侧清 pPr/rPr 的 rFonts 主题属性，verifier 期望侧必须同样规范化。

        2026-09-29 真论文 × 学校模板：「学位论文原创性声明」样本 pPr/rPr 带
        eastAsiaTheme → 期望侧残留、实际侧已清 → verifier 恒 False → 整单回滚。
        """
        from earlyz.actions import new_actions as NA
        doc = _pkg(tmp_path / "in.docx", _p("学位论文原创性声明") + _p("声明正文。"))
        ppr_extra = (
            f'<w:pPr {NS}><w:rPr><w:rFonts w:cs="Times New Roman" '
            'w:eastAsiaTheme="minorEastAsia"/><w:b/><w:sz w:val="44"/></w:rPr></w:pPr>'
        )
        params = {"selector": {"semantic_role": "heading1", "title_key": "声明"},
                  "properties": {"ppr_extra_xml": ppr_extra}}
        NA.set_paragraph_format(doc, dict(params))
        params.pop("_resolved_paragraphs", None)
        assert NA.verify_paragraph_format(doc, params) is True

    def test_styled_titles_backfill_when_no_numbered_chapter(self, tmp_path):
        """模板只有带 heading 样式的同名标题、没有编号章标题：普通规则仍由它们回填（旧行为）。"""
        body = (
            _p("摘  要", '<w:pStyle w:val="1"/><w:jc w:val="center"/>', _rpr("黑体", 36))
            + _body_rows()
            + _p("结  论", '<w:pStyle w:val="1"/><w:jc w:val="center"/>', _rpr("黑体", 36))
            + _body_rows()
        )
        spec = decompile_template(_pkg(tmp_path / "tpl.docx", body, _STYLES_WITH_H1))
        rules = _h1_rules(spec)
        gen = rules["rule:tpl.heading1"]
        assert gen.expected["font_size_pt"] == 18.0
        assert gen.expected["jc"] == "center"
        assert "rule:tpl.heading1.title.摘要" in rules

    def test_declaration_class_key_unifies_variants(self, tmp_path):
        """声明类兜底（2026-10-08 用户拍板）：模板写「郑重声明」、文档写「原创性声明」→ 同池套用。

        此前两败：模板「郑重声明」不在词表 → 同名规则生不出来；文档「原创性声明」
        在前置页标题保护下保持原稿 → 声明页永远不获模板格式。
        """
        body = (
            _p("郑  重  声  明", '<w:jc w:val="center"/>', _rpr("宋体", 44))
            + _p("本人声明所呈交的论文是本人独立完成的成果。", _BODY_PPR, _BODY_RPR)
            + _p("1 绪论", _CHAP_PPR, _rpr("黑体", 32))
            + _body_rows()
            + _p("2 技术", _CHAP_PPR, _rpr("黑体", 32))
            + _body_rows()
        )
        tpl = _pkg(tmp_path / "tpl.docx", body)
        spec = decompile_template(tpl)
        rules = _h1_rules(spec)
        decl = rules["rule:tpl.heading1.title.声明"]
        assert decl.expected["font_size_pt"] == 22.0
        doc = _mk_thesis_target(tmp_path / "in.docx")
        res = compile_document(doc, "uploaded_template_docx", tpl,
                               domain="thesis", workdir=str(tmp_path / "work"))
        assert res.to_dict()["passed"] is True
        f = _para_fmt(res.transaction.output_path)
        assert f["学位论文原创性声明"] == ("center", "44")     # 跨名同池：套模板声明取值
