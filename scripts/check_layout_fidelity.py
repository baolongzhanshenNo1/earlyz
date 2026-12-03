"""产物 ↔ 模板 版式保真打分（EZI-0005；判定逻辑在 earlyz/validation/layout_fidelity.py）。

回答一个具体问题：这份产物到底有没有按模板排？给出可复算的正确率分数。
只对可机器判定的项做核对，散文式规范不猜；取不到期望值的项标 N-A。

用法：
  env -u PYTHONPATH .venv/Scripts/python.exe scripts/check_layout_fidelity.py \
      <产物.docx> <模板.docx> [--source <源文档.docx>] [--json]

``--source`` 可选：目录域按**迁移语义**判——源文档有 TOC 域则产物必须有（否则 FAIL），
源文档没有则该项 N-A；不给 ``--source`` 也 N-A（不猜期望）。

输出每项 PASS/FAIL/N-A 与实测值；退出码 0=全部 PASS（N-A 不算失败）、
1=有 FAIL、2=用法错误/跑不起来。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from earlyz.validation.layout_fidelity import (  # noqa: E402
    evaluate_layout_fidelity,
    format_table,
)

_USAGE = ("check_layout_fidelity.py <产物.docx> <模板.docx> "
          "[--source <源文档.docx>] [--json]")


def _usage() -> int:
    print(__doc__)
    return 2


def _parse(argv: list[str]) -> tuple[list[str], bool, str | None]:
    """拆出位置参数、``--json``、``--source``（支持 ``--source X`` 与 ``--source=X``）。"""
    positional: list[str] = []
    json_mode = False
    source: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--json", "-j"):
            json_mode = True
            i += 1
        elif a == "--source":
            if i + 1 >= len(argv):
                raise ValueError("--source 缺少路径")
            source = argv[i + 1]
            i += 2
        elif a.startswith("--source="):
            source = a.split("=", 1)[1]
            i += 1
        else:
            positional.append(a)
            i += 1
    return positional, json_mode, source


def main(argv: list[str]) -> int:
    if any(a in ("-h", "--help") for a in argv[1:]):
        return _usage()
    try:
        args, json_mode, source = _parse(argv[1:])
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return _usage()
    if len(args) != 2 or (source is not None and not source):
        print(f"用法：{_USAGE}", file=sys.stderr)
        return _usage()

    product, template = Path(args[0]), Path(args[1])
    src = Path(source) if source else None
    try:
        report = evaluate_layout_fidelity(product, template, source=src)
    except (FileNotFoundError, ValueError) as exc:
        if json_mode:
            print(json.dumps({"error": str(exc), "exit_code": 2}, ensure_ascii=False))
        else:
            print(f"无法判定：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 —— 编译模板 spec 等失败一律按「跑不起来」处理
        if json_mode:
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}", "exit_code": 2},
                             ensure_ascii=False))
        else:
            print(f"无法判定：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if json_mode:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_table(report))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
