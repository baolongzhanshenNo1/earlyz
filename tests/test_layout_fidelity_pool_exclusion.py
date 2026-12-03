"""判定正文池排除守卫（EZI-0061）——G1.5 摆回必须红。

钉死修复语义（EZI-0060 A1 实证、13 对离线重判零翻红）：

T1. 文本框**内**段（w:pict/v:textbox/w:txbxContent 里的 w:p）不进
    `document_paragraphs` 池；**外层 pict 载段照旧入池**——A1 离线重判就是这个
    口径（每文本框 1 载段 vs 框内 N 段，污染大头是框内段），载段无直写字号
    不参与众数投票（见 T3）；
T2. 封面区段（lint 侧 find_cover_end 口径之前的段）不进池——
    「-435610-2345690存档论文…」类封面说明行不再是正文样本；
T3. 判定主字号期望不被文本框说明文带偏（框内 10.5pt 全部出池，
    众数落在真正文 12.0）。
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from earlyz.validation import layout_fidelity as lf
from earlyz.validation.layout_fidelity import document_paragraphs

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
           f'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           f'<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800"/>'
           f'</w:sectPr></w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
    return path


def _texts(paras) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(f"{W}t")).strip()
            for p, _props in paras]


def test_t1_textbox_inner_paragraphs_excluded_carrier_stays(tmp_path: Path) -> None:
    docx = _docx(tmp_path / "tpl.docx", [
        _txbx("存档论文打印装订的学位论文左侧面需有书脊，书脊文字从上向下排列整齐", 21),
        _txbx("论文题目采用 Times New Roman 粗体小二居中排版不超过两行行距一点五", 21),
        _p("这是真实正文段落之一，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之二，长度足够进入判定正文取样池。", 24),
    ])
    doc = lf._load_docx(str(docx))
    paras = document_paragraphs(doc)
    texts = _texts(paras)
    # 框内 2 段出池；外层 pict 载段照旧在（A1 验证口径——每框 1 载段）
    # → 2 载段 + 2 真正文；载段 itertext 拖带框内文本属已知形态（修复前池
    # 是 2 框内 + 2 载段 + 2 真正文 = 6）。
    assert len(paras) == 4, texts
    assert sum("真实正文" in t for t in texts) == 2, texts


def test_t2_cover_zone_paragraphs_excluded(tmp_path: Path) -> None:
    docx = _docx(tmp_path / "d.docx", [
        _p("-435610-2345690存档论文打印装订的学位论文左侧面需有书脊说明文字若干行", 21),
        _p("某某课题采购项目的封面说明行占位占位占位占位占位占位占位占位占位", 21),
        _p("1 绪论", 24),
        _p("这是真实正文段落之一，长度足够进入判定正文取样池。", 24),
        _p("这是真实正文段落之二，长度足够进入判定正文取样池。", 24),
    ])
    from earlyz.ir.analyzer import analyze_document
    from earlyz.spec.decompiler import find_cover_end
    ce = find_cover_end(analyze_document(str(docx)))
    assert ce == 2, ce          # 封面边界落在「1 绪论」章锚点
    doc = lf._load_docx(str(docx))
    paras = document_paragraphs(doc)
    texts = _texts(paras)
    assert not any("书脊说明" in t or "封面说明行" in t for t in texts), texts


def test_t3_body_size_expectation_not_dragged_by_textbox(tmp_path: Path) -> None:
    """2× 文本框（框内 10.5pt 出池；2 载段各拖带一票 10.5——真实世界载段是
    少数、其票被真正文压制，A1 实测 106/159 主峰 12.0 同形态）
    + 8× 真正文（12pt）→ 期望众数 = 12.0；修复前框内 2 票 + 载段 2 票占池 40%，
    比例放大即带偏（英语笔译实模板 306/465 = 66%）。"""
    inner = [_txbx(f"文本框说明文之{i}格式示范文字占位占位占位占位占位占位占位", 21)
             for i in ("一", "二")]
    inner += [_p(f"这是真实正文段落之{c}，长度足够进入判定正文取样池。", 24)
              for c in ("一", "二", "三", "四", "五", "六", "七", "八")]
    docx = _docx(tmp_path / "tpl.docx", inner)
    doc = lf._load_docx(str(docx))
    paras = document_paragraphs(doc)
    # 2 载段 + 8 真正文（框内 2 段已出池）
    assert len(paras) == 10, _texts(paras)
    meas = lf._template_mode([pr for _p_el, pr in paras], "sz")
    assert meas["value"] == 12.0, meas
