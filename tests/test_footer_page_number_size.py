"""EZI-0046：页脚页码字号必须来自模板页脚实测（禁 9/10.5/14 常量、禁 spec 单段）。

修前实测（3 对重编译 + 全量语料）：9 项「页脚页码字号(pt)」FAIL，8/9 例产物恒 **9.0pt**：

==================  ==========  ========
样本                模板期望    修前产物
==================  ==========  ========
劳动合同（通用）人社部  14.0pt      9.0pt
合同节水管理项目合同    10.5pt      9.0pt
重庆科技大学本科       10.5pt      9.0pt
==================  ==========  ========

**三套口径、同一落点 9pt**（都在 ``earlyz/``）：

1. 建页脚时写死 ``size_pt: 9``（``format_compiler`` 的 ``ensure_footer_parts`` 步骤参数）
   + ``ensure_footer_parts`` 自己的 ``size_pt`` 兜底 9；
2. ``_pn_props`` 只取**第一个**含 PAGE 的 footer part 的**第一段首 run** 的
   ``font_size_pt``——模板页脚首 run 常是只有 ``rPr/sz=18`` 的空壳 run，或根本没有
   ``w:sz``（靠 Footer 样式 18 半磅）→ 恒 9.0pt；``format_footers`` 再把这个单值
   写到所有 part 的**有文字**段落（空壳 run 不写，9pt 残留留着）；
3. 判定层取的是「模板**全部** footer part 里**全部** ``w:sz`` 的众数」。

修法（本文件守卫）：引擎复刻判定层**同一个统计量**——模板页脚全部 part 全部 ``w:sz``
的众数（``new_actions.footer_page_size_pt``，取样口径与
``layout_fidelity._hf_stats`` 逐字一致：``sorted(zip 成员名)`` + 全部 ``w:sz``），
一次写到**每个** footer part 的**每个** run（含空壳 run / 域 run / 段落标记 rPr）。
模板页脚没有任何 ``w:sz`` → 无期望值（判定层判 N-A），引擎**不写**字号、不兜底。

页脚与页眉的语义差异（别照抄页眉）：页眉有「不迁模板页眉文字」红线，字号只认 PAGE
段有效字号；页脚没有这条红线，PAGE run 的众数（连同同 part 的其它 ``w:sz``）就是
可继承的期望。所以本文件所有断言都直接落在产物 ``footer*.xml`` 的 ``w:sz`` 具体值上。
"""
from __future__ import annotations

import re
import zipfile
from collections import Counter
from pathlib import Path

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FOOTER_RE = re.compile(r"^word/footer\d*\.xml$")
HEADER_RE = re.compile(r"^word/header\d*\.xml$")

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)


# ── 夹具：极简 docx（只带 document.xml + 需要的 footer/header 部件）──────────

def _run(text: str = "", sz: int | None = None) -> str:
    rpr = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz is not None else ""
    if text:
        return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'
    return f"<w:r>{rpr}</w:r>"


def _page_par(sz: int | None = None, shell_sz: int | None = None) -> str:
    """PAGE 域段落：begin/instrText/separate/result/end 五个 run。

    ``shell_sz`` 单独给 begin run 一个字号——模板页脚最常见的「空壳 9pt 残留」形态
    （``<w:r><w:rPr><w:sz w:val="18"/></w:rPr></w:r>``）。
    """
    def _rpr(value):
        return f'<w:rPr><w:sz w:val="{value}"/></w:rPr>' if value is not None else ""

    begin_sz = shell_sz if shell_sz is not None else sz
    return (
        "<w:p>"
        f'<w:r>{_rpr(begin_sz)}<w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r>{_rpr(sz)}<w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        f'<w:r>{_rpr(sz)}<w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r>{_rpr(sz)}<w:t xml:space="preserve">1</w:t></w:r>'
        f'<w:r>{_rpr(sz)}<w:fldChar w:fldCharType="end"/></w:r>'
        "</w:p>"
    )


