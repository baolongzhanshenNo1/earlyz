"""标题自动编号：重复号 / 悬空引用（2026-11-08 用户实锤）。

用户文档症状：「1. 1. 引言」双编号，二三级标题各带 1.27cm/2.54cm 左缩进。
机制：模板标题样式带 numPr(numId=7)，样式搬进产物但模板 numbering 定义没跟过来
→ Word 拿默认列表兜底（多画一个号 + 默认 720twips 缩进）。

这里锁三件事：
  · 文本自带序号的标题 → 显式 numId=0 压掉自动编号（内容不动）；
  · 文本没有序号的标题 → 保持样式编号（不能一律关掉）；
  · 样式引用的 numId 缺失 → 从模板补齐，补齐后引用闭合。
"""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(path: Path, body: str, styles: str | None = None, numbering: str | None = None) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        if styles is not None:
            z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}>{styles}</w:styles>')
        if numbering is not None:
            z.writestr("word/numbering.xml",
                       f'<?xml version="1.0"?><w:numbering {NS}>{numbering}</w:numbering>')
    return path


HEADING_STYLE = ('<w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/>'
                 '<w:pPr><w:numPr><w:numId w:val="7"/></w:numPr>'
                 '<w:outlineLvl w:val="0"/></w:pPr></w:style>')
PLAIN_STYLE = ('<w:style w:type="paragraph" w:styleId="9"><w:name w:val="body"/></w:style>')


def _p(text: str, style: str | None = None) -> str:
    ppr = f'<w:pStyle w:val="{style}"/>' if style else ""
    return (f"<w:p>{('<w:pPr>' + ppr + '</w:pPr>') if ppr else ''}"
            f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


def test_suppress_duplicate_heading_numbers(tmp_path: Path):
    from earlyz.actions.numbering_fix import (suppress_duplicate_heading_numbers,
                                              verify_no_duplicate_heading_numbers)
    p = _docx(tmp_path / "a.docx",
              _p("1. 引言", "1") + _p("2.1 基于优化", "1") + _p("正文段落", "9"),
              styles=HEADING_STYLE + PLAIN_STYLE,
              numbering='<w:abstractNum w:abstractNumId="0"/><w:num w:numId="7">'
                        '<w:abstractNumId w:val="0"/></w:num>')
    res = suppress_duplicate_heading_numbers(p, {})
    assert res["suppressed"] == 2
    assert verify_no_duplicate_heading_numbers(p, {}) is True
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    assert xml.count('w:numId w:val="0"') == 2


def test_heading_without_literal_number_keeps_numbering(tmp_path: Path):
    from earlyz.actions.numbering_fix import suppress_duplicate_heading_numbers
    p = _docx(tmp_path / "b.docx", _p("引言", "1"), styles=HEADING_STYLE,
              numbering='<w:abstractNum w:abstractNumId="0"/><w:num w:numId="7">'
                        '<w:abstractNumId w:val="0"/></w:num>')
    res = suppress_duplicate_heading_numbers(p, {})
    assert res["suppressed"] == 0, "没有手打序号时不能把自动编号关掉"


def test_reconcile_imports_missing_numbering_from_template(tmp_path: Path):
    from earlyz.actions.numbering_fix import (reconcile_numbering_refs, verify_numbering_refs)
    tpl = _docx(tmp_path / "tpl.docx", _p("x"),
                styles=HEADING_STYLE,
                numbering='<w:abstractNum w:abstractNumId="2"><w:lvl w:ilvl="0">'
                          '<w:lvlText w:val="%1"/></w:lvl></w:abstractNum>'
                          '<w:num w:numId="7"><w:abstractNumId w:val="2"/></w:num>')
    prod = _docx(tmp_path / "prod.docx", _p("1. 引言", "1"), styles=HEADING_STYLE,
                 numbering='<w:abstractNum w:abstractNumId="0"/><w:num w:numId="1">'
                           '<w:abstractNumId w:val="0"/></w:num>')
    assert verify_numbering_refs(prod, {}) is False        # 修前：引用悬空
    res = reconcile_numbering_refs(prod, {"template": str(tpl)})
    assert res["imported"] == 1 and res["missing_before"] == ["7"]
    assert verify_numbering_refs(prod, {}) is True


def test_number_prefix_regex():
    from earlyz.actions.numbering_fix import _NUM_PREFIX_RE
    assert _NUM_PREFIX_RE.match("1. 引言")
    assert _NUM_PREFIX_RE.match("2.1 基于优化的卸载方法")
    assert _NUM_PREFIX_RE.match("3．方法")
    assert not _NUM_PREFIX_RE.match("2026年工作总结"), "年份不是序号"
    assert not _NUM_PREFIX_RE.match("引言"), "无序号标题不该被当成有号"


def test_refs_check_reports_missing(tmp_path: Path):
    from earlyz.validation.numbering_integrity import check_refs
    p = _docx(tmp_path / "c.docx", _p("x"), styles=HEADING_STYLE,
              numbering='<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>')
    got = check_refs(p)
    assert got["ok"] is False and got["missing"] == ["7"]
