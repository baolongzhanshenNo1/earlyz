"""封面重建候选扫描测试（2026-10-09）。

用户报「封面还是没有处理」：编译不自动动封面（前置确认口径），交付时
主动提示「可按模板重建」——本测试覆盖扫描判据与无分节文档的兜底定位。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"')


def _r(text: str) -> str:
    return f"<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r>"


def _p(*runs: str) -> str:
    return "<w:p>" + "".join(runs) + "</w:p>"


def _docx(path: Path, body: str, extra: dict[str, str] | None = None) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return path


_RELS = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/'
         '2006/relationships"/>')


def _template(path: Path) -> Path:
    return _docx(path, (
        _p(_r("封面示例："))
        + _p(_r("演示大学"))
        + _p(_r("本科毕业设计（论文）"))
        + _p(_r("题目：XXX"))
        + _p(_r("学 院：YYY 学院"))
        + _p(_r("学 号：000"))
        + _p(_r("声明示例："))
        + _p(_r("本人郑重声明……"))),
        extra={"word/_rels/document.xml.rels": _RELS})


def _target_cover_only(path: Path, school: str = "XX大学") -> Path:
    """无分节、含声明的目标（本轮实测形态：整篇一块、封面 [0,4]）。"""
    return _docx(path, (
        _p(_r(school))
        + _p(_r("本科毕业论文（设计）"))
        + _p(_r("题目：基于深度强化学习的移动边缘计算任务卸载方法研究"))
        + _p(_r("学 院：计算机科学与技术学院"))
        + _p(_r("学 号：2021000000"))
        + _p(_r("原创性声明"))
        + _p(_r("本人郑重声明：所呈交的毕业论文（设计）……"))
        + _p(_r("摘 要"))
        + _p(_r("移动边缘计算通过将计算资源下沉至网络边缘……"))))


class TestCoverScan:
    def test_ok_with_fallback_span_and_slots(self, tmp_path):
        from earlyz.actions.cover import scan_cover_candidates
        tgt = _target_cover_only(tmp_path / "t.docx")
        tpl = _template(tmp_path / "tpl.docx")
        sc = scan_cover_candidates(tgt, tpl)
        assert sc["ok"] is True
        assert sc["span"] == [0, 4]
        assert sc["already_template"] is False
        assert sc["slots"]["题目"] == "基于深度强化学习的移动边缘计算任务卸载方法研究"
        assert sc["slots"]["学号"] == "2021000000"

    def test_already_template_suppresses(self, tmp_path):
        from earlyz.actions.cover import scan_cover_candidates
        tgt = _target_cover_only(tmp_path / "t.docx", school="演示大学")
        tpl = _template(tmp_path / "tpl.docx")
        sc = scan_cover_candidates(tgt, tpl)
        assert sc["ok"] is True
        assert sc["already_template"] is True

    def test_no_target_cover_without_declaration(self, tmp_path):
        from earlyz.actions.cover import scan_cover_candidates
        tgt = _docx(tmp_path / "t.docx", (
            _p(_r("第 1 章 引言")) + _p(_r("正文内容。")))
        )
        tpl = _template(tmp_path / "tpl.docx")
        sc = scan_cover_candidates(tgt, tpl)
        assert sc["ok"] is False

    def test_template_missing(self, tmp_path):
        from earlyz.actions.cover import scan_cover_candidates
        tgt = _target_cover_only(tmp_path / "t.docx")
        sc = scan_cover_candidates(tgt, tmp_path / "none.docx")
        assert sc["ok"] is False

    def test_span_fallback_direct(self, tmp_path):
        from lxml import etree
        from earlyz.actions.cover import _target_blocks, _cover_span_fallback
        tgt = _target_cover_only(tmp_path / "t.docx")
        root, blocks = _target_blocks(tgt)
        assert _cover_span_fallback(root, blocks) == [0, 4]


class TestTemplateResolve:
    """模板裸文件名解析（2026-10-09 事故）：目标在 output/、模板在 uploads/
    （数据根兄弟目录）——旧实现只查目标同目录 → 封面重建两次「模板文件不存在」。"""

    def _layout(self, tmp_path):
        root = tmp_path / "data"
        (root / "output").mkdir(parents=True)
        (root / "uploads").mkdir(parents=True)
        return root

    def test_sibling_uploads_exact(self, tmp_path):
        from earlyz.actions.cover import _resolve_template_path
        root = self._layout(tmp_path)
        tpl = _template(root / "uploads" / "12bd2c7c_本科论文模板.docx")
        tgt = _target_cover_only(root / "output" / "论文.docx")
        got = _resolve_template_path("12bd2c7c_本科论文模板.docx", tgt)
        assert got == tpl

    def test_sibling_uploads_suffix_latest(self, tmp_path):
        import os
        from earlyz.actions.cover import _resolve_template_path
        root = self._layout(tmp_path)
        old = _template(root / "uploads" / "61e73322_本科论文模板.docx")
        new = _template(root / "uploads" / "12bd2c7c_本科论文模板.docx")
        os.utime(old, (1_700_000_000, 1_700_000_000))
        os.utime(new, (1_800_000_000, 1_800_000_000))
        tgt = _target_cover_only(root / "output" / "论文.docx")
        got = _resolve_template_path("本科论文模板.docx", tgt)  # 无 uid 前缀
        assert got == new  # 取最新（用户刚上传的那份）

    def test_absolute_untouched(self, tmp_path):
        from earlyz.actions.cover import _resolve_template_path
        root = self._layout(tmp_path)
        tpl = _template(root / "uploads" / "t.docx")
        tgt = _target_cover_only(root / "output" / "论文.docx")
        assert _resolve_template_path(str(tpl), tgt) == tpl

    def test_not_found_returns_as_is(self, tmp_path):
        from earlyz.actions.cover import _resolve_template_path
        root = self._layout(tmp_path)
        tgt = _target_cover_only(root / "output" / "论文.docx")
        assert _resolve_template_path("不存在.docx", tgt) == Path("不存在.docx")

    def test_build_cover_with_bare_name(self, tmp_path):
        """端到端：LLM 直报上传名（真实事故参数）→ 封面重建预览不再报
        「模板文件不存在」。"""
        from earlyz.actions.cover import build_cover_from_template
        root = self._layout(tmp_path)
        _template(root / "uploads" / "12bd2c7c_本科论文模板.docx")
        tgt = _target_cover_only(root / "output" / "论文.docx")
        out = build_cover_from_template(str(tgt), {
            "template_path": "12bd2c7c_本科论文模板.docx",
            "apply": False, "zones": ["cover"],
            "slots": {"题目": "基于深度强化学习的移动边缘计算任务卸载方法研究",
                      "学 院": "计算机科学与技术学院",
                      "学 号": "2021000000"},
        })
        assert not out.get("error"), out
        assert out.get("zones_found") or out.get("preview") or out.get("changed") is False
