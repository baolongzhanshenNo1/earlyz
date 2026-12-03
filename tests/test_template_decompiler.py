"""TSD — 模板语义反编译器测试（2026-08-15 根因修复验收）。

覆盖：
- 示例式模板（规范写在段落直接格式里，styles.xml 无正文样式）→ semantic_role 规则
- 注释段 / 占位行排除；位置伪影键（page_break_before）永不进规则
- 节级页边距规则 + 封面锚点规则
- compile_format_spec('uploaded_template_docx') 适配器集成
- 全链路 compile_document：段落级动作真实落盘 + 幂等
"""

import json
import zipfile

import pytest

from earlyz.spec.decompiler import decompile_template, _field_name
from earlyz.spec.compilers import compile_format_spec
from earlyz.pipeline.format_compiler import (
    compile_document,
    compile_document_idempotent_check,
)

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _pkg(path: str, document: str, styles: str = "") -> str:
    """最小合法 docx 包（document + styles）。"""
    styles_xml = styles or (
        '<?xml version="1.0"?>'
        f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults></w:styles>'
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
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", styles_xml)
    return path


def _p(text: str, ppr: str = "", rpr: str = "") -> str:
    r = f"<w:r><w:rPr>{rpr}</w:rPr><w:t>{text}</w:t></w:r>" if rpr else f"<w:r><w:t>{text}</w:t></w:r>"
    return f"<w:p><w:pPr>{ppr}</w:pPr>{r}</w:p>"


# ── 合成示例式模板：规范全在段落直接格式，styles.xml 无正文样式 ──────────

_TPL_BODY_PPR = (
    '<w:jc w:val="both"/>'
    '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
)
_TPL_BODY_RPR = (
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
    '<w:sz w:val="24"/>'
)
_TPL_H1_PPR = (
    '<w:jc w:val="center"/><w:keepNext/>'
    '<w:spacing w:before="251" w:after="157"/>'
    '<w:outlineLvl w:val="0"/>'
    '<w:pageBreakBefore/>'
)
_TPL_H1_RPR = (
    '<w:rFonts w:ascii="Times New Roman" w:eastAsia="黑体"/>'
    '<w:b/><w:sz w:val="36"/>'
)
_TPL_COVER_FIELD_RPR = '<w:rFonts w:ascii="Times New Roman"/><w:sz w:val="30"/>'


def _mk_template(path: str) -> str:
    paras = [
        # 封面
        _p("毕业设计（论文）", '<w:jc w:val="center"/>',
           '<w:rFonts w:ascii="Times New Roman" w:eastAsia="黑体"/><w:b/><w:sz w:val="52"/>'),
        _p("专 业 名 称：XXX XXX", '<w:jc w:val="center"/>', _TPL_COVER_FIELD_RPR),
        _p("学 生 姓 名：X X X", '<w:jc w:val="center"/>', _TPL_COVER_FIELD_RPR),
        _p("二○二四年五月", '<w:jc w:val="center"/>', _TPL_COVER_FIELD_RPR),
        # 注释段（应被排除，不污染 body 统计）
        _p("（黑体小2加粗）", '<w:jc w:val="center"/>', '<w:sz w:val="36"/>'),
        # 占位行（应被排除）
        _p("……", '<w:jc w:val="center"/>', _TPL_BODY_RPR),
        # 章标题 ×2
        _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR),
        _p("第二章 技术", _TPL_H1_PPR, _TPL_H1_RPR),
        # 正文 ×4
        _p("正文示例一正文示例一正文示例一。", _TPL_BODY_PPR, _TPL_BODY_RPR),
        _p("正文示例二正文示例二正文示例二。", _TPL_BODY_PPR, _TPL_BODY_RPR),
        _p("正文示例三正文示例三正文示例三。", _TPL_BODY_PPR, _TPL_BODY_RPR),
        _p("正文示例四正文示例四正文示例四。", _TPL_BODY_PPR, _TPL_BODY_RPR),
    ]
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {NS}><w:body>'
        + "".join(paras)
        + '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" '
          'w:left="1800" w:header="851" w:footer="992"/></w:sectPr>'
        + "</w:body></w:document>"
    )
    return _pkg(path, doc)


