"""产物 PDF ↔ 模板 PDF 版式对比（2026-10-17）。

为什么要两个 PDF：docx 的 twips 与 PDF 的 pt 不是一套坐标，直接拿模板 pgMar
去比产物 PDF 会系统性偏差（页眉页脚混入、分节起点、渲染器缩放）。把模板也
渲染成 PDF、用同一套测量，比出来的差值才作数。

用法：
  # 1) 先渲染模板（Word COM；与产物同一渲染器）
  env -u PYTHONPATH .venv/Scripts/python.exe scripts/compare_pdf_layout.py --render-template <模板.docx>
  # 2) 对比（不给 --page 时自动挑「两页同栏数、边缘最接近」的一页）
  env -u PYTHONPATH .venv/Scripts/python.exe scripts/compare_pdf_layout.py <产物.pdf> <模板.pdf>

输出：左/右文字边缘、分栏数、栏推进比例、页眉横线位置，逐项给差值。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _char_boxes(page):
    tp = page.get_textpage()
    out = []
    for i in range(tp.count_chars()):
        ch = tp.get_text_range(i, 1)
        if not ch or ch.strip() == "":
            continue
        l, b, r, t = tp.get_charbox(i)
        out.append((l, b, r, t))
    return out


def _cluster(vals, gap=18.0):
    vals = sorted(vals)
    if not vals:
        return []
    groups, cur = [], [vals[0]]
    for v in vals[1:]:
        if v - cur[-1] > gap:
            groups.append(cur)
            cur = [v]
        else:
            cur.append(v)
    groups.append(cur)
    return groups


def _q(arr, f):
    return arr[min(len(arr) - 1, max(0, int(len(arr) * f)))]


def _header_rule_y(page, limit_pt: float):
    """页眉横线：页顶区里「深色像素最多的一行」。

    返回 (y_pt, coverage)。coverage = 该行深色像素占页宽比例；低于 0.15 视为无横线。
    旧实现要求 >50% 页宽全黑，Word 的页眉线常只覆盖版心宽度 → 永远返回 None。
    """
    try:
        import numpy as np
    except Exception:
        return None, 0.0
    arr = np.asarray(page.render(scale=2.0).to_numpy(), dtype="uint8")
    if arr.size == 0:
        return None, 0.0
    gray = arr[..., :3].mean(axis=2)
    width = arr.shape[1]
    limit = min(int(limit_pt * 2), arr.shape[0])
    # 横线 = 某一行里有**很长的连续深色段**（正文文字行最长连续段很短，
    # 直接取「深色像素最多的行」会选中标题行 → 判成没有页眉线）
    dark_mask = gray[:limit] < 170
    if dark_mask.size == 0 or not dark_mask.any():
        return None, 0.0
    best_row, best_run = None, 0
    for y in range(dark_mask.shape[0]):
        row = dark_mask[y]
        if not row.any():
            continue
        # 连续 True 的最大长度
        idx = np.flatnonzero(np.diff(np.concatenate(([0], row.view(np.int8), [0]))))
        if idx.size >= 2:
            run = int((idx[1::2] - idx[0::2]).max())
            if run > best_run:
                best_run, best_row = run, y
    if best_row is None:
        return None, 0.0
    cov = best_run / width
    if cov < 0.3:
        return None, round(cov, 2)
    return round(best_row / 2.0, 1), round(cov, 2)


def measure(page) -> dict:
    pw, ph = page.get_width(), page.get_height()
    boxes = [b for b in _char_boxes(page)
             if -1 <= b[0] and b[2] <= pw + 1 and b[1] > 0 and b[3] < ph]
    if not boxes:
        return {"page": (pw, ph), "left": None, "right": None, "cols": 0,
                "advance": None, "rule": None, "chars": 0}
    left = _q(sorted(b[0] for b in boxes), 0.02)
    right = _q(sorted(b[2] for b in boxes), 0.98)
    groups = [g for g in _cluster([b[0] for b in boxes]) if len(g) >= 5]
    advance = None
    if len(groups) == 2:
        text_w = right - left
        if text_w > 50:
            advance = round((groups[1][0] - groups[0][0]) / text_w, 3)
    rule, rule_cov = _header_rule_y(page, 80)
    return {"page": (round(pw, 1), round(ph, 1)), "left": round(left, 1),
            "right": round(right, 1), "cols": len(groups), "advance": advance,
            "rule": rule, "rule_cov": rule_cov, "chars": len(boxes)}


def _render_template(docx: str) -> int:
    from earlyz.validation.renderers import render_with_word
    r = render_with_word(docx)
    pdf = r.get("pdf") or r.get("pdf_path")
    print("RENDERED:", pdf)
    return 0


def main(argv) -> int:
    if "--render-template" in argv:
        return _render_template(argv[argv.index("--render-template") + 1])
    prod, tpl = Path(argv[1]), Path(argv[2])
    page_arg = None
    if "--page" in argv:
        page_arg = int(argv[argv.index("--page") + 1])
    import pypdfium2 as pdfium
    dp, dt = pdfium.PdfDocument(str(prod)), pdfium.PdfDocument(str(tpl))
    n = min(len(dp), len(dt), 4)

    pages = [page_arg] if page_arg is not None else list(range(n))
    best = None
    for i in pages:
        a, b = measure(dp[i]), measure(dt[i])
        if None in (a["left"], b["left"]):
            continue
        same_cols = a["cols"] == b["cols"]
        delta = abs(a["left"] - b["left"]) + abs(a["right"] - b["right"])
        score = (0 if same_cols else 1, delta)
        if best is None or score < best[0]:
            best = (score, i, a, b)
    if best is None:
        print("没有可比页（PDF 无文字层？）")
        return 2
    _score, idx, a, b = best

    rows = [
        ("左文字边缘(pt)", b["left"], a["left"], abs(a["left"] - b["left"]) <= 3),
        ("右文字边缘(pt)", b["right"], a["right"], abs(a["right"] - b["right"]) <= 5),
        ("分栏数", b["cols"], a["cols"], a["cols"] == b["cols"]),
    ]
    if a["cols"] == 2 and b["cols"] == 2 and a["advance"] and b["advance"]:
        rows.append(("栏推进占版心比例", b["advance"], a["advance"],
                     abs(a["advance"] - b["advance"]) <= 0.03))
    rule_ok = ((a["rule"] is None and b["rule"] is None)
               or (a["rule"] is not None and b["rule"] is not None
                   and abs(a["rule"] - b["rule"]) <= 3))
    rows.append(("页眉横线距页顶(pt)", b["rule"], a["rule"], rule_ok))

    print(f"产物: {prod.name}  第 {idx + 1} 页  {a['page']}")
    print(f"模板: {tpl.name}  第 {idx + 1} 页  {b['page']}\n")
    w = max(len(r[0]) for r in rows)
    for name, exp, act, ok in rows:
        flag = "PASS" if ok else "FAIL"
        print(f"  [{flag}] {name:<{w}}  模板={exp}  产物={act}  差={_diff(exp, act)}")
    fails = [r for r in rows if not r[3]]
    print(f"\n{len(rows) - len(fails)}/{len(rows)} 通过")
    return 0 if not fails else 1


def _diff(exp, act):
    if isinstance(exp, (int, float)) and isinstance(act, (int, float)):
        return round(act - exp, 1)
    return "—"


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv))
