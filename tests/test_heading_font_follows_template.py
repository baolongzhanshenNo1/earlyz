"""EZI-0019：标题中文字体随模板（``w:rFonts/@w:eastAsia``），西文/数字仍 TNR。

实测（东台招标，三级标题 10 段两侧文本重合 10/10）：模板 28/28 仿宋，产物 10/10 宋体
——一项都没迁。根因：``align_headings_to_template`` 只搬 jc/bold/字号，**从不写
``@w:eastAsia``**。本文件守四条断言：

- **A1** 取值 = 模板**同级**标题实测众数，取样复用 ``layout_fidelity`` 里 EZI-0016 的
  ``heading_samples_by_level`` + ``_template_mode``（不另写一套：引擎与评分器各测各的，
  产物照模板排也会被判 FAIL）。
- **A3** ``ascii``/``hAnsi`` 恒 Times New Roman——中文字体不许漏进西文槽（产物现状恰好
  是反的：``ascii="仿宋_GB2312;仿宋" w:eastAsia="宋体"``）。
- **A4** 模板该级没有 eastAsia 证据（无样本 / 无主峰 / 产物段取不到级别）时**不下发**，
  理由写进 ``info["fonts"]``，不许拿默认值猜。

EZI-0024 追加两组：

- **A1** 同文对齐的匹配键含**级别**：模板同文段是正文/二级时，产物同文的一级标题段
  一个属性都不抄（东台 34 个 ``Heading1`` 被抄成 10.5/12/16 三种字号）。
- **A2** 「样本少但全一致」也算字体证据（东台一级 3/3 黑体）、**A3** 保留反例
  （真章标题字号不符仍判 FAIL，判定层一行未改）。

EZI-0028 追加一组（东台二级「附件格式标题」）：

- 模板该级**没有主峰**（8 仿宋 + 6 黑体，50% < 60%）时，整级不下发，但模板对某一段
  **自己写了** ``eastAsia``（run/样式级）就按「同文且同级」逐段照抄——6 段附件格式标题
  因此拿到模板的黑体。
- 反例 1：逐段照抄**不是**把众数甩给全级（8/6 分裂的级别里，产物必须也是 8/6）。
- 反例 2：模板这一段没写字体（只有 docDefaults）→ 不下发，不许拿默认值猜。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from earlyz.actions.heading_parity import (
    _template_heading_east_asia,
    align_headings_to_template,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_CT = (_DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
       'officedocument.wordprocessingml.document.main+xml"/></Types>')

_STYLES = (_DECL + f"<w:styles {_NS}>"
           '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
           '<w:name w:val="Normal"/></w:style>'
           '<w:style w:type="paragraph" w:styleId="BodyText">'
           '<w:name w:val="Body Text"/><w:basedOn w:val="Normal"/>'
           '<w:rPr><w:sz w:val="24"/></w:rPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Heading1">'
           '<w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
           '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Heading2">'
           '<w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:outlineLvl w:val="1"/></w:pPr>'
           '<w:rPr><w:sz w:val="28"/></w:rPr></w:style>'
           '<w:style w:type="paragraph" w:styleId="Heading3">'
           '<w:name w:val="heading 3"/><w:basedOn w:val="Normal"/>'
           '<w:pPr><w:outlineLvl w:val="2"/></w:pPr>'
           '<w:rPr><w:sz w:val="24"/></w:rPr></w:style></w:styles>')

# 东台三级标题的形态（模板实测段名前缀）：`1.1 / 1.2 …`，6 段刚好过 EZI-0016 的
# 「有效样本 ≥ 5」门槛。
_L3 = ("1.1 采购概况", "1.2 资金来源", "1.3 合格的投标人",
       "1.4 资格审查方法", "1.5 招标文件的组成", "1.6 招标文件的补充")
_L1 = ("第一章 投标人须知", "第二章 投标文件格式", "第三章 合同文件",
       "第四章 评标办法", "第五章 技术标准", "第六章 附件清单")

# 东台招标二级标题的真实形态（EZI-0028）：14 段同文可比样本 = 8 段仿宋 + 6 段黑体
# （主峰 8/14 ≈ 57% < 60%）。后 6 段是「附件格式标题」——投标文件格式里那批表格式标题，
# 模板在 run 上写的是黑体，产物一直是仿宋。
_L2_FUSONG = ("1.采购人信息", "3.项目联系方式", "1、总则", "2、招标内容及要求",
              "3、投标文件", "4、开标及资格审查", "5、评审", "5.2.3 中标人确定后")
_L2_HEITI = ("1.报价一览表（一标段）", "1.报价一览表（二标段）", "4.法定代表人身份证明书",
             "6. 投 标 函", "8.所供产品功能及技术参数偏离表", "11.东台市政府采购事前信用承诺书")


def _p(text, level=3, sz=12, east_asia=None, ascii_=None, bold=False, jc=None,
       style="Heading3"):
    """一个段落；``level`` 写 outlineLvl（0/1/2），``east_asia``/``ascii_`` 写 rFonts。"""
    inner = f'<w:pStyle w:val="{style}"/>' if style else ""
    if level is not None:
        inner += f'<w:outlineLvl w:val="{level}"/>'
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    ppr = f"<w:pPr>{inner}</w:pPr>" if inner else ""
    rf = ""
    if east_asia or ascii_:
        attrs = ""
        if ascii_:
            attrs += f' w:ascii="{ascii_}" w:hAnsi="{ascii_}"'
        if east_asia:
            attrs += f' w:eastAsia="{east_asia}"'
        rf = f"<w:rFonts{attrs}/>"
    rpr = ""
    if rf or bold or sz:
        rpr = "<w:rPr>" + rf + ("<w:b/>" if bold else "") + (
            f'<w:sz w:val="{int(round(sz * 2))}"/>' if sz else "") + "</w:rPr>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _mk(path: Path, paras) -> Path:
    doc = _DECL + f"<w:document {_NS}><w:body>{''.join(paras)}<w:sectPr/></w:body></w:document>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("word/document.xml", doc.encode("utf-8"))
        z.writestr("word/styles.xml", _STYLES.encode("utf-8"))
    return path


def _l3_doc(path: Path, *, east_asia=None, ascii_=None, texts=_L3) -> Path:
    return _mk(path, [_p(t, level=2, east_asia=east_asia, ascii_=ascii_) for t in texts])


def _para(path: Path, text: str):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    for p in root.iter(f"{W}p"):
        if "".join(t.text or "" for t in p.iter(f"{W}t")).strip() == text:
            return p
    return None


def _fonts(path: Path, text: str) -> dict:
    """该段首个带文字 run 的 rFonts 四属性（缺的给 None）。"""
    p = _para(path, text)
    assert p is not None, f"段落不存在: {text}"
    for r in p.iter(f"{W}r"):
        if not any((t.text or "").strip() for t in r.iter(f"{W}t")):
            continue
        rf = r.find(f"{W}rPr/{W}rFonts")
        if rf is None:
            return {}
        return {k: rf.get(f"{W}{k}") for k in ("ascii", "hAnsi", "eastAsia", "cs")}
    return {}


def _size(path: Path, text: str) -> float | None:
    """该段首个带文字 run 的 ``w:sz``（半磅 → pt）。"""
    p = _para(path, text)
    assert p is not None, f"段落不存在: {text}"
    for r in p.iter(f"{W}r"):
        if not any((t.text or "").strip() for t in r.iter(f"{W}t")):
            continue
        el = r.find(f"{W}rPr/{W}sz")
        return int(el.get(f"{W}val")) / 2.0 if el is not None else None
    return None


def _jc(path: Path, text: str) -> str | None:
    """该段段落直接格式的 ``w:jc``。"""
    p = _para(path, text)
    assert p is not None, f"段落不存在: {text}"
    el = p.find(f"{W}pPr/{W}jc")
    return el.get(f"{W}val") if el is not None else None


# ── A1 / A2：中文字体按模板同级众数下发 ─────────────────────────────
def test_heading_east_asia_follows_template_level_mode(tmp_path):
    """模板三级标题 6/6 仿宋 → 产物同名三级标题全部写成仿宋（东台形态）。"""
    tpl = _l3_doc(tmp_path / "tpl.docx", east_asia="仿宋", ascii_="仿宋")
    tgt = _l3_doc(tmp_path / "tgt.docx", east_asia="宋体", ascii_="宋体")

    info = align_headings_to_template(tgt, tpl)

    assert info["fonts"]["heading3"]["east_asia"] == "仿宋", info["fonts"]
    assert info["fonts"]["heading3"]["applied"] is True, info["fonts"]
    assert info["fonts"]["heading3"]["total"] == len(_L3)
    for t in _L3:
        assert _fonts(tgt, t)["eastAsia"] == "仿宋", (t, _fonts(tgt, t))
    assert info["fonts"]["heading3"]["paragraphs"] == len(_L3), info["fonts"]


# ── A3：西文/数字仍是 Times New Roman，没被中文字体污染 ────────────────
def test_ascii_and_hansi_stay_times_new_roman(tmp_path):
    """产物原本 ascii/hAnsi 也写着中文字体（东台现状）——下发后必须校正成 TNR。"""
    tpl = _l3_doc(tmp_path / "tpl.docx", east_asia="仿宋_GB2312;仿宋", ascii_="仿宋")
    tgt = _l3_doc(tmp_path / "tgt.docx", east_asia="宋体", ascii_="宋体")

    align_headings_to_template(tgt, tpl)

    got = _fonts(tgt, _L3[0])
    assert got["eastAsia"] == "仿宋_GB2312;仿宋", got     # 中文随模板（原样照抄）
    assert got["ascii"] == "Times New Roman", got         # 西文/数字 TNR
    assert got["hAnsi"] == "Times New Roman", got


# ── A4：模板没有该级 eastAsia 证据 → 不下发 ───────────────────────────
def test_no_downlink_when_template_has_no_east_asia(tmp_path):
    """模板同级标题没写 rFonts → 产物保持原值，且 info 里留下「为什么不发」。"""
    tpl = _l3_doc(tmp_path / "tpl.docx")                  # 完全没有 rFonts
    tgt = _l3_doc(tmp_path / "tgt.docx", east_asia="宋体", ascii_="宋体")

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading3"]
    assert rec["applied"] is False, rec
    assert rec["total"] == 0, rec
    assert "note" in rec and "不下发" in rec["note"], rec
    assert _fonts(tgt, _L3[0])["eastAsia"] == "宋体"       # 没被默认值猜成别的


def test_split_level_downlinks_each_paragraph_own_font(tmp_path):
    """东台二级形态（EZI-0028）：14 段同文，模板 8 仿宋 + 6 黑体，产物原全 仿宋。

    主峰 8/14 ≈ 57% < 60% → 该级**没有可信众数**，整级一个字体都不下发（旧行为），
    于是 6 个「附件格式标题」在模板里明明是黑体，产物却一直是仿宋。
    众数没有主峰 ≠ 模板没写：这 6 段自己在 run 上写着 ``w:eastAsia="黑体"``。
    修后：整级仍不下发（``applied`` False），但按「模板同文且同级」逐段照抄，
    6 段黑体、8 段仿宋，各自等于模板给这一段自己的值。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=1, east_asia="仿宋_GB2312;仿宋", ascii_="仿宋_GB2312;仿宋")
        for t in _L2_FUSONG
    ] + [
        _p(t, level=1, east_asia="黑体", ascii_="黑体", bold=True)
        for t in _L2_HEITI
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=1, east_asia="仿宋_GB2312;仿宋", ascii_="仿宋_GB2312;仿宋")
        for t in _L2_FUSONG + _L2_HEITI
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading2"]
    assert rec["applied"] is False, rec                     # 不整级下发
    assert rec["trusted"] is False and rec["share"] < 0.6, rec
    assert "无主峰" in rec["note"], rec
    assert rec["per_paragraph"] == len(_L2_FUSONG) + len(_L2_HEITI), rec
    for t in _L2_HEITI:
        got = _fonts(tgt, t)
        assert got["eastAsia"] == "黑体", (t, got)           # 附件格式标题 = 模板黑体
        assert got["ascii"] == "Times New Roman", (t, got)   # 西文/数字仍 TNR
    for t in _L2_FUSONG:
        assert _fonts(tgt, t)["eastAsia"] == "仿宋_GB2312;仿宋", (t, _fonts(tgt, t))


