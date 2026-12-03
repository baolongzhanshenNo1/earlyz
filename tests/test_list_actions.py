"""Phase 2 — 多级编号系统：set_list_level_format / map_paragraph_to_list + Lint/Plan 全链路。"""

import json
import zipfile
from xml.etree import ElementTree as StdET

import pytest
from lxml import etree

from earlyz.actions.list_actions import (
    set_list_level_format,
    verify_list_level_format,
    map_paragraph_to_list,
    verify_paragraph_list,
)
from earlyz.actions.catalog import build_catalog_registry
from earlyz.ir.ooxml_format import extract_structure_bundle

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _numbering_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="1440" w:hanging="360"/></w:pPr></w:lvl>'
        '<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2.%3"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="2160" w:hanging="360"/></w:pPr></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        "</w:numbering>"
    )


def _mk_docx(path: str, numbering_xml: str | None = None) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        '<w:r><w:t>第一条</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        '<w:r><w:t>第一款</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>无编号段</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/numbering.xml", numbering_xml or _numbering_xml())
    return path


def _read_numbering(path: str) -> etree._Element:
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/numbering.xml"))


def _find_lvl(root: etree._Element, aid: int, ilvl: int) -> etree._Element:
    for a in root.findall(f"{W}abstractNum"):
        if int(a.get(f"{W}abstractNumId", -1)) != aid:
            continue
        for l in a.findall(f"{W}lvl"):
            if int(l.get(f"{W}ilvl", -1)) == ilvl:
                return l
    raise AssertionError(f"abstractNum {aid} ilvl {ilvl} not found")


