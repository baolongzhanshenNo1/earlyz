# -*- coding: utf-8 -*-
"""封面保全门（delivery 层 3.5）单测 —— 审计 L「门禁盲区」的回归护栏。

背景（2026-09-25 横向机制审计）：把封面守卫关掉跑真实编译，封面「姓 名:」
行被 jc=None→center、首行缩进 1680→None，而门禁仍报 success=True /
LEVEL_A_WORD_VERIFIED / hard_errors=[]。本文件把「封面被正文格式污染」
「封面节页眉写脏」钉成硬错误，同时把用户拍板的白名单（空段计数差异、
sectPr/页面设置）钉成不报错。
"""
from __future__ import annotations

import zipfile

from earlyz.validation.delivery import _cover_preservation_errors

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_RELS_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _p(text="", *, jc=None, sz=None, first_line_chars=None, hanging=None, sect=""):
    ppr = ""
    if jc or sz or first_line_chars or hanging or sect:
        ppr = "<w:pPr>"
        if jc:
            ppr += f'<w:jc w:val="{jc}"/>'
        if first_line_chars:
            ppr += f'<w:ind w:firstLineChars="{first_line_chars}"/>'
        if hanging:
            ppr += f'<w:ind w:hanging="{hanging}"/>'
        ppr += sect
        ppr += "</w:pPr>"
    if not text:
        return f"<w:p>{ppr}</w:p>"
    rpr = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz else ""
    return f"<w:p>{ppr}<w:r>{rpr}<w:t>{text}</w:t></w:r></w:p>"


def _mk(tmp_path, name, *, cover_jc="center", cover_first_line=None,
        cover_hanging=None, cover_empties=0, cover_sect=None, header_text=None):
    """封面三段（校名/题名/姓名行）+ 正文一章；封面节挂 cover_sect。"""
    if cover_sect is None:
        cover_sect = ('<w:sectPr><w:headerReference w:type="default" r:id="rId1"/>'
                      "</w:sectPr>" if header_text is not None else "<w:sectPr/>")
    cover = [
        _p("示例理工大学高科学院", jc="center", sz=36),
        _p("护肤产品电商管理系统设计与实现分析", jc="center", sz=44),
        _p("姓    名：张小明", jc=(cover_jc or None),
           first_line_chars=cover_first_line, hanging=cover_hanging, sect=cover_sect),
    ]
    cover += [_p("") for _ in range(cover_empties)]
    body = [_p("第一章 绪论", jc="center", sz=32),
            _p("本文围绕电商管理系统的设计与实现展开论述，首先分析现状。")]
    items = {
        "word/document.xml": (_DECL + f"<w:document {_WNS} {_RNS}><w:body>"
                              + "".join(cover) + "".join(body)
                              + "<w:sectPr/></w:body></w:document>").encode("utf-8"),
        "word/styles.xml": (_DECL + f'<w:styles {_WNS}/>').encode("utf-8"),
    }
    if header_text is not None:
        items["word/header1.xml"] = (
            _DECL + f'<w:hdr {_WNS}><w:p><w:r><w:t>{header_text}</w:t></w:r>'
            "</w:p></w:hdr>").encode("utf-8")
        items["word/_rels/document.xml.rels"] = (
            _DECL + f'<Relationships xmlns="{_RELS_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/header" Target="header1.xml"/>'
            "</Relationships>").encode("utf-8")
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        for n, data in items.items():
            z.writestr(n, data)
    return str(path)


def test_cover_gate_clean_passes(tmp_path):
    """原稿=产物（封面未被碰）→ 无封面错误。"""
    src = _mk(tmp_path, "src.docx")
    out = _mk(tmp_path, "out.docx")
    assert _cover_preservation_errors(src, out) == []


def test_cover_gate_detects_body_first_line_indent(tmp_path):
    """封面段落被套上正文首行缩进 → 硬错误。"""
    src = _mk(tmp_path, "src2.docx")
    out = _mk(tmp_path, "out2.docx", cover_first_line=200)
    errs = _cover_preservation_errors(src, out)
    assert any("首行缩进" in e for e in errs), errs


