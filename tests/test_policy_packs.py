"""Phase 3 — Policy Packs：5 个领域内置规范包（thesis/contract/gov/bid/tech）。"""

import json
import zipfile

import pytest

from earlyz.spec.compilers import compile_format_spec, resolve_built_in_spec
from earlyz.spec.models import FormatSpec


class TestPackCatalog:
    """内置规范包目录：5 个领域均可编译。"""

    @pytest.mark.parametrize("domain,pack_id,rules_min", [
        ("thesis", "thesis", 5),
        ("contract", "contract", 6),
        ("gov", "gov", 6),
        ("bid", "bid", 5),
        ("tech", "tech", 5),
    ])
    def test_pack_compiles(self, domain, pack_id, rules_min):
        res = compile_format_spec("built_in_spec", pack_id, domain=domain)
        assert res.spec.domain == domain
        assert res.rule_count >= rules_min
        assert res.spec.source_type == "built_in_spec"
        # 每条规则都有 provenance（可解释性原则）
        for r in res.spec.rules:
            assert r.provenance.source == "builtin"

    def test_pack_id_resolution(self):
        """ID → packs 目录 JSON；路径直通。"""
        p = resolve_built_in_spec("contract")
        assert p.name == "contract_pack.json"
        assert resolve_built_in_spec(str(p)) == p

    def test_unknown_pack_raises(self):
        with pytest.raises(FileNotFoundError):
            resolve_built_in_spec("no_such_pack_xyz")

    def test_contract_pack_covers_list_rules(self):
        """合同包覆盖多级编号（合同核心）。"""
        res = compile_format_spec("built_in_spec", "contract", domain="contract")
        list_rules = [r for r in res.spec.rules if "abstract_num_id" in r.selector]
        assert len(list_rules) == 3  # 1. / 1.1 / 1.1.1

    def test_gov_pack_covers_margins(self):
        """公文包覆盖 GB/T 9704 页边距。"""
        res = compile_format_spec("built_in_spec", "gov", domain="gov")
        margin_rule = next(r for r in res.spec.rules if "top_cm" in r.expected)
        assert margin_rule.expected["top_cm"] == 3.7
        assert margin_rule.expected["bottom_cm"] == 3.5


class TestPackLintCycle:
    """Pack 应用到文档的全链路（lint → plan）。"""

    def _mk_docx(self, path: str) -> str:
        doc = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章 绪论</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>'
            '<w:sectPr/></w:body></w:document>'
        )
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml",
                       '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                       "</Types>")
            z.writestr("_rels/.rels",
                       '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                       "</Relationships>")
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
                       "</w:styles>")
        return path

    def test_thesis_pack_lint_and_plan(self, tmp_path):
        from earlyz.ir.analyzer import analyze_document
        from earlyz.lint.engine import lint_format
        from earlyz.planner.planner import plan_format_repairs, PlanningPolicy

        doc = self._mk_docx(str(tmp_path / "t.docx"))
        spec = compile_format_spec("built_in_spec", "thesis", domain="thesis").spec
        ir = analyze_document(doc)
        violations = lint_format(ir, spec).violations
        assert len(violations) > 0  # 文档不符合论文规范
        plan = plan_format_repairs(ir, spec, violations, PlanningPolicy(max_risk="R2"))
        assert plan.actions  # 确定性修复计划

    def test_gov_pack_full_cycle(self, tmp_path):
        """公文包全链路：compile_document 修复 + 幂等。"""
        from earlyz.pipeline.format_compiler import compile_document

        doc = self._mk_docx(str(tmp_path / "g.docx"))
        res = compile_document(doc, "built_in_spec", "gov", domain="gov",
                               workdir=str(tmp_path / "work"))
        assert res.transaction.status == "applied"
        assert res.validation.passed is True
        # 幂等
        res2 = compile_document(res.artifacts["output_path"], "built_in_spec", "gov",
                                domain="gov", workdir=str(tmp_path / "work2"))
        assert len(res2.plan.actions) == 0
