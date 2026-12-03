"""题注序号/英文加粗：表题与图题分类取值 + handler/verifier 同口径（2026-09-29）。

真论文 × 西安理工 2026 版模板交付 FAILED：`format_caption_numbers failed: verifier returned False`。
根因两层：
- 取值层：模板表题整段加粗（含 Altera/HBsAg），图题只序号加粗（Symbol 不粗）。structure
  把两类合池多数票 → latin_bold=True → 图题也按「英文加粗」处理。
- 机制层：handler 在 latin_bold=True 时不动英文 run，verifier 却恒查「纯英文不得加粗」
  → 源稿图题「E-R」本就加粗 → verifier 恒 False。另：混合 run 拆分把「E-R」里单独的
  「-」当序号加粗。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from earlyz.actions.new_actions import (
    _caption_bold_flags,
    format_caption_numbers,
    verify_caption_numbers,
)

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _r(text: str, bold: bool = False, extra: str = "") -> str:
    rpr = f"<w:rPr>{extra}{'<w:b/><w:bCs/>' if bold else ''}</w:rPr>" if (bold or extra) else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _docx(path: Path, body: str) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    styles = f'<?xml version="1.0"?><w:styles {NS}/>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _runs(path: Path, prefix: str) -> list[tuple[str, bool]]:
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    for p in root.iter(f"{W}p"):
        text = "".join(t.text or "" for t in p.iter(f"{W}t"))
        if text.startswith(prefix):
            out = []
            for r in p.findall(f"{W}r"):
                t = "".join(x.text or "" for x in r.findall(f"{W}t"))
                rpr = r.find(f"{W}rPr")
                out.append((t, rpr is not None and rpr.find(f"{W}b") is not None))
            return out
    raise AssertionError(f"paragraph {prefix!r} not found")


def _p(*runs: str) -> str:
    return "<w:p>" + "".join(runs) + "</w:p>"


class TestStructureSplitsByKind:
    def test_table_and_figure_bold_sampled_separately(self, tmp_path):
        """西安理工 2026 版形态：表题英文加粗、图题英文不加粗 → 分类键各自取值。"""
        from earlyz.spec.structure import extract_template_structure
        body = (
            _p(_r("表", True), _r("1.1", True), _r(" ", True), _r("Altera", True),
               _r("可提供的基本宏功能单元", True))
            + _p(_r("表", True), _r("3.1", True), _r(" ", True), _r("某地", True),
                 _r("HBsAg", True), _r("阳性率", True))
            + _p(_r("图"), _r("1.2", True), _r(" "), _r("数据通道模块内部结构"))
            + _p(_r("图"), _r("2.2", True), _r(" "), _r("进入"), _r("Symbol"), _r("操作界面"))
        )
        tpl = _docx(tmp_path / "tpl.docx", body)
        cap = extract_template_structure(tpl)["caption"]
        assert cap["table_latin_bold"] is True
        assert cap["figure_latin_bold"] is False
        assert cap["table_number_bold"] is True
        assert cap["figure_number_bold"] is True
        # 合池键保留（旧 spec 消费者 / 无分类样本时的回落值）
        assert "latin_bold" in cap and "number_bold" in cap

    def test_flags_fall_back_to_pooled_when_kind_has_no_sample(self):
        cap = {"number_bold": True, "latin_bold": False, "table_latin_bold": True}
        assert _caption_bold_flags(cap, "table") == (True, True)
        assert _caption_bold_flags(cap, "figure") == (True, False)
        assert _caption_bold_flags({}, "figure") == (True, None)


class TestHandlerVerifierAgree:
    def test_real_thesis_shape_passes_verifier(self, tmp_path):
        """真论文形态：图题「E-R」加粗、表题正文不粗；按分类取值 handler 后 verifier 必须 True。"""
        doc = _docx(tmp_path / "in.docx",
                    _p(_r("图"), _r("4.1", True), _r("4", True), _r(" "), _r("系统总体"),
                       _r("E-R", True), _r("图"))
                    + _p(_r("表"), _r("4.1 ", True), _r("用户表"), _r(" Spring", True)))
        params = {"caption": {"number_bold": True, "latin_bold": True,
                              "table_number_bold": True, "table_latin_bold": True,
                              "figure_number_bold": True, "figure_latin_bold": False}}
        format_caption_numbers(doc, params)
        assert verify_caption_numbers(doc, params) is True
        fig = dict(_runs(doc, "图"))
        assert fig["E-R"] is False            # 图题英文按模板去粗
        assert fig["4.1"] is True             # 序号加粗
        tbl = dict(_runs(doc, "表"))
        assert tbl[" Spring"] is True         # 表题英文按模板保留加粗

    def test_pooled_latin_bold_true_verifier_consistent(self, tmp_path):
        """旧形态 spec（只有合池 latin_bold=True）：handler 不动英文 → verifier 也不得查英文。"""
        doc = _docx(tmp_path / "in.docx",
                    _p(_r("图"), _r("4.14", True), _r(" "), _r("系统总体"), _r("E-R", True), _r("图")))
        params = {"caption": {"number_bold": True, "latin_bold": True}}
        format_caption_numbers(doc, params)
        assert verify_caption_numbers(doc, params) is True

    def test_hyphen_alone_is_not_a_caption_number(self, tmp_path):
        """混合 run「系统总体E-R图」拆分：单独的「-」不是序号，不得加粗。"""
        doc = _docx(tmp_path / "in.docx",
                    _p(_r("图4.14 系统总体E-R图")))
        params = {"caption": {"number_bold": True, "latin_bold": False}}
        format_caption_numbers(doc, params)
        runs = _runs(doc, "图")
        bold_texts = [t for t, b in runs if b]
        assert "-" not in bold_texts
        assert any("4.14" in t for t in bold_texts)
        assert verify_caption_numbers(doc, params) is True

    def test_mixed_run_keeps_cjk_bold_of_source_run(self, tmp_path):
        """混合 run 拆分只动序号/英文段加粗，中文段保留原 run 加粗（表题整段加粗的模板）。"""
        doc = _docx(tmp_path / "in.docx", _p(_r("表4.1 用户表", True)))
        params = {"caption": {"table_number_bold": True, "table_latin_bold": True}}
        format_caption_numbers(doc, params)
        runs = _runs(doc, "表")
        assert all(b for t, b in runs if t.strip()), runs
        assert verify_caption_numbers(doc, params) is True
