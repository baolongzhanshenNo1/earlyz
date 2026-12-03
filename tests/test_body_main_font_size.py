"""EZI-0047：正文主字号期望必须锚定模板正文段落（判定层同口径）。

修前实测（43 清洗集 + 30 留出集，判定层 ``正文主字号(pt)`` 7 项 FAIL，**双向**）：

====================  ================================  ==================
样本                   模板期望（判定层 ``body_text_paragraphs``）  修前产物
====================  ================================  ==================
人大本科（双峰）        [10.5, 20.0]（10.5×13/34=38%）  12.0
项目立项申请表（双峰）  [16.0, 14.0]（16×12/28=43%）    10.5
中南民族建筑学（双峰）  [22.0, 18.0]（22×7/17=41%）     10.5
英语笔译               10.5（338/465，73%）             12.0
开封招标               10.5（302/339，89%）             14.0
深圳施工招标           12.0（397/571，70%）             10.5
湖南师范大学           9.0（140/188，74%）              16.0
====================  ================================  ==================

偏差**双向**说明不是「没写字号」，而是**取样域取错**：``spec/decompiler``
的 ``_template_body_size`` 只收「正文类角色 + 文本 >10 字 + 封面区外」的段落，且只看
段落**自己**写的字号——正文段过半没写就判「字号是继承来的」返回 None，走 Normal
兜底（人大 12pt / 湖南师大 16pt）；抽到少数派直接值时又写小（深圳 10.5 / 开封 14）。
判定层 ``body_text_paragraphs`` 收的是「非表格 + 无 outlineLvl + 非 TOC + 有文字」的
**全部**段落，并且读**有效**属性（含 pStyle 链与 Normal/docDefaults 继承）。同一份
人大模板：判定层 65 段、引擎 10 段；湖南师大：192 段 / 7 段。

修复不是改换算，而是让引擎复用判定层同一个取样/取值函数（``compile_document`` 里
``_align_body_size_with_template``）：候选集合里最高频的那个写进 ``rule:tpl.body``，
判定层「落在任一候选即 PASS」，所以双峰模板也不会打架。

本文件锁死五条机制：

* 期望 = 模板正文段落有效字号的众数（短行/非 body 角色段落照样参与投票）；
* 双峰取众数（不是最大值、不是第一个遇到的），候选集合与判定层逐字相同；
* 产物原本偏大（12/16）与偏小（10.5/14）两个方向都要被拉回模板值，且落在产物 XML
  的 ``w:sz`` 上（半磅：10.5pt → 21、12pt → 24、9pt → 18）；
* 样本不足（<5 段）/ 分布过散时判定层退回注解或 N-A —— 引擎**不改** spec；
* 幂等：重复锚定、重复编译，产物字号不变。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: 正文长段（>10 字，进 decompiler 的正文样本池）
LONG = "本合同经甲乙双方签字盖章后生效，双方应严格履行各自义务并承担违约责任"
#: 短行（8 字，decompiler 池不收；判定层照收——真实模板里的条款、摘要行就是这样）
SHORT = "内容摘要内容摘要"


def _r(text: str, sz_half: int | None = None) -> str:
    rpr = ('<w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体"/>'
           + (f'<w:sz w:val="{sz_half}"/><w:szCs w:val="{sz_half}"/>' if sz_half else "")
           + "</w:rPr>")
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str, sz_half: int | None = None, pstyle: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{pstyle}"/></w:pPr>' if pstyle else ""
    return f"<w:p>{ppr}{_r(text, sz_half)}</w:p>"


def _r_head(text: str, sz_half: int, east_asia: str = "黑体") -> str:
    rpr = (f'<w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="{east_asia}"/>'
           f'<w:sz w:val="{sz_half}"/><w:szCs w:val="{sz_half}"/></w:rPr>')
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _p_outline(text: str, lvl: int, sz_half: int | None = None,
               east_asia: str = "黑体", jc: str | None = "center",
               pstyle: str | None = None) -> str:
    """带 ``w:outlineLvl`` 的段落（标题/手写目录条目的形态）。"""
    inner = (f'<w:pStyle w:val="{pstyle}"/>' if pstyle else "")
    inner += f'<w:outlineLvl w:val="{lvl}"/>'
    if jc:
        inner += f'<w:jc w:val="{jc}"/>'
    run = _r_head(text, sz_half, east_asia) if sz_half else _r(text)
    return f"<w:p><w:pPr>{inner}</w:pPr>{run}</w:p>"


def _docx(path: Path, body: str, normal_sz_half: int | None = None,
          extra_styles: str = "") -> Path:
    """最小 docx：``body`` 是段落 XML；``normal_sz_half`` 写进 Normal 样式（继承源）。"""
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    nrpr = f'<w:rPr><w:sz w:val="{normal_sz_half}"/></w:rPr>' if normal_sz_half else ""
    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>'
              f'<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
              f'<w:name w:val="Normal"/>{nrpr}</w:style>{extra_styles}</w:styles>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def _some(n: int, sz_half: int, text: str = LONG) -> str:
    return "".join(_p(text, sz_half) for _ in range(n))


def _spec(tpl: Path):
    from earlyz.spec.compilers import compile_format_spec

    return compile_format_spec("uploaded_template_docx", str(tpl), "thesis").spec


def _body_rule(spec):
    rules = [r for r in spec.rules if r.rule_id == "rule:tpl.body"]
    assert rules, "模板未产出 rule:tpl.body"
    return rules[0]


def _body_sizes(path) -> set[str]:
    """产物 XML 里全部 ``w:sz/@w:val``（半磅值，如 21 = 10.5pt）。"""
    from lxml import etree

    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return {sz.get(f"{W}val") for sz in root.iter(f"{W}sz")}


def _body_sizes_of_body_paras(path) -> list[str]:
    """只取**正文段落**（判定层同一取样）的字号，避免表头/字符边框噪声。"""
    from earlyz.validation.layout_fidelity import (
        _load_docx, body_text_paragraphs, document_paragraphs,
    )

    props = body_text_paragraphs(document_paragraphs(_load_docx(str(path))),
                                 exclude_form_labels=False)
    return [f"{p['sz']}pt" for p in props if p["sz"] is not None]


def _compile(doc: Path, tpl: Path, work: Path):
    from earlyz.pipeline.format_compiler import compile_document

    return compile_document(str(doc), "uploaded_template_docx", str(tpl),
                            domain="thesis", workdir=str(work),
                            word_render_callback=None)


class TestExpectationFollowsTemplateBodyPool:
    """期望值 = 模板正文段落**有效字号**众数（判定层 ``body_text_paragraphs`` 同口径）。"""

    def test_short_paras_count_in_vote(self, tmp_path):
        """短行照样参与投票（人大/湖南师大形态）：decompiler 只看长文 → 12.0，判定层 10.5。"""
        from earlyz.spec.decompiler import decompile_template
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        body = _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24)  # 真实形态：长文锚定开头（封面探测不吞正文），短行居中投票
        tpl = _docx(tmp_path / "tpl.docx", body)
        base = next(r for r in decompile_template(tpl).rules
                    if r.rule_id == "rule:tpl.body").expected
        assert base["font_size_pt"] == 12.0, "夹具失败：decompiler 应只看到 2 段长文 12pt"

        spec = _spec(tpl)
        info = _align_body_size_with_template(spec, str(tpl))
        assert info["applied"] is True, info
        assert info["before"] == 12.0 and info["after"] == 10.5, info
        assert info["candidates"] == [10.5], "单峰只该有一个候选"
        assert _body_rule(spec).expected["font_size_pt"] == 10.5

    def test_two_peaks_take_mode(self, tmp_path):
        """双峰取众数（不是最大值）：10.5×5 压过 20.0×3（人大 10.5/20、立项 16/14 形态）。"""
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        body = _some(2, 24) + _some(5, 21, SHORT) + _some(3, 40, SHORT)
        tpl = _docx(tmp_path / "tpl.docx", body)
        spec = _spec(tpl)
        info = _align_body_size_with_template(spec, str(tpl))
        assert info["applied"] is True, info
        assert info["candidates"] == [10.5, 20.0], "候选集合 = 判定层前二高频"
        assert info["after"] == 10.5, "双峰取最高频，不是最大/第一个"
        assert _body_rule(spec).expected["font_size_pt"] == 10.5

    def test_style_chain_size_counts(self, tmp_path):
        """pStyle 链上的字号也算「模板正文实测」（判定层读有效属性，引擎只看直接值）。"""
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        style = ('<w:style w:type="paragraph" w:styleId="BodyText">'
                 '<w:name w:val="Body Text"/><w:rPr><w:sz w:val="21"/></w:rPr></w:style>')
        # 6 段短行走 pStyle（10.5pt），2 段长文直接写 12pt（decompiler 只看得到这批）
        body = _some(2, 24) + "".join(_p(SHORT, None, "BodyText") for _ in range(6))
        tpl = _docx(tmp_path / "tpl.docx", body, extra_styles=style)
        spec = _spec(tpl)
        info = _align_body_size_with_template(spec, str(tpl))
        assert info["applied"] is True, info
        assert info["after"] == 10.5, info
        assert _body_rule(spec).expected["font_size_pt"] == 10.5

    def test_samples_too_few_keeps_decompiler_value(self, tmp_path):
        """模板正文样本 <5 段：判定层退回 spec 注解 —— 引擎必须不改（否则两侧又错开）。"""
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        body = _some(3, 21, SHORT)
        tpl = _docx(tmp_path / "tpl.docx", body)
        spec = _spec(tpl)
        rule = _body_rule(spec)
        before = rule.expected.get("font_size_pt")
        info = _align_body_size_with_template(spec, str(tpl))
        assert info["applied"] is False, info
        assert rule.expected.get("font_size_pt") == before

    def test_scattered_distribution_not_applied(self, tmp_path):
        """分布过散（前二合计 <60%）→ 判定层 N-A，引擎不造期望。"""
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        body = "".join(_p(LONG, int(pt * 2)) for pt in (8, 9, 10, 11, 12, 13, 14, 15, 16, 17))
        tpl = _docx(tmp_path / "tpl.docx", body)
        spec = _spec(tpl)
        rule = _body_rule(spec)
        before = rule.expected.get("font_size_pt")
        info = _align_body_size_with_template(spec, str(tpl))
        assert info["applied"] is False, info
        assert rule.expected.get("font_size_pt") == before


class TestProductXmlAfterAlignment:
    """产物 XML 硬断言：真跑 ``compile_document``，看写进去的 ``w:sz`` 半磅值。

    不依赖 helper 存在与否——把源码摆回基线（引擎取 12.0/10.5），这里的断言必须变红。
    """

    def test_product_too_large_is_pulled_down(self, tmp_path):
        """产物原本偏大：模板 10.5pt，修前产物 12pt（``w:sz`` 24）→ 修后 21。"""
        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24))
        target = _docx(tmp_path / "target.docx", "".join(_p(LONG) for _ in range(5)))
        res = _compile(target, tpl, tmp_path / "work")
        assert res.artifacts["body_size_aligned"]["after"] == 10.5
        out = Path(res.transaction.output_path)
        assert _body_sizes(out) == {"21"}, f"产物字号应为 10.5pt（w:sz=21），实际 {_body_sizes(out)}"

    def test_product_too_small_is_pulled_up(self, tmp_path):
        """产物原本偏小：模板 12pt，修前产物 10.5pt（``w:sz`` 21）→ 修后 24。"""
        tpl = _docx(tmp_path / "tpl.docx", _some(2, 21) + _some(8, 24, SHORT) + _some(2, 21))
        target = _docx(tmp_path / "target.docx", "".join(_p(LONG) for _ in range(5)))
        res = _compile(target, tpl, tmp_path / "work")
        assert res.artifacts["body_size_aligned"]["after"] == 12.0
        out = Path(res.transaction.output_path)
        assert _body_sizes(out) == {"24"}, f"产物字号应为 12pt（w:sz=24），实际 {_body_sizes(out)}"

    def test_bimodal_product_written_with_mode(self, tmp_path):
        """双峰模板 10.5/20 → 产物写成 10.5pt（21），不是 20pt（40）。"""
        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(5, 21, SHORT) + _some(3, 40, SHORT))
        target = _docx(tmp_path / "target.docx", "".join(_p(LONG) for _ in range(5)))
        res = _compile(target, tpl, tmp_path / "work")
        assert res.artifacts["body_size_aligned"]["candidates"][:2] == [10.5, 20.0]
        out = Path(res.transaction.output_path)
        assert _body_sizes(out) == {"21"}, f"产物字号应为 10.5pt（w:sz=21），实际 {_body_sizes(out)}"

    def test_same_text_parity_keeps_body_size(self, tmp_path):
        """同文对齐（heading_parity 的纯文本兜底）不许把正文段改回样例字号。

        模板里同一段文字既是「排成标题样子的示例段」（12pt/加粗/居中）又出现在正文里时，
        5.99 的同文对齐会把产物正文段按文本抄成 12pt，正文主字号众数就此漂到 12.0
        （人大本科「[此处键入正文]」样例 7 段实测）。正文规则在交付前必须最后落地一次。
        """
        from lxml import etree

        from earlyz.pipeline.format_compiler import compile_document

        sample = "示例正文段落"
        tpl_body = ("".join(_p(LONG, 24) for _ in range(2))
                    + "".join(_p(SHORT, 21) for _ in range(6))
                    + '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
                      f'<w:r><w:rPr><w:sz w:val="24"/><w:b/></w:rPr>'
                      f'<w:t xml:space="preserve">{sample}</w:t></w:r></w:p>')
        tpl = _docx(tmp_path / "tpl.docx", tpl_body)
        target = _docx(tmp_path / "target.docx", _p(sample) + "".join(_p(LONG) for _ in range(5)))
        res = compile_document(str(target), "uploaded_template_docx", str(tpl),
                              domain="thesis", workdir=str(tmp_path / "work"),
                              word_render_callback=None)
        parity = res.artifacts.get("heading_parity") or {}
        assert parity.get("applied"), f"夹具失败：同文对齐没触发 {parity}"
        root = etree.fromstring(zipfile.ZipFile(res.transaction.output_path).read("word/document.xml"))
        got = {}
        for para in root.iter(f"{W}p"):
            text = "".join(t.text or "" for t in para.iter(f"{W}t")).strip()
            if text:
                got[text] = [sz.get(f"{W}val") for sz in para.iter(f"{W}sz")]
        assert got[sample] == ["21"], f"正文段被同文对齐改成样例字号：{got[sample]}"
        assert res.artifacts["body_format_reassert"]["paragraphs"] >= 6

    def test_judge_item_passes(self, tmp_path):
        """判定层这一项真的 PASS（期望是它自己从模板实测的，不是我们喂的）。"""
        from earlyz.validation.layout_fidelity import evaluate_layout_fidelity

        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24))
        target = _docx(tmp_path / "target.docx", "".join(_p(LONG) for _ in range(5)))
        out = Path(_compile(target, tpl, tmp_path / "work").transaction.output_path)
        item = next(i for i in evaluate_layout_fidelity(out, tpl).items
                    if i.name == "正文主字号(pt)")
        assert item.verdict == "PASS", f"{item.expected} vs {item.actual}：{item.note}"
        assert item.actual == 10.5

    def test_baseline_value_shape_is_red(self, tmp_path):
        """摆回基线的产物形态：同一份产物用 decompiler 的 12.0 写 → ``w:sz`` 24（红）。"""
        from earlyz.actions.new_actions import set_paragraph_format
        from earlyz.spec.decompiler import decompile_template

        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24))
        base = next(r for r in decompile_template(tpl).rules
                    if r.rule_id == "rule:tpl.body").expected
        assert base["font_size_pt"] == 12.0

        prod = _docx(tmp_path / "prod_bad.docx", "".join(_p(LONG) for _ in range(5)))
        set_paragraph_format(prod, {
            "selector": {"semantic_role": "body"},
            "properties": {"font_size_pt": base["font_size_pt"]},
        })
        assert _body_sizes(prod) == {"24"}
        assert _body_sizes_of_body_paras(prod) == ["12.0pt"] * 5


class TestIdempotent:
    """幂等：重复锚定 / 重复编译，字号不变。"""

    def test_align_twice_same_value(self, tmp_path):
        from earlyz.pipeline.format_compiler import _align_body_size_with_template

        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24))
        spec = _spec(tpl)
        first = _align_body_size_with_template(spec, str(tpl))
        second = _align_body_size_with_template(spec, str(tpl))
        assert first["after"] == second["after"] == 10.5
        assert second["before"] == 10.5          # 第二次跑：值已经是对的
        assert _body_rule(spec).expected["font_size_pt"] == 10.5

    def test_recompile_keeps_body_size(self, tmp_path):
        """产物再编译一次：正文段字号仍是 10.5pt（不会因为已写过而漂移）。"""
        tpl = _docx(tmp_path / "tpl.docx", _some(2, 24) + _some(8, 21, SHORT) + _some(2, 24))
        target = _docx(tmp_path / "target.docx", "".join(_p(LONG) for _ in range(5)))
        first = Path(_compile(target, tpl, tmp_path / "work1").transaction.output_path)
        assert _body_sizes(first) == {"21"}
        second = Path(_compile(first, tpl, tmp_path / "work2").transaction.output_path)
        assert _body_sizes(second) == {"21"}
        assert _body_sizes_of_body_paras(second) == ["10.5pt"] * 5

    def test_writer_is_noop_on_repeat(self, tmp_path):
        """同一动作跑第二次：document.xml 逐字节不变。"""
        from earlyz.actions.new_actions import set_paragraph_format

        target = _docx(tmp_path / "twice.docx", "".join(_p(LONG) for _ in range(4)))
        params = {"selector": {"semantic_role": "body"},
                  "properties": {"font_size_pt": 10.5}}
        set_paragraph_format(target, params)
        once = zipfile.ZipFile(target).read("word/document.xml")
        set_paragraph_format(target, params)
        twice = zipfile.ZipFile(target).read("word/document.xml")
        assert once == twice


#: 手写目录条目形态：编号 + 标题 + 制表符 + 页码。`classify_paragraph_role` 认它是
#: heading1（带 outlineLvl），但 `FrontRoleAssigner` 在「还没见过真标题」的阶段会把
#: 它判成 ``body`` —— 正文规则重放就这样圈进了标题段（EZI-0050 根因）。
TOC_LIKE = "1 引言\t1"


def etree_root(path: Path):
    """读产物 ``word/document.xml`` 的 lxml 根。"""
    from lxml import etree

    return etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))


class TestOutlineHeadingNotReplayed:
    """重放集不得包含带 outlineLvl 的段（EZI-0050：留出集 9 项 PASS→FAIL 的唯一成因）。"""

    def _paras(self, path: Path) -> dict[str, list[list[tuple[str, str]]]]:
        """文本 → [每段的 [(sz 半磅, eastAsia)]]（同文段落逐段保留，不合并）。"""
        root = etree_root(path)
        out: dict[str, list[list[tuple[str, str]]]] = {}
        for para in root.iter(f"{W}p"):
            text = "".join(t.text or "" for t in para.iter(f"{W}t"))
            pairs = []
            for r in para.iter(f"{W}r"):
                rpr = r.find(f"{W}rPr")
                if rpr is None:
                    pairs.append((None, None))
                    continue
                sz = rpr.find(f"{W}sz")
                f = rpr.find(f"{W}rFonts")
                pairs.append((sz.get(f"{W}val") if sz is not None else None,
                              f.get(f"{W}eastAsia") if f is not None else None))
            out.setdefault(text, []).append(pairs)
        return out

    def test_replay_set_drops_outline_paragraphs(self, tmp_path):
        """按角色解析 → 剔除带 outlineLvl 的段；剩下的仍是全部正文段。"""
        from earlyz.actions.new_actions import (
            _capture_resolved_paragraphs, _read_part, _read_styles_map,
            _resolve_captured_paragraphs,
        )
        from earlyz.pipeline.format_compiler import _body_targets_without_outline

        body = (_p("重庆科技大学")
                + _p_outline(TOC_LIKE, 0, sz_half=32, pstyle="TOC1")
                + _p_outline("1 引言", 0, pstyle="Heading1")
                + "".join(_p(LONG) for _ in range(4)))
        target = _docx(tmp_path / "target.docx", body, normal_sz_half=21)
        info = _body_targets_without_outline(target, {"semantic_role": "body"})
        assert info["dropped_outline"] == 1, info
        assert info["kept"] == 4, info
        # 捕获集解析回来只能是正文段（标题段一个都不许在里面）
        root = _read_part(target, "word/document.xml")
        kept = _resolve_captured_paragraphs(root, info["captured"])
        texts = ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in kept]
        assert TOC_LIKE not in texts, texts
        assert sum(1 for t in texts if t == LONG) == 4, texts

    def test_compile_keeps_heading_format_on_outline_paragraph(self, tmp_path):
        """真跑 ``compile_document``：目录条目形态的标题段保持标题值，不被正文重放刷掉。

        摆回基线（重放集只按 role 解析、不过滤 outlineLvl）时：``TOC_LIKE`` 段带
        outlineLvl=0 却落进 body 重放集 → 被写成正文 10.5pt 宋体（``w:sz=21``）→ 本测试变红。
        """
        from earlyz.pipeline.format_compiler import compile_document

        tpl = _docx(tmp_path / "tpl.docx",
                    _p_outline("1 引言", 0, sz_half=32) + _some(6, 21, SHORT))
        target = _docx(tmp_path / "target.docx",
                       _p("重庆科技大学")
                       + _p_outline(TOC_LIKE, 0, sz_half=32, pstyle="TOC1")
                       + _p_outline("1 引言", 0, pstyle="Heading1")
                       + "".join(_p(LONG) for _ in range(4)),
                       normal_sz_half=21)
        res = compile_document(str(target), "uploaded_template_docx", str(tpl),
                              domain="thesis", workdir=str(tmp_path / "work"),
                              word_render_callback=None)
        reassert = res.artifacts.get("body_format_reassert") or {}
        assert reassert.get("dropped_outline", 0) >= 1, reassert
        got = self._paras(Path(res.transaction.output_path))
        # 目录条目段（带 outlineLvl）仍是标题形态：16pt=32 半磅 / 黑体
        assert got[TOC_LIKE] == [[("32", "黑体")]], got[TOC_LIKE]
        # 同一篇里的正文段照样被写成模板正文 10.5pt（21）/ 宋体 —— 过滤没有放过正文
        assert got[LONG] == [[("21", "宋体")]] * 4, got[LONG]
