"""Phase 2 — 复杂页眉页脚：first/even/default 三态覆盖（论文前置部分核心）。"""

import zipfile

import pytest
from lxml import etree

from earlyz.actions.header_footer_actions import (
    set_header_reference,
    verify_header_reference,
    set_footer_reference,
    verify_footer_reference,
    set_title_page_flag,
    verify_title_page_flag,
    set_even_odd_headers_flag,
    verify_even_odd_headers_flag,
)
from earlyz.actions.catalog import build_catalog_registry

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _mk_docx(path: str) -> str:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:r><w:t>摘要内容</w:t></w:r></w:p>'
        '<w:sectPr><w:type w:val="nextPage"/></w:sectPr>'
        "</w:body></w:document>"
    )
    settings = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "</w:settings>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
        "</Relationships>"
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/settings.xml", settings)
    return path


def _read(path: str, part: str) -> etree._Element:
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read(part))


class TestSetHeaderReference:
    def test_default_header_created_and_bound(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_header_reference(p, {"header_type": "default", "text": "第一章 绪论"})
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            doc = etree.fromstring(z.read("word/document.xml"))
        # header part 已创建
        header_parts = [n for n in names if n.startswith("word/header") and n.endswith(".xml")]
        assert len(header_parts) == 1
        hdr = _read(str(p), header_parts[0])
        texts = "".join(t.text or "" for t in hdr.iter(f"{W}t"))
        assert "第一章 绪论" in texts
        # sectPr 引用绑定
        sect = doc.find(f"{W}body/{W}sectPr")
        ref = sect.find(f"{W}headerReference")
        assert ref is not None
        assert ref.get(f"{W}type") == "default"
        # ContentTypes 与 rels 注册
        ct = _read(str(p), "[Content_Types].xml")
        overrides = [o.get("PartName") for o in ct.findall(f"{CT}Override")]
        assert any("word/header" in (o or "") for o in overrides)
        drels = _read(str(p), "word/_rels/document.xml.rels")
        rel_targets = [r.get("Target") for r in drels.findall(f"{PR}Relationship")]
        assert any("header" in (t or "") for t in rel_targets)

    def test_first_header_auto_title_page(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_header_reference(p, {"header_type": "first", "text": "封面页眉"})
        doc = _read(str(p), "word/document.xml")
        sect = doc.find(f"{W}body/{W}sectPr")
        ref = sect.find(f"{W}headerReference")
        assert ref.get(f"{W}type") == "first"
        assert sect.find(f"{W}titlePg") is not None  # first 自动启用 titlePg

    def test_even_header_enables_even_odd_flag(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_header_reference(p, {"header_type": "even", "text": "偶数页眉"})
        settings = _read(str(p), "word/settings.xml")
        assert settings.find(f"{W}evenAndOddHeaders") is not None

    def test_page_number_field_in_header(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_header_reference(p, {"header_type": "default", "text": "第 ", "page_number": True, "suffix": " 页"})
        header_parts = [n for n in zipfile.ZipFile(p).namelist() if n.startswith("word/header")]
        hdr = _read(str(p), header_parts[0])
        instr = "".join(i.text or "" for i in hdr.iter(f"{W}instrText"))
        assert "PAGE" in instr  # 页码域

    def test_idempotent_same_params(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"header_type": "default", "text": "第一章 绪论"}
        set_header_reference(p, params)
        with zipfile.ZipFile(p) as z:
            count1 = len([n for n in z.namelist() if n.startswith("word/header")])
        set_header_reference(p, params)  # 重复执行
        with zipfile.ZipFile(p) as z:
            count2 = len([n for n in z.namelist() if n.startswith("word/header")])
        assert count1 == count2 == 1  # 不产生重复 part

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"header_type": "default", "text": "第一章 绪论"}
        assert verify_header_reference(p, params) is False
        set_header_reference(p, params)
        assert verify_header_reference(p, params) is True


class TestSetFooterReference:
    def test_footer_created_and_bound(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_footer_reference(p, {"footer_type": "default", "text": "第", "page_number": True, "suffix": "页"})
        with zipfile.ZipFile(p) as z:
            footer_parts = [n for n in z.namelist() if n.startswith("word/footer")]
            doc = etree.fromstring(z.read("word/document.xml"))
        assert len(footer_parts) == 1
        sect = doc.find(f"{W}body/{W}sectPr")
        assert sect.find(f"{W}footerReference") is not None

    def test_verifier_roundtrip(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        params = {"footer_type": "default", "text": "第", "page_number": True, "suffix": "页"}
        assert verify_footer_reference(p, params) is False
        set_footer_reference(p, params)
        assert verify_footer_reference(p, params) is True


class TestFlags:
    def test_title_page_flag(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_title_page_flag(p, {"section_index": 0, "enabled": True})
        doc = _read(str(p), "word/document.xml")
        assert doc.find(f"{W}body/{W}sectPr/{W}titlePg") is not None
        assert verify_title_page_flag(p, {"section_index": 0, "enabled": True}) is True

    def test_even_odd_flag(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        set_even_odd_headers_flag(p, {"enabled": True})
        settings = _read(str(p), "word/settings.xml")
        assert settings.find(f"{W}evenAndOddHeaders") is not None
        assert verify_even_odd_headers_flag(p, {"enabled": True}) is True


class TestCatalogRegistration:
    def test_header_footer_actions_registered(self):
        reg = build_catalog_registry()
        for name in ("set_header_reference", "set_footer_reference",
                     "set_title_page_flag", "set_even_odd_headers_flag"):
            assert reg.get(name) is not None
            assert reg.handler(name) is not None
            assert reg.verifier(name) is not None
        assert reg.consistency_report().consistent is True

    def test_execute_through_registry(self, tmp_path):
        p = tmp_path / "t.docx"
        _mk_docx(str(p))
        reg = build_catalog_registry()
        reg.handler("set_header_reference")(str(p), {"header_type": "default", "text": "测试页眉"})
        assert reg.verifier("set_header_reference")(str(p), {"header_type": "default", "text": "测试页眉"}) is True
