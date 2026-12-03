"""页眉错绑三处根因（2026-09-30 真论文 × 学校模板，Word 真机 PDF 实锤）。

① 模板目录页的条目「1.1 概述1」（TOC2 样式 + PAGEREF 域）命中章节正则 →
   目录节被当正文节 →「目录」进不了 identity_headers。
② repair_section_references 的正文页眉按文件名字典序取首尾（header15 < header17 <
   header3）→ 正文偶数页绑成「目录」、奇数页绑成封面残留「2024届…」。
   修法：沿用目标正文节自己绑定的 even/default 页眉。
③ _hf_align_slots 按「有文字的模板 part」判断模板定义了哪些槽位 → 模板用空 part
   定义的 first 槽位被当成未定义 → 目标正文首页（titlePg）页眉/页脚引用被删。
   修法：以模板实际绑定的槽位（template_slots，含空 part）为准。
"""
import zipfile

from lxml import etree

from earlyz.actions.new_actions import _hf_align_slots, repair_section_references
from earlyz.spec.structure import extract_template_structure

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
R = f"{{{R_NS}}}"
NS = f'xmlns:w="{W_NS}" xmlns:r="{R_NS}"'
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
HDR_T = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"
FTR_T = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer"


def _p(text: str, ppr: str = "") -> str:
    return f"<w:p><w:pPr>{ppr}</w:pPr><w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def _sect(refs: list[tuple[str, str, str]], title_pg: bool = False) -> str:
    """refs = [(tag, type, rId)]；返回段落级 sectPr 段。"""
    inner = "".join(f'<w:{tag} w:type="{typ}" r:id="{rid}"/>' for tag, typ, rid in refs)
    inner += '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/>'
    if title_pg:
        inner += "<w:titlePg/>"
    return f"<w:p><w:pPr><w:sectPr>{inner}</w:sectPr></w:pPr></w:p>"


def _rid(name: str) -> str:
    """header17.xml → rId117，footer3.xml → rId203（生产代码按 rId 数字续号，夹具必须是数字）。"""
    num = int("".join(c for c in name if c.isdigit()))
    return f"rId{(100 if name.startswith('header') else 200) + num}"


def _write_docx(path, body: str, parts: dict[str, str], styles: str = "",
                even_odd: bool = True) -> None:
    """parts = {"header3.xml": "文本", "footer1.xml": "PAGE"}；rId 见 _rid()。"""
    overrides = "".join(
        f'<Override PartName="/word/{n}" ContentType="application/vnd.openxmlformats-'
        f'officedocument.wordprocessingml.{"header" if n.startswith("header") else "footer"}+xml"/>'
        for n in parts)
    rels = "".join(
        f'<Relationship Id="{_rid(n)}" Type="{HDR_T if n.startswith("header") else FTR_T}" '
        f'Target="{n}"/>' for n in parts)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>' + overrides + "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">{rels}</Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}>{styles}</w:styles>')
        z.writestr("word/settings.xml",
                   f'<?xml version="1.0"?><w:settings {NS}>'
                   + ("<w:evenAndOddHeaders/>" if even_odd else "") + "</w:settings>")
        for n, text in parts.items():
            root = "hdr" if n.startswith("header") else "ftr"
            if text == "PAGE":
                content = ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                           '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
                           '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
            else:
                content = _p(text) if text else "<w:p/>"
            z.writestr(f"word/{n}", f'<?xml version="1.0"?><w:{root} {NS}>{content}</w:{root}>')


def _section_refs(path) -> list[dict[str, str]]:
    with zipfile.ZipFile(path) as z:
        rid = {r.get("Id"): r.get("Target")
               for r in etree.fromstring(z.read("word/_rels/document.xml.rels"))}
        doc = etree.fromstring(z.read("word/document.xml"))
    out = []
    for sp in doc.iter(f"{W}sectPr"):
        refs = {}
        for tag in ("headerReference", "footerReference"):
            for x in sp.findall(f"{W}{tag}"):
                refs[f"{tag[0]}:{x.get(f'{W}type') or 'default'}"] = rid.get(x.get(f"{R}id"))
        out.append(refs)
    return out


# ── ① 模板目录条目不得让目录节被当正文节 ─────────────────────────────

_TOC_STYLES = (
    '<w:style w:type="paragraph" w:styleId="21"><w:name w:val="toc 2"/></w:style>'
)


def _toc_entry(text: str) -> str:
    return (f'<w:p><w:pPr><w:pStyle w:val="21"/></w:pPr>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGEREF _Toc123 \\h </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:r><w:t>{text}</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')


def test_template_toc_section_header_is_identity(tmp_path):
    tpl = tmp_path / "tpl.docx"
    body = (
        _p("摘  要") + _sect([("headerReference", "default", _rid("header1.xml"))])
        + _p("目  录") + _toc_entry("1.1 概述1")
        + _sect([("headerReference", "default", _rid("header2.xml"))])
        # 与真模板同形：章节节靠「1.1 概述」这类编号小节被识别
        + _p("1 绪论") + _p("1.1 概述")
        + _sect([("headerReference", "default", _rid("header3.xml"))])
    )
    _write_docx(tpl, body, {"header1.xml": "摘要", "header2.xml": "目录",
                            "header3.xml": "2026届XXXX专业毕业设计（论文）"},
                styles=_TOC_STYLES)
    st = extract_template_structure(tpl)
    texts = [h["text"] for h in st["identity_headers"]]
    assert "目录" in texts, texts
    # 正文页眉仍来自真正的章节节
    assert st["body_headers"]["default"]["text"].startswith("2026届")


