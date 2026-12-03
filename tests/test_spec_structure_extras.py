"""模板结构补全（2026-10-17 P1/P2）：公式注记、封面槽位、脚注样式、未解析要求。

对应用户拍板「P1/P2 全都做」：
- 公式：模板无 OLE 但有「公式尺寸：标准 10.5 磅…」注记时，spec 也要有取值；
- 封面：模板封面槽位标签（「专 业 名 称：XXX」）要进 structure 可见产物；
- 脚注：模板样式名是「脚注文本1」这类带序号的名字，前缀匹配也要读到；
- 未解析要求：模板写了但 spec 没有机器值的类别，要能列出来告警。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _r(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, ppr: str = "") -> str:
    return f"<w:p>{ppr}{_r(text) if text else ''}</w:p>"


_BODY_PPR = (f'<w:pPr><w:spacing w:line="460" w:lineRule="exact"/>'
             f'<w:ind w:firstLineChars="200" w:firstLine="480"/>'
             f'<w:jc w:val="both"/>'
             f'<w:rPr><w:rFonts w:eastAsia="宋体" w:ascii="Times New Roman"/>'
             f'<w:sz w:val="24"/></w:rPr></w:pPr>')


def _docx(path: Path, body: str, *, footnotes: str = "", styles: str = "") -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml",
                   styles or f'<?xml version="1.0"?><w:styles {NS}/>')
        if footnotes:
            z.writestr("word/footnotes.xml", footnotes)
    return path


class TestEquationAnnotation:
    def test_sizes_from_annotation(self, tmp_path):
        tpl = _docx(tmp_path / "tpl.docx", (
            _p("正文", _BODY_PPR)
            + _p("14）公式尺寸：")
            + _p("标准：10.5磅")
            + _p("下标/上标：5.8磅")
            + _p("次下标/上标：4.5磅")))
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(tpl)
        eq = st.get("equation") or {}
        assert eq.get("font_size_pt") == 10.5
        assert eq.get("script_size_pt") == 5.8
        assert eq.get("sub_script_size_pt") == 4.5
        assert eq.get("source") == "annotation"

    def test_ole_sample_wins_over_annotation(self, tmp_path):
        """有真实公式对象时以样本为准，不被注记覆盖。"""
        ole = ('<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
               '<w:r><w:object><w:OLEObject ProgID="Equation.DSMT4"/></w:object></w:r></w:p>')
        tpl = _docx(tmp_path / "tpl2.docx", ole + _p("14）公式尺寸：") + _p("标准：10.5磅"))
        from earlyz.spec.structure import extract_template_structure
        eq = extract_template_structure(tpl).get("equation") or {}
        assert eq.get("jc") == "center"
        assert "font_size_pt" not in eq


class TestCoverSlots:
    def test_slot_labels_with_values(self, tmp_path):
        tpl = _docx(tmp_path / "tpl.docx", (
            _p("毕业设计（论文）")
            + _p("专 业 名 称：XXX")
            + _p("学 生 姓 名：X X X")
            + _p("指 导 教 师：XXX")
            + _p("二○二四年五月")))
        from earlyz.spec.structure import extract_template_structure
        cover = extract_template_structure(tpl).get("cover") or {}
        assert cover.get("slots") == ["专业名称", "学生姓名", "指导教师"]
        assert cover.get("source") == "template_labels"

    def test_no_slots_means_no_cover(self, tmp_path):
        tpl = _docx(tmp_path / "tpl2.docx", _p("正文第一段", _BODY_PPR))
        from earlyz.spec.structure import extract_template_structure
        assert not extract_template_structure(tpl).get("cover")


class TestFootnoteStylePrefix:
    def test_style_with_suffix_read(self, tmp_path):
        """样式名「脚注文本1」也要读到（CJC 模板就是这样）。"""
        styles = (f'<?xml version="1.0"?><w:styles {NS}>'
                  '<w:style w:type="paragraph" w:styleId="11">'
                  '<w:name w:val="脚注文本1"/>'
                  '<w:rPr><w:rFonts w:eastAsia="宋体"/><w:sz w:val="15"/></w:rPr>'
                  '</w:style></w:styles>')
        notes = (f'<?xml version="1.0"?><w:footnotes {NS}>'
                 '<w:footnote w:type="separator"><w:p/></w:footnote>'
                 '<w:footnote w:id="2"><w:p><w:r><w:t>脚注内容</w:t></w:r></w:p></w:footnote>'
                 '</w:footnotes>')
        tpl = _docx(tmp_path / "tpl.docx", _p("正文", _BODY_PPR),
                    footnotes=notes, styles=styles)
        from earlyz.spec.structure import extract_template_structure
        st = extract_template_structure(tpl)
        fn = (st.get("footnote") or {}).get("footnote") or {}
        assert fn.get("font_size_pt") == 7.5
        assert fn.get("font_east_asia") == "宋体"


class TestUnparsedRequirements:
    def _spec(self, tpl: Path):
        from earlyz.spec.decompiler import decompile_template
        return decompile_template(tpl, domain="thesis")

    def test_footnote_requirement_flagged(self, tmp_path):
        tpl = _docx(tmp_path / "tpl.docx", (
            _p("本文研究任务卸载问题。", _BODY_PPR)
            + _p("请采用脚注放于正文出现处，每页的脚注从 1 开始编序号。")))
        from earlyz.spec.requirements import unparsed_requirements
        cats = [u["category"] for u in unparsed_requirements(tpl, self._spec(tpl))]
        assert "脚注" in cats

    def test_covered_category_not_flagged(self, tmp_path):
        """正文有机器值 → 正文类要求不报。"""
        tpl = _docx(tmp_path / "tpl.docx", _p("本文研究任务卸载问题。", _BODY_PPR))
        from earlyz.spec.requirements import unparsed_requirements
        cats = [u["category"] for u in unparsed_requirements(tpl, self._spec(tpl))]
        assert "正文" not in cats

    def test_warning_text(self):
        from earlyz.spec.requirements import warning_text
        assert warning_text([]) is None
        txt = warning_text([{"category": "公式", "count": 2, "samples": []}])
        assert "公式" in txt and "2" in txt


class TestUnparsedNoticeInReply:
    def test_notice_in_direct_reply(self):
        """未落实要求必须进交付正文（只在 warnings 里用户看不到）。"""
        from types import SimpleNamespace
        from api.agent_loop import _direct_compile_done
        ctx = SimpleNamespace(
            result_filename="x.docx", last_spec_stamp={}, last_fix_details=[],
            changes=[], need_upload=None, working=None, input_path=None,
            last_plan_details=[],
        )
        done = _direct_compile_done(ctx, {
            "success": True,
            "transaction_status": "applied",
            "warnings": [],
            "unparsed_requirements": [{"category": "公式", "count": 2, "samples": []}],
        })
        assert "公式" in done["reply"]
        assert "没有自动落实" in done["reply"]