def _mk_target(path: str) -> str:
    """目标论文：封面/标题/正文/页边距均偏离模板规范。"""
    paras = [
        _p("毕业设计（论文）", '<w:jc w:val="center"/>',
           '<w:rFonts w:ascii="Times New Roman"/><w:sz w:val="36"/>'),
        _p("专 业 名 称：计算机科学", "", '<w:sz w:val="28"/>'),
        _p("学 生 姓 名：马炳翔", "", '<w:sz w:val="28"/>'),
        _p("二○二六年五月", "", '<w:sz w:val="28"/>'),
        _p("第一章 绪论", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>'),
        _p("研究背景研究背景研究背景。", "", ""),
        _p("研究意义研究意义研究意义。", "", ""),
        _p("第二章 技术", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>'),
        _p("技术细节技术细节技术细节。", "", ""),
    ]
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {NS}><w:body>'
        + "".join(paras)
        + '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" '
          'w:left="1800" w:header="851" w:footer="850"/></w:sectPr>'
        + "</w:body></w:document>"
    )
    return _pkg(path, doc)


# ── 规则提取 ────────────────────────────────────────────────────

class TestDecompileRules:
    def test_semantic_roles_extracted(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        spec = decompile_template(tpl, domain="thesis")
        by_role = {
            r.selector.get("semantic_role"): r
            for r in spec.rules if "semantic_role" in (r.selector or {})
        }
        assert "heading1" in by_role and "body" in by_role

        h1 = by_role["heading1"].expected
        assert h1["font_east_asia"] == "黑体"
        assert h1["font_size_pt"] == 18.0
        assert h1["bold"] is True
        assert h1["jc"] == "center"
        # 位置伪影键永不进角色规则
        assert "page_break_before" not in h1

        body = by_role["body"].expected
        assert body["jc"] == "both"
        assert body["ind_first_line_chars"] == 200
        assert body["font_size_pt"] == 12.0
        assert body["font_east_asia"] == "宋体"

    def test_annotation_and_placeholder_excluded(self, tmp_path):
        """注释段/占位行（均居中）不得把 body 的 jc 拉成 center。"""
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        spec = decompile_template(tpl, domain="thesis")
        body = next(r for r in spec.rules
                    if (r.selector or {}).get("semantic_role") == "body")
        assert body.expected["jc"] == "both"

    def test_page_setup_rule(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        spec = decompile_template(tpl, domain="thesis")
        pg = [r for r in spec.rules if (r.selector or {}).get("scope") == "section_all"]
        assert len(pg) == 1
        assert pg[0].expected["header"] == 851
        assert pg[0].expected["footer"] == 992

    def test_cover_anchor_rules_dropped(self, tmp_path):
        """封面不再发字段克隆规则；节级无页眉/页码走 structure.front。"""
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        spec = decompile_template(tpl, domain="thesis")
        covers = [r for r in spec.rules if "cover_anchor" in (r.selector or {})]
        assert covers == []
        assert "front" in spec.structure
        assert spec.structure["front"]["has_visible_header"] is False
        assert spec.structure["front"]["has_page"] is False

    def test_field_name_requires_separator(self):
        assert _field_name("专 业 名 称：计算机") == "专业名称"
        assert _field_name("基于SpringBoot的系统") == ""

    def test_provenance(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        spec = decompile_template(tpl, domain="thesis")
        for r in spec.rules:
            assert r.provenance is not None
            assert r.provenance.source in ("template_ooxml", "written_standard")


class TestSpecAdapter:
    def test_compile_format_spec_uploaded_template(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        res = compile_format_spec("uploaded_template_docx", tpl, "thesis")
        # 合成模板：heading1 + body + 页边距（封面字段规则已停）
        assert res.rule_count >= 3
        assert res.unresolved == []
        kinds = set(res.provenance_summary)
        assert {"body", "heading1", "section_all"} <= kinds
        assert "cover_anchor" not in kinds


class TestFullPipeline:
    def test_e2e_paragraph_level_actions_applied(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        doc = _mk_target(str(tmp_path / "in.docx"))
        res = compile_document(doc, "uploaded_template_docx", tpl,
                               domain="thesis", workdir=str(tmp_path / "work"))
        d = res.to_dict()
        assert d["passed"] is True
        assert d["transaction_status"] == "applied"
        assert d["validation_level"] == "LEVEL_C_STATIC_ONLY"

        # plan：段落级批量 + 页边距齐备（封面字段不再进 plan）
        actions = {a.action for a in res.plan.actions}
        assert "set_paragraph_format" in actions
        assert "set_page_margins_all" in actions
        roles = {a.params.get("selector", {}).get("semantic_role")
                 for a in res.plan.actions
                 if a.action == "set_paragraph_format"}
        assert {"heading1", "body"} <= roles

        # 产物：真实落盘验证
        with zipfile.ZipFile(res.transaction.output_path) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:eastAsia="黑体"' in xml            # 章标题黑体
        assert '<w:sz w:val="36"/>' in xml            # 章标题 18pt
        assert 'w:jc w:val="both"' in xml             # 正文两端对齐
        assert 'w:firstLineChars="200"' in xml        # 正文首行缩进2字符
        assert 'w:footer="992"' in xml                # 页脚边距统一
        # 模板声明章标题另起页（夹具 _TPL_H1_PPR 含 pageBreakBefore）——
        # 2026-10-06「分页要求只从模板取」：模板要求 → 落盘，
        # 且只落在模板声明的两个章标题上（不再由位置伪影推断）
        assert xml.count("pageBreakBefore") == 2
        assert "第一章 绪论" in xml                    # 内容保持
        assert res.validation.content_preserved is True

    def test_idempotent_second_run(self, tmp_path):
        tpl = _mk_template(str(tmp_path / "tpl.docx"))
        doc = _mk_target(str(tmp_path / "in.docx"))
        res = compile_document(doc, "uploaded_template_docx", tpl,
                               domain="thesis", workdir=str(tmp_path / "work"))
        assert compile_document_idempotent_check(
            res, "uploaded_template_docx", tpl) is True

    def test_field_no_colon_not_matched_as_cover(self, tmp_path):
        """无冒号的普通行不得被 prefix 匹配命中（_field_name 返回空）。"""
        assert _field_name("正文示例一") == ""


class TestStructureExtract:
    """取值层：目录/图表题/参考文献必须出自模板，禁止学校常量。"""

    def test_toc_from_annotation_not_school_constant(self, tmp_path):
        paras = [
            _p("目录", '<w:jc w:val="center"/>',
               '<w:rFonts w:eastAsia="黑体"/><w:b/><w:sz w:val="36"/>'),
            _p("(各章的名称楷体3号加粗，其余仿宋小四)"),
            _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR),
            _p("正文示例一正文示例一。", _TPL_BODY_PPR, _TPL_BODY_RPR),
        ]
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>'
            + "".join(paras)
            + '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" '
              'w:left="1800" w:header="851" w:footer="992"/>'
              '<w:pgNumType w:fmt="decimal" w:start="3"/></w:sectPr>'
            + "</w:body></w:document>"
        )
        tpl = _pkg(str(tmp_path / "tpl.docx"), doc)
        spec = decompile_template(tpl, domain="thesis")
        toc = spec.structure["toc"]
        assert toc["1"]["font_east_asia"] == "楷体"
        assert toc["1"]["font_size_pt"] == 16.0
        assert toc["1"]["bold"] is True
        assert toc["2"]["font_east_asia"] == "仿宋"
        assert toc["2"]["font_size_pt"] == 12.0
        # 换模板数字跟着变：不是写死的黑体/14pt
        assert toc["1"]["font_east_asia"] != "黑体"
        assert spec.structure["sections"][0]["start"] == "3"
        assert spec.structure["front_matter_roman"] is False

    def test_caption_number_bold_from_runs(self, tmp_path):
        cap = (
            '<w:p>'
            '<w:r><w:rPr><w:rFonts w:eastAsia="黑体"/><w:sz w:val="24"/></w:rPr>'
            '<w:t>表</w:t></w:r>'
            '<w:r><w:rPr><w:b/><w:sz w:val="24"/></w:rPr>'
            '<w:t>1.1</w:t></w:r>'
            '<w:r><w:rPr><w:rFonts w:eastAsia="黑体"/><w:sz w:val="24"/></w:rPr>'
            '<w:t>某某表</w:t></w:r>'
            '<w:r><w:rPr><w:sz w:val="24"/></w:rPr>'
            '<w:t>brands</w:t></w:r>'
            '</w:p>'
        )
        paras = [
            _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR),
            cap,
            _p("正文示例一正文示例一。", _TPL_BODY_PPR, _TPL_BODY_RPR),
        ]
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>'
            + "".join(paras)
            + '<w:sectPr/></w:body></w:document>'
        )
        tpl = _pkg(str(tmp_path / "tpl.docx"), doc)
        spec = decompile_template(tpl, domain="thesis")
        c = spec.structure["caption"]
        assert c["table_east_asia"] == "黑体"
        assert c["number_bold"] is True
        assert c["latin_bold"] is False
        assert c["table_sz"] == "24"


class TestHeaderVocabFromTemplate:
    def test_identity_headers_follow_template_text(self, tmp_path):
        """页眉词表来自模板 header part，不是写死的「目录」。"""
        from earlyz.spec.structure import extract_template_structure
        from earlyz.actions.new_actions import _classify_section

        hdr = (
            '<?xml version="1.0"?><w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:p><w:r><w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="楷体"/></w:rPr>'
            '<w:t>CONTENTS</w:t></w:r></w:p></w:hdr>'
        )
        rels = (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>'
        )
        docrels = (
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
            '</Relationships>'
        )
        paras = [
            _p("CONTENTS", '<w:jc w:val="center"/>', '<w:b/>'),
        ]
        document = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>'
            + "".join(paras)
            + '<w:p><w:pPr><w:sectPr>'
            '<w:headerReference w:type="default" r:id="rIdH" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/>'
            '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/>'
            '</w:sectPr></w:pPr></w:p>'
            + _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR)
            + '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/>'
            '</w:sectPr></w:body></w:document>'
        )
        path = str(tmp_path / "tpl.docx")
        import zipfile
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml",
                       '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                       '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
                       '</Types>')
            z.writestr("_rels/.rels", rels)
            z.writestr("word/_rels/document.xml.rels", docrels)
            z.writestr("word/document.xml", document)
            z.writestr("word/header1.xml", hdr)
            z.writestr("word/styles.xml",
                       f'<?xml version="1.0"?><w:styles {NS}></w:styles>')
        st = extract_template_structure(path)
        texts = [h["text"] for h in st["identity_headers"]]
        assert "CONTENTS" in texts
        assert "目录" not in texts
        params = {"identity_headers": st["identity_headers"]}
        assert _classify_section("CONTENTS", params) == "CONTENTS"
        assert _classify_section("目录", params) == "other"
        assert _classify_section("第一章 绪论", params) == "body"


