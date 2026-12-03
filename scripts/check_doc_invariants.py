"""文档结构不变量门禁 CLI（Layer 2，2026-10-18）。

用法：
    python scripts/check_doc_invariants.py <docx> [<docx> ...] [--json]

退出码：0 = 全部通过（warnings 不影响）；1 = 有 errors。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from earlyz.validation.invariants import check_document_invariants  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("docs", nargs="+")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    results = {}
    failed = False
    for d in args.docs:
        res = check_document_invariants(d)
        results[str(d)] = res
        if not res["ok"]:
            failed = True
        if not args.json:
            print(f"== {d} ==")
            print(f"  节数={res['stats'].get('sections')} 页眉部件={res['stats'].get('header_parts')} "
                  f"页脚部件={res['stats'].get('footer_parts')}")
            for e in res["errors"]:
                print(f"  [ERROR] {e}")
            for w in res["warnings"]:
                print(f"  [WARN ] {w}")
            print(f"  -> {'PASS' if res['ok'] else 'FAIL'}")
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
