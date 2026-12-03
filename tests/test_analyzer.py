"""T5b — DocumentAnalyzer：DOCX → DocumentIR（3.2 §4）。"""

import os
import zipfile
from types import SimpleNamespace

from earlyz.ir.analyzer import _normalized_content_hash, analyze_document
from earlyz.ir.package import content_hash


def _build_complex_docx() -> str:
    """综合文档：2 节、标题/正文/列表/图片/表格/完整字段/残缺字段。"""
    import tempfile

    W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    A = "http://schemas.openxmlformats.org/drawingml/2006/main"
    PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns = f'xmlns:w="{W}" xmlns:wp="{WP}" xmlns:a="{A}" xmlns:pic="{PIC}" xmlns:r="{R}"'

    drawing = (
        f'<w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="1000000" cy="800000"/>'
        f'<wp:docPr id="1" name="Picture 1"/>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:blipFill><a:blip r:embed="rId5"/></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1000000" cy="800000"/></a:xfrm></pic:spPr>'
        f"</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing>"
    )

    complete_field = (
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> PAGEREF _Toc1 \\h </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>1</w:t></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    )
    broken_field = f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'

    doc = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {ns}>'
        f"<w:body>"
        # 标题段
        f'<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>第1章绪论</w:t></w:r></w:p>'
        # 正文段
        f'<w:p><w:r><w:t>这是一段正文。</w:t></w:r></w:p>'
        # 列表段
        f'<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        f'<w:r><w:t>第一条</w:t></w:r></w:p>'
        # 图片段
        f'<w:p>{drawing}</w:p>'
        # 表格：2 行 2 列，含 vMerge
        f'<w:tbl><w:tblPr><w:tblW w:w="9000" w:type="dxa"/></w:tblPr>'
        f'<w:tblGrid><w:gridCol w:w="4500"/><w:gridCol w:w="4500"/></w:tblGrid>'
        f'<w:tr><w:tc><w:tcPr><w:tcW w:w="4500"/></w:tcPr><w:p><w:r><w:t>A1</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:tcPr><w:tcW w:w="4500"/><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>B1</w:t></w:r></w:p></w:tc></w:tr>'
        f'<w:tr><w:tc><w:tcPr><w:tcW w:w="4500"/></w:tcPr><w:p><w:r><w:t>A2</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:tcPr><w:tcW w:w="4500"/><w:vMerge/></w:tcPr><w:p/></w:tc></w:tr>'
        f"</w:tbl>"
        # 完整字段段
        f'<w:p>{complete_field}</w:p>'
        # 残缺字段段（只有 begin）
        f'<w:p>{broken_field}</w:p>'
        # 第二节（内嵌 sectPr 于段落）
        f'<w:p><w:pPr><w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        f'<w:pgNumType w:fmt="upperRoman" w:start="1"/></w:sectPr></w:pPr>'
        f'<w:r><w:t>第二节内容</w:t></w:r></w:p>'
        # 尾部 sectPr
        f'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        f'<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
        f'<w:pgNumType w:fmt="decimal" w:start="1"/></w:sectPr>'
        f"</w:body></w:document>"
    )

    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="21"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults>"
        '<w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/>'
        '<w:pPr><w:jc w:val="center"/><w:outlineLvl w:val="0"/></w:pPr>'
        '<w:rPr><w:rFonts w:eastAsia="黑体"/><w:b/><w:sz w:val="32"/></w:rPr>'
        "</w:style></w:styles>"
    )

    numbering = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/>'
        '<w:start w:val="1"/><w:pStyle w:val="ListParagraph"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:numFmt w:val="lowerLetter"/><w:lvlText w:val="%2)"/>'
        '<w:start w:val="1"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        "</w:numbering>"
    )

    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>'
        "</Relationships>"
    )

    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Default Extension="png" ContentType="image/png"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                   '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/numbering.xml", numbering)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/media/image1.png", b"\x89PNG\r\n\x1a\n fake")
    return path


def _analyze():
    path = _build_complex_docx()
    try:
        return analyze_document(path)
    finally:
        os.unlink(path)


