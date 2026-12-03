#!/usr/bin/env python
"""生成合成压力测试文档（stress fixture）。

为什么需要它：现成模板里「带竖排/合并单元格」的恰好都是纯表单，
清洗后没有真实内容；而「有真实内容」的模板又没有任何结构难点。
两条都不满足，所以程序化生成一份同时含结构难点与真实正文的文档。

覆盖：合并单元格（gridSpan 横跨 + vMerge 纵向）、竖排单元格
（textDirection）、OMML 行间公式、脚注、题注、多级标题、普通表格。

用法：
    python scripts/make_stress_doc.py <输出路径.docx>
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NSMAP = {"w": W, "m": M, "r": R}


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def m(tag: str) -> str:
    return f"{{{M}}}{tag}"


def para(text: str = "", style: str | None = None, bold: bool = False,
         align: str | None = None, outline: int | None = None):
    p = etree.Element(w("p"))
    ppr = etree.SubElement(p, w("pPr"))
    if style:
        ps = etree.SubElement(ppr, w("pStyle"))
        ps.set(w("val"), style)
    if outline is not None:
        ol = etree.SubElement(ppr, w("outlineLvl"))
        ol.set(w("val"), str(outline))
    if align:
        jc = etree.SubElement(ppr, w("jc"))
        jc.set(w("val"), align)
    if text:
        r = etree.SubElement(p, w("r"))
        if bold:
            rpr = etree.SubElement(r, w("rPr"))
            etree.SubElement(rpr, w("b"))
        t = etree.SubElement(r, w("t"))
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = text
    return p


def cell(content_nodes, span: int | None = None, vmerge: str | None = None,
         direction: str | None = None):
    tc = etree.Element(w("tc"))
    tcpr = etree.SubElement(tc, w("tcPr"))
    if span and span > 1:
        gs = etree.SubElement(tcpr, w("gridSpan"))
        gs.set(w("val"), str(span))
    if vmerge:
        vm = etree.SubElement(tcpr, w("vMerge"))
        if vmerge != "restart":
            vm.set(w("val"), "continue")
        else:
            vm.set(w("val"), "restart")
    if direction:
        td = etree.SubElement(tcpr, w("textDirection"))
        td.set(w("val"), direction)
    tcw = etree.SubElement(tcpr, w("tcW"))
    tcw.set(w("type"), "dxa")
    tcw.set(w("w"), "2000")
    for node in content_nodes:
        tc.append(node)
    # Word 硬性要求：单元格最后必须是段落
    if len(tc) == 0 or tc[-1].tag != w("p"):
        tc.append(para(""))
    return tc


def row(cells):
    tr = etree.Element(w("tr"))
    for c in cells:
        tr.append(c)
    return tr


def table(rows):
    tbl = etree.Element(w("tbl"))
    tblpr = etree.SubElement(tbl, w("tblPr"))
    tw = etree.SubElement(tblpr, w("tblW"))
    tw.set(w("type"), "auto")
    tw.set(w("w"), "0")
    borders = etree.SubElement(tblpr, w("tblBorders"))
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = etree.SubElement(borders, w(edge))
        e.set(w("val"), "single")
        e.set(w("sz"), "4")
        e.set(w("color"), "000000")
    grid = etree.SubElement(tbl, w("tblGrid"))
    for _ in range(3):
        gc = etree.SubElement(grid, w("gridCol"))
        gc.set(w("w"), "2000")
    for r in rows:
        tbl.append(r)
    return tbl


def math_display():
    """行间公式：S = (a+b)/2 · Σ(i=1..n) x²  （分式 + 求和 + 上标）

    注意：m:sSup / m:f / m:nary 都是 m:oMath 的直接或 m:e 内的子元素，
    绝不能塞进 m:r 内部——那样 Word 会直接拒绝打开文件（实测）。
    """
    p = etree.Element(w("p"))
    ppr = etree.SubElement(p, w("pPr"))
    jc = etree.SubElement(ppr, w("jc"))
    jc.set(w("val"), "center")
    omathpara = etree.SubElement(p, m("oMathPara"))
    omath = etree.SubElement(omathpara, m("oMath"))

    def mr(parent, text):
        r = etree.SubElement(parent, m("r"))
        t = etree.SubElement(r, m("t"))
        t.text = text
        return r

    mr(omath, "S")
    mr(omath, "=")
    frac = etree.SubElement(omath, m("f"))
    num = etree.SubElement(frac, m("num"))
    mr(num, "a+b")
    den = etree.SubElement(frac, m("den"))
    mr(den, "2")
    mr(omath, "×")
    nary = etree.SubElement(omath, m("nary"))
    narypr = etree.SubElement(nary, m("naryPr"))
    chr_el = etree.SubElement(narypr, m("chr"))
    chr_el.set(m("val"), "∑")
    sub = etree.SubElement(nary, m("sub"))
    mr(sub, "i=1")
    sup = etree.SubElement(nary, m("sup"))
    mr(sup, "n")
    e = etree.SubElement(nary, m("e"))
    ssup = etree.SubElement(e, m("sSup"))
    sse = etree.SubElement(ssup, m("e"))
    mr(sse, "x")
    sssup = etree.SubElement(ssup, m("sup"))
    mr(sssup, "2")
    return p


def footnote_ref(rid: str):
    r = etree.Element(w("r"))
    rpr = etree.SubElement(r, w("rPr"))
    style = etree.SubElement(rpr, w("rStyle"))
    style.set(w("val"), "FootnoteReference")
    ref = etree.SubElement(r, w("footnoteReference"))
    ref.set(w("id"), rid)
    return r


def build_document() -> etree._Element:
    doc = etree.Element(w("document"), nsmap=NSMAP)
    body = etree.SubElement(doc, w("body"))

    body.append(para("面向复杂结构的排版压力测试文档", bold=True, align="center"))
    body.append(para("1 引言", outline=0))
    body.append(para("本文档用于验证排版引擎在真实结构下的行为，包括合并单元格、"
                     "竖排文字、行间公式、脚注与多级标题。所有内容均为测试用途。"))
    body.append(para("1.1 研究背景", outline=1))
    for i in range(1, 6):
        body.append(para(f"第{i}段正文用于填充篇幅并检验段落间距、首行缩进、"
                         f"行距与分页行为。这一段包含足够长的中文内容，"
                         f"以便观察断行、两端对齐与标点避头尾规则的实际表现。"))
    body.append(para("1.2 公式", outline=1))
    body.append(para("下列行间公式用于检验公式保全与居中排版："))
    body.append(math_display())
    body.append(para("表 1 合并单元格与竖排测试表", align="center"))
    body.append(table([
        row([cell([para("跨三列表头", bold=True, align="center")], span=3)]),
        row([cell([para("列一")]), cell([para("列二")]), cell([para("列三")])]),
        row([cell([para("纵向合并")], vmerge="restart"),
             cell([para("竖排文字")], direction="btLr"),
             cell([para("普通单元格")])]),
        row([cell([para("")], vmerge="continue"),
             cell([para("竖排第二行")], direction="btLr"),
             cell([para("另一格")])]),
    ]))
    body.append(para("2 方法与结论", outline=0))
    body.append(para("表 2 数值数据表（用于检验数值列识别与对齐）", align="center"))
    body.append(table([
        row([cell([para("序号", bold=True, align="center")]),
             cell([para("测量值", bold=True, align="center")]),
             cell([para("占比", bold=True, align="center")])]),
        row([cell([para("1")]), cell([para("12.50")]), cell([para("3.2%")])]),
        row([cell([para("2")]), cell([para("1048.75")]), cell([para("18.6%")])]),
        row([cell([para("3")]), cell([para("7.00")]), cell([para("2.1%")])]),
        row([cell([para("4")]), cell([para("256.30")]), cell([para("9.4%")])]),
    ]))
    body.append(para("注：测量值单位为 mm，占比为样本内比例。"))
    p = para("带有脚注的正文段落，用于检验脚注编号与脚注区排版")
    p.append(footnote_ref("1"))
    body.append(p)
    for i in range(1, 5):
        body.append(para(f"结论部分第{i}段，用于检验正文在合并表格之后的排版连续性。"))
    body.append(para("图 1 图片占位说明（本夹具不内嵌图片，避免 media 依赖）",
                     align="center"))

    sectpr = etree.SubElement(body, w("sectPr"))
    pgsz = etree.SubElement(sectpr, w("pgSz"))
    pgsz.set(w("w"), "11906")
    pgsz.set(w("h"), "16838")
    pgmar = etree.SubElement(sectpr, w("pgMar"))
    for k, v in (("top", "1440"), ("right", "1800"), ("bottom", "1440"),
                 ("left", "1800"), ("header", "851"), ("footer", "992"), ("gutter", "0")):
        pgmar.set(w(k), v)
    return doc


STYLES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
  <w:docDefaults>
    <w:rPrDefault><w:rPr><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:rPrDefault>
    <w:pPrDefault><w:pPr><w:spacing w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
  <w:style w:type="character" w:styleId="FootnoteReference">
    <w:name w:val="footnote reference"/><w:vertAlign w:val="superscript"/>
  </w:style>
</w:styles>'''

FOOTNOTES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes xmlns:w="{W}">
  <w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>
  <w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>
  <w:footnote w:id="1"><w:p><w:r><w:t>这是一个测试脚注，用于检验脚注区编号与排版。</w:t></w:r></w:p></w:footnote>
</w:footnotes>'''

CONTENT_TYPES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>
</Types>'''

ROOT_RELS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>'''

DOC_RELS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>
</Relationships>'''


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "stress.docx")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = build_document()
    body_xml = etree.tostring(doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("word/document.xml", body_xml)
        z.writestr("word/styles.xml", STYLES)
        z.writestr("word/footnotes.xml", FOOTNOTES)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
    print(f"[ok] {out} ({out.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