class TestTableCellsFromTemplate:
    def test_table_cell_sz_from_annotation_not_hardcoded(self, tmp_path):
        """表内容字号来自模板注释，不是写死 5 号。"""
        from earlyz.spec.structure import extract_template_structure
        from earlyz.actions.new_actions import format_table_cells

        cell = (
            f'<w:tbl {NS}><w:tr><w:tc><w:p>'
            '<w:r><w:rPr><w:sz w:val="28"/><w:szCs w:val="28"/>'
            '<w:rFonts w:ascii="Calibri"/></w:rPr>'
            '<w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        )
        paras = [
            _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR),
            _p("（表内容楷体小四）"),
        ]
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>'
            + "".join(paras) + cell
            + '<w:sectPr/></w:body></w:document>'
        )
        tpl = _pkg(str(tmp_path / "tpl.docx"), doc)
        st = extract_template_structure(tpl)
        assert st["table_cells"]["sz"] == "24"  # 小四，不是 21
        tgt = _pkg(str(tmp_path / "in.docx"), (
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>x</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:sectPr/></w:body></w:document>'
        ))
        info = format_table_cells(tgt, {"table_cells": st["table_cells"]})
        assert info["changed"] is True
        import zipfile
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:val="24"' in xml
        assert 'w:val="21"' not in xml


class TestCaptionJcFromTemplate:
    def test_caption_jc_from_template_rule_not_hardcoded(self, tmp_path):
        """图/表题 jc 来自模板规则，不是写死 center。"""
        from earlyz.spec.decompiler import decompile_template
        from earlyz.spec.structure import structural_params
        from earlyz.actions.new_actions import format_caption_fonts
        import zipfile

        fig = (
            f'<w:p {NS}><w:pPr><w:jc w:val="right"/></w:pPr>'
            '<w:r><w:rPr><w:sz w:val="24"/><w:rFonts w:eastAsia="宋体"/></w:rPr>'
            '<w:t>图1.1 示例图</w:t></w:r></w:p>'
        )
        tbl = (
            f'<w:p {NS}><w:pPr><w:jc w:val="right"/></w:pPr>'
            '<w:r><w:rPr><w:sz w:val="24"/><w:rFonts w:eastAsia="黑体"/></w:rPr>'
            '<w:t>表1.1 示例表</w:t></w:r></w:p>'
        )
        note = _p("（表标题中文黑体小4号，图标题宋体小4号）")
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document {NS}><w:body>'
            + _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR)
            + note + fig + tbl
            + '<w:sectPr/></w:body></w:document>'
        )
        tpl = _pkg(str(tmp_path / "tpl.docx"), doc)
        spec = decompile_template(tpl, domain="thesis")
        st = structural_params(spec)
        assert st["caption"].get("figure_jc") == "right"
        assert st["caption"].get("table_jc") == "right"
        tgt = _pkg(str(tmp_path / "in.docx"), (
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>图3.1 运营用例图</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>表2-1 基础环境配置表</w:t></w:r></w:p>'
            '<w:sectPr/></w:body></w:document>'
        ))
        info = format_caption_fonts(tgt, {"caption": st["caption"]})
        assert info["changed"] is True
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert xml.count('w:val="right"') >= 2
        assert 'w:val="center"' not in xml


class TestFrontCoverPolicy:
    def test_template4_front_has_no_visible_header(self):
        from pathlib import Path
        from earlyz.spec.structure import extract_template_structure
        tpl = Path(
            r"<workspace>\earlyz"
            r"\.hermes\desktop-attachments"
            r"\示例理工大学高科学院毕业设计（论文）模板-4.docx"
        )
        if not tpl.exists():
            pytest.skip("template-4 fixture missing")
        st = extract_template_structure(tpl)
        assert st["front"]["has_visible_header"] is False
        assert st["front"]["has_page"] is False

    def test_repair_unbinds_cover_like_section(self, tmp_path):
        """身份节之前的节：模板前部无可见页眉 → 解绑 header/footer。"""
        from earlyz.actions.new_actions import repair_section_references
        W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
        CT = "http://schemas.openxmlformats.org/package/2006/content-types"
        path = str(tmp_path / "in.docx")
        doc = (
            f'<?xml version="1.0"?><w:document xmlns:w="{W}" xmlns:r="{R}">'
            "<w:body>"
            "<w:p><w:r><w:t>封面标题</w:t></w:r>"
            "<w:pPr><w:sectPr>"
            f'<w:headerReference w:type="default" r:id="rId2"/>'
            f'<w:footerReference w:type="default" r:id="rId3"/>'
            "</w:sectPr></w:pPr></w:p>"
            "<w:p><w:r><w:t>摘要</w:t></w:r></w:p>"
            "<w:sectPr>"
            f'<w:headerReference w:type="default" r:id="rId4"/>'
            "</w:sectPr>"
            "</w:body></w:document>"
        )
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml",
                       f'<?xml version="1.0"?><Types xmlns="{CT}">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                       '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
                       '<Override PartName="/word/header2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
                       '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
                       "</Types>")
            z.writestr("_rels/.rels",
                       f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                       "</Relationships>")
            z.writestr("word/_rels/document.xml.rels",
                       f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                       '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
                       '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
                       '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header2.xml"/>'
                       "</Relationships>")
            z.writestr("word/document.xml", doc)
            z.writestr("word/header1.xml",
                       f'<?xml version="1.0"?><w:hdr xmlns:w="{W}">'
                       "<w:p><w:pPr><w:pBdr><w:bottom w:val=\"single\" w:sz=\"6\" w:space=\"1\" w:color=\"auto\"/></w:pBdr></w:pPr>"
                       "<w:r><w:t></w:t></w:r></w:p></w:hdr>")
            z.writestr("word/header2.xml",
                       f'<?xml version="1.0"?><w:hdr xmlns:w="{W}">'
                       "<w:p><w:r><w:t>摘要</w:t></w:r></w:p></w:hdr>")
            z.writestr("word/footer1.xml",
                       f'<?xml version="1.0"?><w:ftr xmlns:w="{W}">'
                       "<w:p><w:r><w:instrText> PAGE </w:instrText></w:r></w:p></w:ftr>")
        info = repair_section_references(path, {
            "identity_headers": [{"text": "摘要"}],
            "front": {"has_visible_header": False, "has_page": False},
        })
        assert info.get("changed")
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        # 封面节解绑；摘要节保留页眉
        assert xml.split("摘要")[0].count("headerReference") == 0
        assert "headerReference" in xml
        assert "摘要" in xml