class TestAnalyzerBasics:
    def test_sections_count(self):
        ir = _analyze()
        assert len(ir.sections) == 2
        assert ir.sections[0].index == 0
        assert ir.sections[1].index == 1

    def test_section_page_setup(self):
        ir = _analyze()
        s = ir.sections[0]
        assert s.page_size == {"w": 11906, "h": 16838}
        assert s.pg_num_type == {"fmt": "upperRoman", "start": 1}

    def test_styles_parsed(self):
        ir = _analyze()
        assert len(ir.styles) == 1
        st = ir.styles[0]
        assert st.style_id == "1"
        assert st.style_format.font_east_asia == "黑体"
        assert st.style_format.bold is True
        assert st.style_format.font_size_pt == 16.0
        assert st.style_format.jc == "center"

    def test_numbering_parsed(self):
        ir = _analyze()
        assert len(ir.numbering) == 1
        lst = ir.numbering[0]
        assert lst.num_id == 1
        assert len(lst.levels) == 2
        assert lst.levels[0].num_fmt == "decimal"
        assert lst.levels[1].lvl_text == "%2)"

    def test_paragraphs_and_roles(self):
        ir = _analyze()
        paras = ir.paragraphs
        # 标题/正文/列表/图片/字段×2/第二节 = 7 个 body 段落 + 表格内 3 个
        texts = {p.text for p in paras if p.semantic_role != "table_cell"}
        assert "第1章绪论" in texts
        assert "这是一段正文。" in texts
        heading = next(p for p in paras if p.text == "第1章绪论")
        assert heading.is_heading is True
        assert heading.heading_level == 1

    def test_list_binding(self):
        ir = _analyze()
        item = next(p for p in ir.paragraphs if p.text == "第一条")
        assert item.list_binding == {"num_id": 1, "ilvl": 0}

    def test_table_geometry(self):
        ir = _analyze()
        assert len(ir.tables) == 1
        t = ir.tables[0]
        assert t.row_count == 2
        assert t.col_count == 2
        assert t.grid_widths == [4500, 4500]
        # vMerge restart + continue 各记录一次
        assert len(t.merged_cells) == 2
        assert {m["type"] for m in t.merged_cells} == {"restart", "continue"}

    def test_figure(self):
        ir = _analyze()
        assert len(ir.figures) == 1
        fig = ir.figures[0]
        assert fig.media_rel == "rId5"
        assert fig.extent == {"cx": 1000000, "cy": 800000}
        assert fig.wrap == "inline"

    def test_fields_complete_and_broken(self):
        ir = _analyze()
        fields = ir.fields
        page_ref = next(f for f in fields if f.field_type == "PAGEREF")
        assert page_ref.complete is True
        broken = [f for f in fields if not f.complete]
        assert len(broken) == 1
        assert broken[0].field_type == "UNKNOWN"

    def test_package_health_attached(self):
        ir = _analyze()
        assert ir.package is not None
        assert ir.package["valid"] is True

    def test_content_hash_attached(self):
        ir = _analyze()
        assert ir.metadata is not None
        assert ir.metadata.get("content_hash") is not None


class TestAnalyzerDeterminism:
    def test_node_ids_stable_across_analysis(self):
        """同一文件两次分析 → 相同 node_id 集合（身份恢复的前提）。"""
        ir1 = _analyze()
        ir2 = _analyze()
        ids1 = {p.node_id for p in ir1.paragraphs} | {f.node_id for f in ir1.figures} | {t.node_id for t in ir1.tables}
        ids2 = {p.node_id for p in ir2.paragraphs} | {f.node_id for f in ir2.figures} | {t.node_id for t in ir2.tables}
        assert ids1 == ids2
    def test_node_ids_are_not_indices(self):
        ir = _analyze()
        for p in ir.paragraphs:
            assert ":" in p.node_id
            assert not p.node_id.endswith(f":{ir.paragraphs.index(p)}")

    def test_selector_resolution_on_ir(self):
        """analyze 产出可与 NodeResolver 直接配合。"""
        from earlyz.ir.selectors import NodeResolver, NodeSelector

        ir = _analyze()
        r = NodeResolver(ir)
        n = r.resolve(NodeSelector(node_type="paragraph", semantic_role="heading1", occurrence=0))
        assert n is not None
        assert n.text == "第1章绪论"

    def test_ir_to_dict_summary(self):
        ir = _analyze()
        d = ir.to_dict()
        assert d["schema_version"] == "3.2"
        assert d["tables"] == 1
        assert d["figures"] == 1
        assert d["fields"] == 2


