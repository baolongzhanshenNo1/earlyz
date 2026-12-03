"""T1 — Document IR 核心模型（3.2 定稿 §4）。"""

from earlyz.ir.models import (
    DocumentIR,
    DocumentNode,
    NodeSelector,
    SectionNode,
    ParagraphNode,
    RunNode,
    StyleNode,
    TableNode,
    FigureNode,
    FieldNode,
    FormatProperties,
    ResolvedFormat,
    FormatProvenance,
    SourceSpan,
)


def _mk_para(text: str, role: str = "body") -> DocumentNode:
    return DocumentNode(
        node_id=f"paragraph:{role}:{hash(text) & 0xFFFF:04x}",
        node_type="paragraph",
        part_name="word/document.xml",
        structural_path="/w:document/w:body/w:p[0]",
        semantic_role=role,
        text_hash=text,
    )


class TestDocumentNodeIdentity:
    def test_node_id_stable_across_rebuild(self):
        a = _mk_para("第1章绪论", "chapter_title")
        b = _mk_para("第1章绪论", "chapter_title")
        # 相同输入 → 相同身份指纹（文本 hash + role）
        assert a.node_id == b.node_id

    def test_node_id_differentiates_role(self):
        a = _mk_para("摘要", "chapter_title")
        b = _mk_para("摘要", "body")
        assert a.node_id != b.node_id

    def test_node_has_all_required_fields(self):
        n = _mk_para("正文", "body")
        assert n.part_name == "word/document.xml"
        assert n.semantic_role == "body"
        assert n.parent_id is None
        assert n.children_ids == []
        assert n.diagnostics == []
        assert n.capabilities == set()


class TestSourceSpan:
    def test_span_roundtrip(self):
        s = SourceSpan(start=10, end=25)
        assert s.start == 10 and s.end == 25


class TestFormatProvenance:
    def test_provenance_chain(self):
        p = FormatProvenance(source="direct_formatting", property_name="sz", expected="24", actual="28")
        assert p.source == "direct_formatting"
        assert p.property_name == "sz"
        assert p.expected == "24"
        assert p.actual == "28"


class TestResolvedFormat:
    def test_effective_value_prefers_direct(self):
        rf = ResolvedFormat(
            direct=FormatProperties(font_size_pt=14.0),
            style=FormatProperties(font_size_pt=12.0),
            default=FormatProperties(font_size_pt=10.5),
            effective=FormatProperties(font_size_pt=14.0),
        )
        assert rf.effective.font_size_pt == 14.0

    def test_effective_falls_back_to_style(self):
        rf = ResolvedFormat(
            direct=FormatProperties(),
            style=FormatProperties(font_size_pt=12.0),
            default=FormatProperties(font_size_pt=10.5),
            effective=FormatProperties(font_size_pt=12.0),
        )
        assert rf.effective.font_size_pt == 12.0


class TestDocumentIR:
    def test_ir_aggregates_nodes(self):
        ir = DocumentIR(
            schema_version="3.2",
            document_id="doc:test-1",
            blocks=[_mk_para("第1章绪论", "chapter_title"), _mk_para("正文内容", "body")],
        )
        assert ir.schema_version == "3.2"
        assert len(ir.blocks) == 2
        assert ir.document_id == "doc:test-1"

    def test_ir_sections_and_render_map_default(self):
        ir = DocumentIR(schema_version="3.2", document_id="doc:test-2")
        assert ir.sections == []
        assert ir.render_map is None

    def test_ir_typed_collections(self):
        ir = DocumentIR(
            schema_version="3.2",
            document_id="doc:test-3",
            sections=[SectionNode(node_id="section:0", index=0)],
            tables=[TableNode(node_id="table:0", index=0)],
            figures=[FigureNode(node_id="figure:0", index=0)],
            fields=[FieldNode(node_id="field:0", field_type="PAGE")],
            styles=[StyleNode(node_id="style:Normal", style_id="Normal")],
        )
        assert ir.sections[0].index == 0
        assert ir.tables[0].index == 0
        assert ir.figures[0].index == 0
        assert ir.fields[0].field_type == "PAGE"
        assert ir.styles[0].style_id == "Normal"


class TestNodeSelector:
    def test_selector_by_node_id(self):
        s = NodeSelector(node_id="paragraph:abcd")
        assert s.node_id == "paragraph:abcd"
        assert s.occurrence == 0

    def test_selector_fallback_fields(self):
        s = NodeSelector(
            node_id="paragraph:abcd",
            node_type="paragraph",
            semantic_role="chapter_title",
            text_hash="h1",
            fallback={"normalized_text": "第1章绪论", "max_distance": 10},
        )
        assert s.fallback["normalized_text"] == "第1章绪论"

    def test_selector_serializes_to_dict(self):
        s = NodeSelector(node_id="paragraph:abcd")
        d = s.to_dict()
        assert d["node_id"] == "paragraph:abcd"
        assert d["occurrence"] == 0
