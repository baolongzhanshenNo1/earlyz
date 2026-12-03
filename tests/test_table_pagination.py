# -*- coding: utf-8 -*-
"""表格跨页处理回归（2026-09-26 定案，见 docs/表格跨页处理方案.md）。

真机证据：tx_e79de6c08c04 的 3 行表单表（1395+5895+2640 = 9930 twips）
在同节可用页高 13958 下**装得下却被切开** —— 产品只有「行内不切」（cantSplit），
没有「整表同页」（keepNext 链），这是机制缺口，不是偶发 bug。

覆盖：分类器（表单/块状表 vs 数据表）、表头识别边界、估算模型、
行内不切、整表同页、幂等、复查器。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions import table_layout as TL
from earlyz.actions.new_actions import keep_table_together, verify_keep_table_together

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_WPNS = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
         'wordprocessingDrawing"')


# ── 夹具 ────────────────────────────────────────────────────────

def _tc(text="", *, width=3000, span=None, vmerge=None, img_emu=None):
    tcpr = "<w:tcPr>" + (f'<w:tcW w:w="{width}" w:type="dxa"/>')
    if span:
        tcpr += f'<w:gridSpan w:val="{span}"/>'
    if vmerge:
        tcpr += '<w:vMerge/>' if vmerge == "continue" else '<w:vMerge w:val="restart"/>'
    tcpr += "</w:tcPr>"
    runs = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    drawing = ""
    if img_emu:
        drawing = (f'<w:r><w:drawing><wp:inline><wp:extent cx="635000" cy="{img_emu}"/>'
                   f'</wp:inline></w:drawing></w:r>')
    return f"<w:tc>{tcpr}<w:p>{runs}{drawing}</w:p></w:tc>"


def _tr(cells, *, height=None, cant_split=False, header=False):
    trpr = "<w:trPr>"
    if cant_split:
        trpr += "<w:cantSplit/>"
    if header:
        trpr += "<w:tblHeader/>"
    if height:
        trpr += f'<w:trHeight w:val="{height}" w:hRule="atLeast"/>'
    trpr += "</w:trPr>"
    return f"<w:tr>{trpr}{''.join(cells)}</w:tr>"


def _mk(path, rows, *, cols=None, doc_line=None, page=16838, margins=(1440, 1440),
        with_image_para=False):
    cols = cols or [3000, 3000, 3000]
    grid = "".join(f'<w:gridCol w:w="{c}"/>' for c in cols)
    tbl = (f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/></w:tblPr>'
           f"<w:tblGrid>{grid}</w:tblGrid>" + "".join(rows) + "</w:tbl>")
    sect = (f'<w:sectPr><w:pgSz w:w="11906" w:h="{page}"/>'
            f'<w:pgMar w:top="{margins[0]}" w:bottom="{margins[1]}"/></w:sectPr>')
    doc = (_DECL + f"<w:document {_WNS} {_WPNS}><w:body>"
           + "<w:p><w:r><w:t>表 1-1 示例</w:t></w:r></w:p>" + tbl + sect
           + "</w:body></w:document>")
    if doc_line:
        styles = (_DECL + f"<w:styles {_WNS}><w:docDefaults><w:pPrDefault><w:pPr>"
                  f'<w:spacing w:line="{doc_line}" w:lineRule="exact"/>'
                  "</w:pPr></w:pPrDefault></w:docDefaults></w:styles>")
    else:
        styles = _DECL + f"<w:styles {_WNS}/>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return str(path)


def _tbl_of(path):
    with zipfile.ZipFile(path) as z:
        body = etree.fromstring(z.read("word/document.xml")).find(W + "body")
    return body, body.find(W + "tbl")


def _form_rows():
    """真机同款：教师评语 / 成绩 / 备注，行高 1395+5895+2640。"""
    return [
        _tr([_tc("教师评语"), _tc(""), _tc("成绩")], height=1395, cant_split=True),
        _tr([_tc(""), _tc(""), _tc("")], height=5895, cant_split=True),
        _tr([_tc("备注"), _tc(""), _tc("")], height=2640),          # 真机第三行缺 cantSplit
    ]


# ── 分类器 ──────────────────────────────────────────────────────

def test_real_form_table_classified_as_form(tmp_path):
    p = _mk(tmp_path / "form.docx", _form_rows())
    _, tbl = _tbl_of(p)
    cls = TL.classify_table(tbl)
    assert cls["kind"] == "form"
    for s in ("explicit_row_heights", "mostly_empty_cells", "few_rows",
              "first_row_not_header_like"):
        assert s in cls["signals"], cls
    assert round(cls["detail"]["empty_ratio"], 2) == 0.67


def test_long_data_table_classified_as_data(tmp_path):
    rows = [_tr([_tc("姓名"), _tc("学号"), _tc("成绩")])]
    rows += [_tr([_tc(f"学生{i}"), _tc(f"2023{i:03d}"), _tc("90")]) for i in range(7)]
    p = _mk(tmp_path / "data.docx", rows)
    _, tbl = _tbl_of(p)
    cls = TL.classify_table(tbl)
    assert cls["kind"] == "data"
    assert cls["signals"] == []                       # 一条表单信号都不该命中
    assert TL.should_repeat_header(tbl, cls["kind"]) is True


def test_small_table_without_header_row_is_treated_as_form(tmp_path):
    """3 行小表：命中 few_rows + first_row_not_header_like → 判表单表（整表同页）。

    这是「宁可留白，不可切表」的自然结果：小表本来就该整块待着。
    """
    rows = [_tr([_tc("甲"), _tc("乙")]) for _ in range(3)]
    p = _mk(tmp_path / "small.docx", rows)
    _, tbl = _tbl_of(p)
    cls = TL.classify_table(tbl)
    assert cls["signals"] == ["few_rows", "first_row_not_header_like"]
    assert cls["kind"] == "form"
    assert TL.should_repeat_header(tbl, cls["kind"]) is False    # 表单表不标表头


def test_small_data_table_with_real_header_stays_data(tmp_path):
    """5 行带真表头的表：只有 few_rows 一条信号 → 数据表（可跨页 + 表头续页）。"""
    rows = [_tr([_tc("姓名"), _tc("成绩")], height=200)]
    rows += [_tr([_tc(f"学生{i}"), _tc("90")], height=200) for i in range(4)]
    p = _mk(tmp_path / "sdata.docx", rows)
    _, tbl = _tbl_of(p)
    cls = TL.classify_table(tbl)
    assert cls["signals"] == ["few_rows"]
    assert cls["kind"] == "data"
    assert TL.should_repeat_header(tbl, cls["kind"]) is True


# ── 表头识别边界（用户点名） ────────────────────────────────────

def test_header_rules_boundaries(tmp_path):
    base = [_tc("姓名"), _tc("学号")]
    # 行数 < 4 → 不标
    t = _mk(tmp_path / "h1.docx", [_tr(base)] * 3)
    assert TL.should_repeat_header(_tbl_of(t)[1]) is False
    # 首行有空格 → 不标
    t = _mk(tmp_path / "h2.docx", [_tr([_tc("姓名"), _tc("")])] + [_tr(base)] * 4)
    assert TL.should_repeat_header(_tbl_of(t)[1]) is False
    # 格内文字 > 12 字 → 不标
    t = _mk(tmp_path / "h3.docx",
            [_tr([_tc("姓名"), _tc("这是一个超过十二个字的表头单元格")])] + [_tr(base)] * 4)
    assert TL.should_repeat_header(_tbl_of(t)[1]) is False
    # 首行/次行列数不一致 → 不标
    t = _mk(tmp_path / "h4.docx",
            [_tr([_tc("姓名"), _tc("学号"), _tc("成绩")])] + [_tr(base)] * 4)
    assert TL.should_repeat_header(_tbl_of(t)[1]) is False
    # 正常表头 → 标
    t = _mk(tmp_path / "h5.docx", [_tr(base)] + [_tr(base)] * 5)
    assert TL.should_repeat_header(_tbl_of(t)[1]) is True
    # 表单表硬排除：即使形态像表头也不标
    rows = [_tr([_tc("评语"), _tc("成绩")], height=3000)] + \
           [_tr([_tc(""), _tc("")], height=3000) for _ in range(3)]
    t = _mk(tmp_path / "h6.docx", rows)
    _, tbl = _tbl_of(t)
    assert TL.classify_table(tbl)["kind"] == "form"
    assert TL.should_repeat_header(tbl, "form") is False


# ── 估算模型 ────────────────────────────────────────────────────

def test_real_form_table_estimate_matches_real_numbers(tmp_path):
    p = _mk(tmp_path / "form2.docx", _form_rows())
    body, tbl = _tbl_of(p)
    assert TL.estimate_table_height(tbl) == 9930          # 真机 1395+5895+2640
    assert TL.usable_page_height(body, tbl) == 13958      # 真机 16838−2880


def test_default_line_spacing_read_from_styles(tmp_path):
    p = _mk(tmp_path / "ls.docx", _form_rows(), doc_line=460)
    with zipfile.ZipFile(p) as z:
        styles = etree.fromstring(z.read("word/styles.xml"))
    assert TL.default_doc_line_twips(styles) == 460
    assert TL.default_doc_line_twips(None) == TL.DEFAULT_LINE_TWIPS


def test_gridspan_widens_cell_and_reduces_height(tmp_path):
    """跨列合并格：宽度累加后每行字数变多 → 估高变小（否则会高估）。"""
    narrow = _tr([_tc("一二三四五六七八九十"), _tc("")])
    wide = _tr([_tc("一二三四五六七八九十", span=2)])
    p1 = _mk(tmp_path / "n.docx", [narrow], cols=[1200, 1200], doc_line=460)
    p2 = _mk(tmp_path / "w.docx", [wide], cols=[1200, 1200], doc_line=460)
    h_narrow = TL.estimate_table_height(_tbl_of(p1)[1])
    h_wide = TL.estimate_table_height(_tbl_of(p2)[1])
    assert h_wide < h_narrow


def test_image_height_dominates_cell(tmp_path):
    """格内图片高度按 extent 计入（3 英寸 = 4320 twips），不被文字行高淹没。"""
    row = _tr([_tc("", img_emu=4320 * 635)])                # 3 英寸
    p = _mk(tmp_path / "img.docx", [row])
    assert TL.estimate_table_height(_tbl_of(p)[1]) >= 4300


def test_vmerge_continue_not_double_counted(tmp_path):
    rows = [
        _tr([_tc("备注", vmerge="restart"), _tc("甲")], height=1000),
        _tr([_tc("", vmerge="continue"), _tc("乙")], height=1000),
    ]
    p = _mk(tmp_path / "vm.docx", rows)
    assert TL.estimate_table_height(_tbl_of(p)[1]) == 2000


# ── 动作行为 ────────────────────────────────────────────────────

def test_form_table_kept_on_one_page(tmp_path):
    p = _mk(tmp_path / "keep.docx", _form_rows())
    res = keep_table_together(p, {})
    assert res["kinds"] == ["form"]
    assert res["kept_together"] == 1 and res["splittable"] == 0
    assert res["headers_marked"] == 0                    # 表单表不标表头
    _, tbl = _tbl_of(p)
    trs = tbl.findall(W + "tr")
    for tr in trs:                                       # 全行 cantSplit（含真机缺的第 3 行）
        assert tr.find(W + "trPr").find(W + "cantSplit") is not None
    def has_keep(tr):
        return all(p_.find(W + "pPr") is not None
                   and p_.find(W + "pPr").find(W + "keepNext") is not None
                   for p_ in tr.iter(W + "p"))
    assert has_keep(trs[0]) and has_keep(trs[1])
    assert not has_keep(trs[2])                          # 末行不锁
    assert verify_keep_table_together(p, {}) is True
    assert keep_table_together(p, {})["changed"] is False       # 幂等
    # trPr 子元素顺序必须合规（顺序错 Word 静默忽略）
    order = ["cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
             "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden"]
    for tr in trs:
        names = [etree.QName(c).localname for c in tr.find(W + "trPr")]
        assert names == sorted(names, key=order.index), names


def test_long_data_table_split_allowed_with_repeating_header(tmp_path):
    rows = [_tr([_tc("姓名"), _tc("学号"), _tc("成绩")])]
    rows += [_tr([_tc(f"学生{i}"), _tc(f"2023{i:03d}"), _tc("90")]) for i in range(9)]
    p = _mk(tmp_path / "long.docx", rows)
    res = keep_table_together(p, {})
    assert res["kinds"] == ["data"] and res["kept_together"] == 0
    assert res["headers_marked"] == 1
    _, tbl = _tbl_of(p)
    trs = tbl.findall(W + "tr")
    assert trs[0].find(W + "trPr").find(W + "tblHeader") is not None
    for tr in trs:                                       # 行内不切仍在
        assert tr.find(W + "trPr").find(W + "cantSplit") is not None
    for tr in trs:                                       # 长表绝不锁 keepNext
        for p_ in tr.iter(W + "p"):
            ppr = p_.find(W + "pPr")
            assert ppr is None or ppr.find(W + "keepNext") is None
    assert verify_keep_table_together(p, {}) is True


def test_form_table_taller_than_page_is_not_locked(tmp_path):
    rows = [_tr([_tc("甲"), _tc("乙")], height=12000) for _ in range(3)]   # 36000 > 13958
    p = _mk(tmp_path / "tall.docx", rows)
    res = keep_table_together(p, {})
    assert res["kinds"] == ["form"] and res["kept_together"] == 0
    assert res["headers_marked"] == 0                    # 表单表永不标表头
    _, tbl = _tbl_of(p)
    for tr in tbl.findall(W + "tr"):
        for p_ in tr.iter(W + "p"):
            ppr = p_.find(W + "pPr")
            assert ppr is None or ppr.find(W + "keepNext") is None


def test_over_tall_row_gets_no_cant_split(tmp_path):
    """单行本身超过一页 → 不加 cantSplit（否则整行溢出更难处理）。"""
    row = _tr([_tc("超长行")], height=20000)
    p = _mk(tmp_path / "overtall.docx", [row])
    keep_table_together(p, {})
    _, tbl = _tbl_of(p)
    tr = tbl.find(W + "tr")
    assert tr.find(W + "trPr").find(W + "cantSplit") is None


def test_verifier_detects_missing_keep_chain(tmp_path):
    p = _mk(tmp_path / "vf.docx", _form_rows())
    keep_table_together(p, {})
    # 人为破坏：删掉首行的 keepNext
    with zipfile.ZipFile(p) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    root = etree.fromstring(parts["word/document.xml"])
    tbl = root.find(W + "body").find(W + "tbl")
    tr0 = tbl.find(W + "tr")
    for p_ in tr0.iter(W + "p"):
        ppr = p_.find(W + "pPr")
        kn = ppr.find(W + "keepNext")
        if kn is not None:
            ppr.remove(kn)
    parts["word/document.xml"] = etree.tostring(root, xml_declaration=True,
                                               encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(p, "w") as z:
        for n, b in parts.items():
            z.writestr(n, b)
    assert verify_keep_table_together(p, {}) is False