def test_split_level_never_pushes_the_mode_onto_the_whole_level(tmp_path):
    """反例（EZI-0028）：模板该级 3 仿宋 + 3 黑体 → 产物必须是 3+3，不许全发成众数。

    「模板该级本就不统一时不得乱下发」——整级下发会把 3 段仿宋段也改成黑体（或反之），
    比现状更不像模板。``applied`` 必须 False，逐段值必须与模板逐段一一对应。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=1, east_asia=("仿宋" if i < 3 else "黑体"))
        for i, t in enumerate(_L3)
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=1, east_asia="宋体", ascii_="宋体") for t in _L3
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading2"]
    assert rec["applied"] is False, rec
    assert rec["total"] == 6 and rec["share"] < 0.6, rec
    assert "无主峰" in rec["note"], rec
    assert [_fonts(tgt, t)["eastAsia"] for t in _L3] == ["仿宋"] * 3 + ["黑体"] * 3, \
        [_fonts(tgt, t)["eastAsia"] for t in _L3]


def test_split_level_does_not_guess_font_from_doc_defaults(tmp_path):
    """反例（EZI-0028）：模板这一段自己没写字体（只剩 docDefaults）→ 不许下发。

    逐段证据只认 run 级 / 样式链上「模板对这一段的写法」；``docDefaults`` 是全局默认值，
    拿它填进段落等于猜。该级样本量够（10 段）、主峰 4/8 = 50% 无主峰，但其中 2 段模板
    自己没写字体——这 2 段必须保持原值。
    """
    split = ("1.1 采购概况", "1.2 资金来源", "1.3 合格的投标人", "1.4 资格审查方法",
             "1.5 招标文件的组成", "1.6 招标文件的补充")
    bare = ("1.7 招标文件的澄清", "1.8 招标文件的修改")      # 模板这两段没有 rFonts
    half = len(split) // 2
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=1, east_asia=("黑体" if i < half else "仿宋"))
        for i, t in enumerate(split)
    ] + [_p(t, level=1) for t in bare])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=1, east_asia="宋体", ascii_="宋体") for t in split + bare
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading2"]
    assert rec["applied"] is False and rec["trusted"] is False, rec
    assert rec["per_paragraph"] == len(split), rec        # 只写模板自己写过的那 6 段
    assert [_fonts(tgt, t)["eastAsia"] for t in split] == (
        ["黑体"] * half + ["仿宋"] * half), [_fonts(tgt, t)["eastAsia"] for t in split]
    for t in bare:
        assert _fonts(tgt, t)["eastAsia"] == "宋体", (t, _fonts(tgt, t))   # 没被默认值猜



def test_downlink_when_thin_but_unanimous(tmp_path):
    """模板一级只有 3 段，但 3/3 都是黑体（东台形态）→ 必须下发（EZI-0024 A2）。

    旧口径按**数量**判（<5 整级放弃），把「模板唯一写法」当噪声挡掉了：东台真章标题
    3/3 宋体 vs 模板 3/3 黑体就是这么一直不迁的。全一致 = 有证据且一致，不是猜。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=0, style="Heading1", east_asia="黑体") for t in _L1[:3]
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", east_asia="宋体", ascii_="宋体") for t in _L1[:3]
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["applied"] is True and rec["consistent"] is True, rec
    assert rec["total"] == 3 and rec["east_asia"] == "黑体", rec
    assert _fonts(tgt, _L1[0])["eastAsia"] == "黑体", _fonts(tgt, _L1[0])
    assert _fonts(tgt, _L1[0])["ascii"] == "Times New Roman", _fonts(tgt, _L1[0])


