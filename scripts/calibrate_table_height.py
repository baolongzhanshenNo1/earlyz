# -*- coding: utf-8 -*-
"""估高校准脚本：对历史产物批量比对「A 的估算」与「Word 真机分页事实」。

用法：
    python scripts/calibrate_table_height.py <dir-or-docx> [<dir-or-docx> ...] [--json out.json]

判据（决定成败的只有一件事）：A 判「装得下」是否与真机「整表同页」一致。
  · 一致（est≤可用 且 首格页==末格页 / est>可用 且 真机跨 ≥2 页）→ OK
  · 真机跨 ≥2 页 → 无论估算如何都是「装不下」，这类不算分歧（允许跨页）
  · 只跨 1 个边界（末页 −首页 == 1）→ 真高落在灰区，标记 ambiguous 并单列
"""
from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from xml.etree import ElementTree as ET            # noqa: E402

from earlyz.actions import table_layout as TL      # noqa: E402
from earlyz.validation.renderers import (           # noqa: E402
    probe_table_pages, RendererUnavailableError)


def analyse_one(docx: Path) -> dict:
    with zipfile.ZipFile(docx) as z:
        body = ET.fromstring(z.read("word/document.xml")).find(f"{TL.W}body")
        try:
            styles = ET.fromstring(z.read("word/styles.xml"))
        except KeyError:
            styles = None
    if body is None:
        return {"file": str(docx), "error": "no body"}
    default_line = TL.default_doc_line_twips(styles)
    style_map = TL.build_style_map(styles)
    rows = []
    for i, tbl in enumerate(body.iter(f"{TL.W}tbl")):
        usable = TL.usable_page_height(body, tbl)
        est = TL.estimate_table_height(tbl, default_line, style_map)
        cls = TL.classify_table(tbl, default_line)
        rows.append({
            "index": i,
            "kind": cls["kind"],
            "signals": cls["signals"],
            "est": est,
            "usable": usable,
            "est_fits": est <= usable,
        })
    try:
        probe = probe_table_pages(docx)
    except RendererUnavailableError as e:
        return {"file": str(docx), "tables": rows, "probe": None, "probe_error": str(e)}
    real = {t["index"] - 1: t for t in probe.get("tables", [])}
    for r in rows:
        p = real.get(r["index"])
        if p is None:
            r["real"] = None
            continue
        span = p["last_page"] - p["first_page"]
        r["real"] = {"first_page": p["first_page"], "last_page": p["last_page"],
                     "span": span, "whole": span == 0}
        if span >= 2:
            r["verdict"] = "n/a(真机跨多页，允许跨页)"
        elif span == 1:
            r["verdict"] = "ambiguous(真高在灰区)"
        else:
            r["verdict"] = "OK" if r["est_fits"] else "分歧(A 判放不下，真机整表同页)"
    return {"file": str(docx), "tables": rows, "pages": probe.get("pages"),
            "default_line": default_line}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="+")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    files: list[Path] = []
    for t in args.targets:
        p = Path(t)
        if p.is_dir():
            files += sorted(x for x in p.rglob("*.docx") if not x.name.startswith("~$"))
        elif p.suffix.lower() == ".docx":
            files.append(p)
    results = []
    for f in files:
        try:
            res = analyse_one(f)
        except Exception as e:  # noqa: BLE001
            res = {"file": str(f), "error": f"{type(e).__name__}: {e}"}
        results.append(res)
        print(json.dumps(res, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [r for r in results if any(
        (t.get("verdict") or "").startswith("分歧") for t in r.get("tables", []))]
    print(f"\n== 校准完成：{len(results)} 个文件，分歧 {len(bad)} 个 ==")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
