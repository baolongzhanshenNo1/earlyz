# -*- coding: utf-8 -*-
"""「一、」标题的形态判据 + 标题检查口径 —— 2026-10-31 校准。

背景（用户那轮的着力点）：评分器补上「一、」编号形态后，heading 失败从 0 涨到
57/199。逐段取证发现两类问题混在一起：

1. **判据太窄（引擎侧）**：`_looks_like_heading_shape` 把「、」「：」当句读，
   「四、提交投标文件截止时间、开标时间和地点」「三、获取招标文件：」这类真标题
   被判进正文（全库 13 处漏判全部落在这两类）。
2. **选样太宽（评分器侧）**：模板的目录条目（`一、绪 论1`、`一、投标须知前附表８`）
   与正文条款、字段行都按「一、开头」收进标题池，`mode()` 随后算出一个模板里
   根本不存在的期望值（实测 52/222 个模板样本是目录条目），产物正确也被判错。

手标 126 段（10 份真实语料）校准结果：

    现行闸门（禁 。；，、：）      P=1.00 R=0.82
    放宽「、」+尾冒号              P=0.96 R=0.99
    + 再加「比相邻正文短 50%/60%」  无增益 —— 长度比不是判别信号

所以本文件钉死两件事：**放宽后的文本判据**、**标题检查按模板证据逐段配对**。
"""
from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

import pytest

from earlyz.ir.analyzer import (_is_cn_numbered_heading, _is_numeric_heading,
                               _looks_like_numbered_heading, analyze_document)

_SL_PATH = Path(__file__).resolve().parents[1] / "scripts" / "score_layout.py"
_spec = importlib.util.spec_from_file_location("score_layout_under_test", _SL_PATH)
SL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SL)


# ── ① 文本判据本体 ────────────────────────────────────────────────

# 真标题：段内「、」/ 尾冒号都必须放行（旧闸门全判 False）
_HEADINGS = [
    "一、标题要完整、规范",
    "四、提交投标文件截止时间、开标时间和地点",
    "七、劳动合同的变更、解除和终止",
    "二、招标文件的构成、澄清、修改",
    "第3章 系统设计、实现与测试",
]

# 非标题：字段行、正文句、目录条目、超长
_NOT_HEADINGS = [
    "三、获取招标文件：",                                    # 尾冒号=字段/条款标签
    "七、名词解释：",                                       # 合同条款标签（放手会套章标题字号）
    "一、项目编号：ZJXC-LX2023-100",                       # 字段行（冒号后有值）
    "二、采购单位名称：兰溪市卫生健康局",
    "三、实施时间、地点：合同签订后，甲方安排指定地点。",      # 正文句（含 。）
    "七、本规范由研究生院负责解释，自公布之日起实施。",
    "一、标题" + "要" * 45,                                # 超 40 字
    "一、绪论1",                                          # 目录条目（阿拉伯页码尾）
    "二、投标文件否决性条款１４",                            # 目录条目（全角页码尾）
    "一、项目投标报价表………………………………………… 3",           # 目录条目（点线）
]


@pytest.mark.parametrize("text", _HEADINGS)
def test_numbered_shape_accepts_real_headings(text):
    assert _looks_like_numbered_heading(text), text


@pytest.mark.parametrize("text", _NOT_HEADINGS)
def test_numbered_shape_rejects_non_headings(text):
    assert not _looks_like_numbered_heading(text), text


@pytest.mark.parametrize("text,level", [
    ("一、标题要完整、规范", "heading1"),
    ("四、提交投标文件截止时间、开标时间和地点", "heading1"),
    ("第3章 系统设计、实现与测试", "heading1"),
])
def test_classifier_keeps_widened_headings(text, level):
    got = _is_cn_numbered_heading(text) or _is_numeric_heading(text)
    assert got == level, text


def test_field_line_and_sentence_stay_body():
    assert _is_cn_numbered_heading("一、项目编号：ZJXC-LX2023-100") is None
    assert _is_cn_numbered_heading("七、名词解释：") is None
    assert _is_cn_numbered_heading("三、实施时间、地点：合同签订后，甲方安排指定地点。") is None