def test_thin_samples_take_mode_but_keep_each_paragraph_value(tmp_path):
    """3 段里 2 黑体 + 1 宋体（EZI-0037 回工）：众数 67% ≥ 60% 采信，但**逐段**照抄。

    旧口径只认「全一致」，3 段不统一就整级放弃；回工后与判定层 EZI-0039 同口径——
    同文成对 ≥2 段、最高频占比 ≥ ``_DOMINANCE_DEFAULT``（0.6）即采信（样本数仍不够
    ``TEMPLATE_MODE_MIN_SAMPLES``，``consistent`` 为假，所以这不是 EZI-0024 A2 那一支）。
    采信的是「这一批段各自的模板值」：众数 黑体 不许把模板自己写成宋体的那一段覆盖掉。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", east_asia="黑体"),
        _p(_L1[1], level=0, style="Heading1", east_asia="黑体"),
        _p(_L1[2], level=0, style="Heading1", east_asia="宋体"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", east_asia="宋体", ascii_="宋体") for t in _L1[:3]
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 3 and rec["same_text_share"] >= 0.6, rec
    assert rec["consistent"] is False and rec["total"] == 3, rec
    assert rec["trusted"] is True and rec["east_asia"] == "黑体", rec
    assert _fonts(tgt, _L1[0])["eastAsia"] == "黑体", _fonts(tgt, _L1[0])
    assert _fonts(tgt, _L1[1])["eastAsia"] == "黑体", _fonts(tgt, _L1[1])
    # 模板这一段自己写的是宋体 → 众数不许覆盖（EZI-0024 封面护栏）
    assert _fonts(tgt, _L1[2])["eastAsia"] == "宋体", _fonts(tgt, _L1[2])


def test_two_same_text_pairs_are_evidence_below_sample_floor(tmp_path):
    """2/2 同文成对即采信（EZI-0037）：重庆科技大学一级模板只有 2 段（16pt/黑体）。

    EZI-0024 当年按**数量**判（<5 段整级放弃），把「与产物 1:1 对应的同一批标题」也挡掉了。
    判定层从 EZI-0025 起就采信这一支（``_same_text_pairs`` ≥ ``HEADING_SAME_TEXT_MIN``=2 段
    且完全一致，绕过 ``TEMPLATE_MODE_MIN_SAMPLES``）；引擎必须同口径，否则判定层判 FAIL、
    引擎一个字都不写（留出集 30 对里 43 对看不见的四项就是这么来的）。
    1 段同文仍不算证据——见下一条（计算机学报投稿二级，A4 保持现状）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=0, style="Heading1", sz=16, jc="center", east_asia="黑体")
        for t in _L1[:2]
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", sz=22, jc="center",
           east_asia="宋体", ascii_="宋体") for t in _L1[:2]
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 2 and rec["same_text_uniform"] is True, rec
    assert rec["applied"] is True and rec["east_asia"] == "黑体", rec
    for t in _L1[:2]:
        assert _fonts(tgt, t)["eastAsia"] == "黑体", (t, _fonts(tgt, t))
        assert _size(tgt, t) == 16.0, (t, _size(tgt, t))      # 同文字号一致 → 也写


