"""包级清理：孤儿 OLE 部件必须被删，被引用的必须保留（2026-11-07）。

背景：42/199 份产物正文里已没有 `w:object`，但 `word/embeddings/*.bin` 与
`word/_rels/document.xml.rels` 的 OLEObject 关系还留着（大连民族 30 个、矿大 13 个）。
包体虚胖；关系指向的部件一旦缺失，Word 打开会弹「需要修复」。

钉死三件事：
1. 没有任何 XML 部件引用的 embeddings 部件 + 其关系要被删掉；
2. 仍被 `w:object/o:OLEObject@r:id` 引用的部件绝不能删（哪怕正文只有一处引用）；
3. 幂等：第二次 removed_parts=0，且不重写包。
"""
from __future__ import annotations

import zipfile

from lxml import etree

from earlyz.actions.package_cleanup import (dangling_relationship_ids,
                                            drop_orphan_embeddings)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/package/2006/relationships}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _build(path, body_xml: str, ole_targets: list[str]) -> None:
    """ole_targets: 要登记 OLEObject 关系的部件文件名（含被引用与孤儿两种）。"""
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, t in enumerate(ole_targets, start=1):
        rels.append(f'<Relationship Id="rIdOle{i}" '
                    f'Type="{REL}/oleObject" Target="embeddings/{t}"/>')
    rels.append("</Relationships>")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document {NS}><w:body>{body_xml}</w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/_rels/document.xml.rels",
                   "\n".join(rels))
        for t in ole_targets:
            z.writestr(f"word/embeddings/{t}", b"\x00" * 64)


def _names(path) -> set[str]:
    with zipfile.ZipFile(path) as z:
        return set(z.namelist())


def _rel_ids(path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/_rels/document.xml.rels"))
    return [r.get("Id") for r in root.findall(f"{R}Relationship")]


def _object_body(rid: str) -> str:
    return (f'<w:p><w:r><w:object><v:shape xmlns:v="urn:schemas-microsoft-com:vml" id="s1"/>'
            f'<o:OLEObject xmlns:o="urn:schemas-microsoft-com:office:office" '
            f'Type="Embed" ProgID="Equation.DSMT4" ShapeID="s1" r:id="{rid}"/>'
            f'</w:object></w:r></w:p>')


def test_orphan_parts_and_rels_removed(tmp_path):
    doc = tmp_path / "orphan.docx"
    _build(doc, "<w:p><w:r><w:t>正文</w:t></w:r></w:p>",
           ["oleObject1.bin", "oleObject2.bin"])
    assert "word/embeddings/oleObject1.bin" in _names(doc)
    info = drop_orphan_embeddings(doc)
    assert info["changed"] is True, info
    assert info["removed_parts"] == 2 and info["removed_rels"] == 2, info
    assert not [n for n in _names(doc) if "embeddings/" in n]
    assert _rel_ids(doc) == [], _rel_ids(doc)


def test_referenced_part_is_kept(tmp_path):
    doc = tmp_path / "keep.docx"
    _build(doc, _object_body("rIdOle1"),
           ["oleObject1.bin", "oleObject2.bin"])
    info = drop_orphan_embeddings(doc)
    assert info["removed_parts"] == 1, info
    assert info["kept"] == 1, info
    names = _names(doc)
    assert "word/embeddings/oleObject1.bin" in names
    assert "word/embeddings/oleObject2.bin" not in names
    assert _rel_ids(doc) == ["rIdOle1"], _rel_ids(doc)
    # 被引用且部件在 → 不应有任何悬空关系
    assert dangling_relationship_ids(doc) == []


def test_idempotent(tmp_path):
    doc = tmp_path / "idem.docx"
    _build(doc, "<w:p/>", ["oleObject1.bin"])
    assert drop_orphan_embeddings(doc)["removed_parts"] == 1
    again = drop_orphan_embeddings(doc)
    assert again["removed_parts"] == 0 and again["changed"] is False, again


def test_no_embeddings_is_noop(tmp_path):
    doc = tmp_path / "plain.docx"
    _build(doc, "<w:p/>", [])
    info = drop_orphan_embeddings(doc)
    assert info["changed"] is False and info["errors"] == [], info