def _docx(path: Path, *, footers: dict[str, str] | None = None,
          headers: dict[str, str] | None = None, body: str = "") -> Path:
    parts: dict[str, str] = {
        "[Content_Types].xml": CONTENT_TYPES,
        "word/document.xml": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>"
        ),
    }
    for name, inner in (footers or {}).items():
        parts[name] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       f"<w:ftr {NS}>{inner}</w:ftr>")
    for name, inner in (headers or {}).items():
        parts[name] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       f"<w:hdr {NS}>{inner}</w:hdr>")
    with zipfile.ZipFile(path, "w") as z:
        for name, xml in parts.items():
            z.writestr(name, xml)
    return Path(path)


# ── 判定层同口径取样（本文件独立实现，用来断言「引擎与尺子同源」）──────────

def _part_sizes(docx_path: Path, kind: str = "footer") -> dict[str, list[float]]:
    """每个部件里的全部 ``w:sz``（磅）——取样顺序与判定层一致：``sorted(部件名)``。"""
    pat = FOOTER_RE if kind == "footer" else HEADER_RE
    out: dict[str, list[float]] = {}
    with zipfile.ZipFile(docx_path) as z:
        for name in sorted(n for n in z.namelist() if pat.match(n)):
            root = _et_fromstring(z.read(name))
            sizes: list[float] = []
            for sz in root.iter(W + "sz"):
                raw = sz.get(W + "val")
                if raw is not None and str(raw).lstrip("-").isdigit() and int(raw):
                    sizes.append(int(raw) / 2.0)
            out[name] = sizes
    return out


def _all_sizes(docx_path: Path, kind: str = "footer") -> list[float]:
    vals: list[float] = []
    for part_vals in _part_sizes(docx_path, kind).values():
        vals.extend(part_vals)
    return vals


def _mode(values: list[float]) -> float | None:
    return Counter(values).most_common(1)[0][0] if values else None


def _et_fromstring(data: bytes):
    from lxml import etree
    return etree.fromstring(data)


def _half_pts(docx_path: Path, part: str) -> list[int]:
    with zipfile.ZipFile(docx_path) as z:
        root = _et_fromstring(z.read(part))
    return [sz.get(W + "val") for sz in root.iter(W + "sz")]


# ── 1) 模板侧：众数口径 = 判定层口径（含空壳 run 的 9pt 残留）─────────────────

def test_template_footer_mode_matches_ruler_sampling(tmp_path):
    """EZI-0067 契约迁移：期望锚 = 判定层 ``_hf_page_size``（PAGE 段有效字号）。

    旧契约（EZI-0046）= footer_page_size_pt 与 _hf_stats 直写众数同源。
    EZI-0064 判定层换锚（页脚页码字号期望=PAGE 段样式链有效字号）后，引擎
    必须跟着换（同源铁律），否则「产物 12pt、模板 9pt」自说自话（20261121
    基线 10 红实锤）。本夹具无 PAGE 域 → 新锚 None（两侧判 N-A，不写字号、
    不拿常量兜底）；带 PAGE 域形态与判定层逐字同源。
    """
    import earlyz.actions.new_actions as na
    from earlyz.validation.layout_fidelity import _hf_stats, _load_docx, _hf_page_size

    page_14 = "".join([_run("", sz=28)] * 12)          # 12 × 14pt
    shell_9 = _run("", sz=18)                           # 1 × 9pt 空壳残留
    tpl = _docx(
        tmp_path / "tpl.docx",
        footers={
            "word/footer2.xml": f'<w:p>{shell_9}<w:t xml:space="preserve">2</w:t></w:p>',
            "word/footer4.xml": f"<w:p>{shell_9}{page_14}</w:p><w:p>{_run('1', sz=28)}</w:p>",
        },
    )

    # 无 PAGE 域 → 无页码字号期望（新锚 None；判定层同判 N-A）
    assert na.footer_page_size_pt(tpl) is None
    # 判定层文字直写众数仍是 14（文字统计口径不变，供 _hf_stats 消费面）
    stats = _hf_stats(_load_docx(tpl), "footer")
    assert stats["size"] == 14.0
    assert stats["size_n"] == 13 and stats["size_total"] == 15
    # 带 PAGE 域形态：引擎锚与判定层**同一实现**逐字同源（EZI-0045 铁律）
    page_tpl = _docx(
        tmp_path / "tplp.docx",
        footers={"word/footer1.xml": f"<w:p>{_page_par(sz=18)}</w:p>"},
    )
    _anchor = _hf_page_size(_load_docx(page_tpl), "footer")["size"]
    assert _anchor == 9.0
    assert na.footer_page_size_pt(page_tpl) == _anchor