def test_single_same_text_pair_is_not_evidence(tmp_path):
    """1 段同文不算证据（EZI-0037 A4）：计算机学报投稿二级只有 1 段同文，保持现状。

    判定层同文分支要求 ≥ ``HEADING_SAME_TEXT_MIN``（=2）段：1 段没有独立重复，「这一级
    本该长什么样」无从谈起。引擎不许把门槛降到 1 段——字号同理（没有模板证据 → 不写，
    判定层此时退回 spec 规则）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, jc="center", east_asia="黑体"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=22, jc="center",
           east_asia="宋体", ascii_="宋体"),
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 1, rec
    assert rec["trusted"] is False and rec["applied"] is False, rec
    assert _fonts(tgt, _L1[0])["eastAsia"] == "宋体"           # 字体不猜
    assert _size(tgt, _L1[0]) == 22.0                          # 字号照抄模板只会更远 → 不写


def test_same_text_size_copies_each_paragraph_not_the_mode(tmp_path):
    """深圳招标一级形态（EZI-0037 回工）：同文 3 段 16/16/22，众数 16 占 67% ≥ 60%。

    * 字号：众数过 ``_DOMINANCE_DEFAULT`` → **采信这批段的模板值**，逐段照抄各自的
      16/16/22——第三章模板本来就是 22pt，拿众数 16pt 整批写会把它拖成 16pt
      （实测产物 32/32/32/32/32，比基线 32/32/44/32/32 更不像模板）。
    * 同文成对**不统一** → 不做整级补齐（``level_wide`` = 0），模板无同文对应的 10 段保持
      产物原值；字体也不整级下发（两侧重合 3/13 = 23% < ``HEADING_OVERLAP_MIN``）。
    """
    other_texts = [f"第{i}章 附则{i}" for i in range(4, 14)]
    tpl_extra = [f"第{i}章 模板专用附则{i}" for i in range(4, 14)]
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, jc="center", east_asia="黑体"),
        _p(_L1[1], level=0, style="Heading1", sz=16, jc="center", east_asia="黑体"),
        _p(_L1[2], level=0, style="Heading1", sz=22, jc="center", east_asia="黑体"),
    ] + [
        _p(t, level=0, style="Heading1", sz=16, jc="center", east_asia="黑体")
        for t in tpl_extra
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", sz=15, jc="left",
           east_asia="宋体", ascii_="宋体") for t in _L1[:3] + tuple(other_texts)
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 3 and rec["trusted"] is True, rec
    assert rec["applied"] is False and rec["overlap"] < 0.5, rec   # 字体不整级下发
    assert rec["size_trusted"] is True and rec["size_source"] == "same_text", rec
    assert rec["size_value"] == 16.0 and rec["size_downlink"] is False, rec
    assert rec["level_wide"] == 0, rec                            # 不统一 → 不整级补齐
    for t in _L1[:3]:
        assert _fonts(tgt, t)["eastAsia"] == "黑体", (t, _fonts(tgt, t))
    # 逐段照抄模板这一段自己的字号：16 / 16 / 22（第三章不许被众数拖成 16）
    assert [_size(tgt, t) for t in _L1[:3]] == [16.0, 16.0, 22.0], \
        [_size(tgt, t) for t in _L1[:3]]
    for t in other_texts:
        assert _fonts(tgt, t)["eastAsia"] == "宋体", (t, _fonts(tgt, t))
        assert _size(tgt, t) == 15.0, (t, _size(tgt, t))


def test_same_text_without_dominance_writes_no_size(tmp_path):
    """反例（EZI-0037 回工）：同文成对 2×16 + 2×22 = 50% < 60% → 不是证据，不写字号。

    4 段同文但众数没有主峰，采信它等于猜；判定层此时退回 spec 规则，引擎唯一同口径的
    做法是不写（让前面 spec 步骤留下的值留在产物里）。字体同理（50% < 60%）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[1], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[2], level=0, style="Heading1", sz=22, east_asia="黑体"),
        _p(_L1[3], level=0, style="Heading1", sz=22, east_asia="黑体"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", sz=15, east_asia="宋体", ascii_="宋体")
        for t in _L1[:4]
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 4 and rec["same_text_size_share"] < 0.6, rec
    assert rec["size_trusted"] is False and rec["size_downlink"] is False, rec
    assert "无主峰" in rec["note"], rec
    for t in _L1[:4]:
        assert _size(tgt, t) == 15.0, (t, _size(tgt, t))       # 字号不猜


def test_dominant_but_uneven_same_text_never_backfills_the_level(tmp_path):
    """深圳招标形态 + 重合率达标（EZI-0037 回工）：众数 80% 也**不许**整级补齐字号。

    同文成对 4×16 + 1×22（80% ≥ 60%，采信各自的值），同级重合 5/7 = 71% ≥
    ``HEADING_OVERLAP_MIN``（判定层**不收窄**实测样本）。旧实现此时会把该级众数 16pt
    刷给「模板无同文对应」的 2 段——回工后整级补齐只在同文成对**全部一致**时发生，
    这里 ``size_downlink`` 必须为假：模板自己就是 22pt 的那一段不能被拖平。
    """
    extras = ("第9章 附则", "第10章 附则")
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[1], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[2], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[3], level=0, style="Heading1", sz=16, east_asia="黑体"),
        _p(_L1[4], level=0, style="Heading1", sz=22, east_asia="黑体"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", sz=15, east_asia="宋体", ascii_="宋体")
        for t in _L1[:5]
    ] + [
        _p(t, level=0, style="Heading1", sz=15, east_asia="宋体", ascii_="宋体")
        for t in extras
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 5 and rec["overlap"] >= 0.5, rec
    assert rec["size_trusted"] is True and rec["size_downlink"] is False, rec
    assert rec["same_text_size_share"] >= 0.6, rec
    assert rec["size_paragraphs"] == 0, rec
    # 同文段各自的模板字号，22 保住
    assert [_size(tgt, t) for t in _L1[:5]] == [16.0] * 4 + [22.0], \
        [_size(tgt, t) for t in _L1[:5]]
    # 模板无同文对应的段不被众数刷
    for t in extras:
        assert _size(tgt, t) == 15.0, (t, _size(tgt, t))


def test_level_wide_backfill_when_two_sides_are_the_same_batch(tmp_path):
    """重庆科技大学一级形态（EZI-0037）：同文 2/2，同级重合 2/4 = 50%（判定层不收窄）。

    产物该级 4 段里 2 段是「陈旧目录条目」——同一批标题的目录副本（文本带页码，模板无
    同文对应），22pt/宋体。判定层按**整级**众数实测：只给同文段写 16/黑体，众数仍是
    22/宋体 / 宋体 4/4 → 照旧 FAIL。所以该级证据可信且两侧同批（重合率恰好等于
    ``HEADING_OVERLAP_MIN``，判定层不把实测样本收窄）时，模板无同文对应的同级段也必须
    补成证据值（字号+字体）；对齐仍只按段落自己的模板值，不整级下发。
    """
    stale = (f"{_L1[0]}\t1", f"{_L1[1]}\t3")
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=0, style="Heading1", sz=16, jc="center", east_asia="黑体")
        for t in _L1[:2]
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="BodyText", sz=22, jc="both",
           east_asia="宋体", ascii_="宋体") for t in stale
    ] + [
        _p(t, level=0, style="Heading1", sz=16, jc="center",
           east_asia="宋体", ascii_="宋体") for t in _L1[:2]
    ])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["same_text"] == 2 and rec["applied"] is True, rec
    assert rec["level_wide"] == 2, rec                  # 2 段目录副本被整级补齐
    for t in _L1[:2]:
        assert _fonts(tgt, t)["eastAsia"] == "黑体", (t, _fonts(tgt, t))
        assert _size(tgt, t) == 16.0, (t, _size(tgt, t))
        assert _jc(tgt, t) == "center", (t, _jc(tgt, t))
    for t in stale:
        assert _size(tgt, t) == 16.0, (t, _size(tgt, t))       # 字号补齐
        assert _fonts(tgt, t)["eastAsia"] == "黑体", (t, _fonts(tgt, t))
        assert _jc(tgt, t) == "both", (t, _jc(tgt, t))         # 对齐不整级下发