def test_multilevel_subsection_keeps_old_gate():
    """1.1 / 1.1.1 不放宽：合同条款「4.4.1 …为：」会整批变三级标题（实测 121 段）。"""
    assert _is_numeric_heading("4.4.1乙方向甲方开具发票的要求和时限为：") is None
    assert _is_numeric_heading("2.1项目托管范围及其具体约定为：") is None
    # 不带冒号的照旧是标题
    assert _is_numeric_heading("1.1 研究背景") == "heading2"
    assert _is_numeric_heading("1.3.1 国内研究现状") == "heading3"


# ── ② 文档级：分类真的落在阿拉伯的段上 ─────────────────────────

_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_STYLES = (_DECL + f"<w:styles {_WNS}>"
           '<w:style w:type="paragraph" w:default="1" w:styleId="a">'
           '<w:name w:val="Normal"/></w:style></w:styles>')
_CT = (_DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
       'officedocument.wordprocessingml.document.main+xml"/></Types>')


def _para(text="", sz=None, bold=False, jc=None, outline=None):
    ppr = ""
    inner = ""
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    if outline is not None:
        inner += f'<w:outlineLvl w:val="{outline}"/>'
    if inner:
        ppr = f"<w:pPr>{inner}</w:pPr>"
    rpr = ""
    run = ""
    if sz:
        run += f'<w:sz w:val="{int(round(sz * 2))}"/>'
    if bold:
        run += "<w:b/>"
    if run:
        rpr = f"<w:rPr>{run}</w:rPr>"
    if not text:
        return f"<w:p>{ppr}</w:p>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _mk(path: Path, paras) -> Path:
    doc = (_DECL + f"<w:document {_WNS}><w:body>"
           + "".join(paras) + "<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _STYLES.encode("utf-8"))
    return path


_BODY = "本文档说明项目的基本情况与实施要求，正文段落用于给评分器提供正文格式参考。"


def test_analyzer_roles_on_widened_forms(tmp_path):
    src = _mk(tmp_path / "w.docx", [
        _para("关于项目情况的报告"),
        _para("一、标题要完整、规范"),
        _para("二、项目编号：ZJXC-LX2023-100"),
        _para("三、实施时间、地点：合同签订后，甲方安排指定地点。"),
        _para(_BODY),
    ])
    roles = [p.semantic_role for p in analyze_document(str(src)).paragraphs]
    assert roles[1] == "heading1", "段内「、」的真标题必须仍判标题"
    assert roles[2] == "body", "字段行「标签：值」不是标题"
    assert roles[3] == "body", "含句号的正文句不是标题"


# ── ③ 评分器：模板证据 + 逐段配对 ────────────────────────────────

def _heading_check(tpl: Path, out: Path) -> dict:
    res = SL.score(tpl, out, None)
    return next(c for c in res["checks"] if c["key"] == "heading")


def test_toc_entry_sample_does_not_poison_heading_expectation(tmp_path):
    """模板里的目录条目（10.5pt 小字）不得拉低标题期望值。"""
    tpl = _mk(tmp_path / "tpl.docx", [
        _para("一、项 目 基 本 情 况 3", sz=10.5),
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    good = _mk(tmp_path / "out_good.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, good)
    assert chk["ok"] is True, chk["detail"]
    assert "目录" not in chk["detail"] or "配到 1 个" in chk["detail"]


def test_wrong_heading_size_still_fails(tmp_path):
    tpl = _mk(tmp_path / "tpl2.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    bad = _mk(tmp_path / "out_bad.docx", [
        _para("一、项 目 基 本 情 况", sz=12, bold=False, jc="left", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, bad)
    assert chk["ok"] is False
    assert "字号" in chk["detail"]


def test_product_body_clause_of_same_form_is_not_judged(tmp_path):
    """产物里的正文条款（模板无同名标题段）不该被当标题比对。"""
    tpl = _mk(tmp_path / "tpl3.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    out = _mk(tmp_path / "out3.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="center", outline=0),
        _para("一、经有关部门年检通过且在有效期内的营业执照副本", sz=12),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, out)
    assert chk["ok"] is True, chk["detail"]


def test_start_and_both_are_same_visual_alignment(tmp_path):
    """both(两端对齐) 与 start/left 对单行标题视觉一致，不算差异。"""
    tpl = _mk(tmp_path / "tpl4.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="both", outline=0),
        _para(_BODY, sz=12),
    ])
    out = _mk(tmp_path / "out4.docx", [
        _para("一、项 目 基 本 情 况", sz=16, bold=True, jc="start", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, out)
    assert chk["ok"] is True, chk["detail"]


def test_semantic_heading_is_checked_when_template_has_no_numbered_heading(tmp_path):
    """模板只有「摘 要」这类语义标题、没有编号标题时，标题检查不能整块 N/A。"""
    tpl = _mk(tmp_path / "tpl5.docx", [
        _para("摘　要", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    good = _mk(tmp_path / "out5.docx", [
        _para("摘　要", sz=16, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, good)
    assert chk["ok"] is True, chk["detail"]
    bad = _mk(tmp_path / "out5b.docx", [
        _para("摘　要", sz=14, bold=False, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk2 = _heading_check(tpl, bad)
    assert chk2["ok"] is False, chk2["detail"]


def test_cover_sample_title_with_heading_style_is_not_compared(tmp_path):
    """封面样例标题（带 Heading 样式的校名/题名）不进标题检查——它不是标题规范。"""
    tpl = _mk(tmp_path / "tpl6.docx", [
        _para("某某大学", sz=26, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    out = _mk(tmp_path / "out6.docx", [
        _para("酒店会员管理系统", sz=18, bold=False, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, out)
    assert chk["ok"] is None, chk["detail"]   # 无可比对的标题 → 不可判定，不冒充失败


# ── ④ 模板同级标题多值 → 按合法集合判（2026-10-31） ───────────────

def test_template_multi_value_heading_size_accepts_anyof(tmp_path):
    """模板同级标题两套字号并存（16 与 15 各占一半）时，产物取任一值都算对。

    实测来源：员工保密协议 16pt×3 + 15pt×3、浙江政采公告段 12pt 与格式段 16pt。
    这类模板内部自相矛盾，产物的单一取值不可能同时等于两者，按单值判是纯假失败
    （字号不符 73 项里 41% 的产物值本就在模板取值集合内）。
    """
    tpl = _mk(tmp_path / "tpl_m1.docx", [
        _para("一、甲项要求", sz=16, bold=True, jc="center", outline=0),
        _para("二、乙项要求", sz=15, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    for sz in (15, 16):
        out = _mk(tmp_path / f"out_m1_{sz}.docx", [
            _para("一、甲项要求", sz=sz, bold=True, jc="center", outline=0),
            _para("二、乙项要求", sz=sz, bold=True, jc="center", outline=0),
            _para(_BODY, sz=12),
        ])
        chk = _heading_check(tpl, out)
        assert chk["ok"] is True, f"{sz}pt 应在模板合法集合内: {chk['detail']}"


def test_template_multi_value_outlier_size_still_fails(tmp_path):
    """合法集合只收「占比 ≥25%」的值：模板里只出现一次的离群字号不放过。"""
    tpl = _mk(tmp_path / "tpl_m2.docx", [
        _para("一、甲项要求", sz=16, bold=True, jc="center", outline=0),
        _para("二、乙项要求", sz=16, bold=True, jc="center", outline=0),
        _para("三、丙项要求", sz=16, bold=True, jc="center", outline=0),
        _para("四、丁项要求", sz=16, bold=True, jc="center", outline=0),
        _para("五、戊项要求", sz=11, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    out = _mk(tmp_path / "out_m2.docx", [
        _para("一、甲项要求", sz=11, bold=True, jc="center", outline=0),
        _para("二、乙项要求", sz=11, bold=True, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, out)
    assert chk["ok"] is False, chk["detail"]
    assert "字号" in chk["detail"]


def test_template_inconsistent_bold_does_not_require_bold(tmp_path):
    """模板同级标题本身有粗有不粗时，「未加粗」不算差异。"""
    tpl = _mk(tmp_path / "tpl_m3.docx", [
        _para("一、甲项要求", sz=16, bold=True, jc="center", outline=0),
        _para("二、乙项要求", sz=16, bold=False, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    out = _mk(tmp_path / "out_m3.docx", [
        _para("一、甲项要求", sz=16, bold=False, jc="center", outline=0),
        _para("二、乙项要求", sz=16, bold=False, jc="center", outline=0),
        _para(_BODY, sz=12),
    ])
    chk = _heading_check(tpl, out)
    assert chk["ok"] is True, chk["detail"]
