"""语义章标题识别 + 摘要页眉语言对齐 测试。"""

import zipfile

from earlyz.ir.analyzer import analyze_document, classify_paragraph_role
from earlyz.pipeline.print_layout import _align_abstract_headers
from earlyz.actions.new_actions import _read_part, _write_part

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _mk_docx(path, sections):
    """sections: [(first_para_text, even_header_text, default_header_text), ...]
    even/default None 表示不引用。"""
    parts = {'[Content_Types].xml': (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'),
        '_rels/.rels': (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'),
        'word/styles.xml': (
        '<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults></w:styles>'),
        'word/settings.xml': (
        '<?xml version="1.0"?><w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:evenAndOddHeaders/></w:settings>'),
    }
    # headers
    header_ids = {}
    for i, (_, even_txt, default_txt) in enumerate(sections):
        for typ, txt in (("even", even_txt), ("default", default_txt)):
            if txt is None:
                continue
            hid = f"header{i}_{typ}"
            header_ids[(i, typ)] = hid
            parts[f"word/{hid}.xml"] = (
                '<?xml version="1.0"?><w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f'<w:p><w:r><w:t>{txt}</w:t></w:r></w:p></w:hdr>')

    # document body
    body_parts = []
    rels = ['<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    rid = 2
    for i, (first_txt, even_txt, default_txt) in enumerate(sections):
        paras = first_txt if isinstance(first_txt, list) else [first_txt]
        for pt in paras:
            body_parts.append(f'<w:p><w:r><w:t>{pt}</w:t></w:r></w:p>')
        sp = '<w:sectPr>'
        for typ in ("even", "default"):
            key = (i, typ)
            if key in header_ids:
                hid = header_ids[key]
                sp += f'<w:headerReference w:type="{typ}" r:id="rId{rid}"/>'
                rels.append(f'<Relationship Id="rId{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="{hid}.xml"/>')
                rid += 1
        sp += '<w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
        body_parts.append(f'<w:p><w:pPr>{sp}</w:pPr></w:p>')
    parts['word/document.xml'] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<w:body>{"".join(body_parts)}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>')
    parts['word/_rels/document.xml.rels'] = "".join(rels) + "</Relationships>"

    with zipfile.ZipFile(path, "w") as z:
        for name, content in parts.items():
            z.writestr(name, content)
    return str(path)


class TestChapterTitleSemantics:
    def test_chapter_titles_classified_heading1(self, tmp_path):
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("学位论文原创性声明", None, None),
            ("学位论文版权使用授权书", None, None),
            ("摘  要", None, None),
            ("ABSTRACT", None, None),
            ("致谢", None, None),
            ("目  录", None, None),
            ("参考文献", None, None),
        ])
        ir = analyze_document(p)
        roles = {p.text.replace(" ", ""): p.semantic_role for p in ir.paragraphs}
        for title in ("学位论文原创性声明", "学位论文版权使用授权书", "摘要",
                      "ABSTRACT", "目录"):
            assert roles.get(title) == "heading1", f"{title} → {roles.get(title)}"
        assert roles.get("致谢") == "ack_heading"
        assert roles.get("参考文献") == "refs_heading"

    def test_body_text_not_misclassified(self, tmp_path):
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("第一章 绪论", None, None),
            ("摘要两个字在正文长句中不会误判为标题", None, None),
            ("spring: 配置代码块", None, None),
        ])
        ir = analyze_document(p)
        roles = {p.text: p.semantic_role for p in ir.paragraphs}
        assert roles["摘要两个字在正文长句中不会误判为标题"] == "body"
        assert roles["spring: 配置代码块"] == "body"