def test_no_downlink_when_target_paragraph_has_no_level(tmp_path):
    """产物侧同名段没级别（普通正文样式、无 outlineLvl）→ 只搬 jc/字号，不猜字体。"""
    tpl = _mk(tmp_path / "tpl.docx",
              [_p(t, level=2, east_asia="仿宋", ascii_="仿宋") for t in _L3]
              + [_p("附件清单", level=2, east_asia="仿宋", ascii_="仿宋")])
    tgt = _mk(tmp_path / "tgt.docx",
              [_p(t, level=2, east_asia="宋体", ascii_="宋体") for t in _L3]
              + [_p("附件清单", level=None, style="BodyText",
                    east_asia="宋体", ascii_="宋体")])

    info = align_headings_to_template(tgt, tpl)

    # 这一遍（模板侧是标题 / 产物侧没被判成标题）确实命中并搬了对齐/字号
    assert info["roles"].get("text_only", 0) >= 1, info["roles"]
    # 但它自己没有级别 → 没有「同级模板众数」可对 → 中文字体不下发
    assert _fonts(tgt, "附件清单")["eastAsia"] == "宋体", _fonts(tgt, "附件清单")
    assert info["fonts"]["heading3"]["paragraphs"] == len(_L3), info["fonts"]


def test_low_overlap_downlinks_only_same_level_same_text(tmp_path):
    """模板同级与产物同级文本重合 < 50% → **不整级**下发，只写「模板同文且同级」的段。

    EZI-0024：聚合重合率是整级粒度，东台一级 3/34 = 9% 会连带挡掉 3 个真章标题的字体；
    改成逐段证据后，每写一段都有「模板同文且同级」的直接依据，比聚合门槛更严。
    注意仍**不整级下发**：其余 8 段同级但模板无同文，保持原值。
    """
    tpl = _l3_doc(tmp_path / "tpl.docx", east_asia="仿宋", ascii_="仿宋")
    others = ("2.1 合同条款", "2.2 履约保证", "2.3 验收标准", "2.4 违约处理",
              "2.5 争议解决", "2.6 其他约定", "2.7 保密要求", "2.8 知识产权")
    tgt = _mk(tmp_path / "tgt.docx",
              [_p(t, level=2, east_asia="宋体", ascii_="宋体") for t in _L3 + others])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading3"]
    assert rec["applied"] is False, rec                 # 不整级下发
    assert rec["trusted"] is True and rec["overlap"] < 0.5, rec
    assert "只写「模板同文且同级」" in rec["note"], rec
    assert rec["paragraphs"] == len(_L3), rec
    for t in _L3:
        assert _fonts(tgt, t)["eastAsia"] == "仿宋", (t, _fonts(tgt, t))
    for t in others:
        assert _fonts(tgt, t)["eastAsia"] == "宋体", (t, _fonts(tgt, t))


