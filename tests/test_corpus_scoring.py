"""EZI-0007 语料聚合层单测：喂假 items，不跑编译、不开 Word。

被测对象是 ``earlyz/validation/corpus_scoring.py`` 的纯逻辑：

* manifest 契约（相对路径基准、键名拼错要撞出来、重名、越界分数）；
* 逐项通过率（N-A 不进分母、按「组 × 项」计样本）；
* 失败聚类（按失败组数降序、典型期望/实测去重且限量）；
* 整体分数口径（微平均 vs 组均）与退出码；
* Markdown 两张表（含竖线转义）与 JSON 载荷形状。

真实 docx 的判定正确性由 ``tests/test_layout_fidelity_score.py`` 守；这里只守统计，
所以一条断言都不依赖文件系统里的 docx（manifest 用 tmp_path 造空文件即可）。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from earlyz.validation.corpus_scoring import (  # noqa: E402
    CONSTANT_NA_MARK,
    DEAD_METRIC_MARK,
    MAX_ERROR_CHARS,
    NA_RATIO_LIMIT,
    CaseResult,
    ManifestCase,
    ManifestError,
    build_payload,
    case_result,
    compare_payloads,
    error_summary,
    load_manifest,
    load_result_payload,
    metric_health,
    overall_exit_code,
    render_comparison_markdown,
    render_markdown,
    step_5_95_headline,
    summarize,
    verdict_map,
)
from earlyz.validation.corpus_scoring import main as corpus_main  # noqa: E402

SCRIPT_PATH = ROOT / "scripts" / "corpus_layout_score.py"


# ────────────────────────────── 造数据 ──────────────────────────────


def _item(name: str, verdict: str, expected=None, actual=None, category: str = "正文") -> dict:
    return {"name": name, "expected": expected, "actual": actual,
            "verdict": verdict, "category": category}


def _result(name: str, items: list[dict], **kw) -> CaseResult:
    return CaseResult(name=name, template="tpl.docx", doc=f"{name}.docx", items=items, **kw)


def _write_manifest(tmp_path: Path, payload) -> Path:
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def _touch(tmp_path: Path, *names: str) -> None:
    for n in names:
        f = tmp_path / n
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"PK\x03\x04")  # 内容无所谓：load_manifest 只查存在性


# ────────────────────────────── manifest ──────────────────────────────


def test_manifest_resolves_paths_relative_to_manifest_dir(tmp_path):
    _touch(tmp_path, "docs/a.docx", "tpl/t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "tpl/t.docx", "doc": "docs/a.docx"},
        {"name": "乙", "template": "tpl/t.docx", "doc": "docs/a.docx", "expect_min_score": 0.9},
    ]})
    cases = load_manifest(m)
    assert [c.name for c in cases] == ["甲", "乙"]
    assert cases[0].template == (tmp_path / "tpl/t.docx").resolve()
    assert cases[0].doc == (tmp_path / "docs/a.docx").resolve()
    assert cases[0].template_rel == "tpl/t.docx"
    assert cases[0].expect_min_score is None
    assert cases[1].expect_min_score == 0.9


def test_manifest_rejects_unknown_key(tmp_path):
    """拼错的键（expect_min_scor）静默忽略 = 验收断言失效，必须当场报错。"""
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx", "expect_min_scor": 0.5}]})
    with pytest.raises(ManifestError, match="未定义键"):
        load_manifest(m)


def test_manifest_rejects_duplicate_names(tmp_path):
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"},
        {"name": "甲", "template": "t.docx", "doc": "a.docx"}]})
    with pytest.raises(ManifestError, match="重复"):
        load_manifest(m)


@pytest.mark.parametrize("bad", [1.5, -0.1, "0.8", True])
def test_manifest_rejects_bad_expect_min_score(tmp_path, bad):
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx", "expect_min_score": bad}]})
    with pytest.raises(ManifestError, match="expect_min_score"):
        load_manifest(m)


def test_manifest_rejects_missing_file_with_resolved_path(tmp_path):
    _touch(tmp_path, "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "nope.docx"}]})
    with pytest.raises(ManifestError) as ei:
        load_manifest(m)
    assert "nope.docx" in str(ei.value)


@pytest.mark.parametrize("payload,match", [
    ([], "顶层必须是对象"),
    ({"cases": []}, "非空数组"),
    ({"cases": [1]}, "必须是对象"),
    ({"cases": [{"name": "", "template": "t", "doc": "d"}]}, "非空字符串"),
    ({}, "顶层必须是对象"),
])
def test_manifest_rejects_malformed_shapes(tmp_path, payload, match):
    m = _write_manifest(tmp_path, payload)
    with pytest.raises(ManifestError, match=match):
        load_manifest(m)


def test_manifest_missing_file_path(tmp_path):
    with pytest.raises(ManifestError, match="manifest 不存在"):
        load_manifest(tmp_path / "nope.json")


def test_manifest_invalid_json(tmp_path):
    p = tmp_path / "m.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManifestError, match="不是合法 JSON"):
        load_manifest(p)


# ────────────────────────────── 单组结果 ──────────────────────────────


def test_case_result_counts_and_score_exclude_na():
    r = _result("g1", [_item("a", "PASS"), _item("b", "FAIL"), _item("c", "N-A")])
    assert (r.passed, r.failed, r.not_applicable, r.total) == (1, 1, 1, 3)
    assert r.judged == 2          # N-A 不进分母
    assert r.score == 0.5
    assert r.exit_code == 1


def test_case_result_all_na_scores_zero_not_one():
    r = _result("g1", [_item("a", "N-A")])
    assert r.judged == 0
    assert r.score == 0.0         # 0/0 不拿满分


def test_case_result_error_is_exit_2_and_not_met():
    r = CaseResult(name="g1", template="t", doc="d", error="RuntimeError: boom")
    assert r.exit_code == 2
    assert r.meets_expectation is False
    assert r.as_dict()["error"] == "RuntimeError: boom"


def test_case_result_expectation_defaults_to_no_fail():
    assert _result("g1", [_item("a", "PASS")]).meets_expectation is True
    assert _result("g1", [_item("a", "PASS"), _item("b", "FAIL")]).meets_expectation is False
    loose = _result("g1", [_item("a", "PASS"), _item("b", "FAIL")], expect_min_score=0.5)
    assert loose.meets_expectation is True   # 显式给了下限就按下限判


def test_item_dict_and_object_both_accepted():
    class Fake(dict):
        pass

    class Obj:
        name, expected, actual, verdict, category, note = "x", 1, 2, "pass", "正文", ""

    r = CaseResult(name="g", template="t", doc="d", items=[Obj()])
    assert r.items[0]["verdict"] == "PASS"      # 大小写归一
    assert r.items[0]["name"] == "x"


def test_na_alias_normalized_and_bad_verdict_rejected():
    r = CaseResult(name="g", template="t", doc="d", items=[_item("x", "NA")])
    assert r.items[0]["verdict"] == "N-A"
    with pytest.raises(ValueError, match="verdict 非法"):
        CaseResult(name="g", template="t", doc="d", items=[_item("x", "MAYBE")])


def test_case_result_from_report_object():
    class Report:
        items = [_item("a", "PASS")]

    case = ManifestCase(name="g1", template=Path("/t.docx"), doc=Path("/d.docx"),
                        template_rel="t.docx", doc_rel="d.docx", expect_min_score=1.0)
    r = case_result(case, Report(), product="/p.docx", compile_seconds=12.345)
    assert r.name == "g1" and r.score == 1.0
    assert r.as_dict()["compile_seconds"] == 12.35
    assert r.expect_min_score == 1.0


# ────────────────────────────── 逐项通过率 ──────────────────────────────


def test_item_pass_rate_counts_cases_not_verdicts():
    """同名项跨组统计：3 组里 1 组 FAIL → 通过率 2/3。"""
    results = [
        _result("g1", [_item("正文行距", "PASS")]),
        _result("g2", [_item("正文行距", "FAIL")]),
        _result("g3", [_item("正文行距", "PASS")]),
    ]
    s = summarize(results)
    row = next(i for i in s["items"] if i["name"] == "正文行距")
    assert (row["cases"], row["judged"], row["passed"], row["failed"]) == (3, 3, 2, 1)
    assert row["pass_rate"] == pytest.approx(0.6667)
    assert row["failed_cases"] == ["g2"]


def test_item_na_is_dropped_from_item_denominator():
    results = [
        _result("g1", [_item("页眉字号", "PASS")]),
        _result("g2", [_item("页眉字号", "N-A")]),
    ]
    row = next(i for i in summarize(results)["items"] if i["name"] == "页眉字号")
    assert row["cases"] == 2 and row["judged"] == 1 and row["not_applicable"] == 1
    assert row["pass_rate"] == 1.0


def test_items_sorted_worst_first_then_name():
    results = [_result("g1", [
        _item("全过", "PASS"), _item("全错", "FAIL"), _item("半错", "FAIL"), _item("甲", "PASS"),
    ])]
    names = [i["name"] for i in summarize(results)["items"]]
    assert names[0] in ("全错", "半错")     # 通过率 0 的排前面
    assert names[-1] == "全过" or names[-1] == "甲"
    assert names.index("全错") < names.index("全过")


# ────────────────────────────── 失败聚类 ──────────────────────────────


def test_failure_clusters_count_and_order():
    results = [
        _result("g1", [_item("正文行距", "FAIL", "360/auto", "460/exact"),
                       _item("页脚页码字号(pt)", "FAIL", 10.0, 10.5)]),
        _result("g2", [_item("正文行距", "FAIL", "360/auto", "460/exact")]),
        _result("g3", [_item("正文行距", "PASS"), _item("页脚页码字号(pt)", "PASS")]),
    ]
    s = summarize(results)
    assert [f["name"] for f in s["failures"]] == ["正文行距", "页脚页码字号(pt)"]
    top = s["failures"][0]
    assert top["failed_cases"] == 2
    assert top["cases"] == ["g1", "g2"]
    assert len(top["examples"]) == 1          # 同 (expected, actual) 去重
    assert top["examples"][0]["expected"] == "360/auto"
    assert top["examples"][0]["actual"] == "460/exact"


def test_failure_examples_capped_and_deduped():
    results = [
        _result(f"g{i}", [_item("页边距", "FAIL",
                                {"left": 1587}, {"left": 1587})]) for i in range(3)
    ]
    results.append(_result("g9", [_item("页边距", "FAIL", {"left": 1200}, {"left": 1701})]))
    cluster = summarize(results)["failures"][0]
    assert cluster["failed_cases"] == 4
    assert len(cluster["examples"]) <= 3
    # 完全相同的一对只留一条
    same = [e for e in cluster["examples"] if e["expected"] == {"left": 1587}]
    assert len(same) == 1


def test_no_failure_when_all_pass():
    s = summarize([_result("g1", [_item("a", "PASS")])])
    assert s["failures"] == []
    assert s["failed"] == 0


# ────────────────────────────── 整体分数 / 退出码 ──────────────────────────────


def test_overall_score_is_micro_average_macro_is_per_case_mean():
    # g1: 2/2, g2: 1/4 → 微平均 3/6=0.5；组均 (1.0+0.25)/2=0.625
    results = [
        _result("g1", [_item("a", "PASS"), _item("b", "PASS")]),
        _result("g2", [_item("a", "PASS"), _item("b", "FAIL"),
                       _item("c", "FAIL"), _item("d", "FAIL")]),
    ]
    s = summarize(results)
    assert s["judged"] == 6 and s["passed"] == 3
    assert s["score"] == 0.5
    assert s["macro_score"] == 0.625


@pytest.mark.parametrize("results,code", [
    ([_result("g1", [_item("a", "PASS")])], 0),
    ([_result("g1", [_item("a", "FAIL")])], 1),
    ([CaseResult(name="g", template="t", doc="d", error="boom")], 2),
])
def test_overall_exit_code(results, code):
    assert overall_exit_code(results) == code


def test_summary_lists_errors_and_unmet():
    results = [
        _result("g1", [_item("a", "PASS")], expect_min_score=1.0),
        _result("g2", [_item("a", "FAIL")], expect_min_score=0.9),
        CaseResult(name="g3", template="t", doc="d", error="RPC server is unavailable"),
    ]
    s = summarize(results)
    assert [e["name"] for e in s["errors"]] == ["g3"]
    assert set(s["unmet_expectations"]) == {"g2", "g3"}


# ────────────────────────────── Markdown ──────────────────────────────


def test_markdown_has_two_required_tables_and_totals():
    results = [
        _result("原论文", [_item("一级标题字号(pt)", "PASS", 16.0, 16.0),
                         _item("正文行距(line/lineRule)", "FAIL", "360/auto", "460/exact")]),
        _result("表格密集", [_item("一级标题字号(pt)", "FAIL", 16.0, 18.0),
                           _item("正文行距(line/lineRule)", "PASS", "360/auto", "360/auto")]),
    ]
    payload = build_payload("m.json", results, generated_at="2026-11-15T20:00:00")
    md = render_markdown(payload)
    assert "## 逐项通过率" in md
    assert "## 失败聚类" in md
    assert "## 逐组结果" in md
    assert "| 项名 | 类目 | 组数 | PASS | FAIL | N-A | N-A 占比 | 通过率 |" in md
    assert "| 项名 | 失败组数 | 典型期望值 vs 实测值 |" in md
    assert "一级标题字号(pt)" in md and "正文行距(line/lineRule)" in md
    assert "50%" in md                       # 2/4 微平均
    assert "原论文" in md and "表格密集" in md


def test_markdown_escapes_pipes_and_newlines():
    results = [_result("g|1", [_item("项|名", "FAIL", "a\nb", "c|d")])]
    md = render_markdown(build_payload("m.json", results))
    assert "g\\|1" in md
    assert "项\\|名" in md
    assert "a<br>b" in md and "c\\|d" in md


def test_markdown_says_no_failures_when_clean():
    md = render_markdown(build_payload("m.json", [_result("g1", [_item("a", "PASS")])]))
    assert "（没有失败项）" in md


def test_markdown_warns_about_error_cases():
    results = [CaseResult(name="坏组", template="t", doc="d", error="RuntimeError: boom")]
    md = render_markdown(build_payload("m.json", results))
    assert "没跑出判定" in md and "坏组" in md
    assert "（失败）" in md


# ────────────────────────────── 跑不起来的组（EZI-0010） ──────────────────────────────
# 背景：某组在编译/打分阶段抛异常时，旧报告只写 0/0 + exit 2，原因只在 JSON 里
# → 等于静默失败。这一组用例钉死「Markdown 必须看得见原因」，且不许污染正常报告。


def _case_table(md: str) -> list[str]:
    """取「逐组结果」表的所有行（表头 + 分隔 + 数据）。"""
    body = md.split("## 逐组结果", 1)[1]
    return [ln for ln in body.splitlines() if ln.startswith("|")]


def _cells(row: str) -> int:
    """一行的单元格数：转义过的竖线（反斜杠+竖线）不算分隔符。"""
    return row.count("|") - row.count("\\|") - 1


def test_error_summary_takes_first_line_and_truncates():
    err = "TypeError: 'bool' object is not iterable\n  File \"x.py\", line 7\n    boom"
    assert error_summary(err) == "TypeError: 'bool' object is not iterable"
    long = error_summary("ValueError: " + "x" * 300)
    assert len(long) <= MAX_ERROR_CHARS
    assert long.startswith("ValueError: xxx") and long.endswith("…")
    assert error_summary("") == ""


def test_markdown_shows_why_a_case_could_not_run():
    """A1：error 非空 → 逐组结果能读到原因（异常类型 + 首行），且表格不歪。"""
    results = [
        _result("好组", [_item("a", "PASS")]),
        CaseResult(name="公文/海南大学", template="t.docx", doc="d.docx",
                   error="TypeError: 'bool' object is not iterable\n第二行不该进报告"),
    ]
    md = render_markdown(build_payload("m.json", results))

    assert "| 错误 |" in md                                     # 逐组结果多一列
    assert "TypeError: 'bool' object is not iterable" in md      # 原因是可见的
    assert "第二行不该进报告" not in md                           # 只取首行，细节留给 JSON
    assert "跑不起来的组：1" in md                               # exit 2 的归因行
    rows = _case_table(md)
    assert len(rows) == 4                                       # 表头 + 分隔 + 两组
    assert {_cells(r) for r in rows} == {8}                     # 列数一致 → 表没歪


def test_markdown_error_text_pipes_are_escaped():
    """错误文本自带竖线时不能把表格切碎。"""
    results = [CaseResult(name="坏组", template="t.docx", doc="d.docx",
                          error="RuntimeError: 期望 a|b 实际 c")]
    md = render_markdown(build_payload("m.json", results))
    assert "RuntimeError: 期望 a\\|b 实际 c" in md
    assert {_cells(r) for r in _case_table(md)} == {8}


def test_markdown_clean_report_has_no_error_column_or_line():
    """A3：无 error 的报告一列不多、一行不加——不能污染正常报告。"""
    md = render_markdown(build_payload("m.json", [_result("g1", [_item("a", "PASS")])]))
    assert "| 错误 |" not in md
    assert "跑不起来的组" not in md
    assert "（失败）" not in md
    assert {_cells(r) for r in _case_table(md)} == {7}


# ────────────────────────────── JSON 载荷 ──────────────────────────────


def test_payload_shape_is_json_serializable():
    results = [_result("g1", [_item("a", "PASS", 16.0, 16.0)], expect_min_score=1.0)]
    payload = build_payload("m.json", results, generated_at="t", workdir="w")
    json.dumps(payload, ensure_ascii=False)     # 不得有不可序列化的值
    assert set(payload) == {"manifest", "generated_at", "workdir", "env",
                            "exit_code", "cases", "summary"}
    assert payload["env"]["EARLYZ_SKIP_WORD_RENDER"] == "1"
    assert payload["exit_code"] == 0
    case = payload["cases"][0]
    for key in ("name", "passed", "total", "score", "exit_code", "items",
                "expect_min_score", "meets_expectation"):
        assert key in case
    for key in ("score", "items", "failures", "cases", "macro_score"):
        assert key in payload["summary"]


def test_payload_marks_render_env_when_not_skipped():
    payload = build_payload("m.json", [], skip_render=False)
    assert payload["env"]["EARLYZ_SKIP_WORD_RENDER"] == "unset"


def test_empty_results_summarize_to_zero_without_crash():
    s = summarize([])
    assert s == {"cases": 0, "passed": 0, "failed": 0, "not_applicable": 0,
                 "total": 0, "judged": 0, "score": 0.0, "macro_score": 0.0,
                 "items": [], "failures": [], "errors": [], "unmet_expectations": [],
                 "duration_s": {"n": 0, "total": 0, "mean": 0.0, "max": 0.0, "min": 0.0},
                 # EZI-0031：空结果也不许崩，健康度为「无」
                 "na_ratio": 0.0, "na_ratio_limit": 0.5,
                 "suspect_dead_metrics": [], "constant_na_items": []}


def test_duration_summary_records_per_pair_wall_time():
    # A4 改口径：一对要 5 分钟，所以逐对 wall time 必须能统计（平均/最长）
    results = [
        _result("g1", [_item("a", "PASS")], duration_s=324.1),
        _result("g2", [_item("a", "PASS")], duration_s=40.5),
        _result("g3", [_item("a", "PASS")]),          # 没记时间的组不参与统计
    ]
    d = summarize(results)["duration_s"]
    assert d["n"] == 2
    assert d["total"] == 364.6
    assert d["mean"] == 182.3
    assert d["max"] == 324.1 and d["min"] == 40.5


def test_projection_estimates_full_corpus():
    results = [_result("g1", [_item("a", "PASS")], duration_s=324.0)]
    s = build_payload("m.json", results, project_pairs=153)["summary"]
    assert s["projection"]["pairs"] == 153
    assert s["projection"]["mean_s_per_pair"] == 324.0
    assert s["projection"]["hours"] == 13.8     # 324s × 153 / 3600


# ────────────────────────────── CLI 壳（不跑编译的路径） ──────────────────────────────


@pytest.fixture(scope="module")
def cli():
    spec = importlib.util.spec_from_file_location("corpus_layout_score_cli", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_cli_help_exits_zero(cli, capsys):
    assert cli.main(["corpus_layout_score.py", "--help"]) == 0
    out = capsys.readouterr().out
    assert "manifest" in out and "--json" in out


def test_cli_bad_manifest_exits_2_without_compiling(cli, tmp_path, capsys):
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "missing.docx"}]})
    assert cli.main(["corpus_layout_score.py", str(m)]) == 2
    assert "manifest 不合法" in capsys.readouterr().err


def test_cli_rejects_report_into_repo_output_dir(cli, tmp_path, capsys):
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"}]})
    with pytest.raises(SystemExit, match="拒绝"):
        cli.main(["corpus_layout_score.py", str(m),
                  "--json", str(ROOT / "output" / "x.json")])


def test_cli_only_unknown_name_exits_2(cli, tmp_path, capsys):
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"}]})
    assert cli.main(["corpus_layout_score.py", str(m), "--only", "不存在"]) == 2
    assert "--only" in capsys.readouterr().err


def test_cli_limit_must_be_positive(cli, tmp_path, capsys):
    _touch(tmp_path, "a.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"}]})
    assert cli.main(["corpus_layout_score.py", str(m), "--limit", "0"]) == 2
    assert "--limit" in capsys.readouterr().err


def test_run_case_passes_manifest_doc_as_source(cli, tmp_path, monkeypatch):
    """A3：manifest 的 ``doc`` 必须作为 ``source`` 传给打分器（目录域迁移语义）。"""
    import types

    import earlyz.validation.layout_fidelity as lf
    from earlyz.validation.corpus_scoring import ManifestCase

    _touch(tmp_path, "src.docx", "tpl.docx")
    case = ManifestCase(name="甲", template=(tmp_path / "tpl.docx").resolve(),
                        doc=(tmp_path / "src.docx").resolve(),
                        template_rel="tpl.docx", doc_rel="src.docx")
    product = tmp_path / "w" / "甲" / "out.docx"
    product.parent.mkdir(parents=True, exist_ok=True)
    product.write_bytes(b"PK\x03\x04")

    class _Res:
        transaction = type("Tx", (), {"output_path": str(product)})()

    seen: dict[str, object] = {}

    def fake_compile(doc, **kw):
        seen["compiled_doc"] = doc
        return _Res()

    def fake_eval(prod, tpl, *, spec=None, source=None):
        seen["eval"] = (prod, tpl, source)
        return type("R", (), {"items": [_item("目录域(TOC)", "N-A")]})()

    fake_fc = types.ModuleType("earlyz.pipeline.format_compiler")
    fake_fc.compile_document = fake_compile
    monkeypatch.setitem(sys.modules, "earlyz.pipeline.format_compiler", fake_fc)
    monkeypatch.setattr(lf, "evaluate_layout_fidelity", fake_eval)

    r = cli._run_case(case, tmp_path / "w")
    assert not r.error, r.error
    assert seen["compiled_doc"] == case.doc
    assert seen["eval"] == (str(product), case.template, case.doc)
    assert r.not_applicable == 1        # N-A 不影响 exit code
    assert r.exit_code == 0


def test_cli_limit_only_and_reports_with_fake_runner(cli, tmp_path, monkeypatch):
    """--limit / --only 的过滤语义 + JSON/Markdown 落盘（用假 runner，不编译）。"""
    _touch(tmp_path, "a.docx", "b.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"},
        {"name": "乙", "template": "t.docx", "doc": "b.docx"},
    ]})
    seen: list[str] = []

    def fake(case, workdir, **_):        # **_：main 现在透传渲染依赖（EZI-0036）
        seen.append(case.name)
        return CaseResult(name=case.name, template=case.template_rel, doc=case.doc_rel,
                          items=[_item("正文主字号(pt)", "PASS", 12.0, 12.0)],
                          duration_s=324.1)

    monkeypatch.setattr(cli, "_run_case", fake)
    out_json, out_md = tmp_path / "out.json", tmp_path / "out.md"
    code = cli.main(["corpus_layout_score.py", str(m), "--limit", "1",
                     "--json", str(out_json), "--md", str(out_md),
                     "--project-pairs", "153", "--workdir", str(tmp_path / "w")])
    assert code == 0
    assert seen == ["甲"]
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["cases"][0]["duration_s"] == 324.1
    assert payload["summary"]["duration_s"]["max"] == 324.1
    assert payload["summary"]["projection"]["pairs"] == 153
    md = out_md.read_text(encoding="utf-8")
    assert "耗时" in md and "13.8" in md and "| 耗时(s) |" in md

    seen.clear()
    assert cli.main(["corpus_layout_score.py", str(m), "--only", "乙", "-q",
                     "--workdir", str(tmp_path / "w")]) == 0
    assert seen == ["乙"]


def test_cli_summary_says_how_many_cases_could_not_run(cli, tmp_path, monkeypatch, capsys):
    """CLI 末行必须报出「N 组失败（跑不起来）」并给出原因；退出码仍是 2（A2）。"""
    _touch(tmp_path, "a.docx", "b.docx", "t.docx")
    m = _write_manifest(tmp_path, {"cases": [
        {"name": "甲", "template": "t.docx", "doc": "a.docx"},
        {"name": "乙", "template": "t.docx", "doc": "b.docx"},
    ]})

    def fake(case, workdir, **_):        # **_：main 现在透传渲染依赖（EZI-0036）
        if case.name == "乙":
            return CaseResult(name=case.name, template=case.template_rel, doc=case.doc_rel,
                              error="TypeError: 'bool' object is not iterable")
        return CaseResult(name=case.name, template=case.template_rel, doc=case.doc_rel,
                          items=[_item("正文主字号(pt)", "PASS", 12.0, 12.0)])

    monkeypatch.setattr(cli, "_run_case", fake)
    out_md = tmp_path / "out.md"
    code = cli.main(["corpus_layout_score.py", str(m), "--md", str(out_md),
                     "--workdir", str(tmp_path / "w")])
    assert code == 2                                  # 有组跑不起来 → 2，语义不变
    out = capsys.readouterr().out
    assert "1 组失败（跑不起来）" in out
    assert "未跑起来：乙" in out
    md = out_md.read_text(encoding="utf-8")
    assert "TypeError: 'bool' object is not iterable" in md
    assert "跑不起来的组：1" in md


# ────────────────── 元基准：N-A 占比 / 死指标 / 恒 N-A（EZI-0031 A1/A2） ──────────────────
# 背景：判定层改了 9 轮，却没有一把尺子检查「尺子的分母」是不是虚的。这里钉死三件事：
# 每项 N-A 占比、超过一半打【疑似死指标】、全部组恒 N-A 必须显式报警。


def _health_rows() -> list[CaseResult]:
    """4 组 × 4 项，N-A 占比分别 100% / 75% / 50% / 0%。"""
    out = []
    for i, (na_header, na_h3, na_body) in enumerate([
        ("N-A", "N-A", "N-A"),
        ("N-A", "N-A", "N-A"),
        ("N-A", "N-A", "PASS"),
        ("N-A", "PASS", "PASS"),
    ]):
        out.append(_result(f"g{i}", [
            _item("页眉字号(pt)", na_header, category="页眉页脚"),
            _item("三级标题字号(pt)", na_h3, category="标题"),
            _item("正文主字号(pt)", na_body, category="正文"),
            _item("正文对齐(jc)", "PASS", category="正文"),
        ]))
    return out


def test_item_na_ratio_flags_dead_metric_only_when_over_limit():
    """A1：每项 N-A 占比可见；> 50% 打【疑似死指标】，恰好 50% 不打。"""
    s = summarize(_health_rows())
    rows = {i["name"]: i for i in s["items"]}
    assert rows["页眉字号(pt)"]["na_ratio"] == 1.0
    assert rows["页眉字号(pt)"]["cases"] == 4 and rows["页眉字号(pt)"]["judged"] == 0
    assert rows["页眉字号(pt)"]["suspect_dead"] is True
    assert rows["页眉字号(pt)"]["constant_na"] is True

    assert rows["三级标题字号(pt)"]["na_ratio"] == 0.75
    assert rows["三级标题字号(pt)"]["suspect_dead"] is True
    assert rows["三级标题字号(pt)"]["constant_na"] is False   # 还有 1 组可判，不是死的

    # 边界：恰好一半 = 没超过上限（刻意的 > 而不是 >=，一半样本还能判）
    assert rows["正文主字号(pt)"]["na_ratio"] == 0.5
    assert rows["正文主字号(pt)"]["suspect_dead"] is False
    assert NA_RATIO_LIMIT == 0.5

    assert rows["正文对齐(jc)"]["na_ratio"] == 0.0
    assert rows["正文对齐(jc)"]["suspect_dead"] is False

    # 汇总层：超阈项按占比降序，恒 N-A 单列
    assert [m["name"] for m in s["suspect_dead_metrics"]] == ["页眉字号(pt)", "三级标题字号(pt)"]
    assert [m["name"] for m in s["constant_na_items"]] == ["页眉字号(pt)"]
    assert s["na_ratio"] == pytest.approx(0.5625)      # 9/16 项次
    assert s["na_ratio_limit"] == NA_RATIO_LIMIT


def test_constant_na_items_are_alarmed_at_top_of_report():
    """A2：恒 N-A 的项必须在报告顶部点名（不许静默占着判定项名单）。"""
    md = render_markdown(build_payload("m.json", _health_rows()))
    head = md.split("## 分母健康度")[0]
    assert CONSTANT_NA_MARK in head
    assert "页眉字号(pt)" in head
    assert "4 组全部 N-A，0 可判" in head            # 项名 + N-A 组数 + 可判组数
    assert "不构成任何覆盖" in head

    assert "## 分母健康度" in md
    assert f"- N-A 占比上限：{NA_RATIO_LIMIT:.0%}" in md
    assert DEAD_METRIC_MARK in md
    assert "| 项名 | 类目 | 组数 | N-A | 可判 | N-A 占比 | 标记 |" in md
    assert "| 页眉字号(pt) | 页眉页脚 | 4 | 4 | 0 | 100% | 【疑似死指标】【恒为 N-A】 |" in md
    assert "| 三级标题字号(pt) | 标题 | 4 | 3 | 1 | 75% | 【疑似死指标】 |" in md


def test_item_table_shows_na_ratio_and_dash_instead_of_fake_zero():
    """0/0 不许写成 0%——「没判」和「全错」必须长得不一样。"""
    md = render_markdown(build_payload("m.json", _health_rows()))
    section = md.split("## 逐项通过率")[1].split("## 失败聚类")[0]
    row = next(ln for ln in section.splitlines() if ln.startswith("| 页眉字号(pt) |"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[5] == "4"          # N-A
    assert cells[6] == "100%"       # N-A 占比
    assert cells[7] == "—"          # 通过率：无可判样本，不是 0%
    full = next(ln for ln in section.splitlines() if ln.startswith("| 正文对齐(jc) |"))
    assert [c.strip() for c in full.strip("|").split("|")][7] == "100%"


def test_report_health_section_appears_even_for_payload_without_health_keys():
    """老结果 JSON（先于本 issue 生成）没有 health 字段，报告也必须照样报警。"""
    payload = build_payload("m.json", _health_rows())
    for key in ("na_ratio", "na_ratio_limit", "suspect_dead_metrics", "constant_na_items"):
        payload["summary"].pop(key, None)
    for it in payload["summary"]["items"]:
        for key in ("na_ratio", "suspect_dead", "constant_na"):
            it.pop(key, None)
    md = render_markdown(payload)
    assert CONSTANT_NA_MARK in md
    assert "页眉字号(pt)" in md.split("## 分母健康度")[0]
    health = metric_health(payload["summary"]["items"])
    assert [m["name"] for m in health["constant_na_items"]] == ["页眉字号(pt)"]


def test_metric_health_ignores_items_without_any_case():
    """没出现过（cases=0）的项不算死指标，避免除零被当成 100%。"""
    health = metric_health([{"name": "空项", "cases": 0, "judged": 0, "not_applicable": 0}])
    assert health["na_ratio"] == 0.0
    assert health["suspect_dead_metrics"] == []
    assert health["constant_na_items"] == []


# ──────────────── 口径变更的只读对照（EZI-0031 A3） ────────────────


def _payload(cases: list[tuple[str, list[dict]]]) -> dict:
    """造一份与 harness 写盘同形的结果 JSON（build_payload 的真实结构）。"""
    results = [_result(name, items) for name, items in cases]
    return build_payload("m.json", results, generated_at="2026-11-16T00:00:00")


def test_compare_lists_flips_worst_first_with_counts():
    old = _payload([
        ("g1", [_item("正文行距", "FAIL", "360/auto", "460/exact"),
                _item("页边距", "PASS", 1, 1),
                _item("页眉字号", "N-A")]),
        ("g2", [_item("正文行距", "PASS", "360/auto", "360/auto"),
                _item("页边距", "FAIL", 1, 2),
                _item("页眉字号", "N-A")]),
    ])
    new = _payload([
        ("g1", [_item("正文行距", "PASS", "360/auto", "360/auto"),
                _item("页边距", "FAIL", 1, 3),
                _item("页眉字号", "PASS", 10, 10)]),
        ("g2", [_item("正文行距", "PASS", "360/auto", "360/auto"),
                _item("页边距", "FAIL", 1, 2),
                _item("页眉字号", "N-A")]),
    ])
    cmp = compare_payloads(old, new)
    assert cmp["cases_compared"] == 2 and cmp["verdicts_compared"] == 6
    assert [(f["item"], f["case"], f["old"], f["new"]) for f in cmp["flips"]] == [
        ("页边距", "g1", "PASS", "FAIL"),      # 恶化排最前
        ("正文行距", "g1", "FAIL", "PASS"),    # 改善第二
        ("页眉字号", "g1", "N-A", "PASS"),      # 覆盖变化最后
    ]
    assert (cmp["regressed"], cmp["improved"], cmp["coverage_changed"]) == (1, 1, 1)
    assert cmp["flip_counts"] == {"FAIL→PASS": 1, "N-A→PASS": 1, "PASS→FAIL": 1}
    assert cmp["score_delta"] == pytest.approx(0.1)   # 2/4 → 3/5
    assert (cmp["judged_delta"], cmp["na_delta"]) == (1, -1)
    # 分母变动：页眉字号从「判不了」变成「判得了」，这类位移必须被看见
    assert cmp["denominator_shift"] == [{
        "item": "页眉字号", "old_cases": 2, "new_cases": 2,
        "old_judged": 0, "new_judged": 1, "old_na": 2, "new_na": 1,
    }]
    # 翻转条目要带证据：两侧的期望与实测都在（口径变更常同时改期望和实测）
    margin = cmp["flips"][0]
    assert (margin["old_expected"], margin["expected"]) == (1, 1)
    assert (margin["old_actual"], margin["actual"]) == (1, 3)


def test_compare_reports_identical_results_as_no_flip():
    payload = _payload([("g1", [_item("正文行距", "PASS", 1, 1)])])
    cmp = compare_payloads(payload, payload)
    assert cmp["flips"] == [] and cmp["flip_counts"] == {}
    assert cmp["score_delta"] == 0.0 and cmp["denominator_shift"] == []
    md = render_comparison_markdown(cmp)
    assert "（没有 verdict 翻转：1 项的判定完全一致）" in md


def test_compare_reports_items_missing_on_either_side():
    old = _payload([("g1", [_item("旧项", "PASS"), _item("同项", "PASS")])])
    new = _payload([("g1", [_item("新项", "FAIL"), _item("同项", "PASS")])])
    cmp = compare_payloads(old, new)
    assert cmp["flips"] == []
    assert cmp["only_in_baseline"] == [{"case": "g1", "item": "旧项", "verdict": "PASS"}]
    assert cmp["only_in_current"] == [{"case": "g1", "item": "新项", "verdict": "FAIL"}]
    md = render_comparison_markdown(cmp)
    assert "只在基线里有" in md and "`g1` / 旧项" in md
    assert "只在现行里有" in md and "`g1` / 新项" in md


def test_compare_markdown_has_the_four_required_columns():
    """A3 要求翻转清单至少含：项名 / 组 / 旧 verdict / 新 verdict（外加两侧证据）。"""
    old = _payload([("g1", [_item("正文行距", "FAIL", "360/auto", "460/exact")])])
    new = _payload([("g1", [_item("正文行距", "PASS", "360/auto", "360/auto")])])
    md = render_comparison_markdown(compare_payloads(old, new, baseline_label="old.json"))
    assert "| 项名 | 组 | 旧 verdict | 新 verdict | 旧期望 → 新期望 | 旧实测 → 新实测 |" in md
    assert "| 正文行距 | g1 | FAIL | PASS | 360/auto | 460/exact → 360/auto |" in md
    assert "翻转 **1** 项" in md and "`old.json`" in md
    assert "## 分母变动" not in md            # 没有分母变化就别加空表


@pytest.mark.parametrize("bad,match", [
    ([], "必须是结果 JSON 的对象"),
    ({}, "缺 `cases` 或为空"),
    ({"cases": []}, "缺 `cases` 或为空"),
    ({"cases": [{"name": "g1"}]}, "缺 `items`"),
    ({"cases": [{"items": []}]}, "缺 `name`"),
])
def test_verdict_map_rejects_payloads_that_are_not_harness_output(bad, match):
    """读错文件时不许产出「0 项翻转」——空对照等于假装口径没变。"""
    with pytest.raises(ValueError, match=match):
        verdict_map(bad)


def test_verdict_map_rejects_duplicate_item_in_same_case():
    payload = {"cases": [{"name": "g1", "items": [_item("a", "PASS"), _item("a", "FAIL")]}]}
    with pytest.raises(ValueError, match="重复出现"):
        verdict_map(payload)


def test_load_result_payload_reads_real_shape_and_rejects_bad_files(tmp_path):
    good = _payload([("g1", [_item("a", "PASS")])])
    p = tmp_path / "r.json"
    p.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
    loaded = load_result_payload(p)
    assert loaded["cases"][0]["name"] == "g1"
    assert loaded["summary"]["passed"] == 1

    with pytest.raises(ValueError, match="不存在"):
        load_result_payload(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="不是合法 JSON"):
        load_result_payload(bad)


def test_compare_cli_writes_markdown_and_json(tmp_path, capsys):
    old = _payload([("g1", [_item("正文行距", "FAIL", "360/auto", "460/exact")])])
    new = _payload([("g1", [_item("正文行距", "PASS", "360/auto", "360/auto")])])
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    b.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
    md_path, json_path = tmp_path / "cmp.md", tmp_path / "cmp.json"

    code = corpus_main(["--baseline-json", str(a), "--current-json", str(b),
                        "--md", str(md_path), "--json", str(json_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "翻转 1 项" in out and "FAIL→PASS" in out and "正文行距" in out
    assert "verdict 翻转清单" in md_path.read_text(encoding="utf-8")
    assert json.loads(json_path.read_text(encoding="utf-8"))["flips"][0]["new"] == "PASS"

    assert corpus_main(["--baseline-json", str(a), "--current-json", str(b), "-q"]) == 0
    assert capsys.readouterr().out == ""


def test_compare_cli_bad_input_exits_2(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert corpus_main(["--baseline-json", str(bad), "--current-json", str(bad)]) == 2
    assert "对照失败" in capsys.readouterr().err


# ────────────────────────── 渲染口径 renderer / step_5_95（EZI-0036） ──────────────────────────
#
# 守什么：harness 必须把渲染依赖真的传进 compile_document（否则 5.95 永远不跑），
# 报告必须写出「这次是哪种口径」；老结果 JSON 没有这两个键时不许崩、也不许假装有渲染器。


def test_payload_omits_caliber_keys_when_caller_gives_none():
    """老调用点不传 renderer/step_5_95 → 载荷形状必须与改造前逐键一致。"""
    payload = build_payload("m.json", [_result("g1", [_item("a", "PASS")])])
    assert "renderer" not in payload and "step_5_95" not in payload


def test_payload_and_case_record_renderer_and_step_5_95():
    r = _result("g1", [_item("a", "PASS")], renderer="word", step_5_95="ran")
    payload = build_payload("m.json", [r], renderer="word", step_5_95="ran")
    json.dumps(payload, ensure_ascii=False)
    assert (payload["renderer"], payload["step_5_95"]) == ("word", "ran")
    case = payload["cases"][0]
    assert (case["renderer"], case["step_5_95"]) == ("word", "ran")


def test_case_dict_omits_caliber_when_unknown():
    """没走到编译（或老结果）时不许默认成 none/ran——缺键就是「未记录」。"""
    d = _result("g1", [_item("a", "PASS")]).as_dict()
    assert "renderer" not in d and "step_5_95" not in d


def test_markdown_header_reports_renderer_and_step_5_95():
    md = render_markdown(build_payload(
        "m.json", [_result("g1", [_item("a", "PASS")], renderer="word", step_5_95="ran")],
        renderer="word", step_5_95="ran"))
    assert "renderer=word" in md
    assert "step_5_95=ran" in md
    assert "5.95 跨页续表真的执行了" in md


def test_markdown_header_explains_skipped_reasons():
    md = render_markdown(build_payload(
        "m.json", [_result("g1", [_item("a", "PASS")])],
        renderer="word", step_5_95="skipped:未声明table_continued_label"))
    assert "step_5_95=skipped:未声明table_continued_label" in md
    assert "table_continued_label" in md
    md2 = render_markdown(build_payload(
        "m.json", [_result("g1", [_item("a", "PASS")])],
        renderer="none", step_5_95="skipped:无渲染器"))
    assert "renderer=none" in md2 and "5.95 整段跳过" in md2


def test_markdown_marks_old_payload_caliber_as_unrecorded():
    """老结果 JSON（无 renderer/step_5_95）→ 写「未记录」，且不得崩。"""
    results = [_result("g1", [_item("a", "PASS")])]
    old = {"manifest": "m.json", "cases": [r.as_dict() for r in results],
           "summary": summarize(results)}
    md = render_markdown(old)
    assert "renderer=（未记录" in md and "no-renderer" in md
    assert "step_5_95=（未记录" in md


def test_step_5_95_headline_single_mixed_and_empty():
    one = [_result("g1", [], step_5_95="ran")]
    assert step_5_95_headline(one) == "ran"
    mixed = [_result("g1", [], step_5_95="ran"),
             _result("g2", [], step_5_95="skipped:无渲染器"),
             _result("g3", [], step_5_95="ran")]
    assert step_5_95_headline(mixed).startswith("mixed（")
    assert "ran=2" in step_5_95_headline(mixed)
    assert step_5_95_headline([_result("g1", [])]) == ""


def test_cli_render_bundle_default_is_no_render(cli):
    """默认路径不许碰渲染链：不探测 Word、不找 LibreOffice。"""
    assert cli.build_render_bundle(False) == (None, None, "none")


def test_cli_step_5_95_state_reads_artifacts_only(cli):
    class _R:
        def __init__(self, artifacts):
            self.artifacts = artifacts

    assert cli.step_5_95_state(_R({"continued_split": {"changed": True}}), "word") == "ran"
    assert cli.step_5_95_state(_R({"error": "x"}), "word") == "skipped:未声明table_continued_label"
    assert cli.step_5_95_state(_R({}), "word") == "skipped:未声明table_continued_label"
    assert cli.step_5_95_state(_R({}), "none") == "skipped:无渲染器"
    # 没有 artifacts 属性的对象（异常/老返回）也不许炸
    assert cli.step_5_95_state(object(), "none") == "skipped:无渲染器"


def test_cli_run_case_forwards_render_deps_and_records_step(cli, monkeypatch, tmp_path):
    """A1 的核心：word_render_callback / libreoffice_path 必须真的进 compile_document。"""
    product = tmp_path / "product.docx"
    product.write_bytes(b"PK\x03\x04")
    captured: dict = {}

    class _Tx:
        output_path = str(product)

    class _Result:
        transaction = _Tx()
        artifacts = {"continued_split": {"changed": True, "split_count": 2}}

    def fake_compile(doc, **kwargs):
        captured["doc"] = doc
        captured.update(kwargs)
        return _Result()

    class _Report:
        items = [_item("a", "PASS")]

    monkeypatch.setattr("earlyz.pipeline.format_compiler.compile_document", fake_compile)
    monkeypatch.setattr("earlyz.validation.layout_fidelity.evaluate_layout_fidelity",
                        lambda *a, **kw: _Report())

    case = ManifestCase(name="甲", template=tmp_path / "t.docx", doc=tmp_path / "a.docx")
    cb, lo = object(), "C:/LibreOffice/soffice.exe"
    r = cli._run_case(case, tmp_path, word_cb=cb, lo_path=lo, renderer="word")

    assert r.error == ""
    assert captured["word_render_callback"] is cb
    assert captured["libreoffice_path"] == lo
    assert (r.renderer, r.step_5_95) == ("word", "ran")
    assert r.as_dict()["step_5_95"] == "ran"


def test_cli_run_case_default_passes_no_renderer(cli, monkeypatch, tmp_path):
    """不加开关时 compile_document 收到的仍是 None/None（与改造前一致）。"""
    product = tmp_path / "product.docx"
    product.write_bytes(b"PK\x03\x04")
    captured: dict = {}

    class _Tx:
        output_path = str(product)

    class _Result:
        transaction = _Tx()
        artifacts = {}

    monkeypatch.setattr("earlyz.pipeline.format_compiler.compile_document",
                        lambda doc, **kw: (captured.update(kw), _Result())[1])

    class _Report:
        items = [_item("a", "PASS")]

    monkeypatch.setattr("earlyz.validation.layout_fidelity.evaluate_layout_fidelity",
                        lambda *a, **kw: _Report())
    case = ManifestCase(name="甲", template=tmp_path / "t.docx", doc=tmp_path / "a.docx")
    r = cli._run_case(case, tmp_path)
    assert captured["word_render_callback"] is None
    assert captured["libreoffice_path"] is None
    assert (r.renderer, r.step_5_95) == ("none", "skipped:无渲染器")
