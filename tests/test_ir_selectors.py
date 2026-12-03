"""T2 — 稳定 NodeSelector 与身份恢复（3.2 §4.3/§4.4）。"""

import pytest

from earlyz.ir.models import DocumentIR, DocumentNode, ParagraphNode, NodeSelector
from earlyz.ir.selectors import (
    normalize_text,
    build_node_id,
    NodeResolver,
    legacy_index_to_selector,
    AmbiguousSelectorError,
)


def _doc_with(paragraphs: list[tuple[str, str]]) -> DocumentIR:
    """(text, role) → 构造 IR。"""
    ir = DocumentIR(document_id="doc:test")
    for i, (text, role) in enumerate(paragraphs):
        node_id = build_node_id("word/document.xml", "paragraph", role, normalize_text(text), None)
        ir.paragraphs.append(
            ParagraphNode(
                node_id=node_id,
                text=text,
                semantic_role=role,
                text_hash=normalize_text(text),
                source_span=None,
            )
        )
    ir.blocks = list(ir.paragraphs)
    return ir


class TestNormalizeText:
    def test_strips_and_collapses_whitespace(self):
        assert normalize_text("  第1章  绪论  ") == "第1章绪论"

    def test_fullwidth_space_normalized(self):
        assert normalize_text("第1章\u3000绪论") == "第1章绪论"

    def test_preserves_cjk_punct(self):
        assert normalize_text("（一）总则") == "（一）总则"


class TestBuildNodeId:
    def test_same_input_same_id(self):
        a = build_node_id("word/document.xml", "paragraph", "chapter_title", "第1章绪论", None)
        b = build_node_id("word/document.xml", "paragraph", "chapter_title", "第1章绪论", None)
        assert a == b
        assert a.startswith("paragraph:chapter_title:")

    def test_role_changes_id(self):
        a = build_node_id("word/document.xml", "paragraph", "chapter_title", "摘要", None)
        b = build_node_id("word/document.xml", "paragraph", "body", "摘要", None)
        assert a != b

    def test_part_changes_id(self):
        a = build_node_id("word/document.xml", "paragraph", "body", "x", None)
        b = build_node_id("word/header1.xml", "paragraph", "body", "x", None)
        assert a != b

    def test_parent_changes_id(self):
        a = build_node_id("word/document.xml", "run", "body", "x", "parent:1")
        b = build_node_id("word/document.xml", "run", "body", "x", "parent:2")
        assert a != b


class TestNodeResolver:
    def test_resolve_by_exact_node_id(self):
        ir = _doc_with([("第1章绪论", "chapter_title"), ("正文", "body")])
        r = NodeResolver(ir)
        target = ir.paragraphs[0]
        assert r.resolve(NodeSelector(node_id=target.node_id)) is target

    def test_resolve_by_text_hash(self):
        ir = _doc_with([("第1章绪论", "chapter_title")])
        r = NodeResolver(ir)
        n = r.resolve(NodeSelector(node_type="paragraph", text_hash=normalize_text("第1章绪论")))
        assert n is ir.paragraphs[0]

    def test_resolve_by_semantic_role_and_occurrence(self):
        ir = _doc_with([("引言", "chapter_title"), ("第二章", "chapter_title"), ("正文", "body")])
        r = NodeResolver(ir)
        n = r.resolve(NodeSelector(node_type="paragraph", semantic_role="chapter_title", occurrence=1))
        assert n.text == "第二章"

    def test_fallback_normalized_text(self):
        ir = _doc_with([("第1章绪论", "chapter_title")])
        r = NodeResolver(ir)
        n = r.resolve(NodeSelector(fallback={"normalized_text": "第1章绪论"}))
        assert n is ir.paragraphs[0]

    def test_ambiguous_raises(self):
        # 两个同 role 同文本的段落 → 必须 AMBIGUOUS，禁止静默选一个
        ir = _doc_with([("致谢", "body"), ("致谢", "body")])
        r = NodeResolver(ir)
        with pytest.raises(AmbiguousSelectorError):
            r.resolve(NodeSelector(node_type="paragraph", text_hash=normalize_text("致谢")))

    def test_no_match_returns_none(self):
        ir = _doc_with([("第1章绪论", "chapter_title")])
        r = NodeResolver(ir)
        assert r.resolve(NodeSelector(node_type="paragraph", text_hash=normalize_text("不存在"))) is None

    def test_drift_resilience(self):
        """索引漂移场景：删除前面 3 段后，按 node_id 仍定位到原段落。"""
        ir1 = _doc_with([("第1章绪论", "chapter_title"), ("1.1背景", "heading2"), ("1.2意义", "heading2"), ("正文", "body")])
        target = ir1.paragraphs[3]
        target_id = target.node_id

        # 模拟结构变化：第1章及小节被删除，正文前移
        ir2 = _doc_with([("正文", "body"), ("新结尾", "body")])
        r = NodeResolver(ir2)
        n = r.resolve(NodeSelector(node_id=target_id))
        # 文本 hash 一致 → 应命中新文档中的“正文”
        assert n is not None
        assert n.text == "正文"


class TestLegacyIndexCompat:
    def test_legacy_index_to_selector(self):
        s = legacy_index_to_selector("word/document.xml", "paragraph", 392)
        assert s.node_id is None
        assert s.fallback == {"part_name": "word/document.xml", "legacy_index": 392}
        assert s.node_type == "paragraph"

    def test_legacy_selector_resolves_with_role(self):
        """旧索引 → selector 后应通过语义兜底解析，而不是直接用索引。"""
        ir = _doc_with([("A", "body"), ("B", "body"), ("C", "body")])
        r = NodeResolver(ir)
        s = NodeSelector(node_type="paragraph", semantic_role="body", occurrence=1, fallback={"legacy_index": 5})
        assert r.resolve(s).text == "B"
