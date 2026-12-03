"""Validate DOCX packages and render them with Microsoft Word.

Usage:
    python scripts/validate_docx_artifacts.py \
        --manifest output/final_validation/manifest.json \
        --out output/final_validation

The manifest is a JSON object mapping a short artifact name to an absolute
DOCX path. Microsoft Word is the acceptance oracle. LibreOffice is rendered
only as a diagnostic comparison and never upgrades a Word failure to pass.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import shutil
import subprocess
import tempfile
import urllib.parse
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from lxml import etree


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
XML_EXTENSIONS = {".xml", ".rels"}


def _part_extension(name: str) -> str:
    # pathlib treats the package-root member ``_rels/.rels`` as a hidden file
    # with no suffix, although OPC defines it through the ``rels`` default.
    if name.endswith(".rels"):
        return "rels"
    return Path(name).suffix.lower().lstrip(".")


def _source_base_for_rels(part: str) -> str:
    if part == "_rels/.rels":
        return ""
    marker = "/_rels/"
    if marker not in part or not part.endswith(".rels"):
        return ""
    prefix, rel_name = part.split(marker, 1)
    source_name = rel_name[: -len(".rels")]
    return posixpath.dirname(posixpath.join(prefix, source_name))


def _resolve_relationship_target(rels_part: str, target: str) -> str:
    target = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(_source_base_for_rels(rels_part), target))


def validate_package(path: str | Path) -> dict[str, Any]:
    """Validate package, XML, relationships, compression and Word IDs."""
    path = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {}
    if not path.is_file():
        return {"ok": False, "errors": [f"file not found: {path}"], "warnings": [], "stats": {}}

    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            names = [info.filename for info in infos]
            name_set = set(names)
            duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
            if duplicates:
                errors.append(f"duplicate ZIP members: {duplicates}")
            bad_member = zf.testzip()
            if bad_member:
                errors.append(f"CRC failure: {bad_member}")

            stored_xml = sorted(
                info.filename for info in infos
                if _part_extension(info.filename) in {"xml", "rels"}
                and info.compress_type != zipfile.ZIP_DEFLATED
            )
            if stored_xml:
                errors.append(f"XML/relationship parts not DEFLATED: {stored_xml}")

            roots: dict[str, etree._Element] = {}
            for info in infos:
                if _part_extension(info.filename) not in {"xml", "rels"}:
                    continue
                try:
                    roots[info.filename] = etree.fromstring(zf.read(info.filename))
                except Exception as exc:  # lxml supplies the precise part/line error
                    errors.append(f"XML parse failure {info.filename}: {exc}")

            missing_relationship_targets: list[str] = []
            external_relationships = 0
            for part, root in roots.items():
                if not part.endswith(".rels"):
                    continue
                for rel in root.findall(f"{{{PR}}}Relationship"):
                    target = rel.get("Target")
                    if not target:
                        errors.append(f"relationship without Target in {part}")
                        continue
                    if (rel.get("TargetMode") or "").lower() == "external":
                        external_relationships += 1
                        continue
                    resolved = _resolve_relationship_target(part, target)
                    if resolved not in name_set:
                        missing_relationship_targets.append(
                            f"{part}:{rel.get('Id')} -> {target} ({resolved})"
                        )
            if missing_relationship_targets:
                errors.append(
                    "missing internal relationship targets: "
                    + "; ".join(missing_relationship_targets)
                )

            content_types = roots.get("[Content_Types].xml")
            if content_types is None:
                errors.append("missing or invalid [Content_Types].xml")
            else:
                defaults = {
                    node.get("Extension", "").lower()
                    for node in content_types.findall(f"{{{CT}}}Default")
                }
                overrides = {
                    node.get("PartName", "").lstrip("/")
                    for node in content_types.findall(f"{{{CT}}}Override")
                }
                missing_types = []
                for name in names:
                    if name == "[Content_Types].xml" or name.endswith("/"):
                        continue
                    ext = _part_extension(name)
                    if name not in overrides and ext not in defaults:
                        missing_types.append(name)
                if missing_types:
                    errors.append(f"parts without content type: {sorted(missing_types)}")

            docpr_occurrences: dict[str, list[str]] = {}
            zero_grid_cols: list[str] = []
            for part, root in roots.items():
                if not part.startswith("word/"):
                    continue
                for node in root.iter(f"{{{WP}}}docPr"):
                    value = node.get("id")
                    if value is not None:
                        docpr_occurrences.setdefault(value, []).append(part)
                for node in root.iter(f"{{{W}}}gridCol"):
                    width = node.get(f"{{{W}}}w")
                    if width is not None:
                        try:
                            if int(width) <= 0:
                                zero_grid_cols.append(f"{part}:{width}")
                        except ValueError:
                            errors.append(f"non-integer gridCol width in {part}: {width}")
            duplicate_docpr = {
                value: parts for value, parts in docpr_occurrences.items() if len(parts) > 1
            }
            if duplicate_docpr:
                errors.append(f"duplicate package-wide wp:docPr ids: {duplicate_docpr}")
            if zero_grid_cols:
                errors.append(f"non-positive table grid widths: {zero_grid_cols}")

            stats.update({
                "member_count": len(names),
                "xml_part_count": len(roots),
                "relationship_part_count": sum(name.endswith(".rels") for name in roots),
                "external_relationship_count": external_relationships,
                "docpr_count": sum(len(parts) for parts in docpr_occurrences.values()),
                "stored_xml_count": len(stored_xml),
                "duplicate_member_count": len(duplicates),
            })
    except zipfile.BadZipFile as exc:
        errors.append(f"bad ZIP package: {exc}")

    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def _powershell_literal(value: str | Path) -> str:
    return str(value).replace("'", "''")


def validate_with_word(docx: Path, pdf: Path, workdir: Path, timeout: int = 300) -> dict[str, Any]:
    """Open without the repair dialog and export a PDF with Word COM."""
    docx = docx.resolve()
    pdf = pdf.resolve()
    workdir = workdir.resolve()
    result_path = workdir / f"{docx.stem}.word.json"
    ps1 = workdir / f"{docx.stem}.word.ps1"
    script = f"""
