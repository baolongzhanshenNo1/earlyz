# -*- coding: utf-8 -*-
"""行内公式段拆分（2026-09-28 用户拍板「要加」）。

真机用例（源稿 p#38）：
  `其中，D_n 为任务数据量，…，f_e 为边缘服务器算力。本地执行时延为 T_n^loc = C_n / f_n^loc。 (4)`
→ P1 正文 + P2 公式段（公式 + 编号，居中 + 编号右对齐）。

守住：① 只拆「正文里粘着公式 + 行尾编号」的段；② 正文列举（无等号）绝不误拆；
③ 幂等；④ 表格内不拆；⑤ 句号处理可配置且如实计数。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import (
    _inline_formula_span,
    split_inline_equations,
    verify_split_inline_equations,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')

# 真机原文（源稿 p#38）
_REAL = ('<w:p><w:pPr><w:ind w:firstLineChars="200" w:firstLine="480"/></w:pPr>'
         '<w:r><w:t>其中，D_n 为任务数据量，C_n 为所需CPU周期数，f_e 为边缘服务器算力。'
         '本地执行时延为 T_n^loc = C_n / f_n^loc。 (4)</w:t></w:r></w:p>')
# 正文列举（无等号）——绝不能拆
_PROSE_LIST = ('<w:p><w:r><w:t>本文的贡献在于：(1) 建立了时延与能耗联合优化问题并证明其NP-hard性；'
               '(2) 提出了无需信道先验的Double DQN卸载算法。</w:t></w:r></w:p>')
# 引用式（行尾无编号）
_PROSE_REF = ('<w:p><w:r><w:t>由式(2)(3)可推导式(8)（正文从略）：</w:t></w:r></w:p>')
# 独立公式段（已定型，不该被当成行内）
_STANDALONE = ('<w:p><w:pPr><w:jc w:val="both"/></w:pPr>'
               '<w:r><w:t>E_n^off = p_n D_n / R_n (3)</w:t></w:r></w:p>')


def _mk(tmp_path, name, body):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}'
           f'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           f'<w:pgMar w:left="1800" w:right="1800"/></w:sectPr></w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def _paras(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    return list(root.iter(f"{_W}p"))


def _text(p):
    return "".join(t.text or "" for t in p.iter(f"{_W}t"))


# ── 探测器 ────────────────────────────────────────────────────────────

def test_span_detector_on_real_case():
    info = _inline_formula_span(
        "其中，D_n 为任务数据量，C_n 为所需CPU周期数，f_e 为边缘服务器算力。"
        "本地执行时延为 T_n^loc = C_n / f_n^loc。 (4)")
    assert info is not None
    assert info["formula"] == "T_n^loc = C_n / f_n^loc", info
    assert info["num"] == "(4)"
    assert info["punct"] == "。"
    assert info["prose"].endswith("本地执行时延为")


def test_span_detector_rejects_prose_lists():
    """正文列举（无等号）→ 不拆（宁可漏认，不可误认）。"""
    assert _inline_formula_span("本文的贡献在于：(1) 建立了时延与能耗联合优化问题并证明其NP-hard性；"
                                "(2) 提出了无需信道先验的Double DQN卸载算法。") is None
    assert _inline_formula_span("由式(2)(3)可推导式(8)（正文从略）：") is None
    assert _inline_formula_span("定理1. 优化问题(5)是NP-hard的。") is None


# ── 拆分 ──────────────────────────────────────────────────────────────

def test_split_real_case(tmp_path):
    path = _mk(tmp_path, "a.docx", _REAL)
    res = split_inline_equations(path, {})
    assert res["split"] == 1 and res["dropped_punct"] == 1, res
    ps = _paras(path)
    assert len(ps) == 2
    assert _text(ps[0]).endswith("本地执行时延为")
    assert "(4)" in _text(ps[1]) and "T_n^loc" in _text(ps[1])
    assert "。" not in _text(ps[1])                     # 句号移出
    # 公式段版式：缩进归零 + 居中/右制表位
    ppr = ps[1].find(f"{_W}pPr")
    assert ppr.find(f"{_W}ind") is None
    tabs = ppr.find(f"{_W}tabs")
    assert tabs is not None
    got = [(t.get(f"{_W}val"), t.get(f"{_W}pos")) for t in tabs]
    assert ("center", "4153") in got and ("right", "8306") in got, got


def test_split_is_idempotent(tmp_path):
    path = _mk(tmp_path, "b.docx", _REAL)
    assert split_inline_equations(path, {})["split"] == 1
    res2 = split_inline_equations(path, {})
    assert res2["changed"] is False and res2["split"] == 0, res2


def test_keep_punct_when_disabled(tmp_path):
    path = _mk(tmp_path, "c.docx", _REAL)
    res = split_inline_equations(path, {"drop_trailing_punct": False})
    assert res["dropped_punct"] == 0
    assert "。" in _text(_paras(path)[1])


def test_does_not_touch_prose_or_standalone(tmp_path):
    path = _mk(tmp_path, "d.docx", _PROSE_LIST + _PROSE_REF + _STANDALONE)
    res = split_inline_equations(path, {})
    assert res["split"] == 0, res
    assert len(_paras(path)) == 3


def test_table_paragraphs_skipped(tmp_path):
    body = ('<w:tbl><w:tr><w:tc>' + _REAL + '</w:tc></w:tr></w:tbl>')
    path = _mk(tmp_path, "e.docx", body)
    res = split_inline_equations(path, {})
    assert res["split"] == 0, res


# ── 验证器 ────────────────────────────────────────────────────────────

def test_verifier_flips_after_split(tmp_path):
    path = _mk(tmp_path, "f.docx", _REAL)
    assert verify_split_inline_equations(path, {}) is False
    split_inline_equations(path, {})
    assert verify_split_inline_equations(path, {}) is True


def test_verifier_true_on_clean_doc(tmp_path):
    path = _mk(tmp_path, "g.docx", _PROSE_LIST + _STANDALONE)
    assert verify_split_inline_equations(path, {}) is True
