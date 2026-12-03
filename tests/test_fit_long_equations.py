# -*- coding: utf-8 -*-
"""超长公式缩字号（2026-09-28 用户拍板：「如果实在放不下只能缩小字体了，
然后给用户说明情况」）。

守住：
① 只有**真的放不下**才缩（估算宽度 × 字号 > 可用宽度）；
② 缩字号有**绝对下限**（默认 7.5 磅），到下限不再缩 → 幂等；
③ 缩了必须**如实上报**（shrink_details 进 validation.warnings）；
④ OLE（MathType）内部尺寸取不到 → 不猜不动；文档没给字号 → 不发明；
⑤ 不缩不该缩的（短公式一个字节都不动）。
"""
from __future__ import annotations

import zipfile

import lxml.etree as LET

from earlyz.actions.new_actions import (
    _math_width_em,
    _text_width_em,
    normalize_equation_paragraphs,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
       'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
       'xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml"')

# 单栏：版心宽 = 11906 - 1800 - 1800 = 8306 twips（10.5 磅公式能放下的长度）
_SECT = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
         '<w:pgMar w:left="1800" w:right="1800"/></w:sectPr>')
# 双栏：栏宽 4606 twips（窄，长公式必超）
_SECT_2COL = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
              '<w:pgMar w:left="1800" w:right="1800"/>'
              '<w:cols w:num="2" w:space="425" w:equalWidth="1"/></w:sectPr>')

_SHORT = ('<w:p><w:r><w:rPr><w:sz w:val="21"/></w:rPr>'
          '<w:t>E = mc²</w:t></w:r></w:p>')
_LONG = ('<w:p><w:r><w:rPr><w:sz w:val="21"/></w:rPr>'
         '<w:t>y_t = r_t + γ Q(s_{t+1}, argmax_{a′} Q(s_{t+1}, a′; θ); θ⁻) '
         '+ λ Σₙ (α T_n + β E_n) / (1 + p_n h_n / (N₀ B))</w:t></w:r></w:p>')
_NO_SIZE = ('<w:p><w:r><w:t>y_t = r_t + γ Q(s_{t+1}, argmax_{a′} Q(s_{t+1}, a′; θ); θ⁻) '
            'Σₙ (α T_n + β E_n) / (1 + p_n h_n / (N₀ B))</w:t></w:r></w:p>')


def _mk(tmp_path, name, body, sect=_SECT):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {_NS}><w:body>{body}{sect}</w:body></w:document>')
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {_NS}/>'.encode("utf-8"))
    return path


def _sizes(path):
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    out = []
    for sz in root.iter(f"{_W}sz"):
        out.append(sz.get(f"{_W}val"))
    return out


# ── 估算器 ────────────────────────────────────────────────────────────

def test_text_width_em_monotonic():
    assert _text_width_em("") == 0
    assert _text_width_em("ab") < _text_width_em("abcd")
    assert _text_width_em("中文") > _text_width_em("ab")     # 汉字宽于一倍 em 的一半
    assert _text_width_em("a_n") < _text_width_em("aann")    # 上下标小一号


def test_math_width_em_fraction_and_nary():
    f = LET.fromstring(f'<m:f {_NS}><m:num><m:r><m:t>p_n D_n</m:t></m:r></m:num>'
                       f'<m:den><m:r><m:t>R_n</m:t></m:r></m:den></m:f>')
    w = _math_width_em(f)
    assert 0.5 < w < 4, w
    nary = LET.fromstring(f'<m:nary {_NS}><m:e><m:r><m:t>a</m:t></m:r></m:e></m:nary>')
    assert _math_width_em(nary) > 1.2                        # 大运算符本身占位


# ── 缩字号 ────────────────────────────────────────────────────────────

def test_long_formula_in_narrow_column_is_shrunk(tmp_path):
    path = _mk(tmp_path, "a.docx", _LONG, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {})
    assert res["shrunk"] == 1, res
    row = res["shrink_details"][0]
    assert row["fits"] is True and row["to_half_pt"] < row["from_half_pt"]
    assert _sizes(path) and all(int(s) < 21 for s in _sizes(path))


def test_short_formula_untouched(tmp_path):
    path = _mk(tmp_path, "b.docx", _SHORT, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {})
    assert res["shrunk"] == 0 and res["overflow_after_floor"] == 0
    assert set(_sizes(path)) == {"21"}                       # 一个字节都没动


