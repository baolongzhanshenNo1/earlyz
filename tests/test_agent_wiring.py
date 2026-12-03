"""T11c — agent_loop 接线（ADR-006）：工具描述/schema 自动生成 + compile_format 契约工具。"""

import json
import zipfile

import pytest

from earlyz.actions.catalog import (
    AGENT_EXPOSED,
    ACTION_DESCRIPTIONS,
    build_apply_operations_description,
    build_apply_operations_schema,
    build_catalog_registry,
    catalog_consistency_report,
)


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:r><w:t>第一章 绪论</w:t></w:r></w:p>'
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
                   '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>')
    return path


class TestDescriptionGeneration:
    def test_contains_all_exposed_actions(self):
        desc = build_apply_operations_description()
        for name in sorted(AGENT_EXPOSED):
            assert f"- {name}" in desc, f"description 缺少 action: {name}"

    def test_exposed_count_matches_legacy_22(self):
        """暴露集合 = AGENT_EXPOSED 显式清单（22 旧 + 9 Phase2 + 公式/报告/题注/交叉引用/文献/表格动作 = 46）。"""
        reg = build_catalog_registry()
        exposed = {s.name for s in reg.exposed()}
        assert exposed == AGENT_EXPOSED
        assert len(exposed) == 48  # 2026-11-08 +set_paragraph_format（清段前分页唯一通路）

    def test_hidden_actions_not_in_description(self):
        desc = build_apply_operations_description()
        for hidden in ("clean_heading_text", "convert_ole_to_image", "strip_style_numbering"):
            assert hidden not in desc
        # clear_direct_formatting 破坏性保留内部
        assert "clear_direct_formatting" not in desc

    def test_phase2_actions_in_description(self):
        desc = build_apply_operations_description()
        for name in ("create_or_update_style", "set_list_level_format",
                     "set_header_reference", "set_footer_reference",
                     "map_style", "set_title_page_flag",
                     "set_even_odd_headers_flag", "map_paragraph_to_list",
                     "clone_style_from_spec"):
            assert f"- {name}" in desc, f"description 缺少 Phase2 action: {name}"

    def test_fixed_rules_present(self):
        desc = build_apply_operations_description()
        assert "图文排版标准流程" in desc
        assert "务必先 inspect_document" in desc

    def test_missing_description_generates_placeholder(self):
        """防静默遗漏：无说明的 exposed action 生成占位行。"""
        reg = build_catalog_registry()
        for spec in reg.exposed():
            if spec.name in ACTION_DESCRIPTIONS:
                continue
            # 新 action（如 set_doc_defaults）未进 AGENT_EXPOSED，此处只验证
            # 占位机制：给临时 spec 注册无描述 action 后生成
            from earlyz.actions.registry import ActionSpec, RiskLevel
            tmp = ActionRegistry = __import__("earlyz.actions.registry", fromlist=["ActionRegistry"]).ActionRegistry
            r2 = tmp()
            r2.register(ActionSpec(name="placeholder_action", version=1, category="x", scope="doc",
                                   description=""))
            d = build_apply_operations_description(r2)
            assert "placeholder_action（参数说明待补充" in d


class TestSchemaGeneration:
    def test_schema_structure(self):
        schema = build_apply_operations_schema()
        assert schema["type"] == "object"
        assert schema["required"] == ["operations"]
        items = schema["properties"]["operations"]["items"]
        any_of = items["anyOf"]
        actions = [i["properties"]["action"]["enum"][0] for i in any_of]
        assert set(actions) == AGENT_EXPOSED

    def test_schema_action_enum_matches_registry(self):
        schema = build_apply_operations_schema()
        items = schema["properties"]["operations"]["items"]
        any_of = items["anyOf"]
        for i in any_of:
            name = i["properties"]["action"]["enum"][0]
            spec = build_catalog_registry().get(name)
            assert spec is not None
            assert i["required"] == ["action", "params"]


class TestCatalogExposure:
    def test_consistency_still_zero(self):
        rep = catalog_consistency_report()
        assert rep["consistent"] is True
        assert rep["exposed"] == 48  # 2026-11-08 +set_paragraph_format