def test_content_hash_ignores_formatting_only_paragraph_split():
    """Drop caps may split one paragraph without changing character order."""
    original = [SimpleNamespace(text="Testing content")]
    drop_cap_split = [
        SimpleNamespace(text="T"),
        SimpleNamespace(text="esting content"),
    ]

    assert _normalized_content_hash(original) == _normalized_content_hash(drop_cap_split)


def test_content_hash_ignores_derived_toc_cache_text():
    original = [
        SimpleNamespace(text="正文内容", semantic_role="body"),
        SimpleNamespace(text="第一章……1", semantic_role="toc_entry"),
    ]
    refreshed = [
        SimpleNamespace(text="正文内容", semantic_role="body"),
        SimpleNamespace(text="第一章……7", semantic_role="toc_entry"),
    ]

    assert _normalized_content_hash(original) == _normalized_content_hash(refreshed)


def test_content_hash_ignores_toc_heading_exposed_by_unfold():
    source = [SimpleNamespace(text="正文内容", semantic_role="body")]
    unfolded = [
        SimpleNamespace(text="自定义清单标题", semantic_role="heading1"),
        SimpleNamespace(text="第一章……7", semantic_role="toc_entry"),
        SimpleNamespace(text="正文内容", semantic_role="body"),
    ]

    assert _normalized_content_hash(source) == _normalized_content_hash(unfolded)


def test_content_hash_keeps_ordinary_heading_before_body():
    original = [
        SimpleNamespace(text="第一章", semantic_role="heading1"),
        SimpleNamespace(text="正文内容", semantic_role="body"),
    ]
    changed = [
        SimpleNamespace(text="第二章", semantic_role="heading1"),
        SimpleNamespace(text="正文内容", semantic_role="body"),
    ]

    assert _normalized_content_hash(original) != _normalized_content_hash(changed)


def test_content_hash_still_detects_authored_body_change():
    original = [SimpleNamespace(text="正文内容", semantic_role="body")]
    changed = [SimpleNamespace(text="正文被改", semantic_role="body")]

    assert _normalized_content_hash(original) != _normalized_content_hash(changed)


def test_content_hash_ignores_reference_numbering_in_references_section():
    unnumbered = [
        SimpleNamespace(text="参考文献", semantic_role="refs_heading"),
        SimpleNamespace(text="作者. 文献题名", semantic_role="body"),
    ]
    numbered = [
        SimpleNamespace(text="参 考 文 献", semantic_role="refs_heading"),
        SimpleNamespace(text="[1] 作者. 文献题名", semantic_role="refs_item"),
    ]

    assert _normalized_content_hash(unnumbered) == _normalized_content_hash(numbered)


def test_content_hash_detects_reference_body_change_after_number_normalization():
    original = [
        SimpleNamespace(text="参考文献", semantic_role="refs_heading"),
        SimpleNamespace(text="作者. 文献题名", semantic_role="body"),
    ]
    changed = [
        SimpleNamespace(text="参考文献", semantic_role="refs_heading"),
        SimpleNamespace(text="[1] 作者. 另一篇文献", semantic_role="refs_item"),
    ]

    assert _normalized_content_hash(original) != _normalized_content_hash(changed)


