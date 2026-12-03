"""Deterministic print-layout finalizer.

The finalizer owns the print-page policy.  It does not infer page parity from
OOXML section types; it renders a marked copy and measures physical PDF pages.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from pathlib import Path

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML = "http://www.w3.org/XML/1998/namespace"

_MARKER_PREFIX = "EARLYZSEC"
_MAX_PASSES = 12

# CT_SectPr 子元素 canonical 顺序（ECMA-376）。Word 严格校验：错序（如
# titlePg 压在 headerReference/pgSz 前、pgNumType append 到 docGrid 后）
# → Documents.Open 报"文件可能已经损坏"。所有 sectPr 子元素插入必须
# 依此表定位锚点，禁止 insert(0,)/append/addnext(type) 裸写。
_SECTPR_ORDER = (
    "headerReference", "footerReference", "footnotePr", "endnotePr", "type",
    "pgSz", "pgMar", "paperSrc", "pgBorders", "lnNumType", "pgNumType",
    "cols", "formProt", "vAlign", "noEndnote", "titlePg", "textDirection",
    "bidi", "rtlGutter", "docGrid", "printerSettings",
)


def _insert_sectpr_child(sect: etree._Element, child: etree._Element) -> None:
    """按 CT_SectPr canonical 顺序插入子元素（Word 严格校验安全）。

    未识别的既有子元素视为位于其当前位置（保持相对顺序），新元素插到
    第一个"顺序值更大"的既有子元素之前；无锚点则 append。
    """
    child_name = etree.QName(child).localname
    child_rank = _SECTPR_ORDER.index(child_name)
    for existing in sect:
        name = etree.QName(existing).localname
        if name in _SECTPR_ORDER and _SECTPR_ORDER.index(name) > child_rank:
            existing.addprevious(child)
            return
    sect.append(child)


def _text(p: etree._Element) -> str:
    return "".join(t.text or "" for t in p.iter(f"{{{W}}}t"))


def _first_paragraph(node: etree._Element) -> etree._Element | None:
    if node.tag == f"{{{W}}}p":
        return node
    return node.find(f".//{{{W}}}p")


def _meaningful_paragraph(node: etree._Element) -> etree._Element | None:
    """Skip synthetic page-break/spacer paragraphs before a section heading."""
    p = _first_paragraph(node)
    if p is None:
        return None
    if _text(p).strip() or p.find(f".//{{{W}}}drawing") is not None:
        return p
    if p.find(f'.//{{{W}}}br[@{{{W}}}type="page"]') is not None:
        return None
    return None


def _section_start_paragraphs(root: etree._Element) -> list[etree._Element]:
    body = root.find(f"{{{W}}}body")
    if body is None:
        return []
    children = list(body)
    starts: list[etree._Element] = []
    first = next((c for c in children if _first_paragraph(c) is not None), None)
    if first is not None:
        starts.append(_first_paragraph(first))
    for i, child in enumerate(children):
        if child.tag != f"{{{W}}}p":
            continue
        ppr = child.find(f"{{{W}}}pPr")
        if ppr is None or ppr.find(f"{{{W}}}sectPr") is None:
            continue
        for following in children[i + 1 :]:
            p = _meaningful_paragraph(following)
            if p is not None:
                starts.append(p)
                break
    return starts


def _page_break_paragraph() -> etree._Element:
    p = etree.Element(f"{{{W}}}p")
    r = etree.SubElement(p, f"{{{W}}}r")
    etree.SubElement(r, f"{{{W}}}br", {f"{{{W}}}type": "page"})
    spacer = etree.SubElement(p, f"{{{W}}}r")
    t = etree.SubElement(spacer, f"{{{W}}}t")
    t.set(f"{{{XML}}}space", "preserve")
    t.text = " "
    return p


def _zip_replace_docx(src: Path, dst: Path, document_xml: bytes) -> None:
    tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.tmp")
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(
        tmp, "w", zipfile.ZIP_DEFLATED
    ) as zout:
        for item in zin.infolist():
            data = document_xml if item.filename == "word/document.xml" else zin.read(item.filename)
            zout.writestr(item, data)
    tmp.replace(dst)


def _add_markers(src: Path, marked: Path) -> int:
    with zipfile.ZipFile(src, "r") as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    starts = _section_start_paragraphs(root)
    for index, p in enumerate(starts):
        marker_run = etree.Element(f"{{{W}}}r")
        rpr = etree.SubElement(marker_run, f"{{{W}}}rPr")
        etree.SubElement(rpr, f"{{{W}}}sz", {f"{{{W}}}val": "2"})
        etree.SubElement(rpr, f"{{{W}}}color", {f"{{{W}}}val": "FFFFFF"})
        t = etree.SubElement(marker_run, f"{{{W}}}t")
        t.set(f"{{{XML}}}space", "preserve")
        t.text = f"{_MARKER_PREFIX}{index:04d}"
        ppr = p.find(f"{{{W}}}pPr")
        if ppr is not None:
            p.insert(p.index(ppr) + 1, marker_run)
        else:
            p.insert(0, marker_run)
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _zip_replace_docx(src, marked, data)
    return len(starts)


def _remove_markers(src: Path, cleaned: Path) -> None:
    with zipfile.ZipFile(src, "r") as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    for p in root.iter(f"{{{W}}}p"):
        for r in list(p.findall(f"{{{W}}}r")):
            if _MARKER_PREFIX in _text(r):
                p.remove(r)
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _zip_replace_docx(src, cleaned, data)


def _render_pdf(docx: Path, libreoffice_path: str, workdir: Path) -> Path:
    pdf = workdir / f"{docx.stem}.pdf"
    # Word is the acceptance renderer on Windows. LibreOffice remains the
    # fallback for machines that do not have Word installed.
    try:
        import win32com.client

        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = None
        try:
            document = word.Documents.Open(
                str(docx), ReadOnly=True, AddToRecentFiles=False
            )
            document.Repaginate()
            document.ExportAsFixedFormat(
                str(pdf), 17, False, 0, 0, 0, 0, 0, True, False,
                0, True, True, False,
            )
        finally:
            if document is not None:
                document.Close(False)
            word.Quit()
        if pdf.exists():
            return pdf
    except Exception:
        if pdf.exists():
            pdf.unlink()

    profile = workdir / f"lo-profile-{uuid.uuid4().hex}"
    profile_uri = profile.as_uri()
    # 兜底渲染器前置校验：空路径/文件缺失时 CreateProcess 会抛 WinError 87（参数错误），
    # 对 LLM/用户毫无可读性 —— 这里转为清晰错误，由上层决定降级或提示安装。
    if not libreoffice_path or not Path(libreoffice_path).exists():
        raise RuntimeError(
            "本机未找到 LibreOffice（Word COM 渲染也不可用），无法生成打印版 PDF。"
            "请安装 LibreOffice 或修复本机 Word 后重试。"
        )
    command = [
        str(libreoffice_path),
        "--headless",
        f"-env:UserInstallation={profile_uri}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(workdir),
        str(docx),
    ]
    subprocess.run(command, capture_output=True, text=True, timeout=180, check=True)
    if not pdf.exists():
        raise RuntimeError(f"LibreOffice 未生成 PDF: {pdf}")
    return pdf


def _marker_pages(pdf: Path, marker_count: int) -> dict[int, int]:
    from earlyz.validation import pdf_backend  # PDFium（2026-09-30 替换 PyMuPDF）

    pages: dict[int, int] = {}
    for info in pdf_backend.read_pages(pdf, text=True):
        for match in re.finditer(rf"{_MARKER_PREFIX}(\d{{4}})", info.text):
            pages[int(match.group(1))] = info.index + 1
    missing = [i for i in range(marker_count) if i not in pages]
    if missing:
        raise RuntimeError(f"打印分页标记未找到: {missing[:8]}")
    return pages


def _insert_blank_before_sections(docx: Path, section_indices: list[int]) -> None:
    if not section_indices:
        return
    with zipfile.ZipFile(docx, "r") as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find(f"{{{W}}}body")
    starts = _section_start_paragraphs(root)
    if body is None or any(i >= len(starts) for i in section_indices):
        raise RuntimeError("目标 section 起始段不存在，拒绝猜测分页位置")
    for index in sorted(set(section_indices), reverse=True):
        start = starts[index]
        start.addprevious(_page_break_paragraph())
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _zip_replace_docx(docx, docx, data)


def _find_body_start_by_regex(starts: list, sects: list) -> int | None:
    """旧正则识别：^第X章 格式（保留向后兼容；新链路用 IR 语义识别）。"""
    body_start = None
    for i, p in enumerate(starts):
        normalized = re.sub(r"\s+", "", _text(p))
        typ = sects[i].find(f"{{{W}}}type") if i < len(sects) else None
        typ_val = typ.get(f"{{{W}}}val") if typ is not None else None
        if (
            re.match(r"^第[一二三四五六七八九十百\d]+章", normalized)
            and typ_val in ("nextPage", "oddPage", None)
            and i > 0
        ):
            body_start = i
            # A continuous TOC section and the following nextPage section can
            # point at the same heading. Prefer the nextPage section.
            if typ_val in ("nextPage", "oddPage"):
                break
    return body_start


def _normalize_print_page_numbering(docx: Path, body_start: int | None = None) -> None:
    """Keep roman front matter and continue arabic body numbering."""
    with zipfile.ZipFile(docx, "r") as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    starts = _section_start_paragraphs(root)
    sects = list(root.iter(f"{{{W}}}sectPr"))
    if body_start is None:
        body_start = _find_body_start_by_regex(starts, sects)
    if body_start is None:
        raise RuntimeError("未找到正文第一个章节，拒绝猜测打印页码分界")
    first_header = next(
        (i for i, sp in enumerate(sects) if sp.find(f"{{{W}}}headerReference") is not None),
        body_start,
    )
    for index, sect in enumerate(sects):
        pg = sect.find(f"{{{W}}}pgNumType")
        if first_header <= index < body_start:
            if pg is None:
                pg = etree.Element(f"{{{W}}}pgNumType")
                _insert_sectpr_child(sect, pg)
            pg.set(f"{{{W}}}fmt", "upperRoman")
            if index == first_header:
                pg.set(f"{{{W}}}start", "1")
            else:
                pg.attrib.pop(f"{{{W}}}start", None)
        elif index >= body_start:
            if pg is not None:
                sect.remove(pg)
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _zip_replace_docx(docx, docx, data)


def _add_front_title_page_flags(docx: Path, body_start: int | None = None) -> None:
    """Suppress front/body-boundary headers on forced blank first pages."""
    with zipfile.ZipFile(docx, "r") as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    starts = _section_start_paragraphs(root)
    sects = list(root.iter(f"{{{W}}}sectPr"))
    if body_start is None:
        body_start = _find_body_start_by_regex(starts, sects)
    if body_start is None:
        return
    first_header = next(
        (i for i, sp in enumerate(sects) if sp.find(f"{{{W}}}headerReference") is not None),
        body_start,
    )
    for i in range(first_header, min(body_start + 1, len(sects))):
        sp = sects[i]
        if sp.find(f"{{{W}}}titlePg") is not None:
            continue
        title = etree.Element(f"{{{W}}}titlePg")
        _insert_sectpr_child(sp, title)
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _zip_replace_docx(docx, docx, data)


def enforce_print_layout(
    input_docx: Path,
    output_docx: Path,
    libreoffice_path: str,
    force_odd_from_section: int = 1,
    body_start: int | None = None,
) -> dict:
    """Copy and enforce odd physical starts for all sections after the cover.

    body_start: 正文第一个章节所在 section index（新链路由 IR 语义识别传入）；
    为 None 时使用旧正则识别（^第X章），行为与历史版本一致。
    """
    input_docx = Path(input_docx)
    output_docx = Path(output_docx)
    output_docx.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(input_docx, output_docx)
    _normalize_print_page_numbering(output_docx, body_start=body_start)
    _add_front_title_page_flags(output_docx, body_start=body_start)
    logs: list[str] = []

    with tempfile.TemporaryDirectory(prefix="earlyz-print-") as temp:
        workdir = Path(temp)
        for pass_no in range(1, _MAX_PASSES + 1):
            marked = workdir / f"marked-{pass_no}.docx"
            marker_count = _add_markers(output_docx, marked)
            pdf = _render_pdf(marked, libreoffice_path, workdir)
            pages = _marker_pages(pdf, marker_count)
            targets: list[int] = []
            shift = 0
            for i in range(force_odd_from_section, marker_count):
                effective_page = pages[i] + shift
                if effective_page % 2 == 0:
                    targets.append(i)
                    shift += 1
            logs.append(
                f"pass={pass_no} sections={marker_count} starts="
                + ",".join(f"{i}:{pages[i]}" for i in range(marker_count))
                + f" needs_blank={targets}"
            )
            if not targets:
                cleaned = workdir / "cleaned.docx"
                _remove_markers(marked, cleaned)
                shutil.copy2(cleaned, output_docx)
                return {
                    "success": True,
                    "output": str(output_docx),
                    "section_pages": pages,
                    "passes": pass_no,
                    "logs": logs,
                }
            _insert_blank_before_sections(output_docx, targets)

    raise RuntimeError("打印版奇数页强制超过最大迭代次数")