def test_cover_gate_detects_body_justify(tmp_path):
    """封面 Centered 段被刷成正文两端对齐 → 硬错误。"""
    src = _mk(tmp_path, "src3.docx")
    out = _mk(tmp_path, "out3.docx", cover_jc="both")
    errs = _cover_preservation_errors(src, out)
    assert any("两端对齐" in e for e in errs), errs


def test_cover_gate_detects_dirty_cover_header(tmp_path):
    """封面节页眉有可见文本（用户写脏 / 被正文页眉污染）→ 硬错误。"""
    src = _mk(tmp_path, "src4.docx")
    out = _mk(tmp_path, "out4.docx", header_text="污染页眉")
    errs = _cover_preservation_errors(src, out)
    assert any("页眉" in e for e in errs), errs


def test_cover_gate_whitelists_empty_and_sectpr(tmp_path):
    """白名单：空段计数差异（节尾清理）+ sectPr/页面设置 → 不报错。"""
    src = _mk(tmp_path, "src5.docx", cover_empties=4,
              cover_sect=_sect_mar("1134"))
    out = _mk(tmp_path, "out5.docx", cover_empties=0,
              cover_sect=_sect_mar("1021"))
    assert _cover_preservation_errors(src, out) == []


def _sect_mar(top):
    return f'<w:sectPr><w:pgMar w:top="{top}" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'


def test_cover_gate_skips_doc_without_cover(tmp_path):
    """无封面区（首段就是章标题）→ 本层不适用，不报错。"""
    items_doc = (_DECL + f"<w:document {_WNS} {_RNS}><w:body>"
                 + _p("第一章 绪论", jc="center", sz=32)
                 + _p("本文围绕电商管理系统展开论述，这里是一段足够长的正文内容。")
                 + "<w:sectPr/></w:body></w:document>")
    for nm in ("src6.docx", "out6.docx"):
        with zipfile.ZipFile(tmp_path / nm, "w") as z:
            z.writestr("word/document.xml", items_doc.encode("utf-8"))
            z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode())
    assert _cover_preservation_errors(str(tmp_path / "src6.docx"),
                                      str(tmp_path / "out6.docx")) == []


# ── 期刊题名区（article head）不适用封面保全门（2026-09-27 真机误判）─────────────
# 真机缺陷：期刊稿（题名/作者/单位/摘要/关键词…）的「封面区」= 前 15 段（边界锚点落在
# 正文第一个标题），模板按前部角色下发格式（题名 firstLine=879、单位 ind_hanging=105、
# 摘要/关键词 jc=both、页眉书眉含 PAGE 域）→ 门禁报 13 条 cover polluted → 正确产物被拦、
# 用户拿不到文件。判据：源稿封面区非空段喂 FrontRoleAssigner 全部落 FRONT_ROLES
# 且至少一个「非题名」前部角色 → 判为期刊题名区 → A/B 轴都不适用。


def _mk_journal(tmp_path, name, *, indent=None, jc=None, header_text=None):
    """期刊题名区：题名/作者/单位/摘要/关键词 + 正文第一章。"""
    cover_sect = ('<w:sectPr><w:headerReference w:type="default" r:id="rId1"/>'
                  "</w:sectPr>") if header_text is not None else ""
    cover = [
        _p("能量高效的移动边缘计算自适应任务卸载方法", jc="center", sz=44,
           first_line_chars=indent),
        _p("张 三1) 李 四2)", jc="center", sz=32),
        _p("1)（XX大学 计算机科学与技术学院 北京 100084）", jc="center", sz=21),
        _p("摘  要 针对移动边缘计算的任务卸载问题，本文提出一种自适应方法，"
           "并在真实数据集上验证了有效性。", jc=jc, first_line_chars=indent),
        _p("关键词 移动边缘计算；任务卸载；深度强化学习", jc=jc, sect=cover_sect),
    ]
    body = [_p("1 引言", jc="center", sz=32),
            _p("移动边缘计算通过在网络边缘部署计算资源，降低任务时延。")]
    items = {
        "word/document.xml": (_DECL + f"<w:document {_WNS} {_RNS}><w:body>"
                              + "".join(cover) + "".join(body)
                              + "<w:sectPr/></w:body></w:document>").encode("utf-8"),
        "word/styles.xml": (_DECL + f'<w:styles {_WNS}/>').encode("utf-8"),
    }
    if header_text is not None:
        items["word/header1.xml"] = (
            _DECL + f'<w:hdr {_WNS}><w:p><w:r><w:t>{header_text}</w:t></w:r></w:p></w:hdr>'
        ).encode("utf-8")
        items["word/_rels/document.xml.rels"] = (
            _DECL + f'<Relationships xmlns="{_RELS_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/header" Target="header1.xml"/>'
            "</Relationships>").encode("utf-8")
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        for n, data in items.items():
            z.writestr(n, data)
    return str(path)


