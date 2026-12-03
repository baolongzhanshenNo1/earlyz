"""判定正文池污染 dump 守卫（EZI-0060）。

钉死三件事：

T1. 文本框段落（w:pict/v:textbox/w:txbxContent 内）被官方判据收进判定正文池，
    且 dump 正确分区（txbx）；污染前/净化后主字号众数不同（10.5 vs 12.0）；
T2. 无文本框文档 → txbx=0，污染前后众数一致（不误报）；
T3. 取样平价护栏：dump 池段数 == body_text_paragraphs(exclude_form_labels=False)
    ——上游判据漂移立刻 AssertionError，禁第二套实现。
"""
from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from earlyz.validation import layout_fidelity as lf  # noqa: E402
from earlyz.validation.layout_fidelity import body_text_paragraphs  # noqa: E402

# 以模块路径加载 scripts/judge_body_pool_dump.py（scripts 不是包）
_spec = importlib.util.spec_from_file_location(
    "judge_body_pool_dump", ROOT / "scripts" / "judge_body_pool_dump.py")
jbd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jbd)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:v="urn:schemas-microsoft-com:vml"')
CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>"""


def _p(text: str, sz_half_pt: int) -> str:
    return (f'<w:p><w:pPr><w:rPr><w:sz w:val="{sz_half_pt}"/></w:rPr></w:pPr>'
            f'<w:r><w:rPr><w:sz w:val="{sz_half_pt}"/></w:rPr>'
            f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')


def _txbx(text: str, sz_half_pt: int) -> str:
    return ('<w:p><w:r><w:pict><v:shape style="width:100pt;height:50pt">'
            '<v:textbox><w:txbxContent>'
            f'{_p(text, sz_half_pt)}'
            '</w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>')


def _docx(path: Path, inner: list[str]) -> Path:
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{"".join(inner)}'
           f'{_sect()}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _sect() -> str:
    return ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/>'
            '</w:sectPr>')


def test_t1_textbox_pollutes_pool_and_modes_flip(tmp_path: Path) -> None:
    """3× 文本框说明文（框内 10.5pt）+ 4× 真正文（12pt）：
    修复前(raw)众数 10.5（框内+载段拖带）、修复后 12.0（框内出池、载段少数票
    被真正文压制）。txbx_n = 被修复排除的框内段数（3）。"""
    docx = _docx(tmp_path / "tpl.docx", [
        _txbx("存档论文打印装订的学位论文左侧面需有书脊，书脊文字从上向下排列整齐", 21),
        _txbx("论文题目采用 Times New Roman 粗体小二居中排版不超过两行行距一点五", 21),
        _txbx("作者信息中文楷体数字字母 Times New Roman 三号居中行距一点五倍", 21),
        _p("这是真实正文段落之一，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之二，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之三，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之四，长度足够进入判定正文取样池。", 24),
    ])
    d = jbd.dump_case("synthetic/t1", docx)
    assert d["txbx_n"] == 3, d
    sz_pol = d["modes"]["raw"]["sz"]
    sz_cln = d["modes"]["fixed"]["sz"]
    assert sz_pol[0] == 10.5, sz_pol
    assert sz_cln[0] == 12.0, sz_cln


def test_t2_clean_doc_no_false_report(tmp_path: Path) -> None:
    docx = _docx(tmp_path / "tpl.docx", [
        _p("这是真实正文段落之一，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之二，长度足够进入判定正文取样池。", 24),
    ])
    d = jbd.dump_case("synthetic/t2", docx)
    assert d["txbx_n"] == 0, d
    sz_pol = d["modes"]["raw"]["sz"]
    sz_cln = d["modes"]["fixed"]["sz"]
    assert sz_pol[0] == sz_cln[0] == 12.0


def test_t3_sampler_parity_guard(tmp_path: Path) -> None:
    """dump 池段数必须等于官方 body_text_paragraphs —— 平价护栏本身在跑。"""
    docx = _docx(tmp_path / "tpl.docx", [
        _txbx("文本框说明文一句占位文本占位文本占位文本占位文本", 21),
        _p("这是真实正文段落之一，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之二，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之三，长度足够进入判定正文取样池。", 24),
    ])
    doc = lf._load_docx(str(docx))
    paras = lf.document_paragraphs(doc)
    official = body_text_paragraphs(paras, exclude_form_labels=False)
    d = jbd.dump_case("synthetic/t3", docx)
    assert d["pool_n"] == len(official), (d["pool_n"], len(official))
