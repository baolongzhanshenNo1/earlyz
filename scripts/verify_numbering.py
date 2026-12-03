"""标题编号验收 CLI（2026-11-08）。

用法：
  python scripts/verify_numbering.py <docx> [--json out.json]
  python scripts/verify_numbering.py --batch <jsonl> [--json out.json]

判据见 earlyz/validation/numbering_integrity.py：
  A styles→numbering 引用闭合；B 标题不重复编号；C 标题无 1cm 以上左缩进。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from earlyz.validation.numbering_integrity import verify  # noqa: E402


def main() -> int:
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
            print(f"[{i}/{len(rows)}] {'OK  ' if out.get('ok') else 'FAIL'} {p.name[:60]}", flush=True)
        if args.json:
            Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        bad = [x for x in results if not x.get("ok")]
        print(f"\n合计 {len(results)} | 通过 {len(results) - len(bad)} | 失败 {len(bad)}")
        for x in bad:
            chk = x.get("checks") or {}
            print(f"  - {Path(str(x.get('source') or x['file'])).name[:40]} → "
                  f"闭合={chk.get('styles_numbering_closed', {}).get('ok')} "
                  f"重复号={chk.get('heading_numbers', {}).get('count')}")
        return 0

    if not args.docx:
        ap.error("需要 docx 或 --batch")
    res = verify(Path(args.docx))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