def test_shrink_stops_at_absolute_floor_and_is_idempotent(tmp_path):
    """极端长公式：缩到绝对下限（7.5 磅）就停，第二遍不再缩。"""
    path = _mk(tmp_path, "c.docx", _LONG, sect=_SECT_2COL)
    res1 = normalize_equation_paragraphs(path, {})
    assert res1["shrunk"] == 1
    assert res1["shrink_details"][0]["to_half_pt"] == 15      # 下限 7.5 磅
    res2 = normalize_equation_paragraphs(path, {})
    assert res2["shrunk"] == 0, res2
    assert res2["overflow_after_floor"] == 1                  # 如实记：缩到底仍放不下
    assert res2["shrink_details"][0]["fits"] is False
    assert set(_sizes(path)) == {"15"}                        # 没有继续缩


def test_no_size_no_invention(tmp_path):
    """文档没给字号 → 不发明字号、不缩（no_size_skipped）。"""
    path = _mk(tmp_path, "d.docx", _NO_SIZE, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {})
    assert res["shrunk"] == 0 and res["no_size_skipped"] == 1, res


def test_ole_equation_skipped(tmp_path):
    """MathType OLE：内部尺寸取不到 → 不猜不动。"""
    ole = ('<w:p><w:r><w:rPr><w:sz w:val="21"/></w:rPr>'
           '<w:object><v:shape id="s1" style="width:120pt"/>'
           '<o:OLEObject ProgID="Equation.DSMT4" ShapeID="s1" r:id="rId1"/>'
           '</w:object></w:r></w:p>')
    path = _mk(tmp_path, "e.docx", ole, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {})
    assert res["shrunk"] == 0 and res["ole_skipped"] >= 1, res


def test_fit_can_be_disabled(tmp_path):
    path = _mk(tmp_path, "f.docx", _LONG, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {"fit_width": False})
    assert res["shrunk"] == 0
    assert set(_sizes(path)) == {"21"}


def test_custom_floor_respected(tmp_path):
    path = _mk(tmp_path, "g.docx", _LONG, sect=_SECT_2COL)
    res = normalize_equation_paragraphs(path, {"fit_min_half_pt": 18})
    assert res["shrink_details"][0]["to_half_pt"] == 18

_MEDIUM = ('<w:p><w:r><w:rPr><w:sz w:val="21"/></w:rPr>'
           '<w:t>y = a_1 x_1 + a_2 x_2 + a_3 x_3 + a_4 x_4 + a_5 x_5</w:t></w:r></w:p>')


def test_shrink_is_not_a_ratchet(tmp_path):
    """不变量测试：任何宽度下「跑两遍 == 跑一遍」。

    真论文实测（2026-09-28 第二次编译）：`shrunk: 2` —— 缩放按 1.0×可用宽、
    判定按 0.98×可用宽时，缩完仍判「放不下」→ 每遍再缩一点 = 棘轮式递减。

    **诚实说明**：本测试**不是**该 bug 的复现器 —— 单测静态场景下旧代码第二遍
    也不会缩（实测已验证 ✗）；真论文那次棘轮来自**链上跨遍差异**（其后动作改了
    字号/可用宽），单测复现不了。真正的保证是**构造上**的：判定与缩放共用同一个
    `_EQ_FIT_MARGIN`，且 `int()` 向下取整 → 缩完必然 `need <= 0.97 × avail` →
    下一遍**必然**判「放得下」。本测试锁住这个不变量（含非空转断言）。
    """
    cases = (("narrow", _LONG, _SECT_2COL),
             ("mid", _MEDIUM, _SECT_2COL),
             ("wide", _LONG, _SECT))
    shrank_any = False
    for name, body, sect in cases:
        path = _mk(tmp_path, f"{name}.docx", body, sect=sect)
        r1 = normalize_equation_paragraphs(path, {})
        sz1 = _sizes(path)
        r2 = normalize_equation_paragraphs(path, {})
        sz2 = _sizes(path)
        assert r2["shrunk"] == 0, f"{name}: 第二遍又缩了（棘轮）r1={r1} r2={r2}"
        assert sz2 == sz1, f"{name}: 字号在第二遍被改动 {sz1} -> {sz2}"
        if r1["shrunk"]:
            shrank_any = True
    assert shrank_any, "三个用例一个都没缩 → 测试空转（没有覆盖到棘轮场景）"
