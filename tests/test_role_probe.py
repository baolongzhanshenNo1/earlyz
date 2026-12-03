"""角色探测单测（2026-10-10 发送时角色判定方案）。

覆盖：合成模板型/正文型/模糊/坏文件/非 docx；打分边界与 fail-open。
阈值校准依据见 earlyz/roles.py 模块注释（真实文件实测）。
"""

from __future__ import annotations

import zipfile

from earlyz.roles import _classify, probe_role


def _xml(texts: list[str], fields: int = 0, headings: int = 0) -> str:
    paras = [f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in texts]
    for _ in range(fields):
        paras.append('<w:p><w:r><w:instrText>TOC \\o "1-3"</w:instrText></w:r></w:p>')
    for i in range(headings):
        paras.append(
            f'<w:p><w:pPr><w:pStyle w:val="Heading{i % 3 + 1}"/></w:pPr>'
            f"<w:r><w:t>第{i}章 标题</w:t></w:r></w:p>"
        )
    return "<w:document>" + "".join(paras) + "</w:document>"


def _write_docx(path, document_xml: str) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", document_xml)


def _template_xml() -> str:
    # 小体量 + 说明句密集 → 模板
    texts = ["封面示例："] + ["此处填写相关内容"] * 6 + ["字体为2号黑体，居中"] * 4
    texts.append("正" * 1800)
    return _xml(texts)


def _document_xml() -> str:
    # 大体量 + 域密集 → 正文
    return _xml(["本文研究内容如下" + "正" * 34960], fields=25)


def test_template_strong(tmp_path):
    p = tmp_path / "t.docx"
    _write_docx(p, _template_xml())
    r = probe_role(p)
    assert r["ok"] is True
    assert (r["role_hint"], r["strength"]) == ("template", "strong")
    assert r["evidence"]["score"] >= 3
    assert r["evidence"]["placeholder_hits"] >= 5


def test_document_strong(tmp_path):
    p = tmp_path / "d.docx"
    _write_docx(p, _document_xml())
    r = probe_role(p)
    assert (r["role_hint"], r["strength"]) == ("document", "strong")
    assert r["evidence"]["score"] <= -3
    assert r["evidence"]["fields"] >= 20


def test_ambiguous_unknown(tmp_path):
    p = tmp_path / "a.docx"
    _write_docx(p, _xml(["常规内容" + "字" * 9000]))
    r = probe_role(p)
    assert (r["role_hint"], r["strength"]) == ("unknown", "none")
    assert r["ok"] is True


def test_weak_template(tmp_path):
    p = tmp_path / "w.docx"
    _write_docx(p, _xml(["内容" + "字" * 4800, "说明：", "示例：", "注意：", "请按此格式"]))
    r = probe_role(p)
    assert (r["role_hint"], r["strength"]) == ("template", "weak")


def test_broken_zip_fail_open(tmp_path):
    p = tmp_path / "bad.docx"
    p.write_bytes(b"not a zip at all")
    r = probe_role(p)
    assert r["ok"] is False
    assert (r["role_hint"], r["strength"]) == ("unknown", "none")
    assert "error" in r["evidence"]


def test_non_docx_unknown(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"%PDF-1.4")
    r = probe_role(p)
    assert r["ok"] is True
    assert (r["role_hint"], r["strength"]) == ("unknown", "none")
    assert r["evidence"]["reason"] == "non-docx"


def test_missing_document_xml_fail_open(tmp_path):
    p = tmp_path / "noDoc.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/styles.xml", "<w:styles/>")
    r = probe_role(p)
    assert r["ok"] is False
    assert (r["role_hint"], r["strength"]) == ("unknown", "none")


def test_classify_heading_skeleton_bonus():
    # 标题骨架 + 1 处占位 + 小体量：小体量+2 / 骨架+1 → strong
    xml = _xml(["此处填写"] + ["短" * 900], headings=10)
    role_hint, strength, ev = _classify(xml)
    assert ev["heading_paras"] >= 8
    assert ev["score"] >= 3  # 小体量+2 / 骨架+1
    assert role_hint == "template"
