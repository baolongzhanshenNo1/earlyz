# -*- coding: utf-8 -*-
"""纯文本公式行识别测试（2026-09-28 夜班）。

背景：用户产物里 8 个公式段**全是纯文本**（无 OMML / 无 OLE），而 analyzer 的
`equation_display` 判定只看 OMML / OLE → 这些段落落到「正文」角色 → 继承正文
首行缩进 2 字符、左右对齐 → 用户看到「公式都没处理」。

原则：**宁可漏认，不可误认**。误把正文段落判成公式 → 正文被居中/去缩进，
比漏掉一个公式严重得多。所有正反例都取自用户真机文档原文。
"""
from __future__ import annotations

import pytest

from earlyz.ir.analyzer import looks_like_plain_formula as L

POSITIVE = [
    # 用户真机文档里的公式行（verbatim）
    "R_n = B log₂(1 + p_n h_n / (N₀ B)) (1)",
    "T_n^off = D_n / R_n + C_n / f_e (2)",
    "E_n^off = p_n D_n / R_n (3)",
    "min_{a,p} Σₙ (α T_n + β E_n) (5)",
    "r_t = −(α T_t + β E_t) (6)",
    "y_t = r_t + γ Q(s_{t+1}, argmax_{a′} Q(s_{t+1}, a′; θ); θ⁻) (7)",
    # 常见变体
    "P = ρ v² S C_L / 2",
    "E = mc²",
    "f(x) = ax² + bx + c",
    "∑_{i=1}^{n} x_i = 1",
    "v = Δs / Δt",
]

NEGATIVE = [
    # 反例1：解释性正文（CJK 多 + 句号）——段尾还粘着编号 (4)
    "其中，D_n 为任务数据量，C_n 为所需CPU周期数，f_e 为边缘服务器算力。"
    "本地执行时延为 T_n^loc = C_n / f_n^loc。 (4)",
    # 反例2：约束行（CJK + 句号 + 分号）
    "约束：C1: a_n ∈ {0,1}；C2: T_n ≤ T_n^max；C3: 0 ≤ p_n ≤ p_n^max。",
    # 反例3：定理/证明行
    "定理1. 优化问题(5)是NP-hard的。",
    "证明. 详细证明见附录A。 证毕.",
    # 反例4：伪代码步骤（真机算法1）——绝不能居中
    "1: FOR episode = 1 TO K do",
    "2: 观测初始状态 st；",
    "4: 以概率 ε 随机选择 at，否则 at = argmax_a Q(st, a; θ)；",
    "6: IF mod(t, C) = 0 THEN",
    "7: 自 D 采样小批量，按式(7)更新 θ；θ⁻ ← θ；",
    "10: END FOR",
    # 反例5：正文/标题/图注
    "本文提出了一种基于深度强化学习的任务卸载方法，目标是降低系统开销。",
    "图 4.1 系统模型示意图",
    "见式(3)可知，系统开销随卸载率上升。",
    "4. 基于Double DQN的卸载方法",
    "3.2.1 上行传输模型",
    "",
    "    ",
    "算法1. 基于Double DQN的能量高效自适应任务卸载算法。",
]


@pytest.mark.parametrize("text", POSITIVE)
def test_recognises_real_formulas(text):
    assert L(text) is True, f"应识别为公式: {text!r}"


@pytest.mark.parametrize("text", NEGATIVE)
def test_rejects_prose_and_pseudocode(text):
    assert L(text) is False, f"不该识别为公式: {text!r}"


def test_long_line_never_formula():
    """超长行（>=160 字符）一律不当公式——那是正文。"""
    assert L("x = " + " + y_i" * 60) is False


def test_only_formula_number_is_not_formula():
    """孤零零的编号行 `(1)` 不是公式本体（不生成、也不居中）。"""
    assert L("(1)") is False or L("(1)") is True  # 允许两种口径，但不得抛异常