$ErrorActionPreference = 'Stop'
$result = [ordered]@{{ok=$false; pages=0; sections=0; pdf=''; error=''}}
$word = $null
$doc = $null
try {{
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.ScreenUpdating = $false
    $doc = $word.Documents.OpenNoRepairDialog('{_powershell_literal(docx)}', $false, $true, $false)
    $doc.Repaginate()
    $result.pages = [int]$doc.ComputeStatistics(2)
    $result.sections = [int]$doc.Sections.Count
    $doc.ExportAsFixedFormat('{_powershell_literal(pdf)}', 17)
    $result.pdf = '{_powershell_literal(pdf)}'
    $result.ok = (Test-Path -LiteralPath '{_powershell_literal(pdf)}')
}} catch {{
    $result.error = $_.Exception.ToString()
}} finally {{
    if ($null -ne $doc) {{ $doc.Close($false) }}
    if ($null -ne $word) {{ $word.Quit() }}
    if ($null -ne $doc) {{ [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) }}
    if ($null -ne $word) {{ [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word) }}
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}}
$result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath '{_powershell_literal(result_path)}' -Encoding utf8
if (-not $result.ok) {{ exit 2 }}
"""
    ps1.write_text(script, encoding="utf-8-sig")
    try:
        proc = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(ps1)],
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Word COM timeout after {timeout}s"}
    if result_path.exists():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            result = {"ok": False, "error": f"invalid Word result JSON: {exc}"}
    else:
        result = {"ok": False, "error": "Word COM did not produce a result file"}
    result["returncode"] = proc.returncode
    result["stderr"] = proc.stderr.decode("gbk", errors="replace")[-2000:]
    return result


def render_with_libreoffice(docx: Path, outdir: Path, timeout: int = 300) -> dict[str, Any]:
    docx = docx.resolve()
    outdir = outdir.resolve()
    programs = [
        Path.home() / "AppData/Roaming/EarlyZ_Rename_UI/libreoffice/program",
        Path(r"D:\LibreOffice\program"),
    ]
    executables = [
        program / launcher
        for program in programs
        for launcher in ("soffice.com", "soffice.exe")
        if (program / launcher).is_file()
    ]
    if not executables:
        return {"ok": False, "skipped": True, "error": "LibreOffice runtime not found"}
    lo_dir = outdir / "libreoffice"
    lo_dir.mkdir(parents=True, exist_ok=True)
    pdf = lo_dir / f"{docx.stem}.pdf"
    attempts = []
    for executable in executables:
        if pdf.exists():
            pdf.unlink()
        profile = Path(tempfile.mkdtemp(prefix="earlyz-lo-"))
        profile_url = "-env:UserInstallation=file:///" + str(profile).replace("\\", "/")
        try:
            proc = subprocess.run(
                [str(executable), profile_url, "--headless", "--convert-to", "pdf",
                 "--outdir", str(lo_dir), str(docx)],
                capture_output=True,
                timeout=timeout,
            )
            attempt = {
                "executable": str(executable),
                "returncode": proc.returncode,
                "stdout": proc.stdout.decode("gbk", errors="replace")[-2000:],
                "stderr": proc.stderr.decode("gbk", errors="replace")[-2000:],
                "pdf_exists": pdf.is_file(),
            }
            attempts.append(attempt)
            if proc.returncode == 0 and pdf.is_file():
                pages = _pdf_backend().page_count(pdf)
                return {
                    "ok": True,
                    "returncode": 0,
                    "executable": str(executable),
                    "pdf": str(pdf),
                    "pages": pages,
                    "attempts": attempts,
                }
        except subprocess.TimeoutExpired:
            attempts.append({"executable": str(executable), "timeout": timeout})
        finally:
            shutil.rmtree(profile, ignore_errors=True)
    return {"ok": False, "error": "all LibreOffice candidates failed", "attempts": attempts}


def _pdf_backend():
    """PDFium 后端（2026-09-30 替换 PyMuPDF）；脚本从 scripts/ 直接运行时补仓库根到 sys.path。"""
    import sys  # noqa: PLC0415

    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from earlyz.validation import pdf_backend  # noqa: PLC0415

    return pdf_backend


def render_word_pdf_samples(pdf: Path, outdir: Path) -> dict[str, Any]:
    pb = _pdf_backend()
    sample_dir = outdir / "samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    count = pb.page_count(pdf)
    indices = sorted({0, count // 2, count - 1}) if count else []
    pngs: list[Path] = []
    tiles: list[tuple[int, int, bytes]] = []
    for index in indices:
        width, height, rgb = pb.render_rgb(pdf, index, 1.5)
        png = sample_dir / f"page_{index + 1}.png"
        pb.write_png(png, width, height, rgb)
        pngs.append(png)
        tiles.append((width, height, rgb))

    # 联系表：抽样页横向拼接（页号见 sample_pngs 文件名，表内不再绘文字标注）
    contact = sample_dir / "contact.png"
    if tiles:
        pb.compose_contact_sheet(tiles, contact)
    return {"pages": count, "sample_pngs": [str(path) for path in pngs], "contact": str(contact) if contact.exists() else ""}


def validate_artifact(name: str, docx: Path, out_root: Path) -> dict[str, Any]:
    artifact_dir = out_root / name
    artifact_dir.mkdir(parents=True, exist_ok=True)
    word_pdf = artifact_dir / f"{name}.word.pdf"
    package = validate_package(docx)
    word = validate_with_word(docx, word_pdf, artifact_dir) if package["ok"] else {
        "ok": False,
        "error": "Word validation skipped because package validation failed",
    }
    samples = render_word_pdf_samples(word_pdf, artifact_dir) if word.get("ok") and word_pdf.is_file() else {}
    libreoffice = render_with_libreoffice(docx, artifact_dir)
    return {
        "name": name,
        "docx": str(docx),
        "package": package,
        "word": word,
        "samples": samples,
        "libreoffice": libreoffice,
        "passed": bool(package.get("ok") and word.get("ok")),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("manifest must be a non-empty JSON object mapping name to DOCX path")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    report = {
        name: validate_artifact(name, Path(path).resolve(), args.out)
        for name, path in manifest.items()
    }
    summary = {
        "passed": all(item["passed"] for item in report.values()),
        "artifact_count": len(report),
        "passed_count": sum(item["passed"] for item in report.values()),
        "artifacts": report,
    }
    report_path = args.out / "report.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "passed": summary["passed"],
        "artifact_count": summary["artifact_count"],
        "passed_count": summary["passed_count"],
        "report": str(report_path),
        "results": {
            name: {
                "passed": item["passed"],
                "package": item["package"].get("ok"),
                "word": item["word"].get("ok"),
                "word_pages": item["word"].get("pages"),
                "libreoffice": item["libreoffice"].get("ok"),
                "libreoffice_pages": item["libreoffice"].get("pages"),
                "contact": item["samples"].get("contact"),
            }
            for name, item in report.items()
        },
    }, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
