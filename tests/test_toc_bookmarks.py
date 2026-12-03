"""目录书签守卫（EZI-0038）：源无 TOC 域不生成 + 已写的书签不许被后续步骤删掉。

背景（真机实测，43 对语料）：
- 一批文档**源文档没有 TOC 域**（手写目录：`1.\\t文档介绍\\t4`），产物却被写成带域的
  条目：`<w:hyperlink w:anchor="_Toc910000000">` + `PAGEREF _Toc910000000` + 占位页码 `1`；
- 而 `bookmarkStart` 数 = **0** —— 17/17 全悬空，Word 打开报「错误！未找到引用源」；
- 逐 action 打点确认：书签**写了**（`insert_toc_if_missing` 之后 `bookmarkStart=17`），
  是随后 `format_compiler` 6.48「封面完整性兜底」调
  `cover_guard.restore_cover_from_source` 把整篇当封面、按文本指纹整段替换成源文档段落
  （源段没有这些书签）时被删掉的。

两条守卫：
1. `insert_toc_if_missing` 默认（compile 链）不再造目录 —— 2026-11-15 定案「目录只迁移不生成」；
   显式 `allow_generate=True`（交互式「生成目录」）才走老路径。
2. `restore_cover_from_source` 整段替换时保住目标段的书签对（`_Toc*` / `_Ref*` / 任意名字），
   源段自带同名书签时以源为准。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions import new_actions as NA

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DOC_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""
_TOC_STYLES = "".join(
    f'<w:style w:type="paragraph" w:styleId="TOC{i}"><w:name w:val="toc {i}"/></w:style>'
    for i in (1, 2, 3)
)
STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles {DOC_NS}><w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
    f'<w:name w:val="Normal"/></w:style>{_TOC_STYLES}</w:styles>'
)


def _para(text: str, outline: int | None = None, jc: str | None = None) -> str:
    bits = ""
    if jc:
        bits += f'<w:jc w:val="{jc}"/>'
    if outline is not None:
        bits += f'<w:outlineLvl w:val="{outline}"/>'
    ppr = f"<w:pPr>{bits}</w:pPr>" if bits else ""
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _sect_para(text: str) -> str:
    """带分节符的段落（封面区锚点：与真机单节/多节文档同一套判定）。"""
    return ('<w:p><w:pPr><w:sectPr><w:cols w:num="1"/></w:sectPr></w:pPr>'
            f'<w:r><w:t>{text}</w:t></w:r></w:p>')


def _entry(number: str, title: str, page: str) -> str:
    """手写目录条目：编号 / 标题 / 页码 之间是 <w:tab/> 元素（真实文档形态）。"""
    return ('<w:p><w:r>'
            f'<w:t>{number}</w:t><w:tab/><w:t xml:space="preserve">{title}</w:t>'
            f'<w:tab/><w:t>{page}</w:t>'
            "</w:r></w:p>")


def _pageref_para(title: str, target: str, page: str = "1") -> str:
    """域条目段：标题 + 制表位 + PAGEREF（生成路径产出的形态）。"""
    return ('<w:p><w:r><w:t xml:space="preserve">' + title + '</w:t><w:tab/></w:r>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> PAGEREF {target} \\h </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:r><w:t>{page}</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')


def _bookmark_para(text: str, name: str, bid: int, jc: str = "center") -> str:
    return (f'<w:p><w:pPr><w:jc w:val="{jc}"/></w:pPr>'
            f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            f'<w:r><w:t>{text}</w:t></w:r>'
            f'<w:bookmarkEnd w:id="{bid}"/></w:p>')


def _make_docx(path: Path, paras: list[str]) -> Path:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {DOC_NS}><w:body>{''.join(paras)}"
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/></w:sectPr>'
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels", DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _xml(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def _para_texts(path: Path) -> list[str]:
    root = etree.fromstring(_xml(path).encode("utf-8"))
    return [
        "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
        for p in root.find(f"{W}body").iter(f"{W}p")
    ]


def _doc_with_handwritten_toc(tmp_path: Path) -> Path:
    """源文档形态：手写目录条目（无 TOC 域）+ 带 outlineLvl 的正文标题。"""
    return _make_docx(tmp_path / "src_handwritten.docx", [
        _para("项目进度简报"),
        _para("目  录"),
        _entry("1.", "文档介绍", "4"),
        _entry("1.1.", "编写目的", "4"),
        _entry("2.", "系统概述", "5"),
        _para("文档介绍", 0),
        _para("说明文档的编写目的"),
        _para("编写目的", 1),
        _para("本简报的适用范围"),
        _para("系统概述", 0),
        _para("系统总体说明"),
    ])


# ── A1：compile 链默认不生成目录 ────────────────────────────────────────────

def test_pipeline_default_does_not_generate_toc(tmp_path):
    """源无 TOC 域 + compile 链参数（无 allow_generate）→ 一个域/条目/书签都不许造。

    `format_compiler` 5.6 结构段下发的参数形状是 `{"max_level":…, "toc":…, "toc_title":…}`，
    从不带 `allow_generate` —— 这正是 43 对语料走的路径。
    """
    doc = _doc_with_handwritten_toc(tmp_path)
    texts_before = _para_texts(doc)
    res = NA.insert_toc_if_missing(doc, {
        "max_level": 2,
        "toc": {"1": {"font_size_pt": 14.0}, "2": {"font_size_pt": 12.0}},
        "toc_title": {},
    })
    assert res["changed"] is False, res
    assert res["skipped"] == "source_has_no_toc_field", res

    raw = _xml(doc)
    assert "PAGEREF" not in raw, "源无 TOC 域却写了 PAGEREF 域"
    root = etree.fromstring(raw.encode("utf-8"))
    assert not list(root.iter(f"{W}hyperlink")), "源无 TOC 域却造了目录条目"
    assert not list(root.iter(f"{W}bookmarkStart")), "源无 TOC 域却写了 _Toc 书签"
    # 手写目录条目（编号 / 制表符 / 页码文字）与正文一字不许改
    assert _para_texts(doc) == texts_before
    # 条目仍然是「编号 + 制表符 + 标题 + 制表符 + 页码」的手写形态（没被拆成域条目）
    root_after = etree.fromstring(_xml(doc).encode("utf-8"))
    entry = next(
        p for p in root_after.find(f"{W}body").iter(f"{W}p")
        if "文档介绍" in "".join(t.text or "" for t in p.iter(f"{W}t"))
        and len(list(p.iter(f"{W}tab"))) == 2
    )
    assert entry is not None
    assert len(list(root_after.iter(f"{W}tab"))) == 6  # 3 条手写条目 × 2 个制表符


def test_verify_generated_is_not_a_false_failure(tmp_path):
    """不生成 ≠ 失败：默认参数下复查必须放行（否则结构段记假 failed）。"""
    doc = _doc_with_handwritten_toc(tmp_path)
    assert NA.verify_toc_generated(doc, {"max_level": 2}) is True


def test_explicit_allow_generate_still_works(tmp_path):
    """交互式「生成目录」：显式 allow_generate=True 仍走老的从零生成路径。"""
    doc = _doc_with_handwritten_toc(tmp_path)
    res = NA.insert_toc_if_missing(doc, {"allow_generate": True, "toc": {"1": {}},
                                        "toc_title": {}})
    assert res["changed"] is True, res
    raw = _xml(doc)
    assert "PAGEREF" in raw
    root = etree.fromstring(raw.encode("utf-8"))
    assert list(root.iter(f"{W}bookmarkStart")), "生成了条目却没写书签"


def test_existing_toc_field_is_never_regenerated(tmp_path):
    """源**有** TOC 域：迁移语义下原样保留（`toc_exists`），不许重写条目。"""
    entry = ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-2" \\h \\z \\u </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             '<w:r><w:t>文档介绍</w:t><w:tab/></w:r>'
             '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> PAGEREF _Toc900000001 \\h </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             '<w:r><w:t>1</w:t><w:fldChar w:fldCharType="end"/></w:r>'
             '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    target = ('<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
              '<w:bookmarkStart w:id="3" w:name="_Toc900000001"/>'
              '<w:r><w:t>文档介绍</w:t></w:r><w:bookmarkEnd w:id="3"/></w:p>')
    doc = _make_docx(tmp_path / "src_with_toc.docx", [_para("目  录"), entry, target])
    before = _xml(doc)
    res = NA.insert_toc_if_missing(doc, {"max_level": 2, "toc": {"1": {}}, "toc_title": {}})
    assert res["changed"] is False and res["skipped"] == "toc_exists", res
    assert _xml(doc) == before, "已有 TOC 域的文档被改写了"


# ── A2：整段替换（封面还原）不得丢书签 ──────────────────────────────────────

def test_cover_restore_keeps_bookmarks(tmp_path):
    """`restore_cover_from_source` 整段替换后，目标段的书签必须还在。

    真机事故（数据库设计说明书）：封面边界把整篇当封面，目录生成的 17 个 `_Toc9*`
    书签被一次性换掉 → 17 个 PAGEREF / 超链接锚点全悬空。
    """
    from earlyz.actions.cover_guard import restore_cover_from_source

    # 封面区 = 首个带 sectPr 的段落之前（源/目标同一套判定）
    src = _make_docx(tmp_path / "cover_src.docx",
                     [_para("题名 X", jc="center"), _sect_para("作者甲"), _para("正文")])
    tgt = _make_docx(tmp_path / "cover_tgt.docx",
                     [_bookmark_para("题名 X", "_Toc910000000", 7),
                      _sect_para("作者甲"), _para("正文")])
    info = restore_cover_from_source(tgt, src)
    assert info.get("paragraphs", 0) >= 1, f"没有发生还原，用例前提不成立：{info}"

    root = etree.fromstring(_xml(tgt).encode("utf-8"))
    starts = [b.get(f"{W}id") for b in root.iter(f"{W}bookmarkStart")]
    ends = [e.get(f"{W}id") for e in root.iter(f"{W}bookmarkEnd")]
    names = {b.get(f"{W}name") for b in root.iter(f"{W}bookmarkStart")}
    assert "_Toc910000000" in names, f"封面还原把书签丢了：{info}"
    assert sorted(starts) == sorted(ends), f"书签 start/end 不配对：{starts} vs {ends}"
    assert len(starts) == len(set(starts)), f"书签 id 重号：{starts}"


def test_cover_restore_keeps_pageref_targets_resolvable(tmp_path):
    """A2 端到端形态：书签段被整段替换后，区外的 PAGEREF 条目仍解析得到目标。

    真机形态：条目段（带 PAGEREF）在封面区**外**，被替换的是标题段（带书签）——
    替换一发生，PAGEREF 就指向不存在的名字，Word 报「错误！未找到引用源」。
    """
    from earlyz.actions.cover_guard import restore_cover_from_source

    src = _make_docx(tmp_path / "p_src.docx",
                     [_para("题名 X", jc="center"), _sect_para("作者甲"), _para("正文")])
    tgt = _make_docx(tmp_path / "p_tgt.docx", [
        _bookmark_para("题名 X", "_Toc910000000", 7),
        _sect_para("作者甲"),
        _pageref_para("题名 X", "_Toc910000000"),
        _para("正文"),
    ])
    info = restore_cover_from_source(tgt, src)
    assert info.get("paragraphs", 0) >= 1, f"没有发生还原，用例前提不成立：{info}"

    root = etree.fromstring(_xml(tgt).encode("utf-8"))
    names = {b.get(f"{W}name") for b in root.iter(f"{W}bookmarkStart")}
    instrs = [x.text or "" for x in root.iter(f"{W}instrText")]
    targets = [i.split()[1] for i in instrs if i.strip().startswith("PAGEREF")]
    assert targets, "用例前提不成立：没有 PAGEREF"
    assert all(t in names for t in targets), f"悬空 PAGEREF：{targets} ∉ {names}"
