"""产物命名 v3 回归（2026-10-08）。

规则：交付名 = <文档名>-<MMDD-HHMMSS>.<ext>；内部名（tx_/p3fix_/uid_formatted）
永不作为交付名；列表显示名 = 交付名去戳去扩展；同名冲突 -2/-3 步进。
真实样本取自用户产物库（张小明论文各轮产物名）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from earlyz.tools.naming import clean_stem, deliver_name, display_name, unique_in  # noqa: E402

DOC = "示例理工大学高科学院-张小明-护肤产品电商管理系统设计与实现分析(1)"


def test_clean_uid_chain():
    assert clean_stem(f"bd2fd61f_b3f21149_{DOC}") == DOC
    assert clean_stem(f"a3b3c3be_bd2fd61f_b3f21149_{DOC}") == DOC


def test_clean_suggest_chain_and_stamp():
    assert clean_stem(f"4be35c67_{DOC}-suggest-20261007-170207") == DOC
    assert clean_stem(f"{DOC}-suggest-20261007-205526-suggest-20261007-205656") == DOC
    assert clean_stem(f"{DOC}-1007-234702") == DOC
    assert clean_stem(f"{DOC}-1007-234005.pdf") == DOC


def test_clean_conflict_suffix():
    assert clean_stem(f"{DOC}-1008-001528-2") == DOC
    assert clean_stem(f"{DOC}-1008-001528-3") == DOC


def test_clean_internal_names_empty():
    assert clean_stem("tx_170962199a08-candidate") == ""
    assert clean_stem("tx_03083a422c03-backup") == ""
    assert clean_stem("bd2fd61f_formatted") == ""
    assert clean_stem("ed2ba95f_scan_form") == ""


def test_clean_overlong_truncated():
    long = "超长文档名称" * 10
    out = clean_stem(long)
    assert len(out) <= 40


def test_deliver_name_format():
    name = deliver_name(f"{DOC}.docx", ".docx", ts=1791387633.0)
    assert name.startswith(DOC)
    assert name.endswith(".docx")
    assert len(name) - len(DOC) == 1 + 4 + 1 + 6 + 5  # -MMDD-HHMMSS + .docx
    # 内部名提示 → 回退「文档排版结果」
    import time as _t
    stamp = _t.strftime("%m%d-%H%M%S", _t.localtime(1791387633.0))
    assert deliver_name("tx_170962199a08-candidate", ".docx", ts=1791387633.0) == (
        f"文档排版结果-{stamp}.docx"
    )


def test_display_name():
    assert display_name(f"{DOC}-1007-234005.pdf") == DOC
    assert display_name(f"bd2fd61f_b3f21149_{DOC}.docx") == DOC
    # 内部名 → 兜底
    assert display_name("tx_170962199a08-candidate.docx") == "文档排版结果"


def test_display_name_no_truncation():
    long = "超长文档名称" * 10
    assert display_name(long + ".docx") == long  # 显示层不截断
    assert len(clean_stem(long + ".docx")) <= 40  # 文件名层仍截断


def test_unique_in(tmp_path):
    p = unique_in(tmp_path, "x-1008-001528.docx")
    assert p.name == "x-1008-001528.docx"
    p.write_bytes(b"1")
    assert unique_in(tmp_path, "x-1008-001528.docx").name == "x-1008-001528-2.docx"
    (tmp_path / "x-1008-001528-2.docx").write_bytes(b"2")
    assert unique_in(tmp_path, "x-1008-001528.docx").name == "x-1008-001528-3.docx"
