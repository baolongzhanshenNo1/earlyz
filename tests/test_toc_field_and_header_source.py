# -*- coding: utf-8 -*-
"""目录域保活（F9 可更新）+ 页眉文本只来自目标 —— 2026-09-26 用户拍板两则。

用户原话：
  ① 「目录：要不要让它在 Word 里能自动更新（F9）？这个是肯定要的」
     → 交付物保留真 TOC 域（缓存结果 = earlyz 算好的条目），
       `w:updateFields` 仍由 ensure_update_fields 删除（打开不弹窗）。
       此前 unfold_toc_field 把域拆成静态文本，F9 无法重建。
  ② 「正文页眉显示「摘要」，改成哪种？按用户要求，用户说全文排版就改页眉，
     用户没明确说就不动」
     → 页眉文本属「排什么」，只能来自目标文档；目标无同名页眉时不再用
       模板文本新建（此前会造「摘要」「目录」页眉套到报告全文）。
"""
from __future__ import annotations

import inspect
import zipfile

from earlyz.actions import new_actions as NA

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _text_run(t: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'


def _instr_run(instr: str) -> str:
    return f'<w:r><w:instrText xml:space="preserve"> {instr} </w:instrText></w:r>'


def _fld_run(kind: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


def _toc_entry(text: str, anchor: str, page: int, *, style: str = "7",
               prefix: str = "", suffix: str = "") -> str:
    """一个目录条目段：pPr → prefix → 超链接(文本 + PAGEREF 域 + 页码) → suffix。"""
    href = (_text_run(text) + _instr_run(f"PAGEREF {anchor} \\h")
            + _fld_run("separate") + _text_run(str(page)) + _fld_run("end"))
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{prefix}'
            f'<w:hyperlink w:anchor="{anchor}">{href}</w:hyperlink>{suffix}</w:p>')


def _mk(path, *, toc=True, with_field=False, settings_uf=False):
    body = '<w:p><w:r><w:t>标题</w:t></w:r></w:p>'
    if toc:
        head = (_fld_run("begin") + _instr_run('TOC \\o "1-3" \\h \\z \\u')
                + _fld_run("separate")) if with_field else ""
        tail = _fld_run("end") if with_field else ""
        body += _toc_entry("第一章 绪论", "_Toc1", 1, prefix=head)
        body += _toc_entry("第二章 方法", "_Toc2", 3, style="8", suffix=tail)
    doc = (_DECL + f"<w:document {_WNS}><w:body>" + body
           + "<w:sectPr/></w:body></w:document>")
    styles = (_DECL + f'<w:styles {_WNS}>'
              '<w:style w:type="paragraph" w:styleId="7"><w:name w:val="toc 1"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="8"><w:name w:val="toc 2"/></w:style>'
              "</w:styles>")
    uf = '<w:updateFields w:val="true"/>' if settings_uf else ""
    settings = _DECL + f"<w:settings {_WNS}>{uf}</w:settings>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/settings.xml", settings)
    return path


def _read(path, part):
    with zipfile.ZipFile(path) as z:
        return z.read(part).decode("utf-8")


def _write_parts(path, **parts):
    """保留未列出的部件、覆盖列出的（先全读后写，避免边读边写真把 zip 写坏）。"""
    with zipfile.ZipFile(path) as z:
        old = {n: z.read(n) for n in z.namelist()}
    old.update({k: v.encode("utf-8") for k, v in parts.items()})
    with zipfile.ZipFile(path, "w") as z:
        for n, b in old.items():
            z.writestr(n, b)


# ── ① 目录域：静态条目 → 补真域 ─────────────────────────────

def test_static_toc_gets_real_field(tmp_path):
    p = _mk(tmp_path / "t.docx")
    res = NA.ensure_toc_field(p, {})
    assert res["changed"] is True and res["entries"] == 2
    xml = _read(p, "word/document.xml")
    assert 'w:fldCharType="begin"' in xml and 'w:fldCharType="separate"' in xml
    assert 'w:fldCharType="end"' in xml
    assert "TOC" in xml and "PAGEREF" in xml            # 指令 + 原页码域都还在
    # 域头落在首条目段、域尾（域级 end）落在末条目段之后
    assert xml.index('w:fldCharType="begin"') < xml.index("第一章 绪论")
    assert xml.index('w:fldCharType="separate"') < xml.index("第一章 绪论")
    assert xml.rindex('w:fldCharType="end"') > xml.index("第二章 方法")


def test_ensure_toc_field_idempotent(tmp_path):
    p = _mk(tmp_path / "t.docx")
    NA.ensure_toc_field(p, {})
    assert NA.ensure_toc_field(p, {})["changed"] is False
    xml = _read(p, "word/document.xml")
    assert xml.split("第一章 绪论")[0].count('w:fldCharType="begin"') == 1
    assert xml.count("TOC ") == 1


def test_existing_field_instruction_kept(tmp_path):
    """源稿自带 TOC 指令 → 保留（目标提供排什么），不覆盖成默认指令。"""
    p = _mk(tmp_path / "t.docx", with_field=True)
    _write_parts(p, **{"word/document.xml": _read(p, "word/document.xml")
                       .replace('\\o "1-3" \\h \\z \\u', '\\o "1-2" \\t')})
    res = NA.ensure_toc_field(p, {})
    assert res["changed"] is False                       # 域已完整，无需补
    assert '\\o "1-2" \\t' in _read(p, "word/document.xml")


def test_no_toc_skipped(tmp_path):
    p = _mk(tmp_path / "t.docx", toc=False)
    res = NA.ensure_toc_field(p, {})
    assert res["changed"] is False and res.get("skipped") == "no_toc_entries"


def test_verifier_matches_action(tmp_path):
    p = _mk(tmp_path / "t.docx")
    assert NA.verify_toc_field(p, {}) is False           # 还没有域 → 不达标
    NA.ensure_toc_field(p, {})
    assert NA.verify_toc_field(p, {}) is True
    # updateFields 回来 → 打开会弹「更新域」→ 复查必须 False
    p2 = _mk(tmp_path / "t2.docx", settings_uf=True)
    NA.ensure_toc_field(p2, {})
    assert NA.verify_toc_field(p2, {}) is False


def test_unfold_action_unregistered():
    """静态化动作已从工具箱摘除（LLM 不应再拆域）。"""
    from earlyz.actions.catalog import NEW_ACTIONS
    assert "ensure_toc_field" in NEW_ACTIONS
    assert "unfold_toc_field" not in NEW_ACTIONS


# ── ② 页眉文本：不得用模板文本新建 ──────────────────────────

def test_header_text_not_created_from_template():
    """静态护栏：repair_section_references 里不得再有 _create_text_header 调用。"""
    assert "_create_text_header" not in inspect.getsource(NA.repair_section_references)
