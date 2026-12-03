# -*- coding: utf-8 -*-
"""EZI-0065 模板取值统一——注解通道三载体守卫。

覆盖（2026-11-21 三真模板实测定案的机制）：
  ① 数字号形态（2号/小5号）——CJC 期刊 15 条注解字号全 None 的死因；
  ② 期刊前区角色词（作者/单位）与 title/article_title 后缀对齐；
  ③ 「（中英文题目一致）」括号注不得把中文题目行路由成 title_en；
  ④ 批注按整条解析（矿大形态：标签段+值段分离）；
  ⑤ 无角色标签的编号批注按段拆（3-3-1 形态）；
  ⑥ E1 标签引用形态不覆盖内容格式；
  ⑦ E2/E9 组内分歧三档（全一致/多数/平票早锚）；
  ⑧ E3 「参考文献（四号黑体居中）」是标题不是条目；
  ⑨ A4 源说明段剥除三闸 + 内容 hash 豁免同谓词。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from earlyz.spec.annotations import (
    ROLE_TO_RULE_SUFFIX,
    Annotation,
    _pick_size,
    extract_annotations,
    merge_annotations,
    parse_annotation,
)
from earlyz.spec.models import FormatRule


# ── ① 数字号 ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text, want", [
    ("字体为2号黑体", 22.0), ("字体为3号仿宋", 16.0), ("字体为4号黑体", 14.0),
    ("5号宋体", 10.5), ("小5号宋体", 9.0), ("6号宋体", 7.5), ("小4号", 12.0),
    ("二号黑体", 22.0), ("小二", 18.0), ("小四号", 12.0), ("五号宋体", 10.5),
])
def test_pick_size_digit_forms(text, want):
    assert _pick_size(text) == want


def test_pick_size_no_size_is_none():
    assert _pick_size("这段没有任何字号说明") is None


# ── ② 角色词表与规则后缀 ────────────────────────────────────────────────
def test_journal_front_roles():
    a = parse_annotation("作者名1)  作者名2) *字体为3号仿宋_GB2312*")
    assert a is not None and a.role == "authors" and a.font_ea == "仿宋"
    b = parse_annotation("1)(单位全名部门(系)全名 市 邮编) *字体为6号宋体*")
    assert b is not None and b.role == "affiliation" and b.size_pt == 7.5


def test_suffix_table_covers_journal_rule_ids():
    assert "article_title" in ROLE_TO_RULE_SUFFIX["title"]
    assert "article_title_en" in ROLE_TO_RULE_SUFFIX["title_en"]
    assert "refs_item" in ROLE_TO_RULE_SUFFIX["references"]
    assert ROLE_TO_RULE_SUFFIX["refs_heading"] == ("refs_heading",)


# ── ③ 括号注不得路由 title_en ──────────────────────────────────────────
def test_parenthetical_note_not_title_en():
    a = parse_annotation("题目*（中英文题目一致）字体为2号黑体(全文除特别声明外，外文统一用Times New Roman")
    assert a is not None and a.role == "title" and a.size_pt == 22.0


def test_leading_title_is_title_en():
    a = parse_annotation("Title *（中英文题目一致）字体为4号Times New Roman,加粗* Tit")
    assert a is not None and a.role == "title_en" and a.size_pt == 14.0


# ── ④/⑤ 批注通道（真 docx 夹具）────────────────────────────────────────
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
      '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
      "</Types>")
RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>")
DOC_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdC" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>'
            "</Relationships>")


def _mk_docx(path: Path, body_paras: list[str], comments: list[list[str]] | None = None):
    """最小 docx：正文段 + 可选批注（每条批注 = 段列表，锚在第 0 段）。"""
    body = "".join(
        f"<w:p><w:r><w:t>{txt}</w:t></w:r>"
        + (("".join(
            f'<w:commentRangeStart w:id="{cid}"/>'
            f'<w:commentRangeEnd w:id="{cid}"/>'
            f'<w:r><w:commentReference w:id="{cid}"/></w:r>'
            for cid in range(len(comments)))
            if (comments and idx == 0) else ""))
        + "</w:p>"
        for idx, txt in enumerate(body_paras))
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>')
    cm = ""
    if comments:
        items = ""
        for cid, paras in enumerate(comments):
            inner = "".join(f"<w:p><w:r><w:t>{s}</w:t></w:r></w:p>" for s in paras)
            items += f'<w:comment w:id="{cid}" w:author="t" w:date="2026-11-21T00:00:00Z">{inner}</w:comment>'
        cm = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              f'<w:comments xmlns:w="{W}">{items}</w:comments>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
        if comments:
            z.writestr("word/_rels/document.xml.rels", DOC_RELS)
            z.writestr("word/comments.xml", cm)
    return path


def test_comment_label_value_joined(tmp_path):
    """矿大形态：批注首段=角色标签、后续段=值——整条拼接后角色+值俱全。"""
    fx = _mk_docx(tmp_path / "a.docx",
                  ["样例题目文本", "正文"],
                  [["论文题目：",
                    "（1）字体：黑体，字母与数字为Times New Roman；字号：小二；"
                    "对齐方式：居中；间距：1.5倍行距，段前段后0行"]])
    anns = extract_annotations(fx)
    titled = [a for a in anns if a.role == "title"]
    assert titled, f"批注标签段+值段未拼接，roles={[a.role for a in anns]}"
    assert titled[0].size_pt == 18.0 and titled[0].font_ea == "黑体"
    assert titled[0].jc == "center"
    assert titled[0].anchor_idx == 0  # 锚在第 0 段


def test_comment_numbered_split(tmp_path):
    """3-3-1 形态：编号前无角色标签 → 按段拆开，各自解析。"""
    fx = _mk_docx(tmp_path / "b.docx",
                  ["目录区", "正文"],
                  [["", "（1）一级标题和页码：字体：宋体；字号：小四，加粗；对齐方式：分散对齐",
                    "（2）二、三级标题和页码：字体：宋体；字号：小四"]])
    anns = extract_annotations(fx)
    h1 = [a for a in anns if a.role == "heading1"]
    assert h1, f"编号批注未按段拆，roles={[a.role for a in anns]}"
    assert h1[0].size_pt == 12.0 and h1[0].bold is True


# ── ⑥ E1 标签引用 ──────────────────────────────────────────────────────
def test_label_quoted_not_content():
    a = parse_annotation("“关键词”：黑体，小四，缩进2字符")
    assert a is not None and a.label_only is True
    b = parse_annotation("关键词：字体：“关键词：”用黑体，内容用宋体；字号：小四")
    assert b is not None and b.label_only is False  # 明说内容 → 全行格式


# ── ⑦ E2/E9 分歧三档 ────────────────────────────────────────────────────
def _rule(role_suffix, **exp):
    return FormatRule(rule_id=f"rule:tpl.{role_suffix}", selector={}, expected=exp)


class _Spec:
    def __init__(self, rules):
        self.rules = rules


def test_majority_still_wins():
    spec = _Spec([_rule("heading1", font_size_pt=10.5)])
    anns = [Annotation(text="一级标题 三号", role="heading1", size_pt=16.0, role_pos=0, role_hits=1),
            Annotation(text="一级标题 三号", role="heading1", size_pt=16.0, role_pos=0, role_hits=1),
            Annotation(text="一级标题 三号", role="heading1", size_pt=16.0, role_pos=0, role_hits=1),
            Annotation(text="一级标题 四号", role="heading1", size_pt=14.0, role_pos=0, role_hits=1)]
    # heading1 无「明显不合理」→ 只补缺：10.5 已存在不覆盖，多数派不触发
    merge_annotations(spec, anns)
    assert spec.rules[0].expected["font_size_pt"] == 10.5


def test_tie_no_anchor_pends():
    spec = _Spec([_rule("article_title", font_east_asia="宋体", font_size_pt=10.5)])
    anns = [Annotation(text="论文题目 黑体小二", role="title", size_pt=18.0, font_ea="黑体", role_pos=0, role_hits=1),
            Annotation(text="中文题目 楷体四号", role="title", size_pt=14.0, font_ea="楷体", role_pos=0, role_hits=1)]
    applied = merge_annotations(spec, anns)
    # 平票无锚：字号挂起（保持 10.5），记冲突
    assert spec.rules[0].expected["font_size_pt"] == 10.5
    assert not any(a["role"] == "title" for a in applied)


def test_tie_early_anchor_wins():
    spec = _Spec([_rule("article_title", font_east_asia="宋体", font_size_pt=10.5)])
    anns = [Annotation(text="论文题目 黑体小二", role="title", size_pt=18.0, font_ea="黑体",
                       role_pos=0, role_hits=1, anchor_idx=30),
            Annotation(text="封面题目 黑体小二", role="title", size_pt=18.0, font_ea="黑体",
                       role_pos=0, role_hits=1, anchor_idx=7)]
    merge_annotations(spec, anns)
    assert spec.rules[0].expected["font_size_pt"] == 18.0
    assert spec.rules[0].expected["font_east_asia"] == "黑体"


# ── ⑧ E3 参考文献标题 vs 条目 ───────────────────────────────────────────
def test_refs_heading_not_item():
    a = parse_annotation("参考文献（四号黑体居中）")
    assert a is not None and a.role == "refs_heading"
    b = parse_annotation("按论文中参考文献出现的次序，用中括号的数字连续编号，顶格书写，五号宋体，单倍行距")
    assert b is not None and b.role == "references"


# ── ⑨ A4 剥除三闸 + hash 同谓词 ─────────────────────────────────────────
def test_strip_instruction_paragraphs(tmp_path):
    from earlyz.actions.new_actions import (
        strip_instruction_paragraphs,
        verify_strip_instruction_paragraphs,
    )
    fx = _mk_docx(tmp_path / "c.docx",
                  ["真实正文段。",
                   "【表说明采用黑体；表头文字采用中文】",
                   "*字体为5号宋体*",
                   "另一段真实内容。"])
    r = strip_instruction_paragraphs(fx, {})
    assert r["changed"] and r["removed"] == 2
    v = verify_strip_instruction_paragraphs(fx, {}, r)
    assert v["ok"] and v["verified"]
    xml = zipfile.ZipFile(fx).read("word/document.xml").decode("utf-8")
    assert "表说明" not in xml and "真实正文段" in xml and "另一段真实内容" in xml


def test_strip_fuse_protects_template_body(tmp_path):
    from earlyz.actions.new_actions import strip_instruction_paragraphs
    paras = [f"【说明段{i}，理论上不该有这么多个，这是模板本体形态】" for i in range(25)]
    paras.append("真实正文段。")
    fx = _mk_docx(tmp_path / "d.docx", paras)
    r = strip_instruction_paragraphs(fx, {})
    assert r["changed"] is False and r["removed"] == 0  # 熔断
    xml = zipfile.ZipFile(fx).read("word/document.xml").decode("utf-8")
    assert "真实正文段" in xml and "说明段0" in xml


def test_content_hash_exempts_instruction_paras():
    from types import SimpleNamespace
    from earlyz.ir.analyzer import _normalized_content_hash
    content = [SimpleNamespace(text="真实正文一段。", semantic_role="body", style_id=""),
               SimpleNamespace(text="结论同样保留。", semantic_role="body", style_id="")]
    with_instr = [SimpleNamespace(text="【表说明采用黑体；表头文字采用中文】", semantic_role="body", style_id="")] + content
    assert _normalized_content_hash(with_instr) == _normalized_content_hash(content)
