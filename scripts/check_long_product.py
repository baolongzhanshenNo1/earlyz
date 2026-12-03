"""长文产物结构验收（2026-10-17）。

检查跨页表格、分栏、图片、公式、参考文献这些「只有长文才会暴露」的链路：

  env -u PYTHONPATH .venv/Scripts/python.exe scripts/check_long_product.py \
      <产物.docx> <产物.render.pdf> --cols 2 --tables 2 --images 2 --refs 20 --min-pages 3

退出码 0 = 全 PASS。
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _root(docx: Path):
    from lxml import etree
    return etree.fromstring(zipfile.ZipFile(docx).read("word/document.xml"))


def _paras(root):
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p")]


def check(docx: Path, pdf: Path | None, want: dict) -> list[tuple[str, str, bool]]:
    root = _root(docx)
    rows: list[tuple[str, str, bool]] = []

    tables = list(root.iter(f"{W}tbl"))
    rows.append(("表格数", f"{len(tables)}（期望 ≥{want['tables']}）",
                 len(tables) >= want["tables"]))

    hdr = sum(1 for tr in root.iter(f"{W}tr") if tr.find(f"{W}trPr/{W}tblHeader") is not None)
    rows.append(("跨页表头（tblHeader）", f"{hdr} 行", hdr >= 1))

    trs = list(root.iter(f"{W}tr"))
    cant = sum(1 for tr in trs if tr.find(f"{W}trPr/{W}cantSplit") is not None)
    rows.append(("行内不切（cantSplit）", f"{cant}/{len(trs)} 行",
                 bool(trs) and cant == len(trs)))

    cols = 1
    for sp in root.iter(f"{W}sectPr"):
        c = sp.find(f"{W}cols")
        if c is not None:
            cols = max(cols, int(c.get(f"{W}num") or 1))
    rows.append(("分栏数", f"{cols}（期望 {want['cols']}）", cols == want["cols"]))

    drawings = len(list(root.iter(
        "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}inline")))
    rows.append(("图片", f"{drawings}（期望 ≥{want['images']}）", drawings >= want["images"]))

    objects = len(list(root.iter("{urn:schemas-microsoft-com:vml}shape")))
    rows.append(("公式对象（v:shape）", f"{objects}（期望 ≥1）", objects >= 1))

    paras = _paras(root)
    refs = sum(1 for t in paras if re.match(r"^\s*\[\d+\]", t))
    rows.append(("参考文献条目", f"{refs}（期望 ≥{want['refs']}）", refs >= want["refs"]))

    if pdf and pdf.exists():
        import pypdfium2 as pdfium
        pages = len(pdfium.PdfDocument(str(pdf)))
        rows.append(("渲染页数", f"{pages}（期望 ≥{want['min_pages']}）", pages >= want["min_pages"]))
    return rows


def main(argv) -> int:
    docx = Path(argv[1])
    pdf = Path(argv[2]) if len(argv) > 2 and not argv[2].startswith("--") else None
    def opt(name, default):
        return int(argv[argv.index(name) + 1]) if name in argv else default
    want = {"cols": opt("--cols", 2), "tables": opt("--tables", 1),
            "images": opt("--images", 0), "refs": opt("--refs", 0),
            "min_pages": opt("--min-pages", 1)}
    rows = check(docx, pdf, want)
    w = max(len(r[0]) for r in rows)
    for name, val, ok in rows:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<{w}}  {val}")
    fails = [r for r in rows if not r[2]]
    print(f"\n{len(rows) - len(fails)}/{len(rows)} 通过  ({docx.name})")
    return 0 if not fails else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv))
