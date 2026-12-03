"""语料化版式打分 CLI（EZI-0007；聚合逻辑在 ``earlyz/validation/corpus_scoring.py``）。

一问一答：**一批**（文档 × 模板）用例里，引擎到底有几成按模板排？
用 manifest 描述这批用例，逐组跑 ``compile_document`` 再拿
``earlyz.validation.layout_fidelity`` 打分，最后输出

* 逐项通过率（哪个项在掉、掉多少）；
* 失败聚类（同一项在哪些组失败、典型期望值 vs 实测值）；
* 逐组结果（换文档形态后正确率变不变）。

用法::

    env -u PYTHONPATH EARLYZ_SKIP_WORD_RENDER=1 .venv/Scripts/python.exe \\
        scripts/corpus_layout_score.py docs/corpus/manifest.sample.json \\
        --json out.json --md out.md

manifest 契约（详见 ``docs/corpus/README.md``）::

    {"cases": [{"name": str, "template": "相对路径", "doc": "相对路径",
                "expect_min_score": 0.0~1.0（可选）}]}

相对路径以 **manifest 所在目录** 为基准。

每组的 ``doc`` 同时作为**源文档**传给打分器（``evaluate_layout_fidelity(..., source=doc)``）：
目录域按迁移语义判——源有 TOC 域则产物必须有，源没有则产物必须 0 个
（0 个 = PASS，生成了 = FAIL；EZI-0044 前的旧口径是整支判 N-A，已废）。

退出码：``0``=每组都达标、``1``=有组有 FAIL 或未达 expect_min_score、
``2``=用法/manifest 错或某组编译跑不起来。

**不触发渲染 COM（默认）**：本脚本默认把 ``EARLYZ_SKIP_WORD_RENDER`` 强制成 ``1``
（``earlyz/validation/renderers.py`` 读它，关掉 Word/LibreOffice 渲染——也就是
``RPC server is unavailable 0x800706BA`` 的源头）。**注意它不关全部 COM**：
``validate_delivery`` 的标题编号验收仍会起一个隐藏 Word（见 ``docs/corpus/README.md``
「已知局限 2」），本脚本因此严格串行，同一时刻最多一个实例。

显式加 ``--allow-word-render`` 才会接上真实渲染链（EZI-0036）：
``build_word_render_callback()`` 构造 Word 回调、``api.host.components.find_libreoffice()``
定位 LO，两者都传进 ``compile_document``——否则 ``format_compiler`` 里
``_renderer_available=False``，第 5.95 步「跨页续表」整段被跳过，测的就不是 App 的产物。
带这个开关必须先拿 ``word-com`` 锁（见 ``docs/LOCKS.md``）。

报告头（JSON 与 Markdown）都会记录本次口径：``renderer=word|lo|none`` 与
``step_5_95=ran|skipped:...``；老结果 JSON 缺这两项时报告写「未记录」，
按 **no-renderer** 口径解读，不得与开渲染结果并列比较。
"""
from __future__ import annotations

#: 留出集（holdout）横幅（EZI-0033）。留出集的意义是**独立评测**：
#: 一旦据其调口径，它就退化成训练集，所有对外数字随之失效。
HOLDOUT_BANNER = (
    "> ⚠️ **【留出集 / HOLDOUT】** 本报告来自留出集，**禁止据此调整判定口径**。"
    "口径改动只能看训练集（`manifest.json` / `manifest50.json`）；留出集只用于对外汇报，"
    "且每次汇报都须声明「该集是否参与过口径迭代」。\n\n"
)

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from earlyz.validation.corpus_scoring import (  # noqa: E402
    CaseResult,
    ManifestCase,
    ManifestError,
    build_payload,
    case_result,
    error_summary,
    load_manifest,
    overall_exit_code,
    render_markdown,
    step_5_95_headline,
)


def _usage(ap: argparse.ArgumentParser) -> int:
    ap.print_help(sys.stderr)
    return 2


