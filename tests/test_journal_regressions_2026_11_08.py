"""2026-11-08 两个线上回归（期刊文档）：

1. 页脚内容全没 —— normalize_front_matter 在「没有角色节的文档」里把每一节的
   headerReference / footerReference 全删了（期刊/技术文档的节没有「目录/摘要」
   这类角色文本，roles 全空 → cover_end = len(roles) → 每节都算封面）。
2. 一级标题前的红色方框数字 —— 模板样本段的**段落标记格式**（pPr/rPr 的
   color=FF0000 + bdr 红框）被原样搬进产物；Word 渲染自动编号时继承段落标记
   的字符格式，于是一个红框红数字出现在每个一级标题前。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _sect(rid: str = "rId9") -> str:
    return (f'<w:p><w:pPr><w:sectPr>'
            f'<w:headerReference w:type="default" r:id="{rid}"/>'
            f'<w:footerReference w:type="default" r:id="{rid}"/>'
            f'</w:sectPr></w:pPr></w:p>')


def _docx(path: Path, paras: str, with_refs: bool = True) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS} {RNS}><w:body>{paras}<w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
        if with_refs:
            z.writestr("word/header1.xml", f'<?xml version="1.0"?><w:hdr {NS}><w:p/></w:hdr>')
            z.writestr("word/footer1.xml", f'<?xml version="1.0"?><w:ftr {NS}><w:p/></w:ftr>')
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0"?><Relationships '
                   'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/'
                   'officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
                   '<Relationship Id="rId8" Type="http://schemas.openxmlformats.org/'
                   'officeDocument/2006/relationships/header" Target="header1.xml"/>'
                   '</Relationships>')
    return path


def _count_refs(path: Path) -> int:
    from lxml import etree
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    return len(list(root.iter(W + "headerReference"))) + len(list(root.iter(W + "footerReference")))


def test_front_matter_keeps_refs_when_no_role_sections(tmp_path: Path):
    """期刊/技术文档：没有「目录/摘要」角色节时，不许清页眉页脚。"""
    from earlyz.actions.new_actions import normalize_front_matter
    p = _docx(tmp_path / "journal.docx", _sect() * 3)
    before = _count_refs(p)
    assert before == 6
    res = normalize_front_matter(p, {})
    assert res.get("skipped") == "no_role_sections"
    assert _count_refs(p) == before, "没有角色节的文档被清掉了页眉页脚引用"


def test_front_matter_still_clears_real_cover(tmp_path: Path):
    """真封面节（第一个有角色节之前、且不是最后一节）仍要清掉页眉页脚。"""
    from earlyz.actions.new_actions import normalize_front_matter, _write_part, _read_part
    p = _docx(tmp_path / "thesis.docx",
              _sect() + _sect() +
              '<w:p><w:r><w:t>目  录</w:t></w:r></w:p>' + _sect() +
              '<w:p><w:r><w:t>正 文</w:t></w:r></w:p>')
    root = _read_part(p, "word/document.xml")
    body = root.find(W + "body")
    # 第 2 节起标记角色为「目录」「正文」
    sects = list(root.iter(W + "sectPr"))
    from lxml import etree as _e
    r = _e.SubElement(sects[1], W + "titlePg")
    assert r is not None
    _write_part(p, "word/document.xml", root)
    normalize_front_matter(p, {})
    from lxml import etree
    with zipfile.ZipFile(p) as z:
        root2 = etree.fromstring(z.read("word/document.xml"))
    sects2 = list(root2.iter(W + "sectPr"))
    # 第一节是封面 → 清空；其余节保留
    assert sects2[0].find(W + "headerReference") is None
    assert any(s.find(W + "footerReference") is not None for s in sects2[1:])


def test_marker_rpr_is_stripped_from_paragraph_mark(tmp_path: Path):
    """模板段落标记里的红字/红框不能进产物（否则编号变红框红字）。"""
    from lxml import etree
    from earlyz.actions.new_actions import _apply_ooxml_extras

    xml = (f'<w:p {NS}><w:pPr><w:pStyle w:val="1"/></w:pPr>'
           '<w:r><w:t>1. 引言</w:t></w:r></w:p>')
    p = etree.fromstring(xml.encode("utf-8"))
    extra = (f'<w:pPr {NS}><w:rPr><w:rFonts w:hint="eastAsia"/><w:b/><w:color w:val="FF0000"/>'
             '<w:sz w:val="28"/><w:bdr w:val="single" w:sz="4" w:space="0" w:color="FF0000"/>'
             '</w:rPr></w:pPr>')
    _apply_ooxml_extras(p, {"ppr_extra_xml": extra}, "heading1")
    rpr = p.find(W + "pPr").find(W + "rPr")
    assert rpr is not None
    assert rpr.find(W + "color") is None, "红色段落标记没被清掉（编号会渲染成红字）"
    assert rpr.find(W + "bdr") is None, "红框标记没被清掉（编号会带红框）"
    assert rpr.find(W + "sz") is not None, "字号属于正常版式，不该被一起删掉"


def test_caption_split_keeps_title_text(tmp_path: Path):
    """题注被拆成多 run 时（"图" | "5-1 收敛性分析"）不能把后半段吞掉。

    2026-11-08 用户实锤：本科论文「图5-1 收敛性分析」在产物里只剩一个「图」字。
    根因：混合 run 拆分分支在 parts[0] 为空时先把 run 摘出父节点，却仍拿它当
    锚点挂新 run —— 新 run 全挂在已脱离文档的节点上，文字凭空消失。
    """
    from lxml import etree
    from earlyz.actions.new_actions import _bold_digits_letters

    xml = (f'<w:p {NS}><w:r><w:t>图</w:t></w:r>'
           '<w:r><w:t>5-1 收敛性分析</w:t></w:r></w:p>')
    p = etree.fromstring(xml.encode("utf-8"))
    _bold_digits_letters(p, latin_bold=None, number_bold=True)
    got = "".join(t.text or "" for t in p.iter(W + "t"))
    assert got == "图5-1 收敛性分析", f"题注文字被吞：{got!r}"
