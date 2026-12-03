import zipfile
from pathlib import Path

from scripts.validate_docx_artifacts import validate_package


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _write_docx(path: Path, *, missing_image: bool = False, zero_grid: bool = False) -> Path:
    document = (
        f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>'
        '<w:tbl><w:tblPr/><w:tblGrid>'
        f'<w:gridCol w:w="{0 if zero_grid else 1200}"/>'
        '</w:tblGrid><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>'
        '<w:sectPr/></w:body></w:document>'
    )
    parts = {
        "[Content_Types].xml": (
            f'<Types xmlns="{CT}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{PR}"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>'
        ),
        "word/document.xml": document,
        "word/_rels/document.xml.rels": (
            f'<Relationships xmlns="{PR}"><Relationship Id="rId2" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            'Target="media/image1.png"/></Relationships>'
        ),
    }
    if not missing_image:
        parts["word/media/image1.png"] = b"\x89PNG\r\n\x1a\n"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)
    return path


def test_validate_package_accepts_valid_relationship_graph(tmp_path):
    result = validate_package(_write_docx(tmp_path / "valid.docx"))
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["stats"]["stored_xml_count"] == 0


def test_validate_package_rejects_missing_relationship_and_zero_grid(tmp_path):
    result = validate_package(
        _write_docx(tmp_path / "invalid.docx", missing_image=True, zero_grid=True)
    )
    assert result["ok"] is False
    joined = "\n".join(result["errors"])
    assert "missing internal relationship targets" in joined
    assert "non-positive table grid widths" in joined
