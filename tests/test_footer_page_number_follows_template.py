"""EZI-0006 回归：页脚段的 run 级字号必须被读到（不能退化成样式链常量）。

模板页脚「第 {PAGE} 页」的首个 run 常常没有 `w:sz`，真正字号写在后继 run 上。
旧实现只取首 run → fp.font_size_pt=None → 回退样式链/docDefaults → 模板 10pt 被读成 9pt。
本测试用两份"首 run 无字号、次 run 有字号"的模板验证：读到的是模板里的值，且随模板变化。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from earlyz.ir.analyzer import analyze_document  # noqa: E402


def _make_template(path: Path, footer_size_pt: float) -> Path:
    """造一份模板：页脚首个 run 无字号，第二个 run 带指定字号。"""
    doc = Document()
    doc.add_paragraph("正文示例")
    footer_p = doc.sections[0].footer.paragraphs[0]
    footer_p.add_run("第 ")                      # 故意不带字号
    sized = footer_p.add_run("页")
    sized.font.size = Pt(footer_size_pt)         # 真正字号在这里
    doc.save(str(path))
    return path


def _footer_sizes(path: Path) -> list[float | None]:
    ir = analyze_document(path)
    out: list[float | None] = []
    for _part, paras in (ir.footers or {}).items():
        for pa in paras:
            out.append(getattr(pa.get("fp"), "font_size_pt", None))
    return out


@pytest.mark.parametrize("size_pt", [10.0, 8.0])
def test_footer_font_size_follows_template(tmp_path: Path, size_pt: float):
    tpl = _make_template(tmp_path / f"tpl_{int(size_pt)}.docx", size_pt)
    sizes = [s for s in _footer_sizes(tpl) if s is not None]
    assert sizes, "页脚段一个字号都没读到（首 run 无字号时未补齐后继 run）"
    assert all(abs(s - size_pt) < 0.01 for s in sizes), (
        f"页脚字号应跟随模板 {size_pt}pt，实际读到 {sizes}"
    )


def test_footer_size_not_hardcoded(tmp_path: Path):
    """同一逻辑换两个模板值必须给出两个不同结果——防止换成另一个常量。"""
    a = _footer_sizes(_make_template(tmp_path / "a.docx", 10.0))
    b = _footer_sizes(_make_template(tmp_path / "b.docx", 8.0))
    assert set(x for x in a if x is not None) != set(x for x in b if x is not None)
