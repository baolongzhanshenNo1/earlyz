"""CLI：目录验收（F9 更新域之后仍正确）。实现见 earlyz.validation.toc_after_update。

用法：
    python scripts/verify_toc_after_update.py <docx> [--json out.json]
    python scripts/verify_toc_after_update.py --batch <list.jsonl> [--json out.json]
        list.jsonl 每行至少含 {"output": "<docx 路径>"}
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from earlyz.validation.toc_after_update import verify  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", nargs="?")
    ap.add_argument("--batch", help="jsonl，每行含 output 字段")
    ap.add_argument("--json", help="结果落盘路径")
    args = ap.parse_args()

    if args.batch:
        rows = [json.loads(l) for l in Path(args.batch).read_text(encoding="utf-8").splitlines() if l.strip()]
        results = []
        for i, r in enumerate(rows, 1):
            p = Path(r.get("output") or "")
            if not p.exists():
                continue
            out = verify(p)
            out["source"] = r.get("source")
            results.append(out)
            mark = "SKIP" if out.get("skipped") else ("OK  " if out.get("ok") else "FAIL")
            print(f"[{i}/{len(rows)}] {mark} {out.get('file', '')[:56]}", flush=True)
        if args.json:
            Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        checked = [r for r in results if not r.get("skipped")]
        bad = [r for r in checked if not r.get("ok")]
        print(f"\n含目录 {len(checked)} | 通过 {len(checked) - len(bad)} | 失败 {len(bad)}")
        for r in bad:
            fails = [k for k, v in (r.get("checks") or {}).items() if v.get("ok") is False]
            print(f"  - {Path(str(r.get('source') or r['file'])).name[:40]} → {fails}")
        return

    if not args.docx:
        ap.error("需要 docx 或 --batch")
    res = verify(Path(args.docx))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
