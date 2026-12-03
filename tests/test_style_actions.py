"""Phase 2 — 样式系统 action 测试（create_or_update_style / clone_style_from_spec / clear_direct_formatting / map_style）。"""

import zipfile

import pytest
from lxml import etree

from earlyz.actions.style_actions import (
    create_or_update_style,
    verify_style_created,
    clone_style_from_spec,
    verify_style_cloned,
    clear_direct_formatting,
    verify_no_direct_formatting,
    map_style,
    verify_style_mapped,
)
from earlyz.actions.catalog import build_catalog_registry

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _mk_docx(path: str, styles_xml: str | None = None) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:pStyle w:val="BodyText"/><w:jc w:val="center"/>'
        '<w:rPr><w:rFonts w:eastAsia="黑体"/></w:rPr></w:pPr>'
        '<w:r><w:rPr><w:b/></w:rPr><w:t>正文</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>无样式段</w:t></w:r></w:p>'
        '<w:sectPr/></w:body></w:document>'
    )
    if styles_xml is None:
        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:style w:styleId="BodyText" w:type="paragraph"><w:name w:val="正文"/></w:style>'
            '<w:style w:styleId="Heading1" w:type="paragraph"><w:name w:val="标题1"/>'
            '<w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="黑体"/><w:sz w:val="36"/></w:rPr>'
            "</w:style></w:styles>"
        )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles_xml)
    return path


def _read_styles(path: str) -> etree._Element:
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/styles.xml"))


def _read_document(path: str) -> etree._Element:
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


class TestCreateOrUpdateStyle:
    def test_create_new_style(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        create_or_update_style(p, {
            "style_id": "MyStyle",
            "name": "我的样式",
            "type": "paragraph",
            "properties": {"font_east_asia": "楷体", "font_size_pt": 14.0, "bold": True},
        })
        root = _read_styles(str(p))
        style = next(s for s in root.findall(f"{W}style") if s.get(f"{W}styleId") == "MyStyle")
        assert style.get(f"{W}type") == "paragraph"
        rpr = style.find(f"{W}rPr")
        assert rpr.find(f"{W}rFonts").get(f"{W}eastAsia") == "楷体"
        assert rpr.find(f"{W}sz").get(f"{W}val") == "28"
        assert rpr.find(f"{W}b") is not None

    def test_update_existing_style_idempotent(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"style_id": "BodyText", "properties": {"font_east_asia": "宋体"}}
        create_or_update_style(p, params)
        root1 = _read_styles(str(p))
        style1 = next(s for s in root1.findall(f"{W}style") if s.get(f"{W}styleId") == "BodyText")
        east1 = style1.find(f"{W}rPr/{W}rFonts").get(f"{W}eastAsia")
        # 幂等：再次执行同一操作
        create_or_update_style(p, params)
        root2 = _read_styles(str(p))
        style2 = next(s for s in root2.findall(f"{W}style") if s.get(f"{W}styleId") == "BodyText")
        east2 = style2.find(f"{W}rPr/{W}rFonts").get(f"{W}eastAsia")
        assert east1 == east2 == "宋体"

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"style_id": "MyStyle", "properties": {"font_size_pt": 12.0}}
        assert verify_style_created(p, params) is False
        create_or_update_style(p, params)
        assert verify_style_created(p, params) is True