class TestColumnsFromTemplate:
    def test_ieee_fixture_body_is_two_col_figures_column_width(self):
        from pathlib import Path
        from earlyz.spec.structure import extract_template_structure
        ieee = Path(
            r"<attachments>"
            r"\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-2.docx"
        )
        if not ieee.exists():
            pytest.skip("IEEE fixture missing")
        st = extract_template_structure(ieee)
        assert st["body_cols"]["cols_num"] == 2
        assert st["body_cols"]["col_widths"][0] == 5040
        assert st["front_cols"]["cols_num"] == 1
        assert st["figure_width"]["ref"] == "column"
        assert 0.90 <= st["figure_width"]["ratio"] <= 0.99
        assert not st.get("table_width")
        assert (st.get("body_section_anchor") or "").lower().startswith("abstract")
        assert not (st.get("caption") or {}).get("bilingual")
        assert not (st.get("equation") or {}).get("jc")
        assert st["body_cols"].get("pg_w") in (12240, 11906) or st["body_cols"].get("pg_w")
        assert st["body_cols"].get("cols_space") == 288
        assert st["body_cols"].get("sect_type") == "continuous"

    def test_ieee_heading_rules_from_style_not_empty(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        ieee = Path(
            r"<attachments>"
            r"\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-4.docx"
        )
        if not ieee.exists():
            ieee = Path(
                r"<attachments>"
                r"\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-2.docx"
            )
        if not ieee.exists():
            pytest.skip("IEEE fixture missing")
        spec = decompile_template(ieee)
        h1 = next((r.expected for r in spec.rules
                   if (r.selector or {}).get("semantic_role") == "heading1"), {})
        h2 = next((r.expected for r in spec.rules
                   if (r.selector or {}).get("semantic_role") == "heading2"), {})
        assert h1.get("jc") == "center"
        assert h1.get("small_caps") is True
        assert h1.get("spacing_before") == 240
        assert h1.get("spacing_after") == 80
        assert h2.get("italic") is True
        assert h2.get("spacing_before") == 120
        assert h2.get("spacing_after") == 60
        assert h2.get("font_size_pt") == 10.0
        assert h1.get("font_size_pt") == 10.0

    def test_front_roles_from_ieee_and_cjc_templates(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        ieee = Path(
            r"<attachments>"
            r"\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-4.docx"
        )
        if not ieee.exists():
            pytest.skip("IEEE fixture missing")
        spec = decompile_template(ieee)
        by = {(r.selector or {}).get("semantic_role"): r.expected for r in spec.rules}
        assert by.get("article_title", {}).get("jc") == "center"
        assert by.get("article_title", {}).get("font_size_pt") == 24.0
        assert by.get("abstract", {}).get("font_size_pt") == 9.0
        assert by.get("abstract", {}).get("label_bold") is True
        assert by.get("abstract", {}).get("label_italic") is True
        assert by.get("authors", {}).get("jc") == "center"
        assert by.get("authors", {}).get("font_size_pt") == 11.0
        body = by.get("body") or {}
        assert body.get("font_size_pt") == 10.0
        assert body.get("font_ascii") == "Times New Roman"
        dc = by.get("drop_cap") or {}
        assert dc.get("drop_cap") == "drop"
        assert dc.get("drop_cap_lines") == 3
        assert dc.get("font_size_pt") == 48.5
        assert dc.get("spacing_after") == 0
        assert dc.get("spacing_before") == 0
        fig = by.get("caption_figure") or {}
        assert fig.get("font_size_pt") == 8.0
        assert fig.get("jc") == "both"
        tbl = by.get("caption_table") or {}
        assert tbl.get("font_size_pt") == 8.0
        assert tbl.get("jc") == "center"
        assert tbl.get("small_caps") is True
        refs = by.get("refs_item") or {}
        assert refs.get("font_size_pt") == 8.0
        assert refs.get("jc") == "both"
        cjc = Path(r"<attachments>\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        spec = decompile_template(cjc)
        by = {(r.selector or {}).get("semantic_role"): r.expected for r in spec.rules}
        assert by.get("article_title", {}).get("font_east_asia") == "黑体"
        assert by.get("article_title", {}).get("jc") == "center"
        assert by.get("article_title", {}).get("font_size_pt") in (22.0, 21.0, 18.0)
        assert by.get("authors", {}).get("jc") == "center"

    def test_cjc_heading1_from_sample_not_references(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        cjc = Path(r"<attachments>\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            cjc = Path(r"<journal-corpus-root>\计算机学报\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        spec = decompile_template(cjc)
        h1 = next((r.expected for r in spec.rules
                   if (r.selector or {}).get("semantic_role") == "heading1"), {})
        h2 = next((r.expected for r in spec.rules
                   if (r.selector or {}).get("semantic_role") == "heading2"), {})
        assert h1.get("font_east_asia") == "黑体"
        assert h1.get("font_size_pt") == 14.0
        assert h1.get("jc") != "center"
        assert h2.get("font_east_asia") == "黑体"
        # 段前段后来自 heading 1/2 样式，不能被单样本过滤丢掉
        assert h1.get("spacing_before") == 160 or h1.get("spacing_before_lines")
        assert h2.get("spacing_before_lines") == 0.25 or h2.get("spacing_before") in (25, 78)

    def test_cjc_title_spacing_not_stripped(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        cjc = Path(r"<attachments>\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        spec = decompile_template(cjc)
        title = next((r.expected for r in spec.rules
                      if (r.selector or {}).get("semantic_role") == "article_title"), {})
        assert title.get("spacing_before") or title.get("spacing_before_lines")

    def test_cjc_body_indent_single_line_and_abstract_runs(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        cjc = Path(r"<attachments>\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        spec = decompile_template(cjc)
        by = {(r.selector or {}).get("semantic_role"): r.expected for r in spec.rules}
        body = by.get("body") or {}
        assert body.get("ind_first_line_chars") == 200
        assert body.get("line") == 240
        assert body.get("line_rule") == "auto"
        assert body.get("jc") == "both"
        h1 = by.get("heading1") or {}
        assert h1.get("line") == 240
        assert h1.get("line_rule") == "auto"
        authors = by.get("authors") or {}
        assert authors.get("font_east_asia") == "仿宋_GB2312"
        assert authors.get("font_size_pt") == 16.0
        authors_en = by.get("authors_en") or {}
        assert authors_en.get("font_ascii") == "Times New Roman"
        assert authors_en.get("font_size_pt") == 10.5
        abs_cn = by.get("abstract") or {}
        assert abs_cn.get("label_text") == "摘  要"
        refs = by.get("refs_heading") or {}
        assert refs.get("jc") == "center"
        assert refs.get("font_east_asia") == "黑体"
        assert refs.get("font_size_pt") == 10.5
        assert refs.get("label_text") == "参 考 文 献"
        clc = by.get("classification") or {}
        assert clc.get("font_east_asia") == "黑体"
        assert clc.get("font_size_pt") == 9.0
        assert clc.get("spacing_after") == 320
        abs_en = by.get("abstract_en") or {}
        assert abs_en.get("tab_pos") is None
        assert 'pos="937"' in (abs_en.get("ppr_extra_xml") or "")
        assert abs_cn.get("label_font_east_asia") == "黑体"
        assert abs_cn.get("font_east_asia") == "宋体"
        assert abs_cn.get("font_size_pt") == 9.0
        abs_en = by.get("abstract_en") or {}
        assert abs_en.get("label_bold") is True
        assert abs_en.get("font_size_pt") == 10.5
        assert abs_en.get("font_ascii") == "Times New Roman"
        assert abs_en.get("bold") is not True
        kw_en = by.get("keywords_en") or {}
        assert kw_en.get("label_bold") is True
        assert kw_en.get("font_size_pt") == 10.5

    def test_cjc_figure_and_table_caption_from_placeholder(self):
        from pathlib import Path
        from earlyz.spec.decompiler import decompile_template
        from earlyz.spec.structure import extract_template_structure
        cjc = Path(r"<attachments>\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        st = extract_template_structure(cjc)
        cap = st.get("caption") or {}
        assert cap.get("figure_jc") == "center"
        assert cap.get("table_jc") == "center"
        assert cap.get("figure_sz") == "18"  # 小5号
        assert cap.get("figure_east_asia") == "宋体"
        assert cap.get("table_east_asia") == "黑体"
        assert cap.get("table_before_lines") == "50" or cap.get("table_before")
        spec = decompile_template(cjc)
        by = {(r.selector or {}).get("semantic_role"): r.expected for r in spec.rules}
        fig = by.get("caption_figure") or {}
        assert fig.get("jc") == "center"
        tbl = by.get("caption_table") or {}
        assert tbl.get("font_east_asia") == "黑体"
        assert tbl.get("font_size_pt") == 9.0
        assert tbl.get("jc") == "center"
        borders = st.get("table_borders") or {}
        assert borders.get("style") == "three_line"
        assert borders.get("top_sz") == "12"
        assert borders.get("header_sz") == "6"


    def test_table_border_values_follow_current_template(self):
        from pathlib import Path
        from earlyz.spec.structure import extract_template_structure
        paper = Path(r"<attachments>\for paper in Chinese1204.docx")
        ieee = Path(
            r"<attachments>"
            r"\Transactions-template-and-instructions-on-how-to-create-your-article-formatted (4)-5.docx"
        )
        if paper.exists():
            b = extract_template_structure(paper).get("table_borders") or {}
            assert b.get("style") == "three_line"
            assert b.get("top_sz") == "8"
        if ieee.exists():
            b = extract_template_structure(ieee).get("table_borders") or {}
            assert b == {} or not b.get("style")

    def test_one_col_table_ratio_is_page_not_hardcoded(self, tmp_path):
        """单栏模板表宽相对版心；换比例数字跟着变。"""
        from earlyz.spec.structure import extract_template_structure
        from earlyz.actions.new_actions import normalize_table_widths, apply_section_columns
        NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        tbl = (
            f'<w:tbl {NS}><w:tblGrid>'
            '<w:gridCol w:w="2000"/><w:gridCol w:w="2000"/>'
            '</w:tblGrid><w:tr>'
            '<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr>'
            '<w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr>'
            '<w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc>'
            '</w:tr></w:tbl>'
        )
        # 版心 8000，表示例 7200 = 90%
        wide = tbl.replace('2000', '3600')
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>' + _p("第一章 绪论", _TPL_H1_PPR, _TPL_H1_RPR)
            + wide
            + '<w:sectPr><w:pgSz w:w="10000" w:h="14000"/>'
            '<w:pgMar w:left="1000" w:right="1000"/>'
            '<w:cols w:num="1"/></w:sectPr></w:body></w:document>'
        )
        tpl = _pkg(str(tmp_path / "tpl.docx"), doc)
        st = extract_template_structure(tpl)
        assert st["body_cols"]["cols_num"] == 1
        assert st["table_width"]["ref"] == "page"
        assert 0.88 <= st["table_width"]["ratio"] <= 0.92
        # 窄表应拉到模板比例，不是 100% 版心
        narrow = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>' + tbl
            + '<w:sectPr><w:pgSz w:w="10000" w:h="14000"/>'
            '<w:pgMar w:left="1000" w:right="1000"/>'
            '<w:cols w:num="1"/></w:sectPr></w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "in.docx"), narrow)
        info = normalize_table_widths(tgt, {"table_width": st["table_width"]})
        assert info["changed"] is True
        import zipfile
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:w="8000"' not in xml  # 不是拉满版心
        assert 'w:w="3600"' in xml or 'w:w="3599"' in xml or 'w:w="3601"' in xml

    def test_apply_two_cols_from_body_cols(self, tmp_path):
        from earlyz.actions.new_actions import apply_section_columns
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>Title</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:sectPr><w:cols w:num="1"/></w:sectPr></w:pPr></w:p>'
            '<w:p><w:r><w:t>Abstract body</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="1"/></w:sectPr>'
            '</w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "in.docx"), doc)
        info = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1},
            "body_cols": {"cols_num": 2, "cols_space": 288, "col_widths": [5040, 5040],
                          "cols_equal": False},
            "identity_headers": [{"text": "Abstract"}],
        })
        assert info["changed"] is True
        import zipfile
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:num="2"' in xml
        assert 'w:w="5040"' in xml

    def test_single_section_journal_gets_body_cols_not_title_one_col(self, tmp_path):
        """单节稿没有身份边界时，必须用 body 双栏，不能套标题单栏。"""
        from earlyz.actions.new_actions import apply_section_columns
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>Title: Adaptive Task Offloading</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Abstract—Mobile edge computing</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="2" w:space="425"/></w:sectPr>'
            '</w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "in.docx"), doc)
        info = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1, "cols_space": 288, "col_widths": [10368]},
            "body_cols": {"cols_num": 2, "cols_space": 720, "col_widths": [5040, 5040],
                          "cols_equal": False},
            "identity_headers": [{"text": "REPLACE THIS LINE WITH YOUR MANUSCRIPT ID"}],
        })
        assert info["changed"] is True
        import zipfile
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:num="2"' in xml
        assert 'w:w="5040"' in xml
        assert 'w:w="10368"' not in xml

    def test_insert_continuous_at_template_anchor_not_hardcoded(self, tmp_path):
        """源稿单节：按模板双栏节首词切节。换锚点分界跟着变。"""
        from earlyz.actions.new_actions import apply_section_columns
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

        def run(anchor, expect_token):
            doc = (
                '<?xml version="1.0"?><w:document '
                'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body>'
                '<w:p><w:r><w:t>Title: Adaptive Task Offloading</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>Authors: San Zhang</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>Abstract—Mobile edge computing</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>摘要：中文摘要在后</w:t></w:r></w:p>'
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:left="936" w:right="936"/>'
                '<w:cols w:num="2" w:space="425"/></w:sectPr>'
                '</w:body></w:document>'
            )
            tgt = _pkg(str(tmp_path / f"{expect_token}.docx"), doc)
            info = apply_section_columns(tgt, {
                "front_cols": {"cols_num": 1, "cols_space": 288, "col_widths": [10368]},
                "body_cols": {"cols_num": 2, "cols_space": 720, "col_widths": [5040, 5040],
                              "cols_equal": False},
                "body_section_anchor": anchor,
            })
            assert info["split"] is True
            with zipfile.ZipFile(tgt) as z:
                root = etree.fromstring(z.read("word/document.xml"))
            sects = list(root.iter(f"{W}sectPr"))
            assert len(sects) == 2
            first, last = sects
            assert (first.find(f"{W}type").get(f"{W}val") == "continuous")
            assert (first.find(f"{W}cols").get(f"{W}num") or "1") == "1"
            assert last.find(f"{W}cols").get(f"{W}num") == "2"
            # 分节应落在锚点段的前一段
            texts = []
            for p in root.find(f"{W}body").iter(f"{W}p"):
                t = "".join(x.text or "" for x in p.iter(f"{W}t")).strip()
                ppr = p.find(f"{W}pPr")
                has = ppr is not None and ppr.find(f"{W}sectPr") is not None
                texts.append((t[:20], has))
            broken = [t for t, h in texts if h]
            assert broken and expect_token not in broken[0].lower()

        run("Abstract—This document is a guide", "abstract")
        run("摘要：本稿说明", "摘要")

    def test_no_anchor_match_does_not_invent_split(self, tmp_path):
        from earlyz.actions.new_actions import apply_section_columns
        import zipfile
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>Title only no abstract word</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="1"/></w:sectPr>'
            '</w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "nosplit.docx"), doc)
        info = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1},
            "body_cols": {"cols_num": 2, "col_widths": [5040, 5040]},
            "body_section_anchor": "Abstract—guide",
        })
        assert info.get("split") is False
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert xml.count("<w:sectPr") == 1
        assert 'w:num="2"' in xml

    def test_first_heading_split_skips_bilingual_front(self, tmp_path):
        """国内刊模板 2 栏节首是注释时，在中英摘要之后的标题处切开。"""
        from earlyz.actions.new_actions import apply_section_columns
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>中文题目</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>摘要 本文提出一种方法</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Abstract This paper proposes</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            '<w:r><w:t>引言</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
            '</w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "cn.docx"), doc)
        info = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1, "sect_type": "continuous"},
            "body_cols": {"cols_num": 2, "sect_type": "continuous", "col_widths": [4606, 4606]},
            "body_section_anchor": "一级标题*字体为4号黑体*标题1",
            "body_section_anchor_kind": "first_heading",
            "front_tokens": ["中文题目", "摘要", "abstract"],
        })
        assert info["split"] is True
        with zipfile.ZipFile(tgt) as z:
            root = etree.fromstring(z.read("word/document.xml"))
        texts = []
        for p in root.find(f"{W}body"):
            if p.tag != f"{W}p":
                continue
            t = "".join(x.text or "" for x in p.iter(f"{W}t")).strip()
            ppr = p.find(f"{W}pPr")
            has = ppr is not None and ppr.find(f"{W}sectPr") is not None
            texts.append((t, has))
        # 分节空段在「引言」之前
        idx = [i for i, (t, h) in enumerate(texts) if h][0]
        after = [t for t, _ in texts[idx + 1:] if t]
        assert after and after[0] == "引言"

    def test_first_heading_split_skips_title_with_outline_lvl(self, tmp_path):
        """CJC 真实回归：标题段经 set_paragraph_format 标成 outlineLvl 0
        （模板标题自带 outline），正文分节锚点仍必须落在「1 引言」，
        绝不能把题名当正文标题把断点插到文档开头。"""
        from earlyz.actions.new_actions import apply_section_columns
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            "<w:r><w:t>移动边缘计算中基于深度强化学习的自适应任务卸载方法</w:t></w:r></w:p>"
            '<w:p><w:r><w:t>张 三1)  李 四2)</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>摘要：本文提出一种方法</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>关键词：移动边缘计算</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            '<w:r><w:t>1 引言</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
            "</w:body></w:document>"
        )
        tgt = _pkg(str(tmp_path / "cjc.docx"), doc)
        info = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1, "sect_type": "continuous"},
            "body_cols": {"cols_num": 2, "sect_type": "continuous", "col_widths": [4606, 4606]},
            "body_section_anchor": "一级标题*字体为4号黑体*标题1",
            "body_section_anchor_kind": "first_heading",
            "front_tokens": ["题目", "作者名", "摘要", "关键词", "中图法分类号",
                             "title", "name", "abstract", "key"],
        })
        assert info["split"] is True
        with zipfile.ZipFile(tgt) as z:
            root = etree.fromstring(z.read("word/document.xml"))
        texts = []
        for p in root.find(f"{W}body"):
            if p.tag != f"{W}p":
                continue
            t = "".join(x.text or "" for x in p.iter(f"{W}t")).strip()
            ppr = p.find(f"{W}pPr")
            has = ppr is not None and ppr.find(f"{W}sectPr") is not None
            texts.append((t, has))
        # 分节空段必须紧邻「1 引言」之前，而不是文档开头
        idx = [i for i, (t, h) in enumerate(texts) if h][0]
        assert texts[0][0] == "移动边缘计算中基于深度强化学习的自适应任务卸载方法"
        after = [t for t, _ in texts[idx + 1:] if t]
        assert after and after[0] == "1 引言"

    @staticmethod
    def _thesis_multi_section_doc() -> str:
        """学位论文形态（2026-09-29 真论文缩影）：多节源稿，每个前置页各占一节，
        「1 绪论」与「附  录」本来就另起一节；目录里有「附  录28」条目。"""
        def sect(extra=""):
            return (f'<w:p><w:pPr><w:sectPr>{extra}<w:pgMar w:left="1701" w:right="1701"/>'
                    '</w:sectPr></w:pPr></w:p>')
        return (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>毕业设计（论文）</w:t></w:r></w:p>' + sect() +
            '<w:p><w:r><w:t>学校代码：14041</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>培  养  单  位：某某大学</w:t></w:r></w:p>' + sect() +
            '<w:p><w:r><w:t>摘  要</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>本文设计并实现了一个系统</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>关键词：系统；设计</w:t></w:r></w:p>' + sect() +
            '<w:p><w:r><w:t>目  录</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>摘  要III</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>1 绪论1</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>附  录28</w:t></w:r></w:p>' + sect() +
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>1 绪论</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>' + sect() +
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>附  录</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>附录内容</w:t></w:r></w:p>'
            '<w:sectPr><w:pgMar w:left="1701" w:right="1701"/></w:sectPr>'
            '</w:body></w:document>'
        )

    @staticmethod
    def _cjc_like_params() -> dict:
        """CJC 真实参数形态：front=模板第 0 节（sect_type=continuous，Word 对首节忽略）。"""
        front = {"index": 0, "cols_num": 1, "sect_type": "continuous",
                 "col_widths": [9637], "pg_mar": {"left": 1134, "right": 1134}}
        body = {"index": 1, "cols_num": 2, "sect_type": "continuous", "cols_equal": False,
                "col_widths": [4606, 4606], "pg_mar": {"left": 1134, "right": 1134}}
        appendix = {"index": 2, "cols_num": 1, "sect_type": "continuous",
                    "token": "附录", "kind": "token"}
        return {
            "front_cols": front,
            "body_cols": body,
            "body_section_anchor": "一级标题*字体为4号黑体*标题1",
            "body_section_anchor_kind": "first_heading",
            "front_tokens": ["题目", "作者名", "摘要", "关键词", "中图法分类号"],
            "section_plan": [dict(front, kind="skip", token=""),
                             dict(body, kind="first_heading", token=""), appendix],
        }

    @staticmethod
    def _sections(tgt):
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(tgt) as z:
            root = etree.fromstring(z.read("word/document.xml"))
        from earlyz.actions.new_actions import _ordered_sections
        out = []
        for it in _ordered_sections(root):
            sp = it["sp"]
            c = sp.find(f"{W}cols")
            ty = sp.find(f"{W}type")
            out.append({
                "start": it["start_text"],
                "cols": int((c.get(f"{W}num") if c is not None else None) or 1),
                "type": ty.get(f"{W}val") if ty is not None else None,
            })
        return out

    def test_multi_section_thesis_front_sections_stay_single_column(self, tmp_path):
        """真论文回归（2026-09-29）：多节源稿的正文起点 = 「1 绪论」所在节。
        旧逻辑 split_i 写死 1 → 第二封面/摘要/目录全吃正文双栏。"""
        from earlyz.actions.new_actions import apply_section_columns
        tgt = _pkg(str(tmp_path / "thesis.docx"), self._thesis_multi_section_doc())
        apply_section_columns(tgt, self._cjc_like_params())
        secs = self._sections(tgt)
        by_start = {s["start"]: s for s in secs}
        for front in ("毕业设计（论文）", "学校代码：14041", "摘  要", "目  录"):
            assert by_start[front]["cols"] == 1, (front, secs)
        assert by_start["1 绪论"]["cols"] == 2, secs

    def test_multi_section_thesis_keeps_section_start_type(self, tmp_path):
        """模板第 0 节的 sect_type 不得写到目标后续前部节（Word 对首节 type 不生效）：
        旧逻辑把 continuous 写进第二封面节 → 两页封面并成一页。"""
        from earlyz.actions.new_actions import apply_section_columns
        tgt = _pkg(str(tmp_path / "thesis_type.docx"), self._thesis_multi_section_doc())
        apply_section_columns(tgt, self._cjc_like_params())
        secs = self._sections(tgt)
        by_start = {s["start"]: s for s in secs}
        for front in ("学校代码：14041", "摘  要", "目  录"):
            assert by_start[front]["type"] != "continuous", (front, secs)

    def test_multi_section_thesis_no_phantom_sections(self, tmp_path):
        """起点段/附录段本已另起一节时不补分节；目录条目「附  录28」不是附录锚点。
        旧逻辑：目录与绪论之间凭空多出 2 个只含空段的节。"""
        from earlyz.actions.new_actions import apply_section_columns
        tgt = _pkg(str(tmp_path / "thesis_ph.docx"), self._thesis_multi_section_doc())
        before = len(self._sections(tgt))
        info = apply_section_columns(tgt, self._cjc_like_params())
        secs = self._sections(tgt)
        assert len(secs) == before, secs
        assert all(s["start"] for s in secs), secs
        assert info["split"] is False and info["extra_splits"] == 0

    def test_aas_fixture_bilingual_caption_and_equation(self):
        from pathlib import Path
        from earlyz.spec.structure import extract_template_structure
        aas = Path(r"<journal-corpus-root>\自动化学报\for paper in Chinese1204.docx")
        if not aas.exists():
            pytest.skip("AAS fixture missing")
        st = extract_template_structure(aas)
        assert st["caption"].get("bilingual") is True
        assert st["caption"].get("figure_en_jc") == "center"
        assert st["caption"].get("figure_en_ascii") == "Times New Roman"
        assert st["equation"].get("jc") == "right"

    def test_cjc_section_plan_has_appendix_and_background(self):
        from pathlib import Path
        from earlyz.spec.structure import extract_template_structure
        cjc = Path(r"<journal-corpus-root>\计算机学报\CJC-Templet_Word2003.docx")
        if not cjc.exists():
            pytest.skip("CJC fixture missing")
        st = extract_template_structure(cjc)
        toks = [x.get("token") for x in st.get("section_plan") or []]
        assert "附录" in toks
        assert "background" in toks
        kinds = [x.get("kind") for x in st.get("section_plan") or []]
        assert "first_heading" in kinds

    def test_split_combined_caption_and_extra_appendix(self, tmp_path):
        from earlyz.actions.new_actions import format_caption_fonts, apply_section_columns
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        doc = (
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:r><w:t>中文题</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>引言</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>图1 结果 Fig.1 Results</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>附录 证明</w:t></w:r></w:p>'
            '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
            '</w:body></w:document>'
        )
        tgt = _pkg(str(tmp_path / "mix.docx"), doc)
        info = format_caption_fonts(tgt, {
            "caption": {"bilingual": True, "figure_jc": "center", "figure_en_jc": "center",
                        "figure_en_ascii": "Times New Roman", "figure_en_sz": "18"},
            "equation": {"jc": "right"},
        })
        assert info["caption_splits"] == 1
        with zipfile.ZipFile(tgt) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert "图1 结果" in xml and "Fig.1 Results" in xml
        plan = [
            {"cols_num": 1, "kind": "token"},
            {"cols_num": 2, "kind": "first_heading"},
            {"cols_num": 1, "kind": "token", "token": "附录"},
        ]
        info2 = apply_section_columns(tgt, {
            "front_cols": {"cols_num": 1},
            "body_cols": {"cols_num": 2, "col_widths": [4606, 4606]},
            "body_section_anchor_kind": "first_heading",
            "front_tokens": ["中文题"],
            "section_plan": plan,
        })
        assert info2.get("extra_splits", 0) >= 1
        with zipfile.ZipFile(tgt) as z:
            root = etree.fromstring(z.read("word/document.xml"))
        assert len(list(root.iter(f"{W}sectPr"))) >= 3