def _force_skip_render(allow_render: bool) -> bool:
    """把 ``EARLYZ_SKIP_WORD_RENDER=1`` 钉死在进程环境里（返回实际是否关闭渲染）。"""
    if allow_render:
        return os.environ.get("EARLYZ_SKIP_WORD_RENDER", "") == "1"
    os.environ["EARLYZ_SKIP_WORD_RENDER"] = "1"
    return True


def build_render_bundle(allow_render: bool) -> tuple[object | None, str | None, str]:
    """构造编译期渲染依赖（EZI-0036）：``(word_cb, libreoffice_path, renderer)``。

    为什么必须显式构造：``compile_document`` 只认传进来的回调/LO 路径，
    ``format_compiler`` 据此算 ``_renderer_available``；不传就是 ``False``，
    第 5.95 步「跨页续表」整段跳过——语料分数于是测的是「没有渲染器时的产物」，
    与 App 实际交付的不是同一个东西。

    ``renderer`` 标签口径：``word``（Word COM 回调可用）> ``lo``（只找到 LO）> ``none``。
    默认（不加 ``--allow-word-render``）一律返回 ``(None, None, "none")``，
    与改造前字节级等价；此时 ``EARLYZ_SKIP_WORD_RENDER=1`` 也已钉死，双保险。
    """
    if not allow_render:
        return None, None, "none"
    word_cb = None
    try:
        from earlyz.validation.renderers import (
            build_word_render_callback,
            word_render_available,
        )

        if word_render_available():
            word_cb = build_word_render_callback()
    except Exception as exc:  # noqa: BLE001 —— 渲染器不可用不该让整批跑不起来
        print(f"[env] word_render_callback 构造失败：{type(exc).__name__}: {exc}",
              file=sys.stderr)
        word_cb = None
    lo_path = None
    try:
        from api.host.components import find_libreoffice

        lo_path = str(find_libreoffice() or "") or None
    except Exception as exc:  # noqa: BLE001
        print(f"[env] find_libreoffice 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        lo_path = None
    label = "word" if word_cb else ("lo" if lo_path else "none")
    return word_cb, lo_path, label


def step_5_95_state(result: object, renderer: str) -> str:
    """第 5.95 步的真实结局——**只从 ``result.artifacts`` 读，不猜**。

    ``format_compiler`` 在 5.95 里唯一留下的痕迹是 ``artifacts["continued_split"]``
    （只有进了「已声明 ``table_continued_label``」分支才会写，含异常也写 ``{"error":…}``）。
    因此判定是：

    * 有 ``continued_split`` 键 → ``ran``（真的跑过，成功与否看该键内容）；
    * 没有键且本次无渲染器 → ``skipped:无渲染器``（``_renderer_available=False``）；
    * 没有键但渲染器可用 → ``skipped:未声明table_continued_label``。
    """
    artifacts = getattr(result, "artifacts", None) or {}
    if isinstance(artifacts, Mapping) and "continued_split" in artifacts:
        return "ran"
    if renderer == "none":
        return "skipped:无渲染器"
    return "skipped:未声明table_continued_label"


def _guard_output_path(target: Path, what: str) -> None:
    """拒绝往仓库 ``output/`` 写报告——worktree 里那是主仓的 junction（红线）。"""
    try:
        target.resolve().relative_to((ROOT / "output").resolve())
    except ValueError:
        return
    raise SystemExit(
        f"拒绝把 {what} 写进 output/（{target}）：worktree 的 output/ 指向主仓，"
        f"红线不允许改它。换个路径。"
    )


def _run_case(case: ManifestCase, workdir: Path, *,
              word_cb: object | None = None, lo_path: str | None = None,
              renderer: str = "none") -> CaseResult:
    """编译一组并打分。异常不抛出——包装成 error 结果，让一批能跑完。

    ``word_cb`` / ``lo_path`` 原样传给 ``compile_document``（EZI-0036）：它们是
    渲染依赖层的全部输入，缺一个就会让 ``_renderer_available`` 变小、5.95 被跳过。
    """
    # 延迟 import：--help / manifest 校验不该拖起整个排版内核
    from earlyz.pipeline.format_compiler import compile_document
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity

    started = time.perf_counter()
    try:
        work = workdir / case.safe_name
        work.mkdir(parents=True, exist_ok=True)
        result = compile_document(
            case.doc,
            spec_source_type="uploaded_template_docx",
            spec_source=str(case.template),
            domain="thesis",
            workdir=str(work),
            word_render_callback=word_cb,
            libreoffice_path=lo_path,
        )
        state = step_5_95_state(result, renderer)
        product = getattr(getattr(result, "transaction", None), "output_path", None)
        if not product or not Path(product).is_file():
            raise RuntimeError(f"compile_document 未产出 transaction.output_path（得到 {product!r}）")
        elapsed = time.perf_counter() - started
        report = evaluate_layout_fidelity(product, case.template, source=case.doc)
        return case_result(case, report, product=str(product), compile_seconds=elapsed,
                           duration_s=time.perf_counter() - started,
                           renderer=renderer, step_5_95=state)
    except Exception as exc:  # noqa: BLE001 —— 单组失败不该带走整批证据
        elapsed = time.perf_counter() - started
        return CaseResult(
            name=case.name,
            template=case.template_rel or str(case.template),
            doc=case.doc_rel or str(case.doc),
            items=[],
            error=f"{type(exc).__name__}: {exc}",
            expect_min_score=case.expect_min_score,
            duration_s=elapsed,
            compile_seconds=elapsed,
            renderer=renderer,
        )


def _fmt_case_line(idx: int, total: int, r: CaseResult) -> str:
    head = f"[{idx}/{total}] {r.name}"
    if r.error:
        return f"{head}  ERROR {r.error}"
    secs = f"{r.compile_seconds:.1f}s" if r.compile_seconds is not None else "?"
    mark = "ok" if r.meets_expectation else "MISS"
    return (f"{head}  compile={secs}  {r.passed}/{r.judged} "
            f"({r.score:.0%})  exit={r.exit_code}  [{mark}]")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="corpus_layout_score.py",
        description="manifest 驱动的版式语料打分（逐项通过率 + 失败聚类）",
    )
    ap.add_argument("manifest", help="manifest JSON 路径")
    ap.add_argument("--json", dest="json_out", default=None, help="逐组 + 汇总 JSON 输出路径")
    ap.add_argument("--md", dest="md_out", default=None, help="Markdown 报告输出路径")
    ap.add_argument("--workdir", default=None,
                    help="编译工作目录（默认系统临时目录下的独立目录，产物路径写进 JSON）")
    ap.add_argument("--only", action="append", default=None, metavar="NAME",
                    help="只跑指定用例（可重复）；用于长语料分片")
    ap.add_argument("--limit", type=int, default=None, metavar="N",
                    help="只跑（过滤后的）前 N 对；实测一对约 5 分钟，长语料务必抽样")
    ap.add_argument("--project-pairs", type=int, default=None, metavar="N",
                    help="给定时按实测均速推算 N 对的整库耗时，写进 Markdown")
    ap.add_argument("--allow-word-render", action="store_true",
                    help="不强制 EARLYZ_SKIP_WORD_RENDER=1（会触发 Word COM，须先持 word-com 锁）")
    ap.add_argument("-q", "--quiet", action="store_true", help="只打逐组行，不打 Markdown 报告")
    if any(a in ("-h", "--help") for a in argv[1:]):
        ap.print_help()
        return 0
    args = ap.parse_args(argv[1:])

    skip_render = _force_skip_render(args.allow_word_render)
    for label, out in (("--json", args.json_out), ("--md", args.md_out)):
        if out:
            _guard_output_path(Path(out), label)

    try:
        cases = load_manifest(args.manifest)
    except ManifestError as exc:
        print(f"manifest 不合法：{exc}", file=sys.stderr)
        return 2

    if args.only:
        wanted = set(args.only)
        missing = wanted - {c.name for c in cases}
        if missing:
            print(f"--only 指定的用例不存在：{sorted(missing)}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c.name in wanted]
    if args.limit is not None:
        if args.limit < 1:
            print("--limit 必须 ≥1", file=sys.stderr)
            return 2
        cases = cases[: args.limit]

    workdir = Path(args.workdir) if args.workdir else Path(
        os.path.join(os.environ.get("TEMP") or os.environ.get("TMP") or ".", "corpus_layout_score"))
    workdir.mkdir(parents=True, exist_ok=True)

    # 留出集按文件名识别（manifest-holdout.json）；不放进 manifest 契约里，
    # 免得校验器多一个键就拒绝老清单。
    is_holdout = "holdout" in Path(args.manifest).name.lower()
    if is_holdout:
        print(HOLDOUT_BANNER.replace("\n", " ").strip())

    # 证据要能证明跑的是哪份代码（worktree vs 主仓），别拿旧代码的结果当结论
    print(f"[env] EARLYZ_SKIP_WORD_RENDER={'1' if skip_render else 'unset'}")
    # 渲染依赖只构造一次（Word 可用性探测最长 45s），整批复用同一个回调
    word_cb, lo_path, renderer = build_render_bundle(args.allow_word_render)
    if args.allow_word_render:
        print(f"[env] renderer={renderer}  word_cb={'yes' if word_cb else 'no'}"
              f"  libreoffice={lo_path or 'None'}")
    print(f"[env] earlyz={sys.modules['earlyz'].__path__[0] if 'earlyz' in sys.modules else ROOT}")
    print(f"[env] manifest={args.manifest}  cases={len(cases)}  workdir={workdir}")

    results: list[CaseResult] = []
    started = time.perf_counter()
    for idx, case in enumerate(cases, 1):
        r = _run_case(case, workdir, word_cb=word_cb, lo_path=lo_path, renderer=renderer)
        results.append(r)
        print(_fmt_case_line(idx, len(cases), r), flush=True)

    elapsed = time.perf_counter() - started
    step_headline = step_5_95_headline(results) or (
        "skipped:无渲染器" if renderer == "none" else "未执行（无成功编译）")
    payload = build_payload(
        args.manifest, results,
        generated_at=datetime.now().isoformat(timespec="seconds"),
        workdir=str(workdir),
        skip_render=skip_render,
        project_pairs=args.project_pairs,
        renderer=renderer,
        step_5_95=step_headline,
    )
    markdown = render_markdown(payload)
    if is_holdout:
        markdown = HOLDOUT_BANNER + markdown

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[out] json → {args.json_out}")
    if args.md_out:
        Path(args.md_out).write_text(markdown, encoding="utf-8")
        print(f"[out] md → {args.md_out}")
    if not args.quiet:
        print()
        print(markdown)

    s = payload["summary"]
    # 跑不起来的组必须在最后这行就看得见：exit 2 不能只靠 JSON 里的 error 解释（EZI-0010）
    broken = [r for r in results if r.error]
    tail = f"；{len(broken)} 组失败（跑不起来）" if broken else ""
    print(f"\n合计 {s['passed']}/{s['judged']} 项通过（{s['score']:.1%}）；"
          f"{s['cases']} 组；FAIL {s['failed']} 项；N-A {s['not_applicable']} 项{tail}；"
          f"耗时 {elapsed:.1f}s")
    # 口径标签必须出现在最后一行：截图/日志片段脱离报告正文也能看出这是哪种口径
    print(f"口径：renderer={renderer}；step_5_95={step_headline}")
    for r in broken:
        print(f"  ↳ 未跑起来：{r.name} —— {error_summary(r.error)}")
    return overall_exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
