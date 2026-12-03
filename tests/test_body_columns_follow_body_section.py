"""EZI-0035：正文栏数取样必须跟着**正文节**走，不能把封面 2 栏装饰节当样板。

背景（真机）：国管局 2026 版《公共机构能源费用托管项目服务合同》模板的分节是
``[1,2,1,1,1]``——节 1 是「国家机关事务管理局 / 国家市场监督管理总局 / 制定」三行
**封面装饰**（5 段，占全文 1.5%），正文在节 4（317 段，92.2%，**1 栏**）。旧口径
「第一个非首节 ≥2 栏节」把节 1 当正文样板 → ``body_cols`` = 2 → 整篇正文排成双栏
→ 判定「正文分栏数」模板 1 / 产物 2，FAIL。

判据（覆盖率）：2 栏节段落占全文 <5%，且它**后面**另有一个 1 栏节占全文 >50%
→ 该 2 栏节是前部装饰，改认那个正文节。取不到合法正文节时退回旧口径（不报错、
不丢值）。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT = (
    '<?xml version="1.0"?><Types '
    'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
RELS = (
    '<?xml version="1.0"?><Relationships '
    'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)
DOC_RELS = (
    '<?xml version="1.0"?><Relationships '
    'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
)
STYLES = '<?xml version="1.0"?><w:styles %s/>' % NS


def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _sect_break(cols: int) -> str:
    """带 sectPr 的段落 = 本节结束、下一节开始（Word 的节断就是段落属性）。"""
    return ('<w:p><w:pPr><w:sectPr><w:cols w:num="%d"/></w:sectPr></w:pPr>'
            "</w:p>" % cols)


def _counts(sections: list[tuple[int, int]]) -> list[int]:
    """``sections``（每节 (栏数, 正文段数)）→ 引擎实际会数到的逐节段落数。

    带 ``w:sectPr`` 的空段属于它**结束**的那一节，所以非末节各多 1 段。
    """
    last = len(sections) - 1
    return [n + (1 if i < last else 0) for i, (_c, n) in enumerate(sections)]


def _cols_template(path: Path, sections: list[tuple[int, int]], tag: str = "样") -> Path:
    """按 ``sections``（每节 (栏数, 段落数)）拼一份最小 docx 模板。"""
    parts: list[str] = []
    for i, (cols, n) in enumerate(sections):
        for j in range(n):
            parts.append(_p(f"{tag}{i}节{j}段"))
        if i < len(sections) - 1:
            parts.append(_sect_break(cols))
    last_cols = sections[-1][0]
    final = (
        '<w:sectPr><w:pgSz w:w="10000" w:h="14000"/>'
        '<w:pgMar w:left="1000" w:right="1000"/>'
        f'<w:cols w:num="{last_cols}"/></w:sectPr>'
    )
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>" + "".join(parts) + final
           + "</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _st(tmp_path: Path, sections: list[tuple[int, int]]) -> dict:
    from earlyz.spec.structure import extract_template_structure

    return extract_template_structure(_cols_template(tmp_path / "cols.docx", sections))


# ───────────────────────── 合成模板：判据本身 ─────────────────────────


def test_decor_two_col_section_is_not_body_columns(tmp_path):
    """前部 2 栏装饰（2/47 = 4.3%）+ 后面 1 栏正文（85%）→ 正文栏数取 1。"""
    sections = [(1, 2), (2, 1), (1, 1), (1, 40)]
    counts = _counts(sections)
    total = sum(counts)
    st = _st(tmp_path, sections)
    assert (st.get("body_cols") or {}).get("cols_num") == 1
    src = st.get("body_cols_source") or {}
    assert src.get("rule") == "coverage"
    assert src.get("index") == 3
    assert src.get("paras") == counts[3]
    assert src.get("share") == pytest.approx(counts[3] / total, abs=1e-3)
    assert src.get("decor_index") == 1
    assert src.get("decor_share") == pytest.approx(counts[1] / total, abs=1e-3)
    # 来源节必须落进 provenance：判定器/人工都能对上「这个 1 栏按哪一节取的」
    assert any("body_cols <- section[3]" in x for x in st.get("provenance") or [])
    assert any("rule=coverage" in x for x in st.get("provenance") or [])


def test_body_cols_source_has_index_paras_share_without_override(tmp_path):
    """不触发判据时也要记来源节（index + 段落数 + 占比），默认规则名可辨。"""
    sections = [(1, 2), (2, 30), (1, 1)]
    counts = _counts(sections)
    st = _st(tmp_path, sections)
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    src = st.get("body_cols_source") or {}
    assert src.get("index") == 1
    assert src.get("paras") == counts[1]
    assert src.get("share") == pytest.approx(counts[1] / sum(counts), abs=1e-3)
    assert src.get("rule") == "first_multi_col"
    assert "decor_index" not in src


def test_decor_share_at_five_percent_is_not_overridden(tmp_path):
    """阈值是「<5%」：正好 5.0% 不算前部装饰，维持旧口径（2 栏）。

    后面 1 栏节占 85%（>50%，候选确实存在）——不翻转只能是门槛卡住，而不是没候选。
    """
    sections = [(1, 3), (2, 1), (1, 34)]
    counts = _counts(sections)
    assert counts[1] / sum(counts) == pytest.approx(0.05, abs=1e-9)
    st = _st(tmp_path, sections)
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    assert (st.get("body_cols_source") or {}).get("rule") == "first_multi_col"


def test_two_col_section_is_returned_when_no_one_col_section_dominates(tmp_path):
    """2 栏节只占 4.2%，但后面没有 >50% 的 1 栏节 → 不猜，维持旧口径。"""
    sections = [(1, 1), (2, 1), (1, 3), (2, 40)]
    counts = _counts(sections)
    total = sum(counts)
    assert counts[1] / total < 0.05
    assert counts[2] / total <= 0.5
    st = _st(tmp_path, sections)
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    assert (st.get("body_cols_source") or {}).get("rule") == "first_multi_col"


def test_one_col_section_before_decor_is_not_body(tmp_path):
    """「前部」装饰必须在前：2 栏节在末尾时即便段数少也不改口（末节=2 栏是正文）。"""
    st = _st(tmp_path, [(1, 20), (2, 1)])
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    assert (st.get("body_cols_source") or {}).get("rule") == "first_multi_col"


def test_two_column_body_with_trailing_one_col_is_kept(tmp_path):
    """2 栏就是正文（87%）时判据不得抢戏——回归护栏。"""
    sections = [(1, 1), (2, 40), (1, 3)]
    counts = _counts(sections)
    st = _st(tmp_path, sections)
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    src = st.get("body_cols_source") or {}
    assert src.get("rule") == "first_multi_col"
    assert src.get("index") == 1
    assert src.get("paras") == counts[1]


def test_single_section_two_cols_still_two_cols(tmp_path):
    """整篇只有一节且是 2 栏 → 旧口径照旧认它（覆盖率判据不碰单节文档）。"""
    st = _st(tmp_path, [(2, 10)])
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    assert (st.get("body_cols_source") or {}).get("rule") == "first_multi_col"


def test_section_break_only_body_does_not_raise(tmp_path):
    """只剩空节断段（正文段数全 0）：不抛错，仍给出 2 栏与来源节。"""
    st = _st(tmp_path, [(1, 0), (2, 0), (1, 0)])
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    src = st.get("body_cols_source") or {}
    assert src.get("rule") == "first_multi_col"
    assert src.get("index") == 1


def test_no_sectpr_keeps_empty_body_cols_without_error(tmp_path):
    """模板没有任何 sectPr → 走早退分支：body_cols 保持空，不新增假值。"""
    from earlyz.spec.structure import extract_template_structure

    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>" + _p("只有一段，没有分节") + "</w:body></w:document>")
    path = tmp_path / "nosect.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    st = extract_template_structure(path)
    assert st.get("body_cols") == {}
    assert st.get("body_cols_source") == {}


def test_structural_params_carries_body_cols_source(tmp_path):
    """来源节要随 spec 结构进参数层（判定器/报告对照用），不是只活在内部 dict。"""
    from types import SimpleNamespace

    from earlyz.spec.structure import structural_params

    spec = SimpleNamespace(
        structure={
            "body_cols": {"cols_num": 1, "index": 4},
            "body_cols_source": {"index": 4, "paras": 317, "share": 0.9215,
                                 "cols_num": 1, "rule": "coverage"},
        },
        rules=[],
    )
    st = structural_params(spec)
    assert st["body_cols"]["cols_num"] == 1
    assert st["body_cols_source"]["rule"] == "coverage"
    assert st["body_cols_source"]["paras"] == 317


# ───────────────────────── 真机模板（缺失则跳过）─────────────────────────

_TPL_ROOT = Path(r"<corpus-root>")
_CONTRACT = _TPL_ROOT / "合同与技术文档" / "合同协议" / (
    "公共机构能源费用托管项目服务合同(国管局、市场监管总局2026版).docx")
_JOURNAL_TWO_COL = _TPL_ROOT / "期刊-Word" / "机械工程学报中文投稿模板.docx"
_JOURNAL_FRONT_TWO = _TPL_ROOT / "期刊-Word" / "电工技术学报论文模板.docx"


def test_real_contract_body_is_one_col_despite_front_decoration():
    """A2 的真机形态：节 1 是 2 栏封面装饰，正文节 4 是 1 栏 → body_cols 必须是 1。"""
    from earlyz.spec.structure import extract_template_structure

    if not _CONTRACT.exists():
        pytest.skip(f"合同模板缺失：{_CONTRACT}")
    st = extract_template_structure(_CONTRACT)
    sects = st.get("sections") or []
    # 模板事实先摆出来：节 1 的 2 栏 + 节 4 的 1 栏
    assert [int(s.get("cols_num") or 1) for s in sects] == [1, 2, 1, 1, 1]
    assert (st.get("body_cols") or {}).get("cols_num") == 1
    src = st.get("body_cols_source") or {}
    assert src.get("rule") == "coverage"
    assert src.get("index") == 4
    assert src.get("decor_index") == 1
    assert src.get("share", 0) > 0.5


@pytest.mark.parametrize("tpl,expect_index", [
    (_JOURNAL_TWO_COL, 1),
    (_JOURNAL_FRONT_TWO, 1),
])
def test_real_journal_templates_keep_two_column_body(tpl, expect_index):
    """A3 的护栏样本：这两份模板 2 栏就是正文（88%/92% 段落）→ 取样不得改变。"""
    from earlyz.spec.structure import extract_template_structure

    if not Path(tpl).exists():
        pytest.skip(f"模板缺失：{tpl}")
    st = extract_template_structure(tpl)
    assert (st.get("body_cols") or {}).get("cols_num") == 2
    src = st.get("body_cols_source") or {}
    assert src.get("index") == expect_index
    assert src.get("rule") == "first_multi_col"
    assert src.get("share", 0) > 0.5