def test_cover_gate_skips_journal_article_head(tmp_path):
    """期刊题名区：模板前部格式（首行缩进/两端对齐）不算封面污染。"""
    src = _mk_journal(tmp_path, "jsrc.docx")
    out = _mk_journal(tmp_path, "jout.docx", indent=200, jc="both")
    assert _cover_preservation_errors(src, out) == []


def test_cover_gate_journal_ignores_page_number_header(tmp_path):
    """期刊书眉（含页码域）不算「封面节页眉写脏」。"""
    src = _mk_journal(tmp_path, "jsrc2.docx")
    out = _mk_journal(tmp_path, "jout2.docx", header_text="5 期 张三：能量高效的移动边缘计算1")
    assert _cover_preservation_errors(src, out) == []


def test_cover_gate_still_flags_thesis_cover_with_front_like_lines(tmp_path):
    """反例守卫：学位论文封面（含「学院」字样行）仍按 A 轴拦——不放宽真封面。"""
    src = _mk(tmp_path, "tsrc.docx")
    out = _mk(tmp_path, "tout.docx", cover_first_line=200)
    errs = _cover_preservation_errors(src, out)
    assert any("首行缩进" in e for e in errs), errs


def test_cover_gate_hanging_is_not_first_line_indent(tmp_path):
    """口径：w:hanging（悬挂缩进）不是首行缩进，不得报「被套上正文首行缩进」。"""
    src = _mk(tmp_path, "hsrc.docx")
    out = _mk(tmp_path, "hout.docx", cover_hanging=105)
    errs = _cover_preservation_errors(src, out)
    assert not any("首行缩进" in e for e in errs), errs


# ── 2026-09-29：A 轴补悬挂缩进 / 文本改写；B 轴按有效引用 ─────────────────────────


def test_cover_gate_detects_new_hanging_on_thesis_cover(tmp_path):
    """真机 #19：学位论文封面「培养单位」被套上悬挂缩进 105 → 必须拦（旧口径漏报）。"""
    src = _mk(tmp_path, "hg_src.docx")
    out = _mk(tmp_path, "hg_out.docx", cover_hanging=105)
    errs = _cover_preservation_errors(src, out)
    assert any("悬挂缩进 105" in e for e in errs), errs


def test_cover_gate_detects_cover_text_rewrite(tmp_path):
    """真机 #13：封面「中图分类号：TP315」被标签等价口径改写 → 必须拦。"""
    src = _mk(tmp_path, "tx_src.docx")
    out = _mk(tmp_path, "tx_out.docx")
    with zipfile.ZipFile(out) as z:
        items = {n: z.read(n) for n in z.namelist()}
    items["word/document.xml"] = items["word/document.xml"].replace(
        "姓    名：张小明".encode("utf-8"), "姓名张小明".encode("utf-8"))
    with zipfile.ZipFile(out, "w") as z:
        for n, data in items.items():
            z.writestr(n, data)
    errs = _cover_preservation_errors(src, out)
    assert any("文本被改" in e for e in errs), errs


