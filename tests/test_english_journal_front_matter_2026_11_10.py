"""英文期刊题名区：`zone_is_article_head` 只看开头连续的前部角色段。

2026-11-10 实测（IEEE Transactions 模板）：源文档前四段是
题名 / 作者 / 摘要 / Index Terms，紧接着是 "I. INTRODUCTION"（短章节标题）。
`find_cover_end` 的封面形态前缀按「≤24 字」推进，把导言标题也包进封面区
（cover_end=7）→ 旧谓词要求封面区角色**全部**是前部角色 → heading1/drop_cap
混进序列 → 判假 → lint/writer 把题名/作者/摘要/关键词全按「封面区」跳过 →
模板的 24pt 题名、11pt 作者规则一条都不下发（用户看到「题目和作者没被识别」）。

修法：只看**开头连续**的前部角色段（遇第一个非前部角色即停），且必须以题名
开头 + 至少一个强角色。学位论文封面（以校名/封面头开头）不受影响。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from earlyz.ir.analyzer import zone_is_article_head  # noqa: E402


def test_journal_head_with_trailing_section_heading():
    """题名区后面跟章节标题（被 cover_end 一起包进来）→ 仍应判期刊题名区。"""
    roles = ["article_title", "authors", "abstract", "keywords",
             "heading1", "drop_cap"]
    assert zone_is_article_head(roles) is True


def test_thesis_cover_stays_false():
    """学位论文封面：以校名/封面头（body）开头 → 判假，封面保护不变。"""
    assert zone_is_article_head(["body", "body", "article_title",
                                 "affiliation", "authors"]) is False


def test_title_alone_is_not_enough():
    """孤立题名（封面里只有题名被判出）不算题名区。"""
    assert zone_is_article_head(["article_title"]) is False
    assert zone_is_article_head([]) is False


def test_all_front_zone_keeps_old_verdict():
    """全前部角色区维持旧判据（全 FRONT_ROLES + 含强角色 → True），行为不变。"""
    assert zone_is_article_head(["affiliation", "authors", "abstract"]) is True


def test_lead_then_body_is_thesis_not_journal():
    """题名+作者之后跟 body（学位论文封面的日期行/校名行）→ 判假（旧口径）。"""
    assert zone_is_article_head(["article_title", "authors", "body"]) is False
    assert zone_is_article_head(["article_title", "affiliation", "body",
                                 "body"]) is False


def test_cjc_style_head_unchanged():
    """CJC 式题名区（题名+作者+单位×3，全前部角色）→ 仍判真。"""
    roles = ["article_title", "authors", "affiliation", "affiliation",
             "affiliation"]
    assert zone_is_article_head(roles) is True