def test_caption_role_splits_figure_and_table():
    from earlyz.ir.analyzer import classify_paragraph_role
    kw = dict(ppr=None, pstyle_name="", has_drawing=False, in_table=False, numpr=False)
    assert classify_paragraph_role(**kw, text="图X  图片说明") == "caption_figure"
    assert classify_paragraph_role(**kw, text="表X  表说明") == "caption_table"
    assert classify_paragraph_role(
        **kw, text="图X  图片说明 *字体为小5号，图片应为黑白图，图中的子图要有子图说明*"
    ) == "caption_figure"
    assert classify_paragraph_role(**kw, text="参 考 文 献") == "refs_heading"
    assert classify_paragraph_role(**kw, text="参考文献") == "refs_heading"
    assert classify_paragraph_role(**kw, text="References") == "refs_heading"
    assert classify_paragraph_role(**kw, text="致  谢") == "ack_heading"
    assert classify_paragraph_role(**kw, text="中图分类号： TP393 文献标志码： A") == "classification"
    assert classify_paragraph_role(**kw, text="中图法分类号****") == "classification"
    assert classify_paragraph_role(**kw, text="图4.2 系统结构") == "caption_figure"
    assert classify_paragraph_role(**kw, text="表2-1 基础环境配置表") == "caption_table"
    assert classify_paragraph_role(**kw, text="图6-1为美妆登录模块的设计与实现。") == "body"
    assert classify_paragraph_role(
        **kw, text="Fig. 1. System model of the considered MEC network, where each device may offload"
    ) == "caption_figure"
    assert classify_paragraph_role(**kw, text="TABLE I — SIMULATION PARAMETERS") == "caption_table"
    assert classify_paragraph_role(**kw, text="[1] Y. Mao, C. You, J. Zhang") == "refs_item"
    assert classify_paragraph_role(**kw, text="作者简介") == "bio_heading"
    assert classify_paragraph_role(**kw, text="[6] 作者简介") == "bio_heading"
    assert classify_paragraph_role(**kw, text="J. K. Author, private communication, Abbrev. Month") == "body"
    assert classify_paragraph_role(**kw, text="A. Network Model") == "heading2"
    assert classify_paragraph_role(**kw, text="公式1.1 能量守恒") == "caption"
    assert classify_paragraph_role(**kw, text="", has_omath_para=True) == "equation_display"
    assert classify_paragraph_role(**kw, text="", has_omath=True) == "equation_display"
    assert classify_paragraph_role(**kw, text="其中 x 为变量", has_omath=True) == "body"
    assert classify_paragraph_role(**kw, text="", has_equation_ole=True) == "equation_display"
    assert classify_paragraph_role(**kw, text="（1）", has_equation_ole=True) == "equation_display"
    assert classify_paragraph_role(**kw, text="Figure axis labels are often a source of confusion", has_equation_ole=True) == "body"
    assert classify_paragraph_role(**kw, text="（1）") == "body"
    # 右齐公式号
    from lxml import etree
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    ppr = etree.fromstring(f'<w:pPr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:jc w:val="right"/></w:pPr>')
    assert classify_paragraph_role(ppr, "", False, False, False, "（1）") == "equation_display"
    assert classify_paragraph_role(ppr, "", True, False, False, "示意图") == "figure_para"
    assert classify_paragraph_role(**kw, text="Fig.1 Number of flipped pixels") == "caption_figure"
    assert classify_paragraph_role(**kw, text="Table 1 Comparison of methods") == "caption_table"
    assert classify_paragraph_role(**kw, text="I. INTRODUCTION") == "heading1"
    assert classify_paragraph_role(**kw, text="II. SYSTEM MODEL AND PROBLEM FORMULATION") == "heading1"
    assert classify_paragraph_role(**kw, text="A. Network Model") == "heading2"
    assert classify_paragraph_role(**kw, text="C. Problem Formulation") == "heading2"
    assert classify_paragraph_role(**kw, text="V. CONCLUSION") == "heading1"
    assert classify_paragraph_role(**kw, text="1 引言（一级标题：黑体五号）") == "heading1"
    assert classify_paragraph_role(**kw, text="1.1 网络模型") == "heading2"
    assert classify_paragraph_role(**kw, text="Abstract—Mobile edge computing") == "abstract"
    assert classify_paragraph_role(**kw, text="Authors: San Zhang, Member, IEEE") == "authors"
    assert classify_paragraph_role(**kw, text="1 引言") == "heading1"
    assert classify_paragraph_role(**kw, text="Index Terms—Mobile edge computing", in_hyperlink=True) == "keywords"