def test_template_bound_slots_include_empty_parts(tmp_path):
    tpl = tmp_path / "tpl.docx"
    body = (
        _p("封面") + _sect([("headerReference", "first", _rid("header1.xml")),
                           ("footerReference", "first", _rid("footer1.xml")),
                           ("headerReference", "default", _rid("header2.xml"))])
        + _p("1 绪论") + _sect([("headerReference", "default", _rid("header3.xml"))])
    )
    _write_docx(tpl, body, {"header1.xml": "", "footer1.xml": "", "header2.xml": "",
                            "header3.xml": "正文页眉"})
    slots = extract_template_structure(tpl)["hf_bound_slots"]
    assert ["header", "first"] in slots and ["footer", "first"] in slots


# ── ② 正文节沿用目标自己绑定的页眉 ────────────────────────────────

def test_body_sections_keep_own_body_headers(tmp_path):
    """文件名字典序陷阱：header10 < header15 < header17 < header3。"""
    doc = tmp_path / "thesis.docx"
    body = (
        _p("封面") + _sect([("headerReference", "default", _rid("header3.xml"))])
        + _p("致  谢") + _sect([("headerReference", "default", _rid("header10.xml"))])
        + _p("目  录") + _sect([("headerReference", "even", _rid("header15.xml")),
                               ("headerReference", "default", _rid("header15.xml"))])
        + _p("1 绪论") + _sect([("headerReference", "even", _rid("header17.xml")),
                               ("headerReference", "default", _rid("header18.xml")),
                               ("footerReference", "default", _rid("footer1.xml"))])
        + _p("2 核心技术") + _sect([])
        + _p("参考文献")
    )
    _write_docx(doc, body, {
        "header3.xml": "2024届计算机科学与技术专业毕业设计（论文）",
        "header10.xml": "致谢", "header15.xml": "目录",
        "header17.xml": "张三：论文题目", "header18.xml": "2026届计算机科学与技术专业毕业设计（论文）",
        "footer1.xml": "PAGE",
    })
    repair_section_references(doc, {
        "identity_headers": [{"text": "致谢"}, {"text": "目录"}, {"text": "参考文献"}],
        "front": {"has_visible_header": False, "has_page": False},
    })
    refs = _section_refs(doc)
    for si in (3, 4):  # 「1 绪论」「2 核心技术」两节
        assert refs[si].get("h:even") == "header17.xml", refs[si]
        assert refs[si].get("h:default") == "header18.xml", refs[si]


# ── ③ 模板用空 part 定义的 first 槽位不得被当成未定义 ───────────────────

def _tpl_parts_without_first() -> list[dict]:
    return [
        {"kind": "header", "ref_type": "default", "part": "word/header12.xml",
         "text_core": "2026届XXXX专业毕业设计（论文）", "paragraphs": []},
        {"kind": "header", "ref_type": "even", "part": "word/header11.xml",
         "text_core": "学生姓名：学生课题名称", "paragraphs": []},
        {"kind": "footer", "ref_type": "default", "part": "word/footer13.xml",
         "text_core": "1111", "paragraphs": []},
    ]


def _chapter_with_first(tmp_path):
    doc = tmp_path / "chapter.docx"
    body = _p("1 绪论") + _sect([
        ("headerReference", "even", _rid("header17.xml")),
        ("headerReference", "default", _rid("header18.xml")),
        ("headerReference", "first", _rid("header19.xml")),
        ("footerReference", "default", _rid("footer12.xml")),
        ("footerReference", "first", _rid("footer13.xml")),
    ], title_pg=True)
    _write_docx(doc, body, {"header17.xml": "张三：论文题目", "header18.xml": "2026届",
                            "header19.xml": "2026届", "footer12.xml": "PAGE",
                            "footer13.xml": "PAGE"})
    return doc


def test_first_slot_kept_when_template_binds_it(tmp_path):
    doc = _chapter_with_first(tmp_path)
    slots = [["header", "default"], ["header", "even"], ["header", "first"],
             ["footer", "default"], ["footer", "even"], ["footer", "first"]]
    _hf_align_slots(doc, _tpl_parts_without_first(), slots)
    refs = _section_refs(doc)[0]
    assert refs.get("h:first") == "header19.xml", refs
    assert refs.get("f:first") == "footer13.xml", refs


def test_undefined_slot_still_removed(tmp_path):
    """模板确实没有绑定 first 槽位（期刊模板常见）→ 旧语义不变：删目标引用。"""
    doc = _chapter_with_first(tmp_path)
    slots = [["header", "default"], ["header", "even"], ["footer", "default"]]
    _hf_align_slots(doc, _tpl_parts_without_first(), slots)
    refs = _section_refs(doc)[0]
    assert "h:first" not in refs and "f:first" not in refs, refs
