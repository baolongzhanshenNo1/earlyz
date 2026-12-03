# -*- coding: utf-8 -*-
"""EZI-0069 正文分栏——末节口径改正文节配对。

自动化学报两案（20261121 基线）：模板 ``[1,2,1]``（首页单栏→正文双栏→
尾部收稿信息单栏）、产物 ``[1,2]``。「取末节」把模板尾部小节当正文 →
假红 exp=1 act=2。正文节 = ``≥2 栏节中正文段量最大者``（与引擎
``section_geometry`` 同口径的段量）；全单栏维持取末节（0015 ACM 语义）。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="xml" ContentType="application/xml"/></Types>')
RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rDoc" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')


def _para(text: str, *, sect_cols: str | None = None) -> str:
    """一段文字；sect_cols 给定则该段携带段内 sectPr（结束一节）。"""
    ppr = ""
    if sect_cols is not None:
        cols = f'<w:cols w:num="{sect_cols}"/>' if sect_cols != "1" else "<w:cols/>"
        ppr = f"<w:pPr><w:sectPr>{cols}</w:sectPr></w:pPr>"
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _mk(path: Path, sections: list[tuple[str, list[str]]], last_cols: str) -> Path:
    """sections=[(cols, paras)]；最后一节由 body 级 sectPr 收（cols=last_cols）。"""
    body = ""
    nsec = len(sections)
    for si, (cols, paras) in enumerate(sections):
        last_of_doc = si == nsec - 1   # 末节由 body 级 sectPr 收，不发段内分节符
        for k, tx in enumerate(paras):
            if last_of_doc:
                body += _para(tx)
            else:
                body += _para(tx, sect_cols=cols if k == len(paras) - 1 else None)
    cols = f'<w:cols w:num="{last_cols}"/>' if last_cols != "1" else "<w:cols/>"
    doc = (f'<?xml version="1.0"?><w:document {W}><w:body>{body}'
           f"<w:sectPr>{cols}</w:sectPr></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _fact(path: Path) -> dict:
    import sys
    sys.path.insert(0, ".")
    from earlyz.validation.layout_fidelity import _load_docx, _section_cols_fact
    return _section_cols_fact(_load_docx(path))


def test_journal_body_is_middle_section(tmp_path):
    """自动化学报形态：模板 [1,2,1] 正文在中段双栏 → 正文节=节2（不取末节）。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        ("1", ["首页题名区"]), ("2", ["正文一", "正文二", "正文三"]), ("1", ["收稿信息"]),
    ], last_cols="1")
    f = _fact(tpl)
    assert f["seq"] == ["1", "2", "1"]
    assert f["num"] == "2" and f["body_idx"] == 1, f
    prod = _mk(tmp_path / "prod.docx", [
        ("1", ["首页"]), ("2", ["正文一", "正文二", "正文三"]),
    ], last_cols="2")
    pf = _fact(prod)
    assert pf["num"] == "2" and pf["body_idx"] == 1, pf


def test_full_evaluate_flips_journal_false_red(tmp_path):
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity
    tpl = _mk(tmp_path / "tpl.docx", [
        ("1", ["首页题名区"]), ("2", ["正文一", "正文二", "正文三", "正文四"]), ("1", ["收稿信息"]),
    ], last_cols="1")
    prod = _mk(tmp_path / "prod.docx", [
        ("1", ["首页"]), ("2", ["正文一", "正文二", "正文三", "正文四"]),
    ], last_cols="2")
    rep = evaluate_layout_fidelity(prod, tpl)
    items = rep.items if hasattr(rep, "items") and not hasattr(rep, "get") else rep["items"]
    it = next(i for i in items
              if (i["name"] if isinstance(i, dict) else i.name).startswith("正文分栏数"))
    d = it if isinstance(it, dict) else {k: getattr(it, k)
                                        for k in ("name", "verdict", "expected", "actual", "note")}
    assert d["verdict"] == "PASS", d
    assert d["expected"] == "2" and d["actual"] == "2"
    assert "正文节配对" in d["note"], d["note"]


def test_acm_shape_not_regressed(tmp_path):
    """0015 ACM 夹具不回退：[1,3,1,2] 正文节=末节（正文段量最大）→ 2。"""
    tpl = _mk(tmp_path / "acm.docx", [
        ("1", ["标题区"]), ("3", ["作者一", "作者二"]), ("1", ["空隙"]),
        ("2", ["正文一", "正文二", "正文三", "正文四", "正文五"]),
    ], last_cols="2")
    f = _fact(tpl)
    assert f["num"] == "2" and f["body_idx"] == 3, f


def test_contract_sidebar_not_body(tmp_path):
    """EZI-0070 合同形态：双栏示例区（3 段）不是正文，真正文=240 段单栏大节。

    基线 3 新红实锤（能源费用托管族）：模板 [1,2,1,1,1] 第 2 节是「甲乙
    双方信息」双栏填写区、真正文在末节；产物全单栏。「≥2 栏限定」把示例
    区当正文 → exp=2 act=1 假红；全文档段量最大 → exp=1=act PASS。
    """
    tpl = _mk(tmp_path / "c.docx", [
        ("1", ["合同标题", "甲方", "乙方", "签订日"]),
        ("2", ["甲方信息", "乙方信息", "填写说明"]),
        ("1", ["第一条", "空一"]), ("1", ["第二条", "空二"]),
        ("1", [f"条款{i}" for i in range(60)]),
    ], last_cols="1")
    f = _fact(tpl)
    assert f["num"] == "1" and f["body_idx"] == 4, f   # 真正文=末节大节


def test_single_col_keeps_last_section(tmp_path):
    """全单栏 → 维持取末节（0015 语义）。"""
    tpl = _mk(tmp_path / "one.docx", [
        ("1", ["节一"]), ("1", ["节二"]), ("1", ["节三"]),
    ], last_cols="1")
    f = _fact(tpl)
    # EZI-0070：全段量平票取晚 → 单栏均匀文档正文节=末节（值与 0015 取末节同）
    assert f["num"] == "1" and f["body_idx"] == 2, f
    assert "段量最大" in f["how"]