def test_front_assigner_en_author_not_second_title():
    from earlyz.ir.analyzer import FrontRoleAssigner
    box = FrontRoleAssigner()
    assert box.feed("移动边缘计算中基于深度强化学习的自适应任务卸载方法", "", "body") == "article_title"
    assert box.feed("张 三1)  李 四2)", "", "body") == "authors"
    assert box.feed("XX大学 计算机科学与技术学院 北京 100084", "", "body") == "affiliation"
    assert box.feed("摘要：针对移动边缘计算", "", "abstract") == "abstract"
    assert box.feed("关键词：移动边缘计算", "", "keywords") == "keywords"
    assert box.feed("Adaptive Task Offloading Based on Deep Reinforcement Learning", "", "body") == "article_title_en"
    assert box.feed("ZHANG San, LI Si", "", "body") == "authors_en"
    assert box.feed("Abstract—Mobile edge computing offloading", "", "abstract") == "abstract_en"
    assert box.feed("Key words: MEC; DRL", "", "keywords") == "keywords_en"


def test_front_assigner_outline_mutation_does_not_shift_english_title():
    from earlyz.ir.analyzer import FrontRoleAssigner
    box = FrontRoleAssigner()
    # Direct outline can turn title paragraphs into raw heading1. Original style
    # names are stable and must keep the front-matter state machine aligned.
    assert box.feed("中文题目", "Subtitle", "heading1") == "article_title"
    assert box.feed("张三 李四", "作者", "authors") == "authors"
    assert box.feed("摘要：内容", "摘要", "abstract") == "abstract"
    assert box.feed("关键词：A；B", "关键词", "keywords") == "keywords"
    assert box.feed("English Title", "Title1", "heading1") == "article_title_en"
    assert box.feed("ZHANG San, LI Si", "Name", "body") == "authors_en"
    assert box.feed("Abstract—Content", "Abstract", "abstract") == "abstract_en"


def test_ensure_outline_numeric_and_roman_headings(tmp_path):
    import zipfile
    from lxml import etree
    from earlyz.actions.new_actions import ensure_heading_outline, verify_heading_outline
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {NS}><w:body>'
        '<w:p><w:r><w:t>1 引言</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>1.1 网络模型</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>I. INTRODUCTION</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>A. Network Model</w:t></w:r></w:p>'
        '<w:sectPr/>'
        '</w:body></w:document>'
    )
    path = tmp_path / "h.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '</Relationships>')
        z.writestr("word/document.xml", doc)
    r = ensure_heading_outline(path, {})
    assert r.get("changed")
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    paras = list(root.iter(f"{W}p"))
    levels = []
    for p in paras:
        ppr = p.find(f"{W}pPr")
        ol = ppr.find(f"{W}outlineLvl") if ppr is not None else None
        levels.append(ol.get(f"{W}val") if ol is not None else None)
    assert levels[:4] == ["0", "1", "0", "1"]
    assert verify_heading_outline(path, {}) is True