class TestAbstractHeaderAlign:
    def test_swaps_reversed_even_default(self, tmp_path):
        p = _mk_docx(str(tmp_path / "t.docx"), [
            (["摘  要", "ABSTRACT"], "摘要", "ABSTRACT"),   # 反了：even=摘要 default=ABSTRACT
            ("正文", None, None),
        ])
        res = _align_abstract_headers(p)
        assert res["changed"] is True
        root = _read_part(p, "word/document.xml")
        rels = _read_part(p, "word/_rels/document.xml.rels")
        relmap = {r.get("Id"): r.get("Target") for r in rels}
        # 第一个节的 even/default 应已交换
        sps = list(root.iter(f"{W}sectPr"))
        sp = sps[0]
        refs = {hr.get(f"{W}type"): relmap.get(hr.get(f"{R}id")) for hr in sp.findall(f"{W}headerReference")}
        # 新语义：引用不变，part 内容更新为节标题（default='摘要'、even='ABSTRACT'）
        import zipfile
        from lxml import etree as _et
        with zipfile.ZipFile(p) as z:
            for part_name, expect in (("word/header0_default.xml", "摘要"), ("word/header0_even.xml", "ABSTRACT")):
                h = _et.fromstring(z.read(part_name))
                text = "".join(t.text or "" for t in h.iter(f"{W}t"))
                assert text == expect, f"{part_name}: {text!r} != {expect!r}"

    def test_no_change_when_correct(self, tmp_path):
        p = _mk_docx(str(tmp_path / "t.docx"), [
            (["ABSTRACT", "摘  要"], "摘要", "ABSTRACT"),
            ("正文", None, None),
        ])
        res = _align_abstract_headers(p)
        assert res["changed"] is False

    def test_even_missing_filled_from_default(self, tmp_path):
        """偶数页页眉缺失修复：even = 克隆 default 的独立 part（同 part 双引用被 Word 判损坏）。"""
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("致谢", None, "致谢"),   # 只有 default
            ("正文", None, None),
        ])
        res = _align_abstract_headers(p)
        assert res["changed"] is True
        root = _read_part(p, "word/document.xml")
        rels = _read_part(p, "word/_rels/document.xml.rels")
        relmap = {r.get("Id"): r.get("Target") for r in rels}
        sps = list(root.iter(f"{W}sectPr"))
        refs = {hr.get(f"{W}type"): relmap.get(hr.get(f"{R}id")) for hr in sps[0].findall(f"{W}headerReference")}
        assert refs.get("even") and refs.get("even") != refs.get("default"), \
            f"even 应为克隆的独立 part（非 default 同 part）: {refs}"
        import zipfile as zf
        with zf.ZipFile(p) as z:
            names = z.namelist()
        assert f"word/{refs['even']}" in names, f"克隆 part 应实际存在: {refs}"

    def test_cover_section_header_cleared(self, tmp_path):
        """封面性质节（声明页）页眉内容应被清空。"""
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("学位论文原创性声明", None, "声明文字"),
            ("正文", None, None),
        ])
        res = _align_abstract_headers(p)
        assert res["changed"] is True
        import zipfile
        with zipfile.ZipFile(p) as z:
            h = z.read("word/header0_default.xml").decode("utf-8")
        assert "声明文字" not in h

    def test_cover_footer_page_number_cleared(self, tmp_path):
        """封面性质节页脚含页码域 → 清空（封面无页码）。"""
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("学位论文原创性声明", None, None),
            ("正文", None, None),
        ])
        # 给封面节 default 页脚注入 PAGE 域
        with zipfile.ZipFile(p, "a") as z:
            z.writestr("word/footer9.xml",
                       '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                       '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
                       '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>')
        import zipfile as zf
        from lxml import etree as _et
        # 在 s0 节补 footerReference（default → rId99 → footer9）
        doc_root = _read_part(p, "word/document.xml")
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        sp = list(doc_root.iter(f"{W}sectPr"))[0]
        fr = _et.SubElement(sp, f"{W}footerReference")
        fr.set(f"{W}type", "default")
        fr.set(f"{R}id", "rId99")
        _write_part(p, "word/document.xml", doc_root)
        # rels 加 rId99 → footer9
        rels = _read_part(p, "word/_rels/document.xml.rels")
        PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        rel = _et.SubElement(rels, f"{PR}Relationship")
        rel.set("Id", "rId99")
        rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer")
        rel.set("Target", "footer9.xml")
        _write_part(p, "word/_rels/document.xml.rels", rels)

        res = _align_abstract_headers(p)
        assert res["changed"] is True
        with zf.ZipFile(p) as z:
            f = z.read("word/footer9.xml").decode("utf-8")
        assert "PAGE" not in f and "instrText" not in f

    def test_even_footer_filled_from_default(self, tmp_path):
        """缺 even 页脚的节：补 even = default 同 part（偶数页页码不再缺失）。"""
        p = _mk_docx(str(tmp_path / "t.docx"), [
            ("致谢", None, None),
            ("正文", None, None),
        ])
        import zipfile as zf
        from lxml import etree as _et
        with zf.ZipFile(p, "a") as z:
            z.writestr("word/footer7.xml",
                       '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:p><w:r><w:t>1</w:t></w:r></w:p></w:ftr>')
        doc_root = _read_part(p, "word/document.xml")
        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        sp = list(doc_root.iter(f"{W}sectPr"))[0]
        fr = _et.SubElement(sp, f"{W}footerReference")
        fr.set(f"{W}type", "default")
        fr.set(f"{R}id", "rId98")
        _write_part(p, "word/document.xml", doc_root)
        rels = _read_part(p, "word/_rels/document.xml.rels")
        PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        rel = _et.SubElement(rels, f"{PR}Relationship")
        rel.set("Id", "rId98")
        rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer")
        rel.set("Target", "footer7.xml")
        _write_part(p, "word/_rels/document.xml.rels", rels)

        res = _align_abstract_headers(p)
        assert res["changed"] is True
        doc_root = _read_part(p, "word/document.xml")
        sp = list(doc_root.iter(f"{W}sectPr"))[0]
        refs = {hr.get(f"{W}type"): hr.get(f"{R}id") for hr in sp.findall(f"{W}footerReference")}
        assert refs.get("even") and refs.get("even") != refs.get("default"), \
            f"even 页脚应为克隆的独立 part（同 part 双引用被 Word 判损坏）: {refs}"