def test_font_mode_never_overrides_template_paragraph_with_own_font(tmp_path):
    """封面形态：模板一级 3 章 3/3 黑体，封面「招标文件」42pt 宋体（同为一级段）。

    逐段证据 = 模板**同文段自己的** eastAsia 必须等于该级众数才写。封面那段模板自己
    写的是宋体，拿章标题的众数覆盖它就把封面改坏了（比现状更不像模板）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=0, style="Heading1", sz=16, jc="center", east_asia="黑体")
        for t in _L1[:3]
    ] + [_p("招标文件", level=0, style="Heading1", sz=42, jc="center", east_asia="宋体")])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(t, level=0, style="Heading1", sz=16, jc="center",
           east_asia="宋体", ascii_="宋体") for t in _L1[:3]
    ] + [_p("招标文件", level=0, style="Heading1", sz=42, jc="center",
            east_asia="宋体", ascii_="宋体")])

    info = align_headings_to_template(tgt, tpl)

    rec = info["fonts"]["heading1"]
    assert rec["applied"] is True and rec["trusted"] is True, rec
    assert rec["paragraphs"] == 3, rec                     # 只写 3 个章标题
    for t in _L1[:3]:
        assert _fonts(tgt, t)["eastAsia"] == "黑体", (t, _fonts(tgt, t))
    assert _fonts(tgt, "招标文件")["eastAsia"] == "宋体"     # 封面保持模板的宋体


# ── A1（EZI-0024）：同文对齐不得跨级抄属性 ────────────────────────────
def test_text_parity_does_not_cross_heading_levels(tmp_path):
    """东台形态：模板同文段是正文 / 二级时，产物同文的一级标题不许抄它的字号。

    旧口径只按文本配对——「一、项目基本情况」抄到模板正文的 10.5pt、
    「2.招标内容清单」抄到模板二级的 14pt，同一个 ``Heading1`` 出现 3 种字号。
    修后匹配键含级别：只有「第一章…」这种同级同文才抄。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, jc="center", east_asia="黑体"),
        _p("一、项目基本情况", level=None, style="BodyText", sz=10.5, jc="both"),
        _p("2.招标内容清单", level=1, style="Heading2", sz=14, jc="both"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(_L1[0], level=0, style="Heading1", sz=16, jc="center",
           east_asia="宋体", ascii_="宋体"),
        _p("一、项目基本情况", level=0, style="Heading1", sz=16, jc="center",
           east_asia="宋体", ascii_="宋体"),
        _p("2.招标内容清单", level=0, style="Heading1", sz=16, jc="center",
           east_asia="宋体", ascii_="宋体"),
    ])

    info = align_headings_to_template(tgt, tpl)

    # 同级同文那段照模板（16pt / center）
    assert _size(tgt, _L1[0]) == 16.0 and _jc(tgt, _L1[0]) == "center"
    # 跨级同文的两段一个属性都不许抄
    for t in ("一、项目基本情况", "2.招标内容清单"):
        assert _size(tgt, t) == 16.0, (t, _size(tgt, t))
        assert _jc(tgt, t) == "center", (t, _jc(tgt, t))
        assert _fonts(tgt, t)["eastAsia"] == "宋体", (t, _fonts(tgt, t))