def test_toc_entries_tagged_for_hyperlink_field_entries(tmp_path):
    """TOC 域 + 「HYPERLINK \\l _Toc…」域形式条目（无 w:hyperlink 元素）：
    条目必须判 toc_entry，页码刷新不得顶翻 content_hash。

    2026-09-25 张鑫佳实锤回归：状态机曾用 `"TOC" in instrText` 子串匹配，
    把条目内的 HYPERLINK 域（指令含 _Toc 锚点）误标为 TOC 域，该域的 end
    又关闭 toc_result，使每个条目段在边界恰好落回 False → 24 条目录全部
    漏标 → 编译刷新目录页码后 content preservation 误拦交付。
    """
    import zipfile

    from earlyz.ir.analyzer import analyze_document

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def _entry(anchor: str, label: str, page: str) -> str:
        return (
            "<w:p><w:pPr><w:pStyle w:val=\"7\"/></w:pPr>"
            "<w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
            f"<w:r><w:instrText xml:space=\"preserve\"> HYPERLINK \\l _{anchor} </w:instrText></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
            f"<w:r><w:t>{label}</w:t></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
            f"<w:r><w:instrText xml:space=\"preserve\"> PAGEREF _{anchor} \\h </w:instrText></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
            f"<w:r><w:t>{page}</w:t></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r>"
            "</w:p>"
        )

    def _mk(path, page: str) -> None:
        doc = (
            f'<?xml version="1.0"?><w:document {ns}><w:body>'
            "<w:p><w:r><w:t>封面</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>目录</w:t></w:r></w:p>"
            "<w:p><w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
            "<w:r><w:instrText xml:space=\"preserve\"> TOC \\o \"1-2\" \\h \\u </w:instrText></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r></w:p>"
            + _entry("Toc100", "一、导言", page)
            + _entry("Toc200", "二、调查对象与方法", page)
            + "<w:p><w:r><w:fldChar w:fldCharType=\"end\"/></w:r></w:p>"
            "<w:p><w:r><w:t>正文内容</w:t></w:r></w:p>"
            "</w:body></w:document>"
        )
        styles = f'<?xml version="1.0"?><w:styles {ns}></w:styles>'
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)

    p1 = tmp_path / "toc-v1.docx"
    p2 = tmp_path / "toc-v2.docx"
    _mk(p1, "1")
    _mk(p2, "2")

    ir1 = analyze_document(str(p1))
    ir2 = analyze_document(str(p2))
    roles = [p.semantic_role for p in ir1.paragraphs]
    assert roles.count("toc_entry") >= 3, roles
    # 页码自增属派生缓存刷新 → 内容哈希必须不变
    assert ir1.metadata["content_hash"] == ir2.metadata["content_hash"]


def test_toc_region_entries_tagged_after_staticized_unfold(tmp_path):
    """TOC 外层域被 unfold_toc_field 静态化后（条目只剩裸 HYPERLINK/PAGEREF
    域对，首条甚至丢域）仍须判 toc_entry——目录区区域法兜底（2026-09-25
    张鑫佳第二轮回归）：页码刷新不得顶翻 content_hash。"""
    import zipfile

    from earlyz.ir.analyzer import analyze_document

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    long_body = "为掌握社区法律咨询服务现状，本次调查覆盖多个街道并采集了问卷数据，" \
                "在此基础上分析服务供给与居民需求之间的匹配程度以及存在的问题。" * 2

    def _entry(anchor: str, label: str, page: str, with_fields: bool = True) -> str:
        if not with_fields:
            return (f"<w:p><w:r><w:t>{label}{page}</w:t></w:r></w:p>")
        return (
            "<w:p>"
            "<w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
            f"<w:r><w:instrText xml:space=\"preserve\"> HYPERLINK \\l _{anchor} </w:instrText></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
            f"<w:r><w:t>{label}</w:t></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"begin\"/></w:r>"
            f"<w:r><w:instrText xml:space=\"preserve\"> PAGEREF _{anchor} \\h </w:instrText></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"separate\"/></w:r>"
            f"<w:r><w:t>{page}</w:t></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r>"
            "<w:r><w:fldChar w:fldCharType=\"end\"/></w:r>"
            "</w:p>"
        )

    def _mk(path, page: str) -> None:
        doc = (
            f'<?xml version="1.0"?><w:document {ns}><w:body>'
            "<w:p><w:r><w:t>封面标题</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>目录</w:t></w:r></w:p>"
            + _entry("Toc100", "摘要", page, with_fields=False)
            + _entry("Toc200", "一、导言", page)
            + _entry("Toc300", "二、调查对象与方法", page)
            + f"<w:p><w:r><w:t>{long_body}</w:t></w:r></w:p>"
            "</w:body></w:document>"
        )
        styles = f'<?xml version="1.0"?><w:styles {ns}></w:styles>'
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", doc)
            z.writestr("word/styles.xml", styles)

    p1 = tmp_path / "st1.docx"
    p2 = tmp_path / "st2.docx"
    _mk(p1, "1")
    _mk(p2, "2")

    ir1 = analyze_document(str(p1))
    ir2 = analyze_document(str(p2))
    roles = [p.semantic_role for p in ir1.paragraphs]
    assert roles.count("toc_entry") >= 3, roles      # 3 条目（标题段保留原角色）
    assert roles[-1] != "toc_entry"                  # 长正文段未被区域吞掉
    assert ir1.metadata["content_hash"] == ir2.metadata["content_hash"]
