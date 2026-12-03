import zipfile
from pathlib import Path

from lxml import etree

from earlyz.engine.writer import apply_fixes

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"


def _write_image_docx(path: Path) -> None:
    document = etree.Element(f"{{{W}}}document", nsmap={"w": W, "wp": WP})
    body = etree.SubElement(document, f"{{{W}}}body")

    image_p = etree.SubElement(body, f"{{{W}}}p")
    image_run = etree.SubElement(image_p, f"{{{W}}}r")
    drawing = etree.SubElement(image_run, f"{{{W}}}drawing")
    inline = etree.SubElement(drawing, f"{{{WP}}}inline")
    etree.SubElement(inline, f"{{{WP}}}docPr", {"id": "7", "name": "图 1"})

    caption_p = etree.SubElement(body, f"{{{W}}}p")
    caption_run = etree.SubElement(caption_p, f"{{{W}}}r")
    caption_text = etree.SubElement(caption_run, f"{{{W}}}t")
    caption_text.text = "图5-12 数据分析模块流程图"

    second_image = etree.SubElement(body, f"{{{W}}}p")
    second_run = etree.SubElement(second_image, f"{{{W}}}r")
    second_drawing = etree.SubElement(second_run, f"{{{W}}}drawing")
    second_inline = etree.SubElement(second_drawing, f"{{{WP}}}inline")
    etree.SubElement(second_inline, f"{{{WP}}}docPr", {"id": "8", "name": "图 2"})

    body_text_p = etree.SubElement(body, f"{{{W}}}p")
    body_text_run = etree.SubElement(body_text_p, f"{{{W}}}r")
    body_text = etree.SubElement(body_text_run, f"{{{W}}}t")
    body_text.text = "普通正文"

    etree.SubElement(body, f"{{{W}}}sectPr")
    xml = etree.tostring(
        document, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)


def _paragraph_text(paragraph) -> str:
    return "".join(t.text or "" for t in paragraph.iter(f"{{{W}}}t"))


def test_normalize_image_paragraphs_uses_valid_word_order_and_binds_caption(tmp_path):
    path = tmp_path / "images.docx"
    _write_image_docx(path)

    logs = apply_fixes(
        [{"action": "normalize_image_paragraphs", "params": {}}], path
    )

    assert any(line.startswith("[OK") for line in logs)
    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find(f"{{{W}}}body")
    paragraphs = body.findall(f"{{{W}}}p")

    first_image = paragraphs[0]
    assert first_image[0].tag == f"{{{W}}}pPr"
    ppr = first_image[0]
    tags = [etree.QName(child).localname for child in ppr]
    assert tags.index("spacing") < tags.index("ind") < tags.index("jc")
    assert ppr.find(f"{{{W}}}keepLines") is not None
    assert ppr.find(f"{{{W}}}keepNext") is not None
    spacing = ppr.find(f"{{{W}}}spacing")
    assert spacing.get(f"{{{W}}}lineRule") == "atLeast"
    assert spacing.get(f"{{{W}}}line") == "240"
    ind = ppr.find(f"{{{W}}}ind")
    assert ind.get(f"{{{W}}}firstLineChars") == "0"
    assert ppr.find(f"{{{W}}}jc").get(f"{{{W}}}val") == "center"

    caption = paragraphs[1]
    assert _paragraph_text(caption).startswith("图5-12")
    assert caption[0].tag == f"{{{W}}}pPr"
    assert caption[0].find(f"{{{W}}}keepLines") is not None
    assert caption[0].find(f"{{{W}}}jc").get(f"{{{W}}}val") == "center"

    second_ppr = paragraphs[2][0]
    assert second_ppr.find(f"{{{W}}}keepNext") is None
