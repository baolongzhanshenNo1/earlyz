"""公文红头字体兜底（2026-11-21）。

方正小标宋简体是商业字库、不随包；用户机子没装时不再让 Word 自行替换，
而是由 Step 显式换成黑体并把事实带进 validation.warnings（见 format_compiler）。
"""

from pathlib import Path

import pytest

from earlyz.steps import gov_doc as gov_doc_mod


SPEC = {
    "red_header": {"org_name": "XX市人民政府", "doc_number": "X政发〔2024〕1号"},
    "body": {"font_east": "方正小标宋简体"},
}


def _run(spec=None):
    step = gov_doc_mod.RedHeaderStep()
    return step.run(Path("whatever.docx"), spec or SPEC)


def test_substitutes_when_font_missing(monkeypatch):
    monkeypatch.setattr(gov_doc_mod, "font_available", lambda name: False)
    plan = _run()
    assert len(plan) == 1
    params = plan[0]["params"]
    assert params["font_eastAsia"] == gov_doc_mod.GOV_TITLE_FONT_FALLBACK
    assert params["font_substituted_from"] == "方正小标宋简体"


def test_keeps_font_when_installed(monkeypatch):
    monkeypatch.setattr(gov_doc_mod, "font_available", lambda name: True)
    params = _run()[0]["params"]
    assert params["font_eastAsia"] == "方正小标宋简体"
    assert "font_substituted_from" not in params


def test_unknown_availability_keeps_original(monkeypatch):
    """判断不了（非 Windows/读不到注册表）必须保持原行为，不许瞎换。"""
    monkeypatch.setattr(gov_doc_mod, "font_available", lambda name: None)
    params = _run()[0]["params"]
    assert params["font_eastAsia"] == "方正小标宋简体"
    assert "font_substituted_from" not in params


def test_explicit_fallback_font_is_not_reported_as_substitution(monkeypatch):
    """用户显式要黑体时，本机没装别的字体也不该报「替换」。"""
    monkeypatch.setattr(gov_doc_mod, "font_available", lambda name: False)
    spec = dict(SPEC, body={"font_east": "黑体"})
    params = _run(spec)[0]["params"]
    assert params["font_eastAsia"] == "黑体"
    assert "font_substituted_from" not in params


def test_no_red_header_returns_empty_plan(monkeypatch):
    monkeypatch.setattr(gov_doc_mod, "font_available", lambda name: False)
    step = gov_doc_mod.RedHeaderStep()
    assert step.run(Path("x.docx"), {"body": {}}) == []
