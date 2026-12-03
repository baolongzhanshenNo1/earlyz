"""Final artifact gate for deterministic thesis print output."""

from __future__ import annotations

import re
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree

from earlyz.engine.fixer import FixerDiagnostic
from pipeline.print_finalizer import _render_pdf

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"


def _diag(code: str, detail: str, *, severity: str = "error", actual=None) -> FixerDiagnostic:
    return FixerDiagnostic(
        code=code,
        action_index=-1,
        severity=severity,
        detail=detail,
        actual=actual,
    )


def _xml_from_zip(archive: zipfile.ZipFile, name: str) -> etree._Element:
    return etree.fromstring(archive.read(name))


def _text(node: etree._Element) -> str:
    return "".join(t.text or "" for t in node.iter(f"{{{W}}}t"))


def _inside_sdt(node: etree._Element) -> bool:
    parent = node.getparent()
    while parent is not None:
        if parent.tag == f"{{{W}}}sdt":
            return True
        parent = parent.getparent()
    return False


def validate_print_output(
    output_docx: str | Path,
    *,
    source_docx: str | Path | None = None,
    libreoffice_path: str | None = None,
    section_pages: dict[int, int] | None = None,
) -> list[FixerDiagnostic]:
    """Return only hard validation failures for a print artifact.

    The Word PDF render is authoritative when Word is installed; the renderer
    itself falls back to LibreOffice on machines without Word.
    """
    output_docx = Path(output_docx)
    issues: list[FixerDiagnostic] = []
    if not output_docx.exists():
        return [_diag("MISSING_PRINT_OUTPUT", f"打印版不存在: {output_docx}")]

    try:
        with zipfile.ZipFile(output_docx, "r") as archive:
            if archive.testzip() is not None:
                issues.append(_diag("CORRUPT_PRINT_OUTPUT", "打印版 ZIP 校验失败"))
                return issues
            document = _xml_from_zip(archive, "word/document.xml")
            styles = _xml_from_zip(archive, "word/styles.xml")
    except Exception as exc:
        return [_diag("UNREADABLE_PRINT_OUTPUT", f"打印版无法读取: {exc}")]

    body = document.find(f"{{{W}}}body")
    if body is None:
        return [_diag("MISSING_DOCUMENT_BODY", "document.xml 缺少 w:body")]

    objects = list(document.iter(f"{{{W}}}object"))
    drawings = list(document.iter(f"{{{W}}}drawing"))
    inline = list(document.iter(f"{{{WP}}}inline"))
    anchors = list(document.iter(f"{{{WP}}}anchor"))
    if objects:
        issues.append(_diag("OLE_OBJECT_REMAINS", f"仍有 {len(objects)} 个 OLE object"))
    if len(drawings) != len(inline) or anchors:
        issues.append(_diag(
            "IMAGE_NOT_INLINE",
            f"图片结构异常: drawing={len(drawings)}, inline={len(inline)}, anchor={len(anchors)}",
        ))

    docpr_ids = [
        x.get("id") for x in document.iter(f"{{{WP}}}docPr") if x.get("id") is not None
    ]
    duplicate_ids = [k for k, v in Counter(docpr_ids).items() if v > 1]
    if duplicate_ids:
        issues.append(_diag("DUPLICATE_DOCPR_ID", f"docPr id 重复: {duplicate_ids}"))

    image_paras = [
        p for p in document.iter(f"{{{W}}}p")
        if p.find(f".//{{{W}}}drawing") is not None
    ]
    for p in image_paras:
        ppr = p.find(f"{{{W}}}pPr")
        if ppr is None or p.index(ppr) != 0:
            issues.append(_diag("IMAGE_PPR_NOT_FIRST", "图片段 w:pPr 不是段落第一个子元素"))
            break
        if ppr.find(f"{{{W}}}keepLines") is None:
            issues.append(_diag("IMAGE_KEEP_LINES_MISSING", "图片段缺少 keepLines"))
            break

    if source_docx is not None and Path(source_docx).exists():
        try:
            with zipfile.ZipFile(source_docx, "r") as source_zip:
                source_document = _xml_from_zip(source_zip, "word/document.xml")
            expected_visuals = len(list(source_document.iter(f"{{{W}}}drawing"))) + len(
                list(source_document.iter(f"{{{W}}}object"))
            )
            if len(drawings) != expected_visuals:
                issues.append(_diag(
                    "IMAGE_COUNT_CHANGED",
                    f"图片数量变化: source_visuals={expected_visuals}, output_drawings={len(drawings)}",
                ))
        except Exception as exc:
            issues.append(_diag("SOURCE_AUDIT_FAILED", f"源文档图片审计失败: {exc}"))

    # Heading cleanup and ordinary numeric list semantics.
    for p in body.iter(f"{{{W}}}p"):
        text = _text(p)
        compact = re.sub(r"\s+", "", text)
        if _inside_sdt(p):
            continue
        if re.match(r"^第[一二三四五六七八九十百\d]+章", compact):
            if text != text.lstrip() or p.find(f".//{{{W}}}instrText") is not None:
                issues.append(_diag("HEADING_NOT_CLEAN", f"章节标题仍含前导空白或域: {text[:40]!r}"))
        if re.match(r"^\s*[（(]\d+[）)]", text):
            if p.find(f".//{{{W}}}b") is not None:
                issues.append(_diag("NUMERIC_ITEM_BOLD", f"数字序号段仍含粗体: {text[:40]!r}"))

    if section_pages:
        bad = {i: page for i, page in section_pages.items() if i > 0 and page % 2 == 0}
        if bad:
            issues.append(_diag("SECTION_NOT_ODD_PAGE", f"section 起始页仍为偶数: {bad}"))

    # Render the final file and verify every embedded image's physical bbox.
    if libreoffice_path:
        with tempfile.TemporaryDirectory(prefix="earlyz-validate-") as temp:
            try:
                pdf = _render_pdf(output_docx, libreoffice_path, Path(temp))
                from earlyz.validation import pdf_backend  # PDFium（2026-09-30 替换 PyMuPDF）

                infos = pdf_backend.read_pages(pdf, text=True, images=True)
                for info in infos:
                    page_no = info.index + 1
                    for bbox in info.images:
                        x0, y0, x1, y1 = bbox
                        if y0 < -0.5 or x0 < -0.5 or y1 > info.height + 0.5 or x1 > info.width + 0.5:
                            issues.append(_diag(
                                "IMAGE_BBOX_OUTSIDE_PAGE",
                                f"Word/PDF 第{page_no}页图片越界: {tuple(round(v, 1) for v in bbox)}",
                            ))
                            break
                # Front forced blank pages must not expose running header/footer.
                for info in infos:
                    text = " ".join(info.text.split())
                    if re.match(r"^(致谢|摘要|ABSTRACT|目录|绪论) 第[IVXLCDM\d]+页$", text):
                        issues.append(_diag(
                            "FRONT_BLANK_PAGE_HAS_HEADER",
                            f"前置空白页第{info.index + 1}页仍有页眉/页码: {text}",
                        ))
            except Exception as exc:
                issues.append(_diag("WORD_RENDER_FAILED", f"最终 Word/PDF 验证失败: {exc}"))

    return issues