def test_text_parity_still_matches_when_target_level_is_unknown(tmp_path):
    """产物段取不到级别 → 保持旧行为（只按文本认人）；字体仍不下发（级别不明不猜）。

    「摘要 / REFERENCES」这类段常常没被判成标题：模板同文是标题、产物没有级别，
    此时抄 jc/字号是「同文对齐」的本来用途，不属于跨级（EZI-0024 A1 只禁有级别时跨级）。
    """
    tpl = _mk(tmp_path / "tpl.docx", [
        _p(_L3[0], level=2, style="Heading3", sz=12, east_asia="仿宋"),
        _p("摘要", level=2, style="Heading3", sz=12, east_asia="仿宋"),
    ])
    tgt = _mk(tmp_path / "tgt.docx", [
        _p(_L3[0], level=2, style="Heading3", sz=12, east_asia="宋体"),
        _p("摘要", level=None, style="BodyText", sz=9, east_asia="宋体"),
    ])

    align_headings_to_template(tgt, tpl)

    assert _size(tgt, "摘要") == 12.0                 # 文本对上了 → 抄字号
    assert _fonts(tgt, "摘要")["eastAsia"] == "宋体"   # 没有级别 → 不猜字体


# ── A3（EZI-0024）：反例——真一级字号不符仍要判 FAIL ──────────────────
def test_counterexample_real_chapter_wrong_size_still_fails(tmp_path):
    """3 个真章标题 12pt（模板/规则 16pt）+ 5 个条款项 16pt → 仍判 FAIL。

    引擎侧改了「抄谁的属性」，判定侧一行未动：``_comparable_heading_rows`` 把实测
    收窄到 3 段同文样本，12 ≠ 16 → FAIL。旧口径拿 8 段众数（16）会放过它——这条就是
    钉住「不许为过 A1 放宽判定」的反例。
    """
    from earlyz.validation.layout_fidelity import FAIL, evaluate_layout_fidelity

    tpl = _mk(tmp_path / "tpl.docx", [
        _p(t, level=0, style="Heading1", sz=16, jc="center", east_asia="黑体")
        for t in _L1[:3]
    ])
    prod = _mk(tmp_path / "prod.docx",
               [_p(t, level=0, style="Heading1", sz=12, jc="center", east_asia="宋体")
                for t in _L1[:3]]
               + [_p(t, level=0, style="Heading1", sz=16, jc="both", east_asia="宋体")
                  for t in ("一、项目基本情况", "二、供货时间", "三、付款方式",
                            "四、履约保证", "五、违约责任")])
    spec = {"structure": {"sections": []},
            "rules": [{"selector": {"semantic_role": "heading1"},
                       "expected": {"font_size_pt": 16.0}}]}

    report = evaluate_layout_fidelity(prod, tpl, spec=spec, source=prod)
    item = next(i for i in report.items if i.name == "一级标题字号(pt)")
    assert item.verdict == FAIL, (item.verdict, item.expected, item.actual, item.note)
    assert item.actual == 12.0, item.actual
    assert "可比样本 3 段" in item.note, item.note


