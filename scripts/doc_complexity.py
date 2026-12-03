"""文档复杂度画像：量化一份 docx 到底"难"在哪里，用来判断测试文档是否合格。

输出维度（对应真实排版会遇到的坑）：
  结构  sections / 分栏 / 标题层级 / 段落数
  表格  数量 / 合并单元格 / 竖排 / 嵌套 / 跨页表头 / 浮动表
  图    inline / anchor / VML·OLE / 媒体格式
  公式  OMML / OLE / 上下标
  域    TOC / REF / PAGE / SEQ / 其他
  页面  页眉页脚部件数 / 奇偶页 / 首页不同 / 脚注尾注
  语义  书签 / 交叉引用 / 批注 / 修订 / 编号列表
  文本  字符数 / 中文占比 / 长英文串

用法：python doc_complexity.py <docx> [<docx> ...]
"""
from __future__ import annotations

import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
V = "{urn:schemas-microsoft-com:vml}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

CJK = re.compile(r"[\u4e00-\u9fff]")
LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_\-/\.]{20,}")


def _read(z: zipfile.ZipFile, name: str):
    try:
        return etree.fromstring(z.read(name))
    except Exception:  # noqa: BLE001
        return None


def profile(path: str | Path) -> dict:
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        root = _read(z, "word/document.xml")
        styles = _read(z, "word/styles.xml")
        fn = _read(z, "word/footnotes.xml")
        en = _read(z, "word/endnotes.xml")
        settings = _read(z, "word/settings.xml")
        doc_rels = z.read("word/_rels/document.xml.rels").decode("utf-8", "ignore") \
            if "word/_rels/document.xml.rels" in names else ""
        media = [n for n in names if n.startswith("word/media/")]
        embeddings = [n for n in names if n.startswith("word/embeddings/")]

    if root is None:
        return {"file": path.name, "error": "no document.xml"}

    # ── 结构
    sects = list(root.iter(f"{W}sectPr"))
    col_nums = []
    for sp in sects:
        c = sp.find(f"{W}cols")
        try:
            col_nums.append(max(1, int(c.get(f"{W}num") or 1)) if c is not None else 1)
        except (TypeError, ValueError):
            col_nums.append(1)

    paras = list(root.iter(f"{W}p"))
    levels = Counter()
    for p in paras:
        ppr = p.find(f"{W}pPr")
        lvl = None
        if ppr is not None:
            ol = ppr.find(f"{W}outlineLvl")
            if ol is not None:
                lvl = ol.get(f"{W}val")
            st = ppr.find(f"{W}pStyle")
            if st is not None and st.get(f"{W}val"):
                v = st.get(f"{W}val")
                if v.lower().startswith("heading") or v.startswith("标题"):
                    lvl = v[-1]
        if lvl is not None:
            levels[str(lvl)] += 1

    # ── 表格
    tables = list(root.iter(f"{W}tbl"))
    merged = sum(1 for e in root.iter() if etree.QName(e).localname in ("gridSpan", "vMerge"))
    vertical = sum(1 for e in root.iter(f"{W}textDirection"))
    nested = sum(1 for tc in root.iter(f"{W}tc") if tc.find(f".//{W}tbl") is not None)
    repeat_header = sum(1 for tr in root.iter(f"{W}trPr") if tr.find(f"{W}tblHeader") is not None)
    floating = sum(1 for e in root.iter(f"{W}tblpPr"))

    # ── 图 / 对象
    inline = len(list(root.iter(f"{WP}inline")))
    anchor = len(list(root.iter(f"{WP}anchor")))
    vml_shapes = len(list(root.iter(f"{V}shape")))
    objects = len(list(root.iter(f"{W}object")))
    pictures = len(list(root.iter(f"{W}pict")))
    canvas = len(list(root.iter(f"{A}graphicFrame")))
    ext_counter = Counter(Path(m).suffix.lower().lstrip(".") for m in media)

    # ── 公式 / 上下标
    omath = len(list(root.iter(f"{M}oMath")))
    sup = sub = 0
    for r in root.iter(f"{W}r"):
        va = r.find(f"{W}rPr/{W}vertAlign")
        if va is None:
            continue
        sup += va.get(f"{W}val") == "superscript"
        sub += va.get(f"{W}val") == "subscript"

    # ── 域
    fields = Counter()
    for it in root.iter(f"{W}instrText"):
        t = (it.text or "").strip().upper()
        if t.startswith("TOC"):
            fields["TOC"] += 1
        elif t.startswith("REF"):
            fields["REF"] += 1
        elif t.startswith("PAGE"):
            fields["PAGE"] += 1
        elif t.startswith("SEQ"):
            fields["SEQ"] += 1
        elif t:
            fields["OTHER"] += 1
    for fs in root.iter(f"{W}fldSimple"):
        instr = (fs.get(f"{W}instr") or "").upper()
        if instr.startswith("TOC"):
            fields["TOC"] += 1
        elif instr.startswith("REF"):
            fields["REF"] += 1
        elif instr.startswith("PAGE"):
            fields["PAGE"] += 1

    # ── 页面部件
    hf_parts = [n for n in names if re.match(r"word/(header|footer)\d*\.xml", n)]
    even_odd = settings is not None and settings.find(f"{W}evenAndOddHeaders") is not None
    title_pg = sum(1 for sp in sects if sp.find(f"{W}titlePg") is not None)

    def _notes(el) -> int:
        if el is None:
            return 0
        return sum(1 for n in el.iter(f"{W}footnote")
                   if (n.get(f"{W}type") or "") == "" and (n.get(f"{W}id") or "0") != "0")

    footnotes = _notes(fn)
    endnotes = _notes(en)

    # ── 语义
    bookmarks = len(list(root.iter(f"{W}bookmarkStart")))
    comments = len(list(root.iter(f"{W}commentReference")))
    ins = len(list(root.iter(f"{W}ins")))
    dele = len(list(root.iter(f"{W}del")))
    lists = len(list(root.iter(f"{W}numPr")))
    breaks = len(list(root.iter(f"{W}br")))
    hyperlinks = len(list(root.iter(f"{W}hyperlink")))

    # ── 文本
    text = "".join(t.text or "" for t in root.iter(f"{W}t"))
    cjk_chars = len(CJK.findall(text))
    latin_long = len(LATIN_TOKEN.findall(text))

    stats = {
        "sections": len(sects),
        "max_cols": max(col_nums) if col_nums else 1,
        "paragraphs": len(paras),
        "heading_levels": dict(levels),
        "tables": len(tables),
        "merged_cells": merged,
        "vertical_text_cells": vertical,
        "nested_tables": nested,
        "repeat_header_rows": repeat_header,
        "floating_tables": floating,
        "images_inline": inline,
        "images_anchor": anchor,
        "vml_shapes": vml_shapes,
        "ole_objects": objects,
        "pict_objects": pictures,
        "graphic_frames": canvas,
        "media_by_ext": dict(ext_counter),
        "media_files": len(media),
        "embeddings": len(embeddings),
        "omml_equations": omath,
        "superscripts": sup,
        "subscripts": sub,
        "fields": dict(fields),
        "header_footer_parts": len(hf_parts),
        "even_and_odd": bool(even_odd),
        "title_page_sections": title_pg,
        "footnotes": footnotes,
        "endnotes": endnotes,
        "bookmarks": bookmarks,
        "cross_refs": fields.get("REF", 0),
        "comments": comments,
        "revisions_ins": ins,
        "revisions_del": dele,
        "list_items": lists,
        "line_breaks": breaks,
        "hyperlinks": hyperlinks,
        "chars": len(text),
        "cjk_ratio": round(cjk_chars / max(1, len(text)), 3),
        "long_latin_tokens": latin_long,
    }

    # ── 复杂度评分（0–100）：每维饱和计分，突出"没覆盖到的能力"
    def score(cond, points):
        return points if cond else 0

    s = 0
    s += score(stats["sections"] >= 3, 6) + score(stats["sections"] >= 8, 4)
    s += score(stats["max_cols"] >= 2, 8)
    s += score(stats["tables"] >= 3, 6) + score(stats["merged_cells"] >= 5, 6)
    s += score(stats["vertical_text_cells"] > 0, 5)
    s += score(stats["nested_tables"] > 0, 5)
    s += score(stats["repeat_header_rows"] > 0, 3)
    s += score(stats["images_inline"] >= 3, 5) + score(stats["images_anchor"] > 0, 5)
    s += score(stats["vml_shapes"] > 0 or stats["ole_objects"] > 0, 8)
    s += score(stats["media_files"] >= 3, 4)
    s += score(stats["omml_equations"] > 0, 6)
    s += score(stats["superscripts"] > 0, 4)
    s += score(stats["fields"].get("TOC", 0) > 0, 6)
    s += score(stats["cross_refs"] > 0, 5)
    s += score(stats["header_footer_parts"] >= 4, 5)
    s += score(stats["even_and_odd"], 3)
    s += score(stats["title_page_sections"] > 0, 3)
    s += score(stats["footnotes"] > 0, 4)
    s += score(stats["comments"] > 0, 3)
    s += score(stats["revisions_ins"] + stats["revisions_del"] > 0, 3)
    s += score(stats["list_items"] >= 5, 4)
    s += score(stats["long_latin_tokens"] > 0, 3)

    stats["complexity_score"] = min(100, s)
    stats["file"] = path.name
    stats["size_kb"] = round(path.stat().st_size / 1024)
    return stats


def main(argv: list[str]) -> None:
    rows = []
    for p in argv:
        try:
            rows.append(profile(p))
        except Exception as exc:  # noqa: BLE001
            rows.append({"file": Path(p).name, "error": f"{type(exc).__name__}: {exc}"})
    print(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