class TestAgentLoopWiring:
    def test_tools_load_and_apply_operations_generated(self):
        """agent_loop 模块可加载；apply_operations 描述/参数由 registry 生成。"""
        import importlib
        import sys

        # 预置 earlyz 包路径后导入 agent_loop（不触发 LLM 调用）
        sys.path.insert(0, ".")
        mod = importlib.import_module("api.agent_loop")
        tools = {t["function"]["name"]: t["function"] for t in mod.TOOLS}
        # ADR-012/ADR-013 收口：默认工具表不含 apply_operations / enforce_odd_pages
        assert "apply_operations" not in tools
        assert "enforce_odd_pages" not in tools
        assert "compile_format" in tools
        assert "inspect_document" in tools
        assert "format_document" in tools
        expert = {t["function"]["name"]: t["function"] for t in mod.build_tools(True)}
        assert "apply_operations" in expert
        assert "enforce_odd_pages" not in expert  # 已退役，专家模式也不暴露
        desc = expert["apply_operations"]["description"]
        assert "- set_style" in desc
        assert "- strip_style_numbering" not in desc
        params = expert["apply_operations"]["parameters"]
        assert params["required"] == ["operations"]

    def test_compile_format_tool_full_cycle(self, tmp_path):
        """compile_format_tool：真实小文档 + 内置 spec 全闭环。"""
        import sys
        sys.path.insert(0, ".")
        from api.agent_loop import compile_format_tool
        import json as _json

        doc = tmp_path / "t.docx"
        _mk_docx(str(doc))
        spec = tmp_path / "spec.json"
        spec.write_text(_json.dumps({
            "name": "测试", "domain": "thesis",
            "rules": [{
                "rule_id": "rule:body.jc",
                "selector": {"semantic_role": "body"},
                "expected": {"jc": "both"},
                "severity": "error", "auto_fix": True,
                "provenance": {"source": "user_confirmed", "detail": "测试"},
                "confidence": 1.0,
            }],
        }, ensure_ascii=False), encoding="utf-8")

        r = compile_format_tool(str(doc), spec_path=str(spec), spec_kind="built_in_spec", domain="thesis")
        assert r["success"] is True
        assert r["lint_total"] >= 1
        assert r["transaction_status"] == "applied"
        # 渲染门禁：本机有 Word 时 LEVEL_A，无 Word 时降级 LEVEL_C（两者都合法）
        assert r["validation_level"] in ("LEVEL_A_WORD_VERIFIED", "LEVEL_C_STATIC_ONLY")
        assert r["content_preserved"] is True
        assert r["output_path"] and r["journal_path"]

    def test_compile_format_tool_requires_spec(self, tmp_path):
        import sys
        sys.path.insert(0, ".")
        from api.agent_loop import compile_format_tool

        doc = tmp_path / "t.docx"
        _mk_docx(str(doc))
        r = compile_format_tool(str(doc), spec_path=None)
        assert r.get("need_spec") is True

    def test_apply_operations_new_action_route(self, tmp_path):
        """Phase2 新 action 经 apply_operations 路由执行（ADR-006 分流）。"""
        import sys
        sys.path.insert(0, ".")
        from api.agent_loop import apply_operations

        doc = tmp_path / "t.docx"
        _mk_docx(str(doc))
        r = apply_operations(doc, [
            {"action": "create_or_update_style",
             "params": {"style_id": "MyStyle", "properties": {"font_size_pt": 12.0}}},
            {"action": "set_title_page_flag", "params": {"enabled": True}},
        ])
        assert r["ok"] is True
        assert r["changed"] == 2
        # styles.xml 已创建样式
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(doc) as z:
            styles = etree.fromstring(z.read("word/styles.xml"))
            assert any(s.get(f"{W}styleId") == "MyStyle" for s in styles.findall(f"{W}style"))
            docx = etree.fromstring(z.read("word/document.xml"))
            assert docx.find(f"{W}body/{W}sectPr/{W}titlePg") is not None

    def test_apply_operations_mixed_old_and_new(self, tmp_path):
        """新旧 action 混合：旧走 writer_v2、新走 registry，互不干扰。"""
        import sys
        sys.path.insert(0, ".")
        from api.agent_loop import apply_operations

        doc = tmp_path / "t.docx"
        _mk_docx(str(doc))
        r = apply_operations(doc, [
            {"action": "set_title_page_flag", "params": {"enabled": True}},
            {"action": "set_paragraph_alignment", "params": {"para_index": 0, "val": "center"}},
        ])
        assert r["changed"] >= 1
        # 新 action 成功（titlePg 存在）
        import zipfile
        from lxml import etree
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(doc) as z:
            docx = etree.fromstring(z.read("word/document.xml"))
        assert docx.find(f"{W}body/{W}sectPr/{W}titlePg") is not None
