#!/usr/bin/env python3
"""尺子体检（G3）：判定层还认得「对的」和「故意改坏的」吗？

为什么要有这一层（EZI-0043）：``kind=measure`` 的 issue 改的是**尺子本身**，
g0/g1/g1.5 只能证明「测试没红」，证明不了「新尺子还判得对」。实证事故是
``EZI-0037`` 首版：产物从正确的 32/32/44 被改成 28×5，判定器却因为「模板同文
不统一 → 退回 spec」判 PASS——当时流程拦不住，靠 Leader 人眼比对 XML 才抓到。

本脚本**只读调用**判定层（``evaluate_layout_fidelity`` / ``metric_health``），
不改任何判定逻辑。三道体检：

1. **已知好**：从 ``docs/corpus/manifest50-clean.json`` 取 3 对（覆盖 含表格 /
   含目录 / 含封面扉页），**真编译**后判定，可判项必须 0 FAIL；
2. **故意改坏**：对产物做 5 个外科手术式 XML 变异，每个都必须把对应项打成 FAIL；
   某个变异在该样本上施不了（找不到目标段/目标项不存在）就换下一个样本，
   **不许跳过**——跳过的变异不计入 5/5；
3. **N-A 健康度**：``N-A / 总项`` 不得超过 ``--max-na-ratio``（默认 0.60）；
   某项 N-A 率 100% 时打印【疑似死指标】，**只报告不判红**（那是另一个 issue）。

用法::

    env -u PYTHONPATH .venv/Scripts/python.exe scripts/judge_health.py \\
        --json <scratch>/judge_health.json

    # 自检：注入一个「恒判 PASS」的假尺子，体检必须抓到它
    .venv/Scripts/python.exe scripts/judge_health.py --selftest-break-judge

退出码：``0``=全绿；``1``=好样本有 FAIL 或变异没抓全；``2``=N-A 超阈值 /
环境错 / ``--selftest-break-judge`` **成功**抓到了假尺子（自检的「预期成功」
用 2 表达，与「体检失败」区分：自检本来就不该以 0 结束）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

PASS, FAIL, NA = "PASS", "FAIL", "N-A"
MANIFEST = ROOT / "docs" / "corpus" / "manifest50-clean.json"

#: N-A 占比上限（issue 口径：当前 0.456，留余量但可回归）
MAX_NA_RATIO = 0.60

#: 已知好样本：按名字从 manifest50-clean 里取，覆盖三类文档形态。
#: 名字是全名（manifest 的 ``name``），改名会在这里直接报错——不静默换样本。
GOOD_CASES: tuple[dict[str, str], ...] = (
    {
        "name": "学位论文-硕博/2-1-1中国矿业大学（北京）学术型硕士学位论文",
        "covers": "封面扉页",
    },
    {
        "name": "本科-各校/北京航空航天大学本科毕业论文",
        "covers": "含表格",
    },
    {
        "name": "合同与技术文档/技术文档/产品安装部署文档",
        "covers": "含目录",
    },
)

#: 5 个外科手术式变异。``target`` 必须是判定层真实输出的项名；写错就抓不到，
#: 体检会红——这是故意的（项名漂移本身就是要发现的事）。
#:
#: M5 的说明见 :func:`_mut_body_line_spacing`：判定层没有「正文段后距(pt)」项
#: （2026-11-18 grep 0 命中），按 issue「不可施 → 换变异，不许跳过」改为行距变异。
MUTATIONS: tuple[dict[str, Any], ...] = (
    {"id": "M1", "label": "正文字号 +2pt", "target": "正文主字号(pt)"},
    {"id": "M2", "label": "首行缩进清零", "target": "正文首行缩进(字符)"},
    {"id": "M3", "label": "一级标题对齐 居中→左", "target": "一级标题对齐(jc)"},
    {"id": "M4", "label": "左边距改 0.5cm", "target": "页边距(top/right/bottom/left)"},
    {"id": "M5", "label": "正文行距 240/360→480 固定", "target": "正文行距(line/lineRule)"},
)

SCRATCH = Path("<scratch>")
DEFAULT_WORKDIR = (SCRATCH / "judge_health") if SCRATCH.parent.is_dir() else (
    Path(tempfile.gettempdir()) / "judge_health")


# ────────────────────────────── 数据模型 ──────────────────────────────


@dataclass(frozen=True)
class Sample:
    """一对已编译好的样本：产物 + 模板 + 源（源用于迁移语义/适用性）。"""

    name: str
    covers: str
    product: str
    template: str
    source: str | None = None
    compile_seconds: float = 0.0


@dataclass
class MutationResult:
    """一个变异在某个样本上的实际结局（账本要贴的就是这些 verdict）。"""

    mutation: str
    label: str
    target: str
    sample: str = ""
    verdict: str = ""
    expected: Any = None
    actual: Any = None
    note: str = ""
    applied: int = 0
    caught: bool = False
    error: str = ""

    @property
    def code(self) -> str:
        return self.mutation.split(" ", 1)[0]


@dataclass
class HealthResult:
    good_fail: int = 0
    mutations: list[MutationResult] = field(default_factory=list)
    na_ratio: float = 0.0
    dead_metrics: list[str] = field(default_factory=list)
    item_rows: list[dict[str, Any]] = field(default_factory=list)
    good_rows: list[dict[str, Any]] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def mutations_caught(self) -> int:
        return sum(1 for m in self.mutations if m.caught)

    @property
    def mutations_total(self) -> int:
        return len(self.mutations)

    def payload(self) -> dict[str, Any]:
        return {
            "good_fail": self.good_fail,
            "mutations_caught": f"{self.mutations_caught}/{self.mutations_total}",
            "na_ratio": self.na_ratio,
            "dead_metrics": list(self.dead_metrics),
            "elapsed_s": round(self.elapsed_s, 1),
        }


Judge = Callable[..., Any]


def default_judge(product: str, template: str, *, source: str | None = None) -> Any:
    """默认尺子：现场 import，测试注入假尺子时不拖起整个判定层。"""
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity

    return evaluate_layout_fidelity(product, template, source=source)


def _flip_to_pass(report: Any) -> Any:
    """把报告里每条 verdict 翻成 PASS（保留项名/期望值/实测值）。

    ``LayoutItem`` 是 frozen dataclass，不能原地改 verdict——重建一份报告，
    比 ``object.__setattr__`` 这种魔法更不容易在判定层换实现时静默失效。
    """
    from earlyz.validation.layout_fidelity import LayoutItem, LayoutReport

    items = [LayoutItem(i.name, i.expected, i.actual, PASS, i.category, i.note)
             for i in report.items]
    return LayoutReport(product=report.product, template=report.template,
                        items=items, source=report.source)


def always_pass_judge(product: str, template: str, *, source: str | None = None) -> Any:
    """自检用假尺子：先真判，再把每条 verdict 翻成 PASS（「恒判 PASS」）。

    为什么不直接返回空报告：翻 verdict 保留项名与期望值，最像真实事故里的
    「判定器把错的判成对的」，也能保证 N-A / 项名口径不变——只坏在结论上。
    """
    return _flip_to_pass(default_judge(product, template, source=source))


def break_judge(judge: Judge) -> Judge:
    """把一个尺子包成「恒判 PASS」——供 ``--selftest-break-judge`` 注入。"""

    def wrapped(product: str, template: str, *, source: str | None = None) -> Any:
        return _flip_to_pass(judge(product, template, source=source))

    return wrapped


# ────────────────────────────── docx 变异原语 ──────────────────────────────


def _read_docx(path: str | Path) -> tuple[Any, dict[str, bytes], Any]:
    """读 docx：返回 ``(document 根, 全部 zip 成员, styles 根或 None)``。"""
    from lxml import etree

    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    if "word/document.xml" not in parts:
        raise ValueError(f"不是合法 docx（缺 word/document.xml）：{path}")
    root = etree.fromstring(parts["word/document.xml"])
    styles = etree.fromstring(parts["word/styles.xml"]) if "word/styles.xml" in parts else None
    return root, parts, styles


def _write_docx(dst: str | Path, parts: Mapping[str, bytes], root: Any) -> None:
    """把变异后的 document.xml 写回一个新 docx（其余成员原样复制）。"""
    from lxml import etree

    out = dict(parts)
    out["word/document.xml"] = etree.tostring(
        root, xml_declaration=True, encoding="UTF-8", standalone=True)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in out.items():
            z.writestr(name, data)


def _has_text(p: Any) -> bool:
    return any((t.text or "").strip() for t in p.iter(W + "t"))


def _int(v: Any) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _ensure_first(parent: Any, tag: str) -> Any:
    """取 ``w:<tag>`` 子元素；没有就插到第 0 位（pPr/rPr 必须是首子元素）。"""
    from lxml import etree

    el = parent.find(W + tag)
    if el is None:
        el = etree.Element(W + tag)
        parent.insert(0, el)
    return el


def _ensure_child(parent: Any, tag: str) -> Any:
    from lxml import etree

    el = parent.find(W + tag)
    if el is None:
        el = etree.Element(W + tag)
        parent.append(el)
    return el


def _text_runs(p: Any) -> list[Any]:
    return [r for r in p.iter(W + "r") if any((t.text or "").strip() for t in r.findall(W + "t"))]


def _document_paragraphs(root: Any, styles: Any) -> list[tuple[Any, dict[str, Any]]]:
    """判定层的段落取样（只读）；表格内段落已被它排除。"""
    from earlyz.validation.layout_fidelity import document_paragraphs

    return document_paragraphs({"document": root, "styles": styles})


def _bodyish(root: Any, styles: Any) -> Iterable[tuple[Any, dict[str, Any]]]:
    """变异目标 = 非标题、有文字的正文流段落。

    比判定层的 ``body_paragraphs`` 略宽（不排手写目录/表单标签）：变异是
    「把这一片全改坏」，宽一点更不容易因为项名/取样微调而空打；判定仍由真尺子做。
    """
    for p, props in _document_paragraphs(root, styles):
        if _int(props.get("outline_lvl")) is not None:
            continue
        if not _has_text(p):
            continue
        yield p, props


def _mut_body_size_plus2(root: Any, styles: Any) -> int:
    """M1：正文字号 +2pt（逐个正文段的首个文本 run 写直接 sz/szCs）。"""
    changed = 0
    for p, props in _bodyish(root, styles):
        sz = props.get("sz")
        if sz is None:
            continue
        half = int(round((float(sz) + 2.0) * 2))
        for run in _text_runs(p):
            rpr = _ensure_first(run, "rPr")
            _ensure_child(rpr, "sz").set(W + "val", str(half))
            _ensure_child(rpr, "szCs").set(W + "val", str(half))
        changed += 1
    return changed


def _mut_first_line_indent_zero(root: Any, styles: Any) -> int:
    """M2：首行缩进清零（直接 ind firstLineChars/firstLine=0，覆盖样式继承）。"""
    changed = 0
    for p, _props in _bodyish(root, styles):
        ppr = _ensure_first(p, "pPr")
        ind = _ensure_child(ppr, "ind")
        ind.set(W + "firstLineChars", "0")
        ind.set(W + "firstLine", "0")
        for attr in ("hanging", "hangingChars"):
            if ind.get(W + attr) is not None:
                del ind.attrib[W + attr]
        changed += 1
    return changed


def _mut_heading1_align_flip(root: Any, styles: Any) -> int:
    """M3：一级标题对齐翻转（居中→左；本来已是左的样本翻成居中）。

    目标项是「一级标题对齐(jc)」，所以只动 ``outlineLvl=0`` 的段落，不碰正文。
    """
    changed = 0
    for p, props in _document_paragraphs(root, styles):
        if _int(props.get("outline_lvl")) != 0 or not _has_text(p):
            continue
        ppr = _ensure_first(p, "pPr")
        jc = _ensure_child(ppr, "jc")
        cur = (jc.get(W + "val") or props.get("jc") or "start").lower()
        jc.set(W + "val", "start" if cur not in ("start", "left") else "center")
        changed += 1
    return changed


def _mut_left_margin_half_cm(root: Any, styles: Any) -> int:
    """M4：所有节的左边距改成 0.5cm（284 twips；容差 ±20 远小于差异）。"""
    changed = 0
    for sect in root.iter(W + "sectPr"):
        pgmar = sect.find(W + "pgMar")
        if pgmar is None:
            from lxml import etree

            pgmar = etree.SubElement(sect, W + "pgMar")
        pgmar.set(W + "left", "284")
        changed += 1
    return changed


def _mut_body_line_spacing(root: Any, styles: Any) -> int:
    """M5：正文行距改成 480/固定（24pt）。

    口径说明（EZI-0043 决策记录）：issue 原文的 M5 是「段后距清零 →
    「正文段后距(pt)」」，但当前判定层**没有**这一项（``grep 段后`` 在
    ``earlyz/validation/layout_fidelity.py`` 0 命中）。issue 自己给了退路：
    「若某变异在当前样本上不可施……换样本或换变异，不许跳过」。行距是同一类
    段落间距属性、且有真实可判项，故按「换变异」实施，仍算 5/5 之一；
    「缺段后距判定项」作为发现写进账本，不在这里偷偷补判据。
    """
    changed = 0
    for p, _props in _bodyish(root, styles):
        ppr = _ensure_first(p, "pPr")
        spacing = _ensure_child(ppr, "spacing")
        spacing.set(W + "line", "480")
        spacing.set(W + "lineRule", "exact")
        changed += 1
    return changed


MUTATORS: dict[str, Callable[[Any, Any], int]] = {
    "M1": _mut_body_size_plus2,
    "M2": _mut_first_line_indent_zero,
    "M3": _mut_heading1_align_flip,
    "M4": _mut_left_margin_half_cm,
    "M5": _mut_body_line_spacing,
}


def apply_mutation(src: str | Path, dst: str | Path, code: str) -> int:
    """把 ``src`` 的一个变异版本写到 ``dst``；返回改动的段落/节数（0 = 不可施）。"""
    root, parts, styles = _read_docx(src)
    changed = MUTATORS[code](root, styles)
    if changed:
        _write_docx(dst, parts, root)
    return changed


# ────────────────────────────── 体检主体 ──────────────────────────────


def _item_verdict(report: Any, name: str) -> Any | None:
    for item in getattr(report, "items", []):
        if item.name == name:
            return item
    return None


def _dead_metrics(rows: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    """用判定层自己的 ``metric_health`` 算分母健康度（只读，不另造口径）。"""
    from earlyz.validation.corpus_scoring import metric_health

    health = metric_health(rows)
    # 100% N-A = 该项在这 3 对里一次都没判过 → 【疑似死指标】
    dead = [r["name"] for r in health.get("constant_na_items") or []]
    return dead, list(health.get("suspect_dead_metrics") or [])


def run_health(samples: Sequence[Sample], *, judge: Judge = default_judge,
               workdir: str | Path = DEFAULT_WORKDIR) -> HealthResult:
    """跑完三道体检（好样本 / 5 变异 / N-A），返回可 json 的结果。"""
    started = time.perf_counter()
    res = HealthResult()
    work = Path(workdir)

    reports: list[tuple[Sample, Any]] = []
    for s in samples:
        report = judge(s.product, s.template, source=s.source)
        reports.append((s, report))
        failed = [i for i in report.items if i.verdict == FAIL]
        res.good_fail += len(failed)
        res.good_rows.append({
            "name": s.name, "covers": s.covers,
            "product": s.product, "passed": report.passed,
            "judged": report.judged, "failed": report.failed,
            "not_applicable": report.not_applicable,
            "compile_seconds": round(s.compile_seconds, 1),
        })
        print(f"[good] {s.name}（{s.covers}） {report.passed}/{report.judged} "
              f"FAIL {report.failed} N-A {report.not_applicable}", flush=True)
        for it in failed:
            print(f"  ↳ FAIL {it.name}: expected={it.expected!r} "
                  f"actual={it.actual!r} {it.note[:160]}", flush=True)

    # 逐项 N-A（3 对合并算；项名以判定层实际输出为准）
    stats: dict[str, dict[str, Any]] = {}
    for _s, report in reports:
        for it in report.items:
            row = stats.setdefault(it.name, {
                "name": it.name, "category": it.category,
                "cases": 0, "judged": 0, "not_applicable": 0,
            })
            row["cases"] += 1
            if it.verdict == NA:
                row["not_applicable"] += 1
            else:
                row["judged"] += 1
    res.item_rows = sorted(stats.values(), key=lambda r: r["name"])
    dead, suspect = _dead_metrics(res.item_rows)
    res.dead_metrics = dead
    total = sum(r["cases"] for r in res.item_rows)
    na_total = sum(r["not_applicable"] for r in res.item_rows)
    res.na_ratio = round(na_total / total, 4) if total else 0.0

    # 5 个变异：每个都必须在一个样本上把 target 打成 FAIL
    for spec in MUTATIONS:
        mid = spec["id"]
        outcome = MutationResult(mutation=f"{mid} {spec['label']}", label=spec["label"],
                                 target=spec["target"])
        for s in samples:
            dst = work / "mutations" / f"{mid}-{_slug(s.name)}.docx"
            try:
                applied = apply_mutation(s.product, dst, mid)
            except Exception as exc:  # noqa: BLE001 —— 单样本施不了就换下一对
                outcome.sample = s.name
                outcome.error = f"{type(exc).__name__}: {exc}"
                continue
            if not applied:
                outcome.error = f"{s.name}：变异不可施（0 处命中）"
                continue
            try:
                rep = judge(str(dst), s.template, source=s.source)
            except Exception as exc:  # noqa: BLE001
                outcome.sample = s.name
                outcome.error = f"{type(exc).__name__}: {exc}"
                continue
            item = _item_verdict(rep, spec["target"])
            outcome.sample = s.name
            outcome.applied = applied
            if item is None:
                outcome.error = (f"{s.name}：判定层没有「{spec['target']}」项"
                                 f"（样本不适用，换下一对）")
                continue
            outcome.verdict = item.verdict
            outcome.expected = item.expected
            outcome.actual = item.actual
            outcome.note = item.note
            outcome.caught = item.verdict == FAIL
            if outcome.caught:
                outcome.error = ""       # 前一个样本的「不适用」不该跟着命中项走
                break
            outcome.error = (f"{s.name}：变异后「{spec['target']}」仍判 {item.verdict}"
                             f"（expected={item.expected!r} actual={item.actual!r}）")
        res.mutations.append(outcome)
        mark = "✓ caught" if outcome.caught else "✗ MISS"
        print(f"[mut] {mid} {spec['label']} → {spec['target']}: {mark}"
              f"  verdict={outcome.verdict or '-'} @ {outcome.sample or '-'}"
              f"  applied={outcome.applied}", flush=True)
        if outcome.caught:
            print(f"  ↳ expected={outcome.expected!r} actual={outcome.actual!r}", flush=True)

    res.elapsed_s = time.perf_counter() - started
    return res


def _slug(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]


def decide_exit(result: HealthResult, *, max_na_ratio: float) -> int:
    """0=全绿；2=N-A 超阈值（先于其它判定）；1=好样本 FAIL / 变异没抓全。"""
    if result.na_ratio > max_na_ratio + 1e-9:
        return 2
    if result.good_fail > 0:
        return 1
    if result.mutations_caught < result.mutations_total:
        return 1
    return 0


# ────────────────────────────── 真编译 ──────────────────────────────


def _cache_stamp(source: Path, template: Path) -> dict[str, Any]:
    return {
        "source": str(source), "source_mtime": source.stat().st_mtime_ns,
        "source_size": source.stat().st_size,
        "template": str(template), "template_mtime": template.stat().st_mtime_ns,
        "template_size": template.stat().st_size,
    }


def _head_key() -> str:
    """缓存键带 HEAD：同一棵已提交的树上产物可复用，换代码必重编。"""
    import subprocess

    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=8", "HEAD"],
                             capture_output=True, text=True, timeout=30)
        return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "nogit"
    except Exception:  # noqa: BLE001
        return "nogit"


def compile_samples(*, manifest: Path = MANIFEST, workdir: Path = DEFAULT_WORKDIR,
                    force: bool = False) -> list[Sample]:
    """从 manifest 取 3 对真编译；产物缓存到 scratch（键含 HEAD + 源/模板 mtime）。"""
    # 门禁里不持 word-com 锁：钉死跳过渲染，绝不因为外部环境变量而偷偷起 Word
    os.environ["EARLYZ_SKIP_WORD_RENDER"] = "1"
    try:
        cases = json.loads(manifest.read_text(encoding="utf-8"))["cases"]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"读不了 manifest {manifest}：{type(exc).__name__}: {exc}") from exc
    by_name = {c.get("name"): c for c in cases if isinstance(c, Mapping)}

    from earlyz.pipeline.format_compiler import compile_document

    out: list[Sample] = []
    head = _head_key()
    for meta in GOOD_CASES:
        name = meta["name"]
        if name not in by_name:
            raise RuntimeError(f"manifest50-clean.json 里没有样本：{name}")
        case = by_name[name]
        src, tpl = Path(case["doc"]), Path(case["template"])
        for p, what in ((src, "源文档"), (tpl, "模板")):
            if not p.is_file():
                raise RuntimeError(f"{what}不存在：{p}（manifest 路径失效或换机了）")
        cache = workdir / f"head-{head}" / _slug(name)
        cache.mkdir(parents=True, exist_ok=True)
        stamp = cache / "stamp.json"
        product = cache / "product.docx"
        want = _cache_stamp(src, tpl)
        if not force and product.is_file() and stamp.is_file():
            try:
                if json.loads(stamp.read_text(encoding="utf-8")) == want:
                    print(f"[compile] {name} 复用缓存 {product}", flush=True)
                    out.append(Sample(name=name, covers=meta["covers"], product=str(product),
                                      template=str(tpl), source=str(src)))
                    continue
            except Exception:  # noqa: BLE001 —— 缓存坏了就重编
                pass
        print(f"[compile] {name} → {cache}", flush=True)
        t0 = time.perf_counter()
        result = compile_document(
            str(src), spec_source_type="uploaded_template_docx", spec_source=str(tpl),
            domain="thesis", workdir=str(cache / "work"),
            word_render_callback=None, libreoffice_path=None,
        )
        prod = getattr(getattr(result, "transaction", None), "output_path", None)
        if not prod or not Path(prod).is_file():
            raise RuntimeError(f"compile_document 未产出 transaction.output_path（{name}）")
        shutil.copyfile(prod, product)
        stamp.write_text(json.dumps(want, ensure_ascii=False, indent=1), encoding="utf-8")
        out.append(Sample(name=name, covers=meta["covers"], product=str(product),
                          template=str(tpl), source=str(src),
                          compile_seconds=time.perf_counter() - t0))
    return out


# ────────────────────────────── CLI ──────────────────────────────


def _guard_output(path: Path) -> None:
    """拒绝往仓库 output/ 写（worktree 里那是主仓 junction，红线）。"""
    try:
        path.resolve().relative_to((ROOT / "output").resolve())
    except ValueError:
        return
    raise SystemExit(f"拒绝把体检 JSON 写进 output/（{path}）：worktree 的 output 指向主仓。")


def _print_summary(res: HealthResult, *, max_na_ratio: float) -> None:
    print("\n== 尺子体检 ==")
    print(f"已知好样本 FAIL：{res.good_fail}")
    print(f"变异命中：{res.mutations_caught}/{res.mutations_total}")
    print(f"N-A 占比：{res.na_ratio:.4f}（上限 {max_na_ratio:.2f}；"
          f"{sum(r['not_applicable'] for r in res.item_rows)}/"
          f"{sum(r['cases'] for r in res.item_rows)} 项次）")
    if res.dead_metrics:
        print("【疑似死指标】（N-A 100%，只报告不判红）：" + "、".join(res.dead_metrics))
    print(f"耗时：{res.elapsed_s:.1f}s")


def main(argv: Sequence[str] | None = None, *,
         judge: Judge = default_judge,
         samples: Sequence[Sample] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="judge_health.py",
        description="G3 尺子体检：3 对已知好样本 0 FAIL + 5 个变异全被抓 + N-A 不失控",
    )
    ap.add_argument("--json", dest="json_out", default=None, help="体检结果 JSON 输出路径")
    ap.add_argument("--max-na-ratio", type=float, default=MAX_NA_RATIO,
                    help=f"N-A 占比上限（默认 {MAX_NA_RATIO}；超过 exit 2）")
    ap.add_argument("--workdir", default=str(DEFAULT_WORKDIR),
                    help="编译/变异工作目录（默认 <scratch>/judge_health）")
    ap.add_argument("--force-compile", action="store_true", help="忽略产物缓存，重新编译")
    ap.add_argument("--selftest-break-judge", action="store_true",
                    help="自检：注入恒判 PASS 的假尺子，体检必须抓到（成功时 exit 2）")
    args = ap.parse_args(argv)

    workdir = Path(args.workdir)
    t0 = time.perf_counter()
    try:
        if samples is None:
            samples = compile_samples(workdir=workdir, force=args.force_compile)
    except Exception as exc:  # noqa: BLE001 —— 编译跑不起来的证据必须显式
        print(f"[env] ERROR 样本编译失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    used_judge = break_judge(judge) if args.selftest_break_judge else judge
    try:
        res = run_health(samples, judge=used_judge, workdir=workdir)
    except Exception as exc:  # noqa: BLE001
        print(f"[env] ERROR 体检跑不起来：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    res.elapsed_s = time.perf_counter() - t0
    _print_summary(res, max_na_ratio=args.max_na_ratio)

    if args.selftest_break_judge:
        # 假尺子必须被「变异全被抓」这一条打红；它若还能全绿，说明体检自身瞎了。
        caught = (res.good_fail == 0
                  and res.mutations_caught == res.mutations_total
                  and res.na_ratio <= args.max_na_ratio)
        if caught:
            print("[selftest] FAIL：注入恒判 PASS 的假尺子后体检仍全绿 —— 体检没抓到假尺子",
                  file=sys.stderr)
            return 1
        print(f"[selftest] OK：假尺子被抓到（变异 {res.mutations_caught}/"
              f"{res.mutations_total}，good_fail={res.good_fail}）→ exit 2")
        return 2

    if args.json_out:
        out = Path(args.json_out)
        _guard_output(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res.payload(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[out] json → {out}")

    code = decide_exit(res, max_na_ratio=args.max_na_ratio)
    if code == 2:
        print(f"[FAIL] N-A 占比 {res.na_ratio:.4f} 超过上限 {args.max_na_ratio:.2f}："
              f"分母被 N-A 吃掉，通过率不代表产品（exit 2）", file=sys.stderr)
    elif code == 1:
        print("[FAIL] 好样本有 FAIL 或变异没抓全（exit 1）", file=sys.stderr)
    else:
        print("[PASS] 尺子体检通过（exit 0）")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
