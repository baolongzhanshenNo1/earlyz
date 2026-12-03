"""EZI-0043：``scripts/judge_health.py``（尺子体检）的单测——**不真编译、不开 Word**。

为什么单测不编译 43 对里那 3 对真样本：那是 G3 门禁自己的活（``wfk gate EZI-0043 g3``，
900s 预算）；单测要的是**每个变异都真的把对应判定项打成 FAIL**，所以用一份手工合成的
最小 docx 当模板/产物（判定层对「产物 == 模板」必然全 PASS），再逐个施加变异。
这样 5 个变异各有一条真实 verdict，不靠 mock 判定结果。

覆盖：

* 基线：合成样本 5 个目标项都存在且 PASS（项名漂移会在这里直接红）；
* 5 个变异：M1 字号 / M2 首行缩进 / M3 一级标题对齐 / M4 左边距 / M5 行距，
  每个都必须把对应项打成 FAIL；
* ``run_health`` 的 JSON 契约：``good_fail / mutations_caught / na_ratio /
  dead_metrics / elapsed_s``；
* ``main()`` 退出码：全绿 0；好样本有 FAIL 1；N-A 超阈值 2；
  ``--selftest-break-judge`` 注入恒判 PASS 的假尺子 → 体检抓到 → 2；
  以及「假尺子都没抓到（体检自己瞎了）」时必须 1，不许无条件 2。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "judge_health.py"

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

#: 注入式 spec：不依赖 ``compile_format_spec``，把 5 个目标项的规则直接钉死。
#: 期望值与下面的合成 docx 一致，所以「产物=模板」时全 PASS。
SPEC = {
    "structure": {},
    "rules": [
        {"selector": {"semantic_role": "body"},
         "expected": {"font_size_pt": 12.0, "font_east_asia": "宋体",
                      "ind_first_line_chars": 200, "jc": "both"}},
        {"selector": {"semantic_role": "heading1"},
         "expected": {"font_size_pt": 22.0, "font_east_asia": "黑体", "jc": "center"}},
    ],
}

TARGETS = {
    "M1": "正文主字号(pt)",
    "M2": "正文首行缩进(字符)",
    "M3": "一级标题对齐(jc)",
    "M4": "页边距(top/right/bottom/left)",
    "M5": "正文行距(line/lineRule)",
}


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("judge_health_cli", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass 按 cls.__module__ 反查 sys.modules，按路径 import 必须先登记
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _body_para(i: int) -> str:
    return (
        '<w:p><w:pPr><w:jc w:val="both"/>'
        '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
        '<w:spacing w:line="360" w:lineRule="auto"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:eastAsia="宋体"/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr>'
        f'<w:t>这是正文段落 {i}，用于尺子体检的合成样本。</w:t></w:r></w:p>'
    )


def _build_docx(path: Path) -> Path:
    """最小合法 docx：1 个一级标题 + 6 段正文 + 1 节页边距。"""
    heading = (
        '<w:p><w:pPr><w:outlineLvl w:val="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:eastAsia="黑体"/><w:sz w:val="44"/><w:szCs w:val="44"/></w:rPr>'
        '<w:t>第一章 绪论</w:t></w:r></w:p>'
    )
    sect = (
        '<w:sectPr><w:pgMar w:top="1440" w:right="1800" w:bottom="1440" '
        'w:left="1800" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>'
    )
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {W_NS}><w:body>{heading}"
        + "".join(_body_para(i) for i in range(1, 7))
        + f"{sect}</w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:styles {W_NS}><w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:eastAsia="宋体"/><w:sz w:val="24"/></w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/></w:style></w:styles>'
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/></Types>',
        )
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _judge(product, template, *, source=None):
    """真判定层 + 注入 spec；测试不 mock 任何 verdict。"""
    from earlyz.validation.layout_fidelity import evaluate_layout_fidelity

    return evaluate_layout_fidelity(product, template, spec=SPEC, source=source)


def _relabeled(report, verdict):
    """把报告里的 verdict 全改成一个值（frozen dataclass → 重建）。"""
    from earlyz.validation.layout_fidelity import LayoutItem, LayoutReport

    items = [LayoutItem(i.name, i.expected, i.actual, verdict, i.category, i.note)
             for i in report.items]
    return LayoutReport(product=report.product, template=report.template,
                        items=items, source=report.source)


@pytest.fixture(scope="module")
def base_docx(tmp_path_factory) -> Path:
    return _build_docx(tmp_path_factory.mktemp("judge_health_fixture") / "template.docx")


@pytest.fixture
def sample(mod, base_docx):
    return mod.Sample(name="合成样本", covers="单测", product=str(base_docx),
                      template=str(base_docx), source=None)


# ────────────────────────────── 基线 ──────────────────────────────


def test_baseline_green_and_targets_present(base_docx):
    """产物==模板 → 0 FAIL；5 个目标项必须真实存在（项名漂移会红）。"""
    report = _judge(str(base_docx), str(base_docx))
    assert report.failed == 0, [i.as_dict() for i in report.items if i.verdict == "FAIL"]
    names = {i.name: i.verdict for i in report.items}
    for target in TARGETS.values():
        assert names.get(target) == "PASS", f"判定层没有可判的「{target}」：{sorted(names)}"


# ────────────────────────────── 5 个变异 ──────────────────────────────


@pytest.mark.parametrize("code", ["M1", "M2", "M3", "M4", "M5"])
def test_mutation_caught(mod, base_docx, tmp_path, code):
    """每个变异都必须把对应判定项打成 FAIL（不是「变了就算」）。"""
    target = TARGETS[code]
    mutated = tmp_path / f"{code}.docx"
    applied = mod.apply_mutation(base_docx, mutated, code)
    assert applied >= 1, f"{code} 在合成样本上不可施（0 处命中）"

    report = _judge(str(mutated), str(base_docx))
    item = next((i for i in report.items if i.name == target), None)
    assert item is not None, f"{code} 的目标项「{target}」不在判定结果里：{[i.name for i in report.items]}"
    assert item.verdict == "FAIL", (
        f"{code} 没打穿「{target}」：verdict={item.verdict} "
        f"expected={item.expected!r} actual={item.actual!r}"
    )


def test_mutation_does_not_change_item_set(mod, base_docx, tmp_path):
    """变异只改值，不增删判定项——否则「命中」可能只是项名换了。"""
    base_names = [i.name for i in _judge(str(base_docx), str(base_docx)).items]
    for code in TARGETS:
        mutated = tmp_path / f"{code}-set.docx"
        mod.apply_mutation(base_docx, mutated, code)
        assert [i.name for i in _judge(str(mutated), str(base_docx)).items] == base_names


# ────────────────────────────── 体检结果 / JSON ──────────────────────────────


def test_run_health_payload(mod, sample, tmp_path):
    res = mod.run_health([sample], judge=_judge, workdir=tmp_path)
    payload = res.payload()
    assert payload["good_fail"] == 0
    assert payload["mutations_caught"] == "5/5"
    assert payload["na_ratio"] <= 0.60
    assert set(payload) == {"good_fail", "mutations_caught", "na_ratio",
                            "dead_metrics", "elapsed_s"}
    assert all(m.caught for m in res.mutations)
    # 合成样本里 2/3 级标题、目录、页眉页脚、题注、分节数都不可判 → 必须如实列出
    assert "目录域(TOC)" in payload["dead_metrics"]


def test_main_writes_json_and_exits_zero(mod, sample, tmp_path):
    out = tmp_path / "health.json"
    code = mod.main(["--json", str(out), "--workdir", str(tmp_path)], judge=_judge,
                    samples=[sample])
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["good_fail"] == 0
    assert payload["mutations_caught"] == "5/5"


def test_good_fail_exits_one(mod, sample, tmp_path):
    """好样本被打成 FAIL → 1（这是「尺子把对的判错」，不是 N-A 问题）。"""
    def judge_one_fail(product, template, *, source=None):
        report = _judge(product, template, source=source)
        from earlyz.validation.layout_fidelity import LayoutItem, LayoutReport

        items = [LayoutItem(i.name, i.expected, i.actual,
                            "FAIL" if i.name == "正文主字号(pt)" else i.verdict,
                            i.category, i.note) for i in report.items]
        return LayoutReport(product=report.product, template=report.template,
                            items=items, source=report.source)

    code = mod.main(["--workdir", str(tmp_path)], judge=judge_one_fail, samples=[sample])
    assert code == 1


def test_na_over_limit_exits_two(mod, sample, tmp_path):
    """N-A 占比超阈值 → 2（分母被吃掉时，全绿也不可信）。"""
    def judge_all_na(product, template, *, source=None):
        return _relabeled(_judge(product, template, source=source), "N-A")

    out = tmp_path / "na.json"
    code = mod.main(["--json", str(out), "--max-na-ratio", "0.50", "--workdir", str(tmp_path)],
                    judge=judge_all_na, samples=[sample])
    assert code == 2
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["na_ratio"] == 1.0


def test_na_at_limit_passes(mod, sample, tmp_path):
    """阈值是闭区间：na_ratio == 上限不算超（只有 > 才 exit 2）。"""
    def judge_all_na(product, template, *, source=None):
        return _relabeled(_judge(product, template, source=source), "N-A")

    at_limit = mod.run_health([sample], judge=judge_all_na, workdir=tmp_path)
    assert at_limit.na_ratio == 1.0
    assert mod.decide_exit(at_limit, max_na_ratio=1.0) == 1   # 只差「没抓到变异」
    assert mod.decide_exit(at_limit, max_na_ratio=0.999) == 2  # 超一点就是 2


# ────────────────────────────── 假尺子自检 ──────────────────────────────


def test_selftest_break_judge_exits_two(mod, sample, tmp_path):
    """注入「恒判 PASS」的假尺子：好样本仍 0 FAIL，但变异全抓不到 → 必须被抓到（2）。"""
    code = mod.main(["--selftest-break-judge", "--workdir", str(tmp_path)],
                    judge=_judge, samples=[sample])
    assert code == 2


def test_selftest_returns_one_when_health_is_blind(mod, sample, tmp_path, monkeypatch):
    """反例：没有变异项时「0/0」会被误当成全绿——自检必须报 1，不许无条件 2。"""
    monkeypatch.setattr(mod, "MUTATIONS", ())
    code = mod.main(["--selftest-break-judge", "--workdir", str(tmp_path)],
                    judge=_judge, samples=[sample])
    assert code == 1


def test_break_judge_flips_every_verdict(mod, base_docx):
    """自检用的假尺子确实把每条 verdict 都翻成 PASS（否则自检没有意义）。"""
    real = _judge(str(base_docx), str(base_docx))
    fake = mod.break_judge(_judge)(str(base_docx), str(base_docx))
    assert [i.name for i in fake.items] == [i.name for i in real.items]
    assert all(i.verdict == "PASS" for i in fake.items)
    assert any(i.verdict != "PASS" for i in real.items)   # 真尺子至少有 N-A