def _mk_role_numbered_docx(path: str, *, aid: int, num_id: int,
                            num_fmt: str, lvl_text: str, suffix: str) -> str:
    doc = (
        '<?xml version="1.0"?><w:document '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p><w:pPr><w:outlineLvl w:val="0"/>'
        '<w:numPr><w:ilvl w:val="0"/>'
        f'<w:numId w:val="{num_id}"/></w:numPr></w:pPr>'
        '<w:r><w:t>1 引言</w:t></w:r></w:p><w:sectPr/></w:body></w:document>'
    )
    numbering = (
        '<?xml version="1.0"?><w:numbering '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:abstractNum w:abstractNumId="{aid}"><w:lvl w:ilvl="0">'
        '<w:start w:val="1"/>'
        f'<w:numFmt w:val="{num_fmt}"/><w:suff w:val="{suffix}"/>'
        f'<w:lvlText w:val="{lvl_text}"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr>'
        '</w:lvl></w:abstractNum>'
        f'<w:num w:numId="{num_id}"><w:abstractNumId w:val="{aid}"/></w:num>'
        '</w:numbering>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/numbering.xml", numbering)
    return path


class TestSetListLevelFormat:
    def test_update_level_text(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_list_level_format(p, {"abstract_num_id": 0, "ilvl": 1, "lvl_text": "%1-%2"})
        root = _read_numbering(str(p))
        lvl = _find_lvl(root, 0, 1)
        assert lvl.find(f"{W}lvlText").get(f"{W}val") == "%1-%2"

    def test_update_num_fmt(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_list_level_format(p, {"abstract_num_id": 0, "ilvl": 2, "num_fmt": "lowerLetter"})
        root = _read_numbering(str(p))
        lvl = _find_lvl(root, 0, 2)
        assert lvl.find(f"{W}numFmt").get(f"{W}val") == "lowerLetter"

    def test_missing_abstract_raises(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        with pytest.raises(ValueError):
            set_list_level_format(p, {"abstract_num_id": 99, "ilvl": 0, "lvl_text": "%1."})

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"abstract_num_id": 0, "ilvl": 1, "lvl_text": "%1-%2"}
        assert verify_list_level_format(p, params) is False
        set_list_level_format(p, params)
        assert verify_list_level_format(p, params) is True

    def test_idempotent(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"abstract_num_id": 0, "ilvl": 0, "lvl_text": "%1."}
        set_list_level_format(p, params)
        xml1 = _read_numbering(str(p))
        set_list_level_format(p, params)
        xml2 = _read_numbering(str(p))
        assert etree.tostring(xml1) == etree.tostring(xml2)

    def test_lossless_level_bundle_preserves_identity_children(self, tmp_path):
        p = tmp_path / "level_bundle.docx"
        numbering = _numbering_xml().replace(
            '<w:lvlText w:val="%1.%2"/><w:lvlJc',
            '<w:lvlText w:val="%1.%2"/><w:pStyle w:val="Heading2"/>'
            '<w:lvlPicBulletId w:val="4"/><w:lvlJc',
        )
        _mk_docx(str(p), numbering)
        source = StdET.fromstring(
            '<w:lvl xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:suff w:val="space"/><w:lvlJc w:val="center"/>'
            '<w:pPr><w:tabs><w:tab w:val="num" w:pos="900"/></w:tabs>'
            '<w:ind w:left="1500" w:hanging="420"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="Times New Roman"/><w:b/></w:rPr></w:lvl>'
        )
        params = {
            "abstract_num_id": 0,
            "ilvl": 1,
            "level_extra_xml": extract_structure_bundle(source, "lvl"),
        }
        assert verify_list_level_format(p, params) is False
        set_list_level_format(p, params)
        assert verify_list_level_format(p, params) is True
        lvl = _find_lvl(_read_numbering(str(p)), 0, 1)
        assert lvl.find(f"{W}pStyle").get(f"{W}val") == "Heading2"
        assert lvl.find(f"{W}lvlPicBulletId").get(f"{W}val") == "4"
        assert lvl.find(f"{W}suff").get(f"{W}val") == "space"
        assert lvl.find(f"{W}pPr/{W}tabs/{W}tab").get(f"{W}pos") == "900"


class TestMapParagraphToList:
    def test_maps_by_role(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        map_paragraph_to_list(p, {"selector": {"semantic_role": "list_item", "occurrence": 1}, "num_id": 2, "ilvl": 2})
        with zipfile.ZipFile(p) as z:
            doc = etree.fromstring(z.read("word/document.xml"))
        paras = doc.findall(f"{W}body/{W}p")
        p2 = paras[1]
        numpr = p2.find(f"{W}pPr/{W}numPr")
        assert numpr.find(f"{W}ilvl").get(f"{W}val") == "2"
        assert numpr.find(f"{W}numId").get(f"{W}val") == "2"
        # 其他编号段不受影响
        p1 = paras[0]
        assert p1.find(f"{W}pPr/{W}numPr/{W}ilvl").get(f"{W}val") == "0"

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"selector": {"semantic_role": "list_item", "occurrence": 0}, "num_id": 2, "ilvl": 1}
        assert verify_paragraph_list(p, params) is False
        map_paragraph_to_list(p, params)
        assert verify_paragraph_list(p, params) is True


class TestListLintPlanCycle:
    def test_semantic_numbering_rule_remaps_target_abstract_id(self, tmp_path):
        from earlyz.ir.analyzer import analyze_document
        from earlyz.lint.engine import lint_format
        from earlyz.planner.planner import plan_format_repairs, PlanningPolicy
        from earlyz.spec.decompiler import decompile_template

        template = tmp_path / "template.docx"
        target = tmp_path / "target.docx"
        _mk_role_numbered_docx(
            str(template), aid=2, num_id=3,
            num_fmt="upperRoman", lvl_text="第%1章", suffix="space",
        )
        _mk_role_numbered_docx(
            str(target), aid=9, num_id=12,
            num_fmt="decimal", lvl_text="%1", suffix="tab",
        )
        spec = decompile_template(template, "thesis")
        numbering_rules = [
            r for r in spec.rules if (r.selector or {}).get("scope") == "numbering_role"
        ]
        assert len(numbering_rules) == 1
        assert numbering_rules[0].selector["numbering_role"] == "heading1"

        ir = analyze_document(target)
        lint = lint_format(ir, spec)
        violations = [v for v in lint.violations if v.rule_id == numbering_rules[0].rule_id]
        assert violations
        plan = plan_format_repairs(
            ir, spec, violations, PlanningPolicy(max_risk="R2", preserve_content=True)
        )
        assert len(plan.actions) == 1
        action = plan.actions[0]
        assert action.action == "set_list_level_format"
        assert action.params["abstract_num_id"] == 9
        assert action.params["ilvl"] == 0
        assert action.params["num_fmt"] == "upperRoman"

        set_list_level_format(target, action.params)
        repaired = lint_format(analyze_document(target), spec)
        assert not [v for v in repaired.violations if v.rule_id == numbering_rules[0].rule_id]

    def _spec(self, tmp_path, expected_lvl1_text: str) -> str:
        spec = {
            "name": "编号规范", "domain": "contract",
            "rules": [
                {"rule_id": "rule:list.l1",
                 "selector": {"abstract_num_id": 0, "level": 1},
                 "expected": {"lvl_text": expected_lvl1_text, "num_fmt": "decimal"},
                 "severity": "error", "auto_fix": True,
                 "provenance": {"source": "user_confirmed", "detail": "规范"},
                 "confidence": 1.0, "risk_ceiling": "R2"},
            ],
        }
        p = tmp_path / "spec.json"
        p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def test_lint_detects_level_mismatch(self, tmp_path):
        from earlyz.ir.analyzer import analyze_document
        from earlyz.spec.compilers import compile_format_spec
        from earlyz.lint.engine import lint_format

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = self._spec(tmp_path, "%1-%2")  # 文档是 %1.%2 → 不匹配
        ir = analyze_document(str(doc))
        comp = compile_format_spec("built_in_spec", spec, "contract")
        lint = lint_format(ir, comp.spec)
        # lvl_text 不匹配 1 个；num_fmt decimal 匹配 → 总共 1 个 violation
        assert len(lint.violations) == 1
        assert lint.violations[0].expected == {"property": "lvl_text", "value": "%1-%2"}

    def test_planner_generates_list_action(self, tmp_path):
        from earlyz.ir.analyzer import analyze_document
        from earlyz.spec.compilers import compile_format_spec
        from earlyz.lint.engine import lint_format
        from earlyz.planner.planner import plan_format_repairs, PlanningPolicy

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = self._spec(tmp_path, "%1-%2")
        ir = analyze_document(str(doc))
        comp = compile_format_spec("built_in_spec", spec, "contract")
        lint = lint_format(ir, comp.spec)
        plan = plan_format_repairs(ir, comp.spec, lint.violations, PlanningPolicy(max_risk="R2"))
        assert len(plan.actions) == 1
        a = plan.actions[0]
        assert a.action == "set_list_level_format"
        assert a.params["abstract_num_id"] == 0
        assert a.params["ilvl"] == 1
        assert a.params["lvl_text"] == "%1-%2"

    def test_full_cycle_idempotent(self, tmp_path):
        from earlyz.pipeline.format_compiler import compile_document, compile_document_idempotent_check

        doc = tmp_path / "in.docx"
        _mk_docx(str(doc))
        spec = self._spec(tmp_path, "%1-%2")
        res = compile_document(str(doc), "built_in_spec", spec, domain="contract",
                               workdir=str(tmp_path / "work"))
        d = res.to_dict()
        assert d["transaction_status"] == "applied"
        assert d["plan_actions"] == 1
        # 幂等：第二次 0 actions
        assert compile_document_idempotent_check(res, "built_in_spec", spec) is True
        # 产物编号已修正
        with zipfile.ZipFile(res.transaction.output_path) as z:
            num = z.read("word/numbering.xml").decode("utf-8")
        assert 'w:val="%1-%2"' in num


class TestCatalogRegistration:
    def test_list_actions_registered_with_verifiers(self):
        reg = build_catalog_registry()
        for name in ("set_list_level_format", "map_paragraph_to_list"):
            assert reg.get(name) is not None
            assert reg.handler(name) is not None
            assert reg.verifier(name) is not None
        assert reg.consistency_report().consistent is True
