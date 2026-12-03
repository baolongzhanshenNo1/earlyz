# -*- coding: utf-8 -*-
"""LaTeX 脚本残留归一单测（2026-09-27）。

真机背景：用户从 AI 复制的模拟内容带 `$^{1)}$`（作者单位标注）、`$^{[1]}$`（文献引用）、
`D_n` / `T_n^off` / `f_n^loc` / `T_n^max`（正文伪公式记法）→ 产物里字面显示。
判据：基字符必须是单个字母/数字（`file_name` / `a_b_c` 不动）；`$` 只在紧邻脚本时吃掉。
"""
from __future__ import annotations

import zipfile

from earlyz.pipeline.latex_scripts import normalize_latex_scripts_in_docx

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _mk(tmp_path, name, paragraphs, *, rpr="<w:rPr><w:rFonts w:ascii=\"Times New Roman\"/><w:sz w:val=\"21\"/></w:rPr>"):
    doc = (_DECL + f"<w:document {_WNS}><w:body>"
           + "".join(f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{t}</w:t></w:r></w:p>' for t in paragraphs)
           + "<w:sectPr/></w:body></w:document>")
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", (_DECL + f"<w:styles {_WNS}/>").encode("utf-8"))
    return str(path)


def _runs(path):
    """返回 [(text, vertAlign)] 的段落列表。"""
    import lxml.etree as LET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    out = []
    for p in root.iter(f"{W}p"):
        row = []
        for r in p.iter(f"{W}r"):
            t = r.find(f"{W}t")
            va = r.find(f"{W}rPr/{W}vertAlign")
            row.append(((t.text if t is not None else "") or "",
                        va.get(f"{W}val") if va is not None else None))
        out.append(row)
    return out


def test_latex_author_markers_to_superscript(tmp_path):
    """`$^{1)}$` / `$^{[1]}$` → 真上标，且不残留 `$`。"""
    p = _mk(tmp_path, "a.docx", ["ZHANG San$^{1)}LISi^{2)}$", "引用$^{[1]}$见文献"])
    stats = normalize_latex_scripts_in_docx(p)
    assert stats["superscript"] == 3, stats
    rows = _runs(p)
    assert [t for t, _ in rows[0]] == ["ZHANG San", "1)", "LISi", "2)"], rows[0]
    assert [v for _, v in rows[0]] == [None, "superscript", None, "superscript"], rows[0]
    assert "".join(t for t, _ in rows[1]) == "引用[1]见文献", rows[1]
    assert stats["dollar_left"] == 0, stats


def test_latex_inline_math_tokens(tmp_path):
    """`D_n` / `T_n^off` / `f_n^loc` / `T_n^max` / `2^10` → 下标+上标（基字符留在普通 run）。"""
    p = _mk(tmp_path, "b.docx", ["T_n^off = D_n / R_n + C_n / f_e (2)", "T_n ≤ T_n^max", "2^10 与 x^2"])
    stats = normalize_latex_scripts_in_docx(p)
    rows = _runs(p)
    assert [t for t, _ in rows[0]] == ["T", "n", "off", " = D", "n", " / R", "n", " + C", "n", " / f", "e", " (2)"], rows[0]
    assert [v for _, v in rows[0]][:3] == [None, "subscript", "superscript"], rows[0]
    assert stats["subscript"] >= 4 and stats["superscript"] >= 1, stats
    # 约束行：T_n 与 T_n^max
    texts = [t for t, _ in rows[1]]
    assert texts == ["T", "n", " ≤ T", "n", "max"], texts
    # 2^10 / x^2：数字与字母基都命中
    assert [t for t, _ in rows[2]] == ["2", "10", " 与 x", "2"], rows[2]


def test_latex_does_not_touch_words_or_prose_dollar(tmp_path):
    """防误伤：多字母词 `file_name` / `a_b_c`、散文里的单个 `$` 一律不动。"""
    p = _mk(tmp_path, "c.docx", ["变量 file_name 与 a_b_c 不动", "价格 $100 元", "my_var 也保留"])
    stats = normalize_latex_scripts_in_docx(p)
    assert stats["changed"] is False, stats
    assert stats["superscript"] == 0 and stats["subscript"] == 0, stats


def test_dollar_inline_math_delimiter_kept(tmp_path):
    """`$E=mc^{2}$`：`$` 是行内公式定界符，不能被当脚本注记的尾巴吃掉。

    2026-10-17 实测：旧写法归一后变成 `$E=mc2`（闭合 `$` 丢了），
    后续 toggle_tex_equations 找不到定界符 → 公式整段不转。
    """
    p = _mk(tmp_path, "f.docx", ["$E=mc^{2}$"])
    normalize_latex_scripts_in_docx(p)
    rows = _runs(p)
    # 行内公式整体不动：`$`、`^{}` 都留给公式转对象处理
    assert "".join(t for t, _ in rows[0]) == "$E=mc^{2}$", rows[0]
    assert all(v is None for _, v in rows[0]), rows[0]

    from earlyz.actions.equation_text import toggle_tex_equations
    r = toggle_tex_equations(p, {})
    assert r.get("changed") is True, r
    with zipfile.ZipFile(p) as z:
        assert z.read("word/document.xml").count(b"Equation.DSMT4") == 1


def test_latex_idempotent(tmp_path):
    """幂等：跑两遍结果一致。"""
    p = _mk(tmp_path, "d.docx", ["T_n^off = D_n / R_n"])
    normalize_latex_scripts_in_docx(p)
    first = _runs(p)
    stats2 = normalize_latex_scripts_in_docx(p)
    assert stats2["changed"] is False, stats2
    assert _runs(p) == first


def test_latex_keeps_run_properties(tmp_path):
    """拆 run 后每个新 run 都继承原 rPr（字体/字号），只有脚本 run 多一个 vertAlign。"""
    p = _mk(tmp_path, "e.docx", ["D_n"])
    normalize_latex_scripts_in_docx(p)
    import lxml.etree as LET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(p) as z:
        root = LET.fromstring(z.read("word/document.xml"))
    for r in root.iter(f"{W}r"):
        assert r.find(f"{W}rPr") is not None
        assert r.find(f"{W}rPr/{W}rFonts") is not None


def test_latex_cross_run_split(tmp_path):
    """跨 run 拆分（粘贴后再编辑，Word 会大量拆 run）→ 有界合并后归一。

    真机残留样本：`yt = rt + γ Q(st+1, argmax_{a′} Q(...); θ⁻) (7)` 的 `_{a′}` 被拆到多个 run。
    """
    import lxml.etree as LET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    rpr = '<w:rPr><w:rFonts w:ascii="Times New Roman"/></w:rPr>'
    runs = "".join(f'<w:r>{rpr}<w:t xml:space="preserve">{t}</w:t></w:r>'
                   for t in ["argmax", "_", "{a′}", " Q(st+1, a′; θ); θ⁻) (7)"])
    doc = (_DECL + f"<w:document {_WNS}><w:body><w:p>{runs}</w:p><w:sectPr/></w:body></w:document>")
    path = tmp_path / "f.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
    stats = normalize_latex_scripts_in_docx(path)
    assert stats["changed"] is True, stats
    assert stats["subscript"] == 1, stats
    assert stats["residual"] == 0, stats
    rows = _runs(str(path))
    assert [t for t, _ in rows[0]] == ["argmax", "a′", " Q(st+1, a′; θ); θ⁻) (7)"], rows[0]
    assert [v for _, v in rows[0]] == [None, "subscript", None], rows[0]


def test_latex_merge_is_bounded(tmp_path):
    """合并的有界性：rPr 不同的相邻 run 不合并；夹了 bookmark 的也不合并。"""
    import lxml.etree as LET
    r1 = '<w:r><w:rPr><w:rFonts w:ascii="Arial"/></w:rPr><w:t xml:space="preserve">D</w:t></w:r>'
    r2 = '<w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">_n</w:t></w:r>'   # rPr 不同 → 不合并
    doc = (_DECL + f"<w:document {_WNS}><w:body><w:p>{r1}{r2}</w:p><w:sectPr/></w:body></w:document>")
    path = tmp_path / "g.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
    stats = normalize_latex_scripts_in_docx(path)
    assert stats["merged_runs"] == 0, stats
    # rPr 不同 → 拒绝合并 → `D` 与 `_n` 仍分属两个 run → 跨 run 未命中，如实计入残留（不猜）
    assert stats["subscript"] == 0 and stats["residual"] == 1, stats


def test_latex_bare_run_no_rpr_keeps_vertalign(tmp_path):
    """裸 run（无 rPr）也必须拿到 vertAlign —— 2026-10-08 真机缺陷回归。

    用户文档全篇 run 不带 rPr，`_make_run` 此前在 rpr_template=None 时跳过
    整个 rPr 分支 → 54 处记号转换全部无 vertAlign（产物「D_n→Dn」字面残留，
    stats 却声称转了 47+7 处）。
    """
    p = _mk(tmp_path, "bare.docx", ["数据 D_n 与 f_n^loc"], rpr="")
    stats = normalize_latex_scripts_in_docx(p)
    assert stats["subscript"] == 2 and stats["superscript"] == 1, stats
    rows = _runs(p)
    # 「D」留普通段、`n` 下标；「f」留普通段、`n` 下标、`loc` 上标
    assert [t for t, _ in rows[0]] == ["数据 D", "n", " 与 f", "n", "loc"], rows[0]
    assert [v for _, v in rows[0]] == [None, "subscript", None, "subscript",
                                       "superscript"], rows[0]
