"""判定正文池污染 dump——EZI-0060 定性工具。

EZI-0055 A1 实证：判定层正文取样 `layout_fidelity.document_paragraphs` 用
`body.iter(w:p)` **下潜进 w:txbxContent**（文本框内段落当正文取样），且
`body_paragraphs` **无封面区排除**——英语笔译模板的期望 10.5pt 即由污染池产出
（465 段中 304 段文本框说明文 + 34 段封面锚号残行），引擎无罪被误判 FAIL。

本工具**只读不改**：对语料逐对量化污染面——

- 判定正文池 n / 文本框段数（含占比）/ 封面区段数（复用 lint 侧
  `spec.decompiler.find_cover_end` + `ir.analyzer.analyze_document` 的 IR 口径，
  IR 不含文本框段 → 非文本框段按序对齐 IR 索引）；
- 主字号 / 首行缩进 / 行距 三键的「污染前 vs 排除 textbox+封面后」众数对比
  （众数复用 `layout_fidelity._mode`，期望可用性复用 `layout_fidelity._template_mode`）；
- 选取判据**同源复用** `layout_fidelity` 的谓词函数（_has_text / _TOC_STYLE /
  _is_manual_toc_entry / _manual_toc_titles / _CAPTION_STYLE），并逐文档断言
  选取数 == `body_text_paragraphs`（平价护栏：上游改口径，这里立刻红）。

用法::

    <venv>/python scripts/judge_body_pool_dump.py --list \
        --manifest docs/corpus/manifest50-clean.json \
        [--manifest docs/corpus/manifest-holdout.json] \
        [--report docs/corpus/reports/judge-sampling-pollution-2026-11-20.md]

    <venv>/python scripts/judge_body_pool_dump.py --case <案例名前缀> --manifest docs/corpus/manifest50-clean.json

退出码：0=正常；2=案例不存在/文档读不出来。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from earlyz.ir.analyzer import analyze_document  # noqa: E402
from earlyz.spec.decompiler import find_cover_end  # noqa: E402
from earlyz.validation import layout_fidelity as lf  # noqa: E402
from earlyz.validation.layout_fidelity import (  # noqa: E402
    W,
    _inside_table,
    body_text_paragraphs,
)
from earlyz.validation.corpus_scoring import load_manifest  # noqa: E402


def _in_txbx(p) -> bool:
    return any(a.tag == f"{W}txbxContent" for a in p.iterancestors())


def _raw_paras(doc) -> list[tuple[Any, dict]]:
    """修复前语义的段落清单（保留元素引用）：body.iter 全量（含文本框段），
    只排表格内段——与修复前 document_paragraphs 逐字同口径，供测量排除量用。"""
    styles = lf._Styles(doc["styles"])
    body = doc["document"].find(W + "body")
    if body is None:
        return []
    out = []
    for p in body.iter(W + "p"):
        if _inside_table(p):
            continue
        out.append((p, lf.effective_props(p, styles)))
    return out


def _pool_with_zones(paras, cover_end: int):
    """**修复后语义**的判定正文池（EZI-0061：textbox/封面区段排除），保留元素引用。

    谓词全部同源复用 layout_fidelity；返回 (pool, excluded)：pool 每项 =
    (zone, props)、excluded = {"txbx": n, "cover": n}（被修复排除的段——非零
    即修复在生效；官方池再出现 txbx/cover 段只会经由平价断言红出来）。
    """
    toc_titles = lf._manual_toc_titles(paras)
    ir_idx = -1
    pool: list[tuple[str, dict]] = []
    excluded = {"txbx": 0, "cover": 0}
    for p, props in paras:
        if _inside_table(p):
            continue
        if _in_txbx(p):
            excluded["txbx"] += 1
            continue                 # 修复语义 1：文本框段不进正文池
        ir_idx += 1
        if ir_idx < cover_end:
            excluded["cover"] += 1
            continue                 # 修复语义 2：封面区段不进正文池
        # —— body_paragraphs 官方判据（同源函数，逐条复用）——
        if props["outline_lvl"] is not None:
            continue
        if lf._TOC_STYLE.match(props["style_id"] or ""):
            continue
        if not lf._has_text(p):
            continue
        text = lf.flow_text(p)
        if lf._is_manual_toc_entry(p, text):
            continue
        if toc_titles and text in toc_titles:
            continue
        # 口径对齐 body_text_paragraphs(exclude_form_labels=False)——判定字号项
        # 就是这套（含表单标签）；行距/缩进项的 exclude_form_labels=True 差异在
        # 报告解读时说明，不在这层复刻。
        if lf._CAPTION_STYLE.match(props["style_id"] or ""):
            continue
        pool.append(("main", props))
    return pool, excluded


def _raw_pool(paras):
    """**修复前语义**参照池（不含 textbox/封面排除）：只用于「污染前」众数对照，
    展示修复排除了什么；不参与平价断言。"""
    toc_titles = lf._manual_toc_titles(paras)
    pool: list[dict] = []
    for p, props in paras:
        if _inside_table(p):
            continue
        if props["outline_lvl"] is not None:
            continue
        if lf._TOC_STYLE.match(props["style_id"] or ""):
            continue
        if not lf._has_text(p):
            continue
        text = lf.flow_text(p)
        if lf._is_manual_toc_entry(p, text):
            continue
        if toc_titles and text in toc_titles:
            continue
        if lf._CAPTION_STYLE.match(props["style_id"] or ""):
            continue
        pool.append(props)
    return pool


def _key_modes(pool_props, raw_props):
    """三键的「修复前（raw 参照）vs 修复后（官方池）」众数对比。"""
    def modes(props_list):
        out = {}
        for key in ("sz", "first_line", "line"):
            vals = [pr.get(key) for pr in props_list if pr.get(key) is not None]
            out[key] = lf._mode(vals) if vals else (None, 0, 0)
        return out

    return modes(raw_props), modes(pool_props)


def dump_case(name: str, template: Path) -> dict | None:
    doc = lf._load_docx(str(template))
    if doc is None:
        return None
    # 测量面用修复前语义的 raw 清单（元素可见才能数排除量）；判定面（平价目标）
    # 用官方 document_paragraphs（已净化）。
    paras = _raw_paras(doc)
    ir = analyze_document(str(template))
    cover_end = find_cover_end(ir)
    pool, excluded = _pool_with_zones(paras, cover_end)
    # 平价护栏（硬断言）：与官方 body_text_paragraphs(document_paragraphs(doc),
    # exclude_form_labels=False) 数目必须一致——上游改判据这里立刻红，
    # 不许静默漂移成第二套实现。
    official = body_text_paragraphs(
        lf.document_paragraphs(doc), exclude_form_labels=False)
    if len(pool) != len(official):
        raise AssertionError(
            f"取样平价被打破：dump 池 {len(pool)} != 官方 {len(official)}"
            f"（layout_fidelity 判据已改？本工具须同步）")
    raw = _raw_pool(paras)
    m_raw, m_fix = _key_modes([pr for _z, pr in pool], raw)
    sz_usable_fix = lf._template_mode([pr for _z, pr in pool], "sz")
    sz_usable_raw = lf._template_mode(raw, "sz")
    return {
        "name": name,
        "total": len(paras),
        "cover_end": cover_end,
        "pool_n": len(pool),
        "official_n": len(official),
        "txbx_n": excluded["txbx"],
        "cover_n": excluded["cover"],
        "modes": {"raw": m_raw, "fixed": m_fix},
        "sz_usable": {"raw": sz_usable_raw.get("usable"),
                      "fixed": sz_usable_fix.get("usable")},
        "pool": pool,
    }


def _fmt_mode(m):
    val, n, tot = m
    return f"{val}×{n}/{tot}" if tot else "—"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="判定正文池污染 dump（EZI-0060）")
    ap.add_argument("--case", help="单案例深挖（名称前缀匹配）")
    ap.add_argument("--list", action="store_true", help="全量清单模式")
    ap.add_argument("--manifest", action="append", default=[],
                    help="语料 manifest，可多次（默认 clean43+holdout）")
    ap.add_argument("--report", help="把全量结果写成 markdown 报告（默认只打印）")
    args = ap.parse_args(argv)

    manifests = args.manifest or [
        str(ROOT / "docs/corpus/manifest50-clean.json"),
        str(ROOT / "docs/corpus/manifest-holdout.json"),
    ]
    cases = []
    for m in manifests:
        p = Path(m)
        if not p.is_file():
            print(f"manifest 不存在：{m}", file=sys.stderr)
            return 2
        cases.extend(load_manifest(p))

    if args.case:
        hits = [c for c in cases if c.name.startswith(args.case)]
        if not hits:
            print(f"案例不存在：{args.case}", file=sys.stderr)
            return 2
        for c in hits:
            d = dump_case(c.name, Path(str(c.template)))
            if d is None:
                print(f"读不出模板：{c.name}", file=sys.stderr)
                return 2
            print("=" * 60)
            print(f"案例：{d['name']}")
            print(f"document_paragraphs={d['total']}  cover_end(IR)={d['cover_end']}")
            print(f"判定正文池 n={d['pool_n']}（官方 {d['official_n']}）"
                  f"  文本框={d['txbx_n']}  封面区={d['cover_n']}")
            for key in ("sz", "first_line", "line"):
                pol = _fmt_mode(d["modes"]["raw"][key])
                cln = _fmt_mode(d["modes"]["fixed"][key])
                flag = "  ← 翻转" if pol.split("×")[0] != cln.split("×")[0] else ""
                print(f"  {key:>12}: 污染 {pol} | 净化 {cln}{flag}")
            print(f"  sz 期望可用性: 修复前(raw)={d['sz_usable']['raw']}"
                  f" 修复后={d['sz_usable']['fixed']}")
        return 0

    if not args.list:
        print("用 --list 或 --case", file=sys.stderr)
        return 2

    rows = []
    txbx_pairs = clean_flips = cover_pairs = 0
    for c in cases:
        d = dump_case(c.name, Path(str(c.template)))
        if d is None:
            rows.append((c.name, "READ-FAIL", "", "", "", ""))
            continue
        szp = d["modes"]["raw"]["sz"]
        szc = d["modes"]["fixed"]["sz"]
        flip = (szp[0] != szc[0] or
                d["modes"]["raw"]["first_line"][0] != d["modes"]["fixed"]["first_line"][0] or
                d["modes"]["raw"]["line"][0] != d["modes"]["fixed"]["line"][0])
        if d["txbx_n"]:
            txbx_pairs += 1
        if d["cover_n"]:
            cover_pairs += 1
        if flip:
            clean_flips += 1
        rows.append((c.name, str(d["pool_n"]), str(d["txbx_n"]), str(d["cover_n"]),
                     _fmt_mode(szp), _fmt_mode(szc) + ("  ←" if flip else "")))

    print(f"总计 {len(rows)} 对：修复排除文本框段 {txbx_pairs} 对 / 排除封面区段 {cover_pairs} 对 / "
          f"三键众数被修复改变 {clean_flips} 对")
    print(f"{'案例':<44} {'池':>5} {'txbx':>5} {'封面':>4}  污染sz / 净化sz")
    for r in rows:
        print(f"{r[0][:44]:<44} {r[1]:>5} {r[2]:>5} {r[3]:>4}  {r[4]} / {r[5]}")

    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        with rp.open("w", encoding="utf-8") as f:
            f.write("# 判定正文池污染 dump（EZI-0060 A1）\n\n")
            f.write(f"共 {len(rows)} 对：文本框入池 {txbx_pairs} / 封面区入池 "
                    f"{cover_pairs} / 三键任一众数翻转 {clean_flips}。\n\n")
            f.write("| 案例 | 池n | 文本框 | 封面区 | 污染主字号 | 净化主字号 |\n")
            f.write("| --- | --- | --- | --- | --- | --- |\n")
            for r in rows:
                f.write(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} |\n")
        print(f"报告：{rp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