# ── A1：取值必须来自**同级**（不是任一有值的级别）─────────────────────
def test_uses_same_level_mode_not_any_level(tmp_path):
    """模板一级 黑体 6/6、三级 仿宋 6/6 → 产物三级标题拿仿宋，不许串到黑体。"""
    tpl = _mk(tmp_path / "tpl.docx",
              [_p(t, level=0, style="Heading1", east_asia="黑体", ascii_="黑体") for t in _L1]
              + [_p(t, level=2, east_asia="仿宋", ascii_="仿宋") for t in _L3])
    tgt = _mk(tmp_path / "tgt.docx",
              [_p(t, level=0, style="Heading1", east_asia="宋体", ascii_="宋体") for t in _L1]
              + [_p(t, level=2, east_asia="宋体", ascii_="宋体") for t in _L3])

    info = align_headings_to_template(tgt, tpl)

    assert info["fonts"]["heading1"]["east_asia"] == "黑体", info["fonts"]
    assert info["fonts"]["heading3"]["east_asia"] == "仿宋", info["fonts"]
    assert _fonts(tgt, _L1[0])["eastAsia"] == "黑体"
    assert _fonts(tgt, _L3[0])["eastAsia"] == "仿宋"


# ── A1：取样复用 EZI-0016，禁另写一套 ─────────────────────────────────
def test_reuses_ezi0016_heading_sampler(tmp_path):
    """``_template_heading_east_asia`` 的结果必须与评分器同函数算出来的一字不差。"""
    from earlyz.validation.layout_fidelity import (
        _HEAD_PROP_FIELD,
        _load_docx,
        _template_mode,
        heading_samples_by_level,
    )

    tpl = _l3_doc(tmp_path / "tpl.docx", east_asia="仿宋", ascii_="仿宋")
    samples, _excl = heading_samples_by_level(_load_docx(tpl))
    expect = _template_mode(samples[3], _HEAD_PROP_FIELD["font_east_asia"])

    got = _template_heading_east_asia(tpl)[3]

    assert got["value"] == expect["value"] == "仿宋"
    assert (got["n"], got["total"], got["usable"]) == (
        expect["n"], expect["total"], expect["usable"])


# ── 幂等：重跑不再改（parity 是最后一步，可能被重放）──────────────────
def test_idempotent_second_run_writes_nothing(tmp_path):
    tpl = _l3_doc(tmp_path / "tpl.docx", east_asia="仿宋", ascii_="仿宋")
    tgt = _l3_doc(tmp_path / "tgt.docx", east_asia="宋体", ascii_="宋体")

    first = align_headings_to_template(tgt, tpl)
    assert first["applied"] == len(_L3), first

    second = align_headings_to_template(tgt, tpl)

    assert second["applied"] == 0, second          # 一次改动都没有
    assert second["fonts"]["heading3"]["applied"] is True, second["fonts"]  # 口径不变
    assert _fonts(tgt, _L3[0])["eastAsia"] == "仿宋"
    assert _fonts(tgt, _L3[0])["ascii"] == "Times New Roman"