def test_label_size_falls_back_to_style_chain(tmp_path):
    """标签 run 无直接 sz 时，字号回退到段落样式链（Normal=9pt）。

    回归 CJC：模板摘要标签只有 szCs=18、无 sz，样式链 af8→a0→Normal=18；
    此前提取不出 label_font_size_pt，标签继承源稿 docDefaults（14.5pt）。
    """
    import json
    from earlyz.spec.decompiler import decompile_template

    styles = (
        '<?xml version="1.0"?>'
        f'<w:styles {NS}>'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
        '<w:sz w:val="29"/>'  # 源稿式 docDefaults 14.5pt——不得泄漏
        '</w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:styleId="a">'
        '<w:name w:val="Normal"/><w:rPr><w:sz w:val="18"/></w:rPr>'
        '</w:style>'
        '<w:style w:type="paragraph" w:styleId="af8">'
        '<w:name w:val="af8"/><w:basedOn w:val="a"/>'
        '</w:style>'
        '</w:styles>'
    )
    doc = (
        '<?xml version="1.0"?>'
        f'<w:document {NS}>'
        '<w:body>'
        + _p("题目", '<w:jc w:val="center"/>',
             '<w:rFonts w:eastAsia="黑体"/><w:sz w:val="44"/>')
        + _p("作者", "", '<w:sz w:val="32"/>')
        + _p("单位", "", '<w:sz w:val="15"/>')
        + _p("摘  要*中文摘要内容*",
             '<w:pStyle w:val="af8"/>',
             '<w:rFonts w:eastAsia="黑体"/><w:szCs w:val="18"/>')  # 标签：无 sz
        + _p("1 引言", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>')
        + '</w:body></w:document>'
    )
    tpl = _pkg(str(tmp_path / "t.docx"), doc, styles)
    spec = decompile_template(tpl, domain="thesis")
    rule = spec.rule_by_id("rule:tpl.abstract")
    assert rule is not None, "abstract rule missing"
    exp = rule.expected or {}
    assert exp.get("label_font_size_pt") == 9.0, (
        f"label_font_size_pt should fall back to Normal 18 (9pt), got {exp.get('label_font_size_pt')}"
    )
    assert exp.get("label_font_east_asia") == "黑体"


def test_label_after_tab_extracted_from_template_run(tmp_path):
    """模板标签 run 与内容之间若有 <w:tab/>，规则须带 label_after_tab=True。

    2026-08-22 用户裁决「关键词与关键词正文之间是有一个 tab （一个箭头）」：
    值来自模板 run 结构（有就加、没有就减），不是硬编码。
    """
    from earlyz.spec.decompiler import decompile_template

    doc = (
        '<?xml version="1.0"?>'
        f'<w:document {NS}>'
        '<w:body>'
        + _p("题目", '<w:jc w:val="center"/>',
             '<w:rFonts w:eastAsia="黑体"/><w:sz w:val="44"/>')
        + "<w:p><w:pPr><w:pStyle w:val=\"af8\"/></w:pPr>"
          '<w:r><w:rPr><w:rFonts w:eastAsia="黑体"/><w:szCs w:val="18"/></w:rPr>'
          '<w:t>摘  要</w:t></w:r>'
          '<w:r><w:rPr><w:rFonts w:eastAsia="宋体"/><w:sz w:val="15"/></w:rPr>'
          '<w:tab/><w:t>*中文摘要内容*</w:t></w:r></w:p>'
        + _p("1 引言", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>')
        + '</w:body></w:document>'
    )
    tpl = _pkg(str(tmp_path / "t.docx"), doc, (
        '<?xml version="1.0"?>'
        f'<w:styles {NS}>'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
        '<w:sz w:val="29"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:styleId="a">'
        '<w:name w:val="Normal"/><w:rPr><w:sz w:val="18"/></w:rPr>'
        '</w:style>'
        '<w:style w:type="paragraph" w:styleId="af8">'
        '<w:name w:val="af8"/><w:basedOn w:val="a"/>'
        '</w:style>'
        '</w:styles>'
    ))
    spec = decompile_template(tpl, domain="thesis")
    rule = spec.rule_by_id("rule:tpl.abstract")
    assert rule is not None, "abstract rule missing"
    assert rule.expected.get("label_after_tab") is True, (
        "label_after_tab should be True when template label run is followed by <w:tab/>"
    )


def test_label_after_tab_absent_without_tab_run(tmp_path):
    """模板标签 run 后无 <w:tab/> → label_after_tab 不得出现在规则里。"""
    from earlyz.spec.decompiler import decompile_template

    doc = (
        '<?xml version="1.0"?>'
        f'<w:document {NS}>'
        '<w:body>'
        + _p("题目", '<w:jc w:val="center"/>',
             '<w:rFonts w:eastAsia="黑体"/><w:sz w:val="44"/>')
        + _p("关键词 内容示例",
             '<w:pStyle w:val="af8"/>',
             '<w:rFonts w:eastAsia="宋体"/><w:szCs w:val="18"/>')
        + _p("1 引言", '<w:outlineLvl w:val="0"/>', '<w:sz w:val="28"/>')
        + '</w:body></w:document>'
    )
    tpl = _pkg(str(tmp_path / "t.docx"), doc, "")
    spec = decompile_template(tpl, domain="thesis")
    rule = spec.rule_by_id("rule:tpl.keywords")
    assert rule is not None, "keywords rule missing"
    assert "label_after_tab" not in (rule.expected or {}), (
        "label_after_tab must be absent when template has no tab after label"
    )


def test_refs_item_extracted_from_bracketed_example(tmp_path):
    """模板 '[1] 网上的文献…' 示例段必须采样为 refs_item（回归 2026-08-21）。

    _exclude_from_stats 的 _is_ref_entry 把模板 [N] 示例段也排除了，
    导致 refs_item 无样本、参考文献字号从未写入（继承源稿 14.5pt）。
    """
    from earlyz.spec.decompiler import decompile_template

    doc = (
        '<?xml version="1.0"?>'
        f'<w:document {NS}>'
        '<w:body>'
        + _p("题目", '<w:jc w:val="center"/>', '<w:sz w:val="44"/>')
        + _p("摘  要*内容*", "", '<w:sz w:val="18"/>')
        + _p("1 引言", "", '<w:sz w:val="28"/>')
        + _p("参考文献", '<w:jc w:val="center"/>', '<w:sz w:val="21"/>')
        + _p("[1] 网上的文献(举例)。", "", '<w:sz w:val="15"/>')
        + _p("[2] 中文的参考文献。", "", '<w:sz w:val="15"/>')
        + _p("[3] Zhou Yong-Bin. Description.", "", '<w:sz w:val="15"/>')
        + '</w:body></w:document>'
    )
    tpl = _pkg(str(tmp_path / "t2.docx"), doc)
    spec = decompile_template(tpl, domain="thesis")
    rule = spec.rule_by_id("rule:tpl.refs_item")
    assert rule is not None, "refs_item rule should exist from [N] example paragraphs"
    exp = rule.expected or {}
    assert exp.get("font_size_pt") == 7.5, (
        f"refs_item font_size_pt should be 7.5 (sz=15), got {exp.get('font_size_pt')}"
    )