# ── 2) 产物侧：每个 part 的每个 run 都写（含空壳 run / 域 run）──────────────

def test_footer_size_written_to_every_part_and_every_run(tmp_path):
    """修前只写「有文字的段落」，空壳 run 的 9pt 残留会留在产物里 → 众数被拉回 9。

    这里直接把「模板实测 14.0pt」写进产物：两个 footer part 里含
    PAGE 域段（5 个 run 各带 sz=18）、空壳 run（sz=18）、无文字空段、有文字内容段，
    执行后**全部** ``w:sz`` 必须是 28（14pt）；页眉部件不许被改（页眉有不迁文字红线）。
    """
    from earlyz.actions.new_actions import format_footers

    footers = {
        "word/footer1.xml": (
            _page_par(sz=18)
            + f"<w:p>{_run('', sz=18)}</w:p>"    # 只有 rPr 的空壳 run
            + f"<w:p>{_run('第 1 页 共 3 页', sz=18)}</w:p>"
        ),
        "word/footer2.xml": (
            "<w:p></w:p>"                        # 完全空段（无 run）
            + _page_par(sz=18)
        ),
    }
    prod = _docx(tmp_path / "prod.docx", footers=footers,
                 headers={"word/header1.xml": _page_par(sz=18)})

    info = format_footers(prod, {"properties": {"font_size_pt": 14.0}})

    assert info["page_size"]["changed"] > 0
    for part in ("word/footer1.xml", "word/footer2.xml"):
        vals = _half_pts(prod, part)
        assert vals, f"{part} 没有 w:sz"
        assert set(vals) == {"28"}, f"{part} 仍有非 14pt 的字号：{vals}"
    assert set(_all_sizes(prod)) == {14.0}
    # 页眉部件不动（format_footers 只写 footer）
    assert set(_half_pts(prod, "word/header1.xml")) == {"18"}


# ── 3) 模板无 w:sz：无期望值 → 不写、不兜底常量 ────────────────────────────

def test_template_without_sz_writes_no_footer_size(tmp_path):
    """模板页脚没有任何 ``w:sz`` → 判定层判 N-A（无期望值），引擎不许拿 9pt 顶替。

    修前：``ensure_footer_parts`` 的 ``size_pt`` 兜底 9 → 新建页脚带
    ``<w:sz w:val="18"/>``；``format_footers`` 也从 spec 单段拿到 9.0 写下去。
    """
    import earlyz.actions.new_actions as na
    from earlyz.actions.new_actions import ensure_footer_parts, format_footers
    from earlyz.validation.layout_fidelity import _hf_stats, _load_docx

    tpl = _docx(tmp_path / "tpl_nosz.docx",
                footers={"word/footer1.xml": _page_par(sz=None)})
    assert na.footer_page_size_pt(tpl) is None
    assert _hf_stats(_load_docx(tpl), "footer")["size"] is None

    # 3a) 建页脚：不传 size_pt 就不许写 w:sz
    fresh = _docx(tmp_path / "fresh.docx")
    ensure_footer_parts(fresh, {})
    assert b"w:sz" not in zipfile.ZipFile(fresh).read("word/footer1.xml")

    # 3b) 只给 jc/字体：不许凭空长出一个字号
    prod = _docx(tmp_path / "prod_nosz.docx", footers={"word/footer1.xml": _page_par(sz=None)})
    format_footers(prod, {"properties": {"jc": "center"}})
    assert b"w:sz" not in zipfile.ZipFile(prod).read("word/footer1.xml")


# ── 4) 多节多 part：不能只改第一个 part（重庆科技 21 个 footer part）────────

