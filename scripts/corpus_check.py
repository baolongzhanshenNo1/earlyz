"""EarlyZ_Rename_UI 3.2 基准库体检 CLI。

用法：
    python scripts/corpus_check.py <corpus_dir> [--word] [--json out.json]

- <corpus_dir>：包含 *.docx 与可选 manifest.json 的目录
- --word：对每个样本做真实 Word 渲染（LEVEL_A / FAILED，需要本机 Word）
- 输出逐样本结构化报告 + 汇总；退出码 0=全部符合预期，1=有失败或预期不符
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from earlyz.corpus.corpus import run_corpus_check  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="EarlyZ_Rename_UI 异常文档基准库体检")
    ap.add_argument("corpus_dir", help="基准库目录（*.docx + manifest.json）")
    ap.add_argument("--word", action="store_true", help="真实 Word 渲染验收（需要本机 Word）")
    ap.add_argument("--json", default=None, help="报告输出路径（JSON）")
    args = ap.parse_args()

    base = Path(args.corpus_dir)
    if not base.is_dir():
        print(f"目录不存在: {base}", file=sys.stderr)
        return 2

    report = run_corpus_check(base, with_word=args.word)
    payload = report.to_dict()

    print(f"共 {report.total} 样本 | 通过 {report.passed} | 失败 {report.failed} | 预期不符 {report.unexpected}")
    for d in report.docs:
        mark = "✓" if d.status == "pass" else "✗"
        issues = (" — " + "；".join(d.issues)) if d.issues else ""
        print(f"  {mark} {d.file} [{d.status}]（预期 {d.expected}）{issues}")

    if args.json:
        Path(args.json).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入: {args.json}")

    return 0 if (report.failed == 0 and report.unexpected == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