def _hdr_doc(tmp_path, name, *, ref_type, title_pg=False, even_odd=False,
             header_text="2024届计算机科学与技术专业毕业设计（论文）"):
    """封面节只挂一种类型的页眉引用，用于验证「有效引用」判据。"""
    tp = "<w:titlePg/>" if title_pg else ""
    sect = (f'<w:sectPr><w:headerReference w:type="{ref_type}" r:id="rId1"/>'
            f"{tp}</w:sectPr>")
    path = _mk(tmp_path, name, cover_sect=sect, header_text=header_text)
    if even_odd:
        with zipfile.ZipFile(path) as z:
            items = {n: z.read(n) for n in z.namelist()}
        items["word/settings.xml"] = (
            _DECL + f"<w:settings {_WNS}><w:evenAndOddHeaders/></w:settings>"
        ).encode("utf-8")
        with zipfile.ZipFile(path, "w") as z:
            for n, data in items.items():
                z.writestr(n, data)
    return path


def test_cover_gate_ignores_first_header_without_titlepg(tmp_path):
    """真机源稿：header3 是 first 型但 titlePg=False → Word 不显示，不算封面书眉。"""
    src = _mk(tmp_path, "f_src.docx")
    out = _hdr_doc(tmp_path, "f_out.docx", ref_type="first", title_pg=False)
    assert not any("页眉" in e for e in _cover_preservation_errors(src, out))


def test_cover_gate_flags_first_header_with_titlepg(tmp_path):
    """first 页眉 + titlePg=True → 封面首页真显示 → 必须拦。"""
    src = _mk(tmp_path, "ft_src.docx")
    out = _hdr_doc(tmp_path, "ft_out.docx", ref_type="first", title_pg=True)
    assert any("页眉" in e for e in _cover_preservation_errors(src, out))


def test_cover_gate_even_header_needs_even_and_odd(tmp_path):
    """even 页眉只在 settings 全局 evenAndOddHeaders 下生效。"""
    src = _mk(tmp_path, "e_src.docx")
    off = _hdr_doc(tmp_path, "e_off.docx", ref_type="even", even_odd=False)
    on = _hdr_doc(tmp_path, "e_on.docx", ref_type="even", even_odd=True)
    assert not any("页眉" in e for e in _cover_preservation_errors(src, off))
    assert any("页眉" in e for e in _cover_preservation_errors(src, on))


# ── 共享谓词：writer 豁免与交付门同判据（2026-09-29 根因：两套判据不一致）──────────


def test_shared_article_head_predicate():
    from earlyz.ir.analyzer import zone_is_article_head
    # 学位论文封面：校名/题名被判成前部角色，但夹着 body → 不是期刊题名区
    assert not zone_is_article_head(["article_title", "body", "affiliation"])
    # 孤立题名不算
    assert not zone_is_article_head(["article_title"])
    assert not zone_is_article_head([])
    # 期刊题名区
    assert zone_is_article_head(["article_title", "authors", "affiliation", "abstract"])


def _roles_hit(path, role):
    from earlyz.actions import new_actions as NA
    root = NA._read_part(path, "word/document.xml")
    return [NA._text_of(p).strip()
            for p in NA._locate_paragraphs(root, {"semantic_role": role},
                                           NA._read_styles_map(path))]


def test_writer_skips_thesis_cover_front_roles(tmp_path):
    """学位论文封面：role 批量动作不得命中封面内被判成前部角色的段（真机 879 污染根因）。"""
    from pathlib import Path
    path = Path(_mk(tmp_path, "w_thesis.docx"))
    for role in ("article_title", "affiliation", "authors", "classification"):
        hits = _roles_hit(path, role)
        assert not any(t in ("示例理工大学高科学院", "护肤产品电商管理系统设计与实现分析")
                       for t in hits), (role, hits)


def test_writer_still_targets_journal_front_roles(tmp_path):
    """期刊题名区：前部角色照常按模板下发（CJC 路径不变）。"""
    from pathlib import Path
    path = Path(_mk_journal(tmp_path, "w_journal.docx"))
    assert _roles_hit(path, "article_title") == ["能量高效的移动边缘计算自适应任务卸载方法"]
