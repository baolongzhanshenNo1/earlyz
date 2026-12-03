"""PDF 逐页几何对账（2026-10-17）：页边距 / 栏宽比例 / 页眉横线位置。

用法：
  env -u PYTHONPATH .venv/Scripts/python.exe scripts/check_pdf_geometry.py <产物.pdf> <模板.docx> [页码(0-based)]

口径：
- 页边距：正文区字符框的左/右/上界 ↔ 模板 sectPr/pgMar（twips÷20 = pt），容差 6pt；
- 栏宽：按字符 x0 聚类；两栏时比较「实测栏宽 ÷ 版心宽」↔「模板计算值」，容差 0.04；
- 页眉横线：渲染位图后找页眉区最暗的整行，仅报告（模板页眉横线位置需模板 PDF 才能对账）。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
TW = 20.0  # 1pt = 20 twips


def _sect(tpl: Path) -> dict:
    root = etree.fromstring(zipfile.ZipFile(tpl).read("word/document.xml"))
    sp = root.find(f"{W}body").find(f"{W}sectPr")
    out = {}
    if sp is None:
        return out
    mar = sp.find(f"{W}pgMar")
    if mar is not None:
        out["mar"] = {k: float(mar.get(f"{W}{k}") or 0) / TW
                      for k in ("top", "right", "bottom", "left", "header", "footer")}
    cols = sp.find(f"{W}cols")
    if cols is not None:
        out["cols"] = {"num": int(cols.get(f"{W}num") or 1),
                       "space": float(cols.get(f"{W}space") or 0) / TW}
    else:
        out["cols"] = {"num": 1, "space": 0.0}
    # 分栏也可能定义在正文节的 pPr/sectPr（body 级只是最后一节）→ 取最大的 num
    for spx in root.iter(f"{W}sectPr"):
        c = spx.find(f"{W}cols")
        if c is not None:
            num = int(c.get(f"{W}num") or 1)
            if num > out["cols"]["num"]:
                out["cols"] = {"num": num,
                               "space": float(c.get(f"{W}space") or 0) / TW}
    return out


def _char_boxes(page):
    tp = page.get_textpage()
    boxes = []
    for i in range(tp.count_chars()):
        ch = tp.get_text_range(i, 1)
        if not ch or ch.strip() == "":
            continue
        l, b, r, t = tp.get_charbox(i)
        boxes.append((l, b, r, t, ch))
    return boxes


def _cluster(vals, gap=20.0):
    vals = sorted(vals)
    groups, cur = [], [vals[0]] if vals else []
    for v in vals[1:]:
        if v - cur[-1] > gap:
            groups.append(cur)
            cur = [v]
        else:
            cur.append(v)
    if cur:
        groups.append(cur)
    return groups


def _header_rule_y(pdf_page, header_bottom_pt: float) -> float | None:
    """在页眉区找最暗的一整行（横线），返回距页顶的 pt。"""
    try:
        import numpy as np
    except Exception:
        return None
    scale = 2.0
    bmp = pdf_page.render(scale=scale)
    arr = np.asarray(bmp.to_numpy(), dtype="uint8")  # H,W,4 (BGRA)
    if arr.size == 0:
        return None
    gray = arr[..., :3].mean(axis=2)
    h_pt = arr.shape[0] / scale
    limit = min(int(header_bottom_pt * scale), arr.shape[0])
    best_y, best = None, 1e9
    for y in range(0, limit):
        row = gray[y]
        dark = (row < 160).sum()
        if dark > arr.shape[1] * 0.5 and row.mean() < best:
            best, best_y = row.mean(), y
    return None if best_y is None else round(best_y / scale, 1)


def main(argv):
    pdf_path, tpl = Path(argv[1]), Path(argv[2])
    page_no = int(argv[3]) if len(argv) > 3 else 0
    import pypdfium2 as pdfium

    tplv = _sect(tpl)
    mar = tplv.get("mar") or {}
    doc = pdfium.PdfDocument(str(pdf_path))
    page = doc[page_no]
    pw, ph = page.get_width(), page.get_height()
    boxes = _char_boxes(page)

    body = [b for b in boxes
            if -1 <= b[0] and b[2] <= pw + 1 and b[1] > 0 and b[3] < ph]
    if not body:
        body = boxes
    xs0 = sorted(b[0] for b in body)
    xs1 = sorted(b[2] for b in body)

    def _q(arr, f):
        return arr[min(len(arr) - 1, max(0, int(len(arr) * f)))]

    left_edge = _q(xs0, 0.02)
    right_edge = _q(xs1, 0.98)
    top_edge = ph - max(b[3] for b in body)

    exp_left = mar.get("left", 0)
    exp_right = pw - mar.get("right", 0)

    rows = []
    rows.append(("左边距(pt)", exp_left, round(left_edge, 1), abs(left_edge - exp_left) <= 6))
    rows.append(("右边距(pt)", exp_right, round(right_edge, 1), abs(right_edge - exp_right) <= 8))
    rows.append(("首行上边距(pt)", mar.get("top", 0), round(top_edge, 1),
                 top_edge >= mar.get("top", 0) - 6))

    # 栏宽：只统计左半/右半的起始 x（避开居中标题）
    xs = [b[0] for b in body if b[0] < pw * 0.95]
    groups = _cluster(xs, gap=18.0)
    groups = [g for g in groups if len(g) >= 5]
    cols_measured = len(groups)
    exp_cols = (tplv.get("cols") or {}).get("num", 1)
    rows.append(("分栏数", exp_cols, cols_measured, cols_measured == exp_cols))

    if cols_measured == 2 and exp_cols == 2:
        text_w = pw - mar.get("left", 0) - mar.get("right", 0)
        gap = groups[1][0] - groups[0][0]
        space_exp = (tplv.get("cols") or {}).get("space", 0)
        col_w_exp = (text_w - space_exp) / 2
        ratio_exp = round((col_w_exp + space_exp) / text_w, 3)   # 栏推进 = 栏宽 + 栏距
        ratio_act = round(gap / text_w, 3)
        rows.append(("栏宽占版心比例", ratio_exp, ratio_act, abs(ratio_act - ratio_exp) <= 0.04))

    rule_y = _header_rule_y(page, mar.get("header", 0) + 20)
    rows.append(("页眉横线距页顶(pt)", "—", rule_y if rule_y is not None else "未检出", True))

    print(f"PDF: {pdf_path.name}  (第 {page_no + 1} 页, {pw:.0f}×{ph:.0f}pt)")
    print(f"模板: {tpl.name}\n")
    print("（参考测量：绝对坐标未做渲染器校准，仅用于发现明显偏差，不作 PASS/FAIL 判定）\n")
    w = max(len(r[0]) for r in rows)
    for name, exp, act, ok in rows:
        flag = "OK" if ok else "偏差"
        print(f"  [{flag}] {name:<{w}}  模板={exp}  实测={act}")
    fails = [r for r in rows if not r[3]]
    print(f"\n{len(rows) - len(fails)}/{len(rows)} 与模板一致")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv))
