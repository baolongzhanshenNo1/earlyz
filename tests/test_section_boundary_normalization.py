import zipfile
from pathlib import Path

from lxml import etree

from pipeline.agent import EarlyZAgent, W


def _write_minimal_docx(path: Path) -> None:
    document = etree.Element(f"{{{W}}}document", nsmap={"w": W})
    body = etree.SubElement(document, f"{{{W}}}body")

    def add_para(text: str, page_break: bool = False):
        p = etree.SubElement(body, f"{{{W}}}p")
        r = etree.SubElement(p, f"{{{W}}}r")
        if page_break:
            br = etree.SubElement(r, f"{{{W}}}br")
            br.set(f"{{{W}}}type", "page")
        t = etree.SubElement(r, f"{{{W}}}t")
        t.text = text
        return p

    add_para("第1章 绪论")
    add_para("第一章正文")
    add_para("第2章 系统设计", page_break=True)
    add_para("第二章正文")
    sect_pr = etree.SubElement(body, f"{{{W}}}sectPr")
    etree.SubElement(sect_pr, f"{{{W}}}pgSz", {
        f"{{{W}}}w": "11906", f"{{{W}}}h": "16838"
    })

    xml = etree.tostring(
        document, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)


def test_section_split_removes_duplicate_page_break_from_heading(tmp_path):
    target = tmp_path / "target.docx"
    _write_minimal_docx(target)

    agent = object.__new__(EarlyZAgent)
    agent._target_path = target
    agent._spec_rules = {"body": {}}
    agent._ocr_section_audit = lambda: []
    plan = []

    agent._reconcile_header_files(plan)

    with zipfile.ZipFile(target) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find(f"{{{W}}}body")
    chapter2 = next(
        p for p in body.findall(f"{{{W}}}p")
        if "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
        == "第2章 系统设计"
    )

    assert chapter2.find(f'.//{{{W}}}br[@{{{W}}}type="page"]') is None
    assert chapter2.find(f"{{{W}}}pPr/{{{W}}}pageBreakBefore") is None


def test_reconcile_builds_final_sections_before_indexed_page_actions():
    agent = object.__new__(EarlyZAgent)
    calls = []
    method_names = [
        "_reconcile_styles",
        "_reconcile_section_types",
        "_reconcile_header_fonts",
        "_reconcile_page_numbers",
        "_reconcile_footer_links",
        "_reconcile_header_files",
        "_reconcile_toc_entries",
        "_ensure_toc_tabs",
        "_reconcile_content_formats",
        "_reconcile_toc",
        "_reconcile_images",
        "_reconcile_tables",
        "_reconcile_paragraph_spacing",
        "_reconcile_list_numbering",
        "_reconcile_page_margins",
        "_apply_user_overrides",
    ]
    for name in method_names:
        setattr(agent, name, lambda plan, method=name: calls.append(method))

    agent._reconcile()

    split_index = calls.index("_reconcile_header_files")
    assert split_index < calls.index("_reconcile_page_numbers")
    assert split_index < calls.index("_reconcile_footer_links")
