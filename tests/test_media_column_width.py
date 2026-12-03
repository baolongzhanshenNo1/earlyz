"""双栏文档的媒体宽度约束（2026-10-19 期刊模板事故回归）。

事故链：`fit_media_to_page` 对双栏文档**从未生效**——
  1. 栏宽查表用 `id(lxml元素)` 做键，代理被回收后查表落空，退回整页宽；
  2. `_page_content_width` 返回 EMU，却按 twips 参与除栏数，单位差 635 倍；
  3. 该值已是首节栏宽，又除了一次栏数 → 双重缩小；
  4. 只处理 `w:drawing`，漏掉老式 VML/OLE（`w:object`/`v:shape`）图形对象。
结果：439.2pt 的 VML 对象塞在 252pt 栏里，页面外出现 47 个字符，交付门报
`image/table bbox overflow`，而单栏测试全绿（单栏下 cap == max_w，逻辑错也对）。

本文件用**双栏**夹具锁定：所有图片 extent 与 VML 外框都必须 ≤ 栏宽。
"""
from __future__ import annotations

import zipfile

import pytest
from lxml import etree

from earlyz.actions.new_actions import fit_media_to_page

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
V = "{urn:schemas-microsoft-com:vml}"
NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:o="urn:schemas-microsoft-com:office:office"'
)
PGSZ = '<w:pgSz w:w="11906" w:h="16838"/>'
PGMAR = '<w:pgMar w:top="1440" w:right="1134" w:bottom="1440" w:left="1134"/>'


def _emu(pt: float) -> int:
    return int(pt * 914400 / 72)


def _docx(tmp_path, *, cols: str, body_xml: str):
    """最小 docx：单节 + 给定 cols 设置 + 给定正文。"""
    sect = f'<w:sectPr>{PGSZ}{PGMAR}{cols}</w:sectPr>'
    doc = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {NS}><w:body>{body_xml}<w:p><w:pPr>{sect}</w:pPr></w:p></w:body></w:document>'
    )
    path = tmp_path / "t.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/'
                   'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    return path


def _inline_image(width_pt: float) -> str:
    cx, cy = _emu(width_pt), _emu(width_pt / 2)
    return (
        '<w:p><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        '<wp:docPr id="1" name="pic1"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
    )


def _vml_object(width_pt: float) -> str:
    return (
        '<w:p><w:r><w:object>'
        f'<v:shape style="width:{width_pt}pt;height:{width_pt / 3:.2f}pt" type="#_x0000_t75">'
        '<v:imagedata r:id="rId9" o:title="pic"/></v:shape>'
        '</w:object></w:r></w:p>'
    )


def _section_width_emu() -> int:
    """A4 版心 9638 twips，双栏 space=424 → 单栏 (9638-424)/2 = 4607 twips。"""
    return int(((11906 - 1134 - 1134 - 424) // 2) * 635)


def _read_root(path):
    return etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))


def _pt_of(style: str, key: str) -> float:
    for item in style.split(";"):
        if ":" in item:
            k, val = item.split(":", 1)
            if k.strip().lower() == key:
                return float(val.strip().lower().removesuffix("pt"))
    return 0.0


TWO_COLS = '<w:cols w:num="2" w:space="424"/>'


def test_two_column_images_and_vml_capped(tmp_path):
    """双栏节：超栏图片与 VML 对象都必须压到栏宽以内。"""
    body = _inline_image(291) + _vml_object(439.2)
    path = _docx(tmp_path, cols=TWO_COLS, body_xml=body)
    res = fit_media_to_page(path, {})
    assert res["changed"] is True and res["resized"] >= 2

    cap = _section_width_emu()
    root = _read_root(path)
    for ext in root.iter(f"{WP}extent"):
        assert int(ext.get("cx") or 0) <= cap + 1, "图片仍超出栏宽"

    shapes = list(root.iter(f"{V}shape"))
    assert shapes, "VML 对象不应被丢弃"
    cap_pt = cap / 914400 * 72
    for sh in shapes:
        w_pt = _pt_of(sh.get("style") or "", "width")
        assert 0 < w_pt <= cap_pt + 0.5, f"VML 外框 {w_pt}pt 仍超出栏宽 {cap_pt:.1f}pt"


def test_two_column_within_limit_untouched(tmp_path):
    """已经窄于栏宽的素材不应被二次缩小（防止双重除栏数回归）。"""
    body = _inline_image(200) + _vml_object(180)
    path = _docx(tmp_path, cols=TWO_COLS, body_xml=body)
    before = _read_root(path)
    before_cx = [int(e.get("cx")) for e in before.iter(f"{WP}extent")]
    before_style = [(sh.get("style") or "") for sh in before.iter(f"{V}shape")]

    res = fit_media_to_page(path, {})

    after = _read_root(path)
    assert [int(e.get("cx")) for e in after.iter(f"{WP}extent")] == before_cx
    assert [(sh.get("style") or "") for sh in after.iter(f"{V}shape")] == before_style
    assert res["resized"] == 0


def test_single_column_uses_full_text_width(tmp_path):
    """单栏节仍按整幅版心缩放：不超过版心的图不动。"""
    body = _inline_image(300)
    path = _docx(tmp_path, cols="", body_xml=body)
    before_cx = [int(e.get("cx")) for e in _read_root(path).iter(f"{WP}extent")]

    res = fit_media_to_page(path, {})

    after_cx = [int(e.get("cx")) for e in _read_root(path).iter(f"{WP}extent")]
    assert after_cx == before_cx, "单栏 300pt 图在 481pt 版心内，不应缩放"
    assert res["resized"] == 0
