"""T10 — 41 Action 目录注册 + 一致性验收（3.2 §6 / Phase 1 验收指标）。"""

import zipfile

from earlyz.actions.catalog import (
    build_catalog_registry,
    catalog_consistency_report,
    R1_ACTIONS,
    R2_ACTIONS,
    R3_ACTIONS,
    NEW_ACTIONS,
    AGENT_EXPOSED,
    STYLE_ACTIONS,
    LIST_ACTIONS,
    HEADER_FOOTER_ACTIONS,
)


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>hello</w:t></w:r></w:p>"
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgNumType w:fmt="decimal" w:start="1"/></w:sectPr>'
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
    return path


class TestCatalogRegistration:
    def test_all_writer_actions_registered(self):
        """注册数 == 风险表覆盖数（不允许未分类 action 静默进入）。"""
        reg = build_catalog_registry()
        # 41 旧 + 27 P0/P1（C 批 10 + P1 批 11：表格几何 6/图片 3/域书签 2）
        # + 样式 4 + 编号 2 + 页眉页脚 4 = 78
# + 2026-08-16 页眉页码修复：repair_section_references/format_caption_numbers/format_table_cells = 81
# + 2026-08-16 页脚单行化 normalize_footer_parts = 82
# + 2026-08-17 六大投诉修复：format_toc_entries/ensure_toc_tab_stops/
#   normalize_table_widths/format_caption_fonts = 86
# + 2026-08-17 彻查第三轮：ensure_heading_outline/ensure_section_page_breaks = 88
# + 2026-08-18 彻查第五轮：ensure_update_fields = 89
# + 2026-08-18 用户彻查：update_toc_entries/format_references = 91
# + 2026-08-18 用户彻查弹窗：unfold_toc_field = 92
# + 2026-08-18 用户彻查空行/页码：remove_blank_lines_before_headings = 93
# + 2026-08-19 目录页码静默刷新：refresh_page_fields = 94
# + 2026-08-19 模板栏数：apply_section_columns = 95
# + 2026-08-21 IEEE 首字下沉：apply_drop_cap = 96
# + 2026-08-21 模板三线表：apply_table_borders = 97
# + 2026-08-21 页脚 typed+extras 格式通道：format_footers = 98
# + 2026-08-22 模板页眉页脚格式：apply_template_header_footer = 99
        assert len(reg.all()) == len(R1_ACTIONS | R2_ACTIONS | R3_ACTIONS) + len(NEW_ACTIONS) + len(STYLE_ACTIONS) + len(LIST_ACTIONS) + len(HEADER_FOOTER_ACTIONS)
        assert len(reg.all()) == 145  # 2026-11-21 EZI-0068 +clear_table_cell_outline（表内标题残留）  # 2026-11-21 EZI-0065 +strip_instruction_paragraphs（源说明段剥除）  # 2026-11-08 +ensure_toc_section_break（目录与正文分节）  # 2026-10-21 mark_continued_tables（跨页续表，默认关）  # 2026-10-21 align_data_table_columns（数据表数值列对齐）  # 2026-10-20 apply_paragraph_style（模板命名样式）+ ensure_title_pg_flag（titlePg 一致化）
        # 2026-10-18 build_section_skeleton/ensure_footer_parts/split_section_parts = 131；此前 128 于 2026-10-17 set_footnote_numbering（脚注每页重编号）= 127；此前 126 = …2026-10-08 link_citation_references / convert_text_table = 124；章号引用联动 link_chapter_references = 125；2026-10-17 insert_toc_if_missing（论文没目录从零生成）= 126
        assert len(R1_ACTIONS | R2_ACTIONS | R3_ACTIONS) == 41

    def test_consistency_zero_gap(self):
        """Phase 1 验收：handler/verifier 差集为 0。"""
        report = catalog_consistency_report()
        assert report["consistent"] is True
        assert report["missing_handler"] == []
        assert report["missing_verifier"] == []

    def test_risk_classification_complete(self):
        reg = build_catalog_registry()
        risks = {s.name: s.risk.value for s in reg.all()}
        assert all(risks[n] == "R1" for n in R1_ACTIONS)
        assert all(risks[n] == "R2" for n in R2_ACTIONS)
        assert all(risks[n] == "R3" for n in R3_ACTIONS)
    def test_r3_not_exposed(self):
        """R3 默认不暴露；图文三轮流程依赖的 3 个 R3 保持暴露（旧 Agent 能力不变量）。"""
        reg = build_catalog_registry()
        exposed = {s.name for s in reg.exposed()}
        # 明确暴露的 R3（旧 TOOLS 一直使用）
        legacy_r3 = {"extract_textbox_captions", "split_merged_cells", "normalize_cjk_spacing"}
        assert exposed & R3_ACTIONS == legacy_r3

    def test_r1_r2_exposed(self):
        """暴露集合 = AGENT_EXPOSED 显式清单（与旧手写 TOOLS 的 22 个完全一致）。"""
        reg = build_catalog_registry()
        exposed = {s.name for s in reg.exposed()}
        assert exposed == AGENT_EXPOSED
        # 关键高频 action 必须在列
        for core in ("set_style", "format_paragraph", "set_paragraph_alignment",
                     "set_images_inline", "set_page_margins", "set_tbl_header_repeat"):
            assert core in exposed
        # 未暴露的 R1（保留给确定性链路/内部使用）
        for internal in ("set_code_block_style", "ensure_toc_tabs", "set_header_font"):
            assert internal not in exposed

class TestCatalogWrappers:
    def test_handler_wrapper_works(self, tmp_path):
        """set_sectpr_type handler 包装后可在真实 docx 上执行。"""
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        h = reg.handler("set_sectpr_type")
        assert h is not None
        h(str(p), {"section_index": 0, "val": "oddPage"})
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:val="oddPage"' in xml

    def test_verifier_wrapper_true_on_success(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        v = reg.verifier("set_sectpr_type")
        assert v is not None
        # 先执行 handler 再验证 → True
        reg.handler("set_sectpr_type")(str(p), {"section_index": 0, "val": "oddPage"})
        assert v(str(p), {"section_index": 0, "val": "oddPage"}) is True

    def test_verifier_wrapper_false_on_mismatch(self, tmp_path):
        """verifier 失败场景：期望值与文档实际不符 → False（回滚触发条件）。"""
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        v = reg.verifier("set_sectpr_type")
        # 未执行 handler：文档实际是 decimal，期望 oddPage → 不匹配 → False
        assert v(str(p), {"section_index": 0, "val": "oddPage"}) is False

    def test_agent_schema_generated(self):
        """Agent schema 完全由注册表生成（ADR-006）。"""
        reg = build_catalog_registry()
        schema = reg.agent_schema()
        assert schema["name"] == "apply_format_plan"
        assert len(schema["properties"]["actions"]["items"]["anyOf"]) == len(reg.exposed())


class TestPlanPolicyWithCatalog:
    def test_r3_plan_rejected_by_policy(self):
        reg = build_catalog_registry()
        plan = [{"action": "strip_style_numbering", "params": {}}]
        errors = reg.validate_plan(plan, max_risk=reg.all()[0].risk.__class__("R2"))
        assert any("R3" in e for e in errors)

    def test_r1_plan_accepted(self):
        reg = build_catalog_registry()
        from earlyz.actions.registry import RiskLevel
        plan = [{"action": "set_paragraph_alignment", "params": {"jc": "center"}}]
        errors = reg.validate_plan(plan, max_risk=RiskLevel.R2)
        assert errors == []
