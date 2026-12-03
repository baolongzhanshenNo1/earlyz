import zipfile
from pathlib import Path

from earlyz.audit.ooxml_inventory import build_matrix, disposition, scan_package

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"


def _docx(path: Path) -> Path:
    parts = {
        "[Content_Types].xml": (
            f'<Types xmlns="{CT}"><Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": f'<Relationships xmlns="{PR}"><Relationship Id="rId1" Target="word/document.xml" Type="officeDocument"/></Relationships>',
        "word/_rels/document.xml.rels": f'<Relationships xmlns="{PR}"><Relationship Id="rId2" Target="media/image1.png" Type="image"/></Relationships>',
        "word/document.xml": (
            f'<w:document xmlns:w="{W}" xmlns:r="{R}" w:rsidR="00112233"><w:body>'
            '<w:p w:rsidR="44556677"><w:pPr><w:shd w:fill="FFFF00"/></w:pPr>'
            '<w:r><w:rPr><w:kern w:val="28"/></w:rPr><w:t>x</w:t></w:r></w:p>'
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
            '</w:body></w:document>'
        ),
        "word/styles.xml": (
            f'<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:styleId="Body">'
            '<w:name w:val="Body"/><w:rPr><w:sz w:val="21"/></w:rPr>'
            '</w:style></w:styles>'
        ),
        "word/numbering.xml": (
            f'<w:numbering xmlns:w="{W}"><w:abstractNum w:abstractNumId="0">'
            '<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/>'
            '</w:lvl></w:abstractNum></w:numbering>'
        ),
        "word/settings.xml": f'<w:settings xmlns:w="{W}"><w:defaultTabStop w:val="420"/></w:settings>',
        "word/media/image1.png": b"\x89PNG\r\n\x1a\n",
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def test_full_package_inventory_discovers_all_parts_and_paths(tmp_path):
    inv = scan_package(_docx(tmp_path / "x.docx"))
    keys = set(inv["paths"])
    assert any(k.startswith("xml::word/styles.xml::") for k in keys)
    assert any(k.startswith("xml::word/settings.xml::") for k in keys)
    assert any(k.startswith("xml::word/_rels/document.xml.rels::") for k in keys)
    assert "member::word/media/image1.png/#present" in keys
    assert any("w:pPr/w:shd/@w:fill" in k for k in keys)
    root_rels = inv["paths"]["member::package.rels/@contentType"]
    assert root_rels["values"] == {
        "application/vnd.openxmlformats-package.relationships+xml": 1
    }


def test_disposition_matrix_has_no_unclassified_paths(tmp_path):
    inv = scan_package(_docx(tmp_path / "x.docx"))
    matrix = build_matrix({"x": inv})
    assert matrix["unclassified_count"] == 0
    assert matrix["unowned_pipeline_count"] == 0
    assert matrix["union_path_count"] == len(matrix["rows"])
    assert matrix["coverage_counts"] == {"closed": matrix["union_path_count"]}
    assert all(
        all(row["pipeline"].get(key) for key in ("ir", "spec", "planner", "writer", "verifier", "render"))
        for row in matrix["rows"]
    )


def test_known_engineering_dispositions():
    p = disposition("xml::word/document.xml::w:document/w:body/w:p/w:pPr/w:shd/@w:fill")
    assert p["decision"] == "typed_plus_lossless_bundle"
    assert p["coverage"] == "closed"

    rel = disposition("xml::word/_rels/document.xml.rels::pr:Relationships/pr:Relationship/@Id")
    assert rel["decision"] == "regenerate_and_remap"

    history = disposition("xml::word/document.xml::w:document/w:body/w:p/@w:rsidR")
    assert history["decision"] == "intentionally_ignore"

    num = disposition("xml::word/numbering.xml::w:numbering/w:abstractNum/w:lvl/w:lvlText/@w:val")
    assert num["domain"] == "numbering_semantics"
    assert num["coverage"] == "closed"