class TestCloneStyleFromSpec:
    def test_clone_from_source_docx(self, tmp_path):
        src = tmp_path / "src.docx"
        _mk_docx(str(src), styles_xml=(
            '<?xml version="1.0"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:style w:styleId="SpecStyle" w:type="paragraph"><w:name w:val="规范样式"/>'
            '<w:basedOn w:val="Normal"/><w:rPr><w:rFonts w:eastAsia="仿宋"/><w:sz w:val="24"/></w:rPr>'
            "</w:style></w:styles>"
        ))
        dst = tmp_path / "dst.docx"
        _mk_docx(str(dst))
        r = clone_style_from_spec(dst, {
            "style_id": "SpecStyle", "source_style_id": "SpecStyle",
            "source_docx_path": str(src),
        })
        assert r["changed"] is True
        root = _read_styles(str(dst))
        style = next(s for s in root.findall(f"{W}style") if s.get(f"{W}styleId") == "SpecStyle")
        assert style.find(f"{W}rPr/{W}rFonts").get(f"{W}eastAsia") == "仿宋"

    def test_missing_source_style_raises(self, tmp_path):
        src = tmp_path / "src.docx"
        _mk_docx(str(src), styles_xml='<?xml version="1.0"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>')
        dst = tmp_path / "dst.docx"
        _mk_docx(str(dst))
        with pytest.raises(ValueError):
            clone_style_from_spec(dst, {
                "style_id": "Nope", "source_style_id": "Nope",
                "source_docx_path": str(src),
            })

    def test_verifier_roundtrip(self, tmp_path):
        src = tmp_path / "src.docx"
        _mk_docx(str(src), styles_xml=(
            '<?xml version="1.0"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:style w:styleId="SpecStyle" w:type="paragraph"><w:name w:val="规范样式"/>'
            '<w:rPr><w:sz w:val="24"/></w:rPr></w:style></w:styles>'
        ))
        dst = tmp_path / "dst.docx"
        _mk_docx(str(dst))
        params = {"style_id": "SpecStyle", "source_style_id": "SpecStyle",
                  "source_docx_path": str(src)}
        assert verify_style_cloned(dst, params) is False
        clone_style_from_spec(dst, params)
        assert verify_style_cloned(dst, params) is True


class TestClearDirectFormatting:
    def test_clears_ppr_and_rpr_direct(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        clear_direct_formatting(p, {"semantic_role": "body"})
        root = _read_document(str(p))
        body_paras = [x for x in root.findall(f"{W}body/{W}p")]
        # 段落2（正文，带直接格式）：pPr 只保留 pStyle，jc/rPr 被清除
        p2 = body_paras[1]
        ppr = p2.find(f"{W}pPr")
        assert ppr is not None
        assert ppr.find(f"{W}pStyle") is not None
        assert ppr.find(f"{W}jc") is None
        assert ppr.find(f"{W}rPr") is None
        for r in p2.findall(f"{W}r"):
            assert r.find(f"{W}rPr") is None

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        assert verify_no_direct_formatting(p, {"semantic_role": "body"}) is False
        clear_direct_formatting(p, {"semantic_role": "body"})
        assert verify_no_direct_formatting(p, {"semantic_role": "body"}) is True


class TestMapStyle:
    def test_maps_all_paragraphs(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        map_style(p, {"from_style_id": "BodyText", "to_style_id": "Heading1"})
        root = _read_document(str(p))
        pstyles = [x.find(f"{W}pPr/{W}pStyle").get(f"{W}val")
                   for x in root.findall(f"{W}body/{W}p")
                   if x.find(f"{W}pPr/{W}pStyle") is not None]
        assert "BodyText" not in pstyles
        assert pstyles.count("Heading1") == 2

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        assert verify_style_mapped(p, {"from_style_id": "BodyText"}) is False
        map_style(p, {"from_style_id": "BodyText", "to_style_id": "Heading1"})
        assert verify_style_mapped(p, {"from_style_id": "BodyText"}) is True


class TestCatalogRegistration:
    def test_style_actions_registered_with_verifiers(self):
        reg = build_catalog_registry()
        for name in ("create_or_update_style", "clone_style_from_spec",
                     "clear_direct_formatting", "map_style"):
            spec = reg.get(name)
            assert spec is not None, name
            assert reg.handler(name) is not None
            assert reg.verifier(name) is not None
        assert reg.consistency_report().consistent is True

    def test_execute_through_registry(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        reg.handler("create_or_update_style")(str(p), {
            "style_id": "MyStyle", "properties": {"font_size_pt": 12.0},
        })
        assert reg.verifier("create_or_update_style")(str(p), {
            "style_id": "MyStyle", "properties": {"font_size_pt": 12.0},
        }) is True