def test_all_footer_parts_follow_template_mode(tmp_path):
    """重庆科技形态：模板前部罗马页码 9pt（8 个 w:sz）+ 正文 10.5pt（10 个）→ 众数 10.5。

    产物多节 → 多个 footer part（``split_section_parts`` 克隆出来的）。修前只按
    「第一个 part 的第一段首 run」取值并只写有文字段落；这里要求**每个** part 的
    **每个** run 都是 21（10.5pt），产物侧众数 == 模板侧众数。
    """
    import earlyz.actions.new_actions as na
    from earlyz.actions.new_actions import format_footers

    tpl_footers = {}
    for i in range(1, 5):                     # 前置罗马页码：每 part 只剩 1 个 9pt 空壳
        tpl_footers[f"word/footer{i}.xml"] = _page_par(sz=None, shell_sz=18)
    for i in range(5, 8):                     # 正文页码：每 part 5 个 10.5pt
        tpl_footers[f"word/footer{i}.xml"] = _page_par(sz=21)
    tpl = _docx(tmp_path / "tpl_multi.docx", footers=tpl_footers)
    expected = na.footer_page_size_pt(tpl)
    assert expected == 10.5

    prod_footers = {f"word/footer{i}.xml": _page_par(sz=18) for i in range(4, 7)}  # 3 个 part
    prod = _docx(tmp_path / "prod_multi.docx", footers=prod_footers)
    assert _mode(_all_sizes(prod)) == 9.0

    format_footers(prod, {"properties": {"font_size_pt": expected}})
    parts = _part_sizes(prod)
    assert len(parts) == 3
    for name, vals in parts.items():
        assert set(vals) == {10.5}, f"{name} 没跟上模板字号：{vals}"
    assert _mode(_all_sizes(prod)) == expected


# ── 5) 幂等：重复执行不改一个字节 ──────────────────────────────────────────

def test_format_footers_is_idempotent(tmp_path):
    from earlyz.actions.new_actions import format_footers

    prod = _docx(tmp_path / "prod_idem.docx",
                 footers={"word/footer1.xml": _page_par(sz=18),
                          "word/footer2.xml": f"<w:p>{_run('第 1 页', sz=18)}</w:p>"},
                 headers={"word/header1.xml": _page_par(sz=18)})
    params = {"properties": {"font_size_pt": 10.5, "jc": "center"}}
    first = format_footers(prod, params)
    assert first["page_size"]["changed"] > 0
    snapshot = {n: zipfile.ZipFile(prod).read(n) for n in
                ("word/footer1.xml", "word/footer2.xml")}

    second = format_footers(prod, params)
    assert second["page_size"]["changed"] == 0
    after = {n: zipfile.ZipFile(prod).read(n) for n in
             ("word/footer1.xml", "word/footer2.xml")}
    assert after == snapshot


# ── 6) 编译侧取值链：字号只认模板实测，spec 段的 9.0 不许盖过来 ─────────────

def test_compiler_props_take_footer_size_from_template_only():
    """``_footer_page_number_props``：jc/字体取模板 PAGE 段，字号只认模板众数。

    修前这里取的是 spec 段落的 ``font_size_pt``（模板页脚首 run/样式链 → 9.0），
    8/9 例产物 9.0pt 就是这条链写出去的；``template_size_pt=None`` 时不许留常量。
    """
    from earlyz.pipeline.format_compiler import _footer_page_number_props

    hf_parts = [{
        "kind": "footer",
        "part": "word/footer2.xml",
        "paragraphs": [{
            "text_core": "2",
            "run_sig": ["{PAGE}"],
            "jc": "center",
            "font_ascii": "Times New Roman",
            "font_size_pt": 9.0,      # spec 单段链给出的假期望（修前被采用）
        }],
    }]
    props = _footer_page_number_props(hf_parts, 14.0)
    assert props["font_size_pt"] == 14.0
    assert props["jc"] == "center" and props["font_ascii"] == "Times New Roman"

    # 模板无 w:sz → 不许出现字号键（判定层此时 N-A，不留常量兜底）
    assert "font_size_pt" not in _footer_page_number_props(hf_parts, None)
