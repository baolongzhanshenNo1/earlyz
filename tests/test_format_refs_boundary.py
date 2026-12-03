# -*- coding: utf-8 -*-
"""EZI-0066 参考文献区界——带 outlineLvl 的后部标题不得被跳过继续吞条目。

真机实锤（2026-11-21 用户 journal 产物 14:59）：「附录A.」带 outlineLvl=0，
format_references 循环先撞「跳过 outline 段」分支 continue，走不到
_back_heading_role 的 break → 附录定理证明/作者简介被编号成 [8]-[12]。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
      "</Types>")
RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>")

# (text, outline_lvl)
BODY_SPEC = [
    ("参 考 文 献", None),
    ("Mao Y, You C, Zhang Q, et al. A survey on mobile edge computing.", None),
    ("Shi W, Cao J, Zhang Q, et al. Edge computing: Vision and challenges.", None),
    ("Sutton R S, Barto A G. Reinforcement learning: An introduction.", None),
    ("附录A.", 0),                       # ← 带 outline 的区界标题
    ("定理1的详细证明. 将0-1背包问题多项式归约至问题（5）。", None),
    ("Author1 (ZHANG San), born in 1990, Ph.D. candidate.", None),   # 作者简介
    ("Background", 0),                   # 词表 bio_heading
    ("This paper studies the computation offloading problem.", None),
]


def _mk_docx(path: Path) -> Path:
    body = ""
    for text, lvl in BODY_SPEC:
        ppr = ""
        if lvl is not None:
            ppr += f'<w:outlineLvl w:val="{lvl}"/>'
        body += (f"<w:p><w:pPr>{ppr}</w:pPr>"
                 f"<w:r><w:t>{text}</w:t></w:r></w:p>")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    return path


def _texts(path: Path) -> list[str]:
    root = etree_root(path)
    return ["".join(x.text or "" for x in p.iter(f"{{{W}}}t")).strip()
            for p in root.iter(f"{{{W}}}p")]


def etree_root(path: Path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


from lxml import etree  # noqa: E402


def test_appendix_with_outline_stops_refs_numbering(tmp_path):
    from earlyz.actions.new_actions import format_references
    fx = _mk_docx(tmp_path / "refs.docx")
    r = format_references(fx, {"refs": {"numbered": True}})
    assert r["numbered"] == 3, "只应编号 3 条真文献，实编 " + str(r["numbered"])
    texts = _texts(fx)
    # 附录正文与作者简介不得带 [N] 序号
    joined = [t for t in texts if t]
    after_appendix = joined[joined.index("附录A.") + 1:]
    for t in after_appendix:
        assert not re.match(r"^\[\d+\]", t), f"附录区被吞成条目: {t[:30]!r}"
    # 三条真文献带 [1]-[3]
    assert any(t.startswith("[1]") for t in joined)
    assert any(t.startswith("[3]") for t in joined)


def test_back_heading_role_recognition():
    from earlyz.ir.analyzer import _back_heading_role
    assert _back_heading_role("附录A.") == "appendix_heading"
    assert _back_heading_role("Background") == "bio_heading"
    assert _back_heading_role("致  谢") == "ack_heading"


def test_boundary_breaks_even_when_outlined(tmp_path):
    """带 outline 的致谢/附录/Background 全部要 break——区界与 outline 无关。"""
    from earlyz.actions.new_actions import format_references
    spec = [
        ("参 考 文 献", None),
        ("Entry one about edge computing.", None),
        ("致  谢", 0),
        ("感谢国家自然科学基金的资助。", None),
    ]
    body = "".join(
        '<w:p><w:pPr>' + (f'<w:outlineLvl w:val="{lvl}"/>' if lvl is not None else '') + '</w:pPr>'
        f"<w:r><w:t>{t}</w:t></w:r></w:p>"
        for t, lvl in spec)
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>')
    fx = tmp_path / "ack.docx"
    with zipfile.ZipFile(fx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)
    r = format_references(fx, {"refs": {"numbered": True}})
    assert r["numbered"] == 1
    texts = [t for t in _texts(fx) if t]
    assert not texts[-1].startswith("[")
