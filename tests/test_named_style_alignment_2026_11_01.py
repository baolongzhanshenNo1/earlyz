"""模板命名样式挂载时的对齐护栏（2026-11-01）。

背景（实测）：`wire_template_styles` 按名字把模板的 `Heading1` 样式克隆进产物并挂到
heading1 角色段落上。模板内置的 `Heading 1` 常常带 `jc=center`，而模板自己这一级段落
根本没用它（用 `BodyText` + 直接格式左对齐）→ 产物标题整片被拉成居中
（建设项目工程总承包合同 32 段 center≠both）。

护栏口径：该级**整级规则**（不带 title_key 的那条）没有 `jc` 时，删掉克隆样式里的
`w:jc`——字号/加粗仍由样式提供（产物一直靠它），只把对齐还给规则。
"""

from __future__ import annotations

import types
import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.style_actions import _strip_style_jc, wire_template_styles

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_CT = (_DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
       'officedocument.wordprocessingml.document.main+xml"/></Types>')


def _styles(jc: str | None, bold: bool = True) -> str:
    rpr = "<w:rPr>" + ("<w:b/>" if bold else "") + '<w:sz w:val="28"/></w:rPr>'
    ppr = "<w:pPr>" + (f'<w:jc w:val="{jc}"/>' if jc else "") + "</w:pPr>"
    return (_DECL + f"<w:styles {_WNS}>"
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
            '<w:name w:val="Normal"/></w:style>'
            '<w:style w:type="paragraph" w:styleId="Heading1">'
            '<w:name w:val="Heading 1"/><w:basedOn w:val="Normal"/>'
            + ppr + rpr + "</w:style></w:styles>")


def _mk(path: Path, paras, jc: str | None = "center", style: str = "Normal") -> Path:
    body = "".join(
        f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
        f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>' for t in paras)
    doc = _DECL + f"<w:document {_WNS}><w:body>{body}<w:sectPr/></w:body></w:document>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _styles(jc).encode("utf-8"))
    return path


def _spec(*rules) -> types.SimpleNamespace:
    return types.SimpleNamespace(rules=[
        types.SimpleNamespace(selector=sel, expected=exp) for sel, exp in rules])


def _style_jc(path: Path, sid: str = "Heading1") -> str | None:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/styles.xml"))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for st in root.iter(f"{w}style"):
        if st.get(f"{w}styleId") != sid:
            continue
        jc = st.find(f"{w}pPr/{w}jc")
        return jc.get(f"{w}val") if jc is not None else None
    return None


def test_strip_style_jc_removes_alignment(tmp_path):
    tgt = _mk(tmp_path / "t.docx", ["一、项目概况"])
    assert _style_jc(tgt) == "center"
    assert _strip_style_jc(tgt, "Heading1") is True
    assert _style_jc(tgt) is None


def test_strip_style_jc_noop_when_absent(tmp_path):
    tgt = _mk(tmp_path / "t2.docx", ["一、项目概况"], jc=None)
    assert _strip_style_jc(tgt, "Heading1") is False


def test_wire_strips_jc_when_rule_has_no_alignment(tmp_path):
    """整级规则没有 jc（模板这一级本来就左对齐）→ 删掉克隆样式的居中。"""
    tpl = _mk(tmp_path / "tpl.docx", ["一、项 目 概 况"], jc="center")
    tgt = _mk(tmp_path / "tgt.docx", ["一、项 目 概 况"], jc=None)
    spec = _spec(({"semantic_role": "heading1"}, {"font_size_pt": 11.0}))
    info = wire_template_styles(tgt, tpl, spec)
    assert info.get("heading1", {}).get("jc_stripped") is True, info
    assert _style_jc(tgt) is None


def test_wire_keeps_jc_when_rule_centers_headings(tmp_path):
    """整级规则明确居中 → 不许动样式。"""
    tpl = _mk(tmp_path / "tpl2.docx", ["一、项 目 概 况"], jc="center")
    tgt = _mk(tmp_path / "tgt2.docx", ["一、项 目 概 况"], jc=None)
    spec = _spec(({"semantic_role": "heading1"}, {"jc": "center", "font_size_pt": 16.0}))
    info = wire_template_styles(tgt, tpl, spec)
    assert not info.get("heading1", {}).get("jc_stripped"), info
    assert _style_jc(tgt) == "center"


def test_title_key_rule_does_not_count_as_role_alignment(tmp_path):
    """同名标题规则（heading1#目录 居中）不代表整级对齐——整级无 jc 时仍要删。"""
    tpl = _mk(tmp_path / "tpl3.docx", ["一、项 目 概 况"], jc="center")
    tgt = _mk(tmp_path / "tgt3.docx", ["一、项 目 概 况"], jc=None)
    spec = _spec(({"semantic_role": "heading1", "title_key": "目录"}, {"jc": "center"}),
                 ({"semantic_role": "heading1"}, {"font_size_pt": 11.0}))
    info = wire_template_styles(tgt, tpl, spec)
    assert info.get("heading1", {}).get("jc_stripped") is True, info


def test_bool_expected_does_not_crash(tmp_path):
    """`expected` 在部分规则里是 bool（只标「有期望」），读 jc 不能炸。"""
    tpl = _mk(tmp_path / "tpl4.docx", ["一、项 目 概 况"], jc="center")
    tgt = _mk(tmp_path / "tgt4.docx", ["一、项 目 概 况"], jc=None)
    spec = _spec(({"semantic_role": "heading1"}, True))
    info = wire_template_styles(tgt, tpl, spec)
    assert "_errors" not in info, info
    assert _style_jc(tgt) is None      # 读不到 jc 就按「整级无对齐」处理
