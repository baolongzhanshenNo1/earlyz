"""B/C 公式文本定型动作测试（2026-10-06）。

覆盖：
  C toggle_tex_equations：整段 \\[…\\] → 对象；行内 $…$ 就地拆 run 插对象；
    货币 $3.9 … $12.9 不误伤（_looks_like_math 守卫）。
  B convert_text_equations：apply=false 只出提案不落盘；apply=true 替换且保留编号。
  双口径：全程走 .docx 文件（apply_operations 真机口径），验证 _work_root 回包。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_DOC_TMPL = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<w:body>
{body}
</w:body></w:document>"""


def _mk_docx(path: Path, paras: list) -> None:
    rows = []
    for t in paras:
        runs = t if isinstance(t, list) else [t]
        rows.append("<w:p>" + "".join(
            f'<w:r><w:t xml:space="preserve">{x}</w:t></w:r>' for x in runs) + "</w:p>")
    body = "\n".join(rows)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        z.writestr("word/document.xml", _DOC_TMPL.format(body=body))


def _doc_root(path: Path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _paras_text(root) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p")]


class TestToggleTex:
    def test_display_inline_currency(self, tmp_path):
        """整段 \\[…\\] 转对象 + 行内 $…$ 就地插入 + 货币不误伤。"""
        from earlyz.actions.equation_text import toggle_tex_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, [
            "行内公式 $x^2+y$ 收尾。",
            "\\[E = mc^2\\]",
            "价格 $3.9 到 $12.9 之间。",
        ])
        res = toggle_tex_equations(str(p))
        assert res["changed"] is True
        assert res["display_converted"] == 1
        assert res["inline_converted"] == 1
        # 货币对必须留在 skipped，正文一字不动
        assert any("非数学" in s["skip_reason"] for s in res["skipped"])

        root = _doc_root(p)
        objs = list(root.iter(f"{W}object"))
        assert len(objs) == 2, "应有两个 DSMT4 对象（显示 1 + 行内 1）"
        texts = _paras_text(root)
        # 行内：上下文保留、$…$ 消失
        assert texts[0] == "行内公式  收尾。" or texts[0].startswith("行内公式")
        assert "$" not in texts[0]
        # 整段：公式文本消失
        assert "E = mc" not in texts[1]
        # 货币段原样
        assert texts[2] == "价格 $3.9 到 $12.9 之间。"
        # 回包完好：OLE 二进制与关系都在
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            assert sum(1 for n in names if n.startswith("word/embeddings/oleObject")) == 2
            assert sum(1 for n in names if n.startswith("word/media/image")) == 2
        from earlyz.actions.equation_text import verify_toggle_tex_equations
        assert verify_toggle_tex_equations(str(p)) is True

    def test_untouched_without_delimiters(self, tmp_path):
        from earlyz.actions.equation_text import toggle_tex_equations

        p = tmp_path / "plain.docx"
        _mk_docx(p, ["Rn = B log2(1 + x) (1)"])
        res = toggle_tex_equations(str(p))
        assert res["changed"] is False
        assert _paras_text(_doc_root(p)) == ["Rn = B log2(1 + x) (1)"]


class TestConvertText:
    def test_dry_run_then_apply_keeps_number(self, tmp_path):
        """E9：apply=false 只出提案；apply=true 替换且保留段尾编号。"""
        from earlyz.actions.equation_text import (convert_text_equations,
                                                  verify_convert_text_equations)

        p = tmp_path / "t.docx"
        _mk_docx(p, ["Rn = B log2(1 + x) (1)", "正文不动段。"])
        convs = [{"match_text": "Rn = B log2(1 + x)", "latex": "R_n = B \\log_2(1+x)"}]

        # ① 提案阶段：不动文档
        res = convert_text_equations(str(p), {"conversions": convs, "apply": False})
        assert res["applied"] is False
        assert res["ok_count"] == 1
        assert _paras_text(_doc_root(p))[0].startswith("Rn = B log2")
        assert verify_convert_text_equations(str(p), {"conversions": convs,
                                                      "apply": False}) is True

        # ② 确认后落盘：文本消失、编号保留、对象在位
        res = convert_text_equations(str(p), {"conversions": convs, "apply": True})
        assert res["changed"] is True
        assert res["conversions"][0]["applied"] is True
        texts = _paras_text(_doc_root(p))
        assert not texts[0].startswith("Rn = B log2")
        assert "(1)" in texts[0]
        assert texts[1] == "正文不动段。"
        assert verify_convert_text_equations(str(p), {"conversions": convs,
                                                      "apply": True}) is True

    def test_bad_latex_reported_not_crashed(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, ["x = 1"])
        res = convert_text_equations(str(p), {
            "conversions": [{"match_text": "x = 1", "latex": "\\notacommand{"}],
            "apply": False})
        assert res["ok_count"] == 0
        assert "LaTeX 编译失败" in res["conversions"][0]["error"]

    def test_preview_is_real_formula_and_package_valid(self, tmp_path):
        """预览图必须是真公式位图 + 包完整（2026-10-06：旧占位 WMF 红叉事故）。

        断言：① WMF 有 Placeable 魔数且含 StretchDIB 记录（0x0F43）；
        ② media 文件明显大于旧占位实现（188B 级）；③ [Content_Types].xml 登记
        wmf Default（缺了 → 无效 OPC 包）；④ 严格解析器（python-docx）能打开。
        """
        from docx import Document

        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, ["E = mc^2"])
        res = convert_text_equations(str(p), {
            "conversions": [{"match_text": "E = mc^2",
                             "latex": r"E = m c^2"}],
            "apply": True})
        assert res["ok_count"] == 1 and res["changed"] is True

        with zipfile.ZipFile(p) as z:
            media = [n for n in z.namelist() if n.endswith(".wmf")]
            assert media, "没有 WMF 预览文件"
            wmf = z.read(media[0])
            assert len(wmf) > 1024, f"WMF 过小（{len(wmf)}B）= 占位/坏图"
            assert wmf[:4] == bytes.fromhex("d7cdc69a"), "缺 Placeable 魔数"
            assert (0x0F43).to_bytes(2, "little") in wmf[22:], "缺 StretchDIB 记录"
            ct = z.read("[Content_Types].xml").decode("utf-8")
            assert "wmf" in ct and "image/x-wmf" in ct, "wmf 未登记 ContentTypes"
        Document(str(p))   # 包完整性：严格解析器能打开（旧实现此处报 KeyError）

    def test_empty_conversions_error_not_silent_noop(self, tmp_path):
        """2026-10-07 真机事故：空 conversions 曾静默空转 changed=false，
        LLM 转述成「无公式被匹配」——须显式 error 指引（含 conversions 字样）。"""
        from earlyz.actions.equation_text import convert_text_equations
        p = tmp_path / "eq.docx"
        _mk_docx(p, ["Rn = B log2(1 + pn hn / (N0 B)) (1)"])
        res = convert_text_equations(str(p), {"conversions": [], "apply": False})
        assert res.get("total") == 0 and res.get("ok_count") == 0
        assert "conversions" in (res.get("error") or ""), res


class TestEquationLayoutPreserved:
    """2026-10-07 真机版式事故回归：期刊模板编译产物 [居中tab]公式[右tab](N)。

    转换必须原地替换、保留制表位与段落对齐——旧实现把对象贴到编号 run 前
    → [tab][tab][对象](N) → 对象被挤到右制表位之后换行（「公式跑左边、
    编号不在右缘」）、且强行 jc=center 覆盖模板对齐。
    """

    def _mk_tabbed(self, tmp_path: Path) -> Path:
        p = tmp_path / "t.docx"
        _mk_docx(p, ["placeholder"])
        body = (
            "<w:p><w:pPr>"
            '<w:tabs><w:tab w:val="center" w:pos="2303"/>'
            '<w:tab w:val="right" w:pos="4606"/></w:tabs>'
            '<w:jc w:val="left"/></w:pPr>'
            "<w:r><w:tab/></w:r>"
            '<w:r><w:t xml:space="preserve">Rn = B log2(1 + x) </w:t></w:r>'
            "<w:r><w:tab/></w:r>"
            '<w:r><w:t xml:space="preserve">(1)</w:t></w:r>'
            "</w:p>")
        tmp = p.with_suffix(".tmp.docx")
        with zipfile.ZipFile(p) as zin, \
                zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.namelist():
                data = zin.read(item)
                if item == "word/document.xml":
                    data = _DOC_TMPL.format(body=body).encode("utf-8")
                zout.writestr(item, data)
        tmp.replace(p)
        return p

    def test_convert_preserves_tab_layout(self, tmp_path):
        """转换后 run 结构 = [tab][对象][tab](1)，tabs/jc 原样保留。"""
        from earlyz.actions.equation_text import convert_text_equations

        p = self._mk_tabbed(tmp_path)
        convs = [{"match_text": "Rn = B log2(1 + x)",
                  "latex": r"R_n = B \log_2(1+x)"}]
        res = convert_text_equations(str(p), {"conversions": convs, "apply": True})
        assert res["ok_count"] == 1 and res["changed"] is True

        root = _doc_root(p)
        para = next(q for q in root.iter(f"{W}p")
                    if next(q.iter(f"{W}object"), None) is not None)
        tabs = para.find(f"{W}pPr/{W}tabs")
        assert tabs is not None and len(tabs) == 2, "制表位被改坏"
        jc = para.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "left", \
            "段落对齐被擅自改成 center"
        kinds = []
        for r in para.findall(f"{W}r"):
            if r.find(f"{W}tab") is not None:
                kinds.append("tab")
            elif r.find(f"{W}object") is not None:
                kinds.append("object")
            else:
                kinds.append("text:" + "".join(t.text or "" for t in r.iter(f"{W}t")))
        assert kinds == ["tab", "object", "tab", "text:(1)"], kinds

    def test_display_convert_lays_number_tab(self, tmp_path):
        """无制表位公式段（编号全角空格粘尾）转换对象后 → 编号落右贴版心缘制表位。"""
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "plain_eq.docx"
        _mk_docx(p, ["占位。"])
        body = ('<w:p><w:r><w:t xml:space="preserve">Rn = B log2(1 + x)\u3000\u3000(1)'
                "</w:t></w:r></w:p>"
                '<w:sectPr><w:pgSz w:w="12000" w:h="16000"/>'
                '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
                "</w:sectPr>")
        tmp = p.with_suffix(".tmp.docx")
        with zipfile.ZipFile(p) as zin, \
                zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.namelist():
                data = zin.read(item)
                if item == "word/document.xml":
                    data = _DOC_TMPL.format(body=body).encode("utf-8")
                zout.writestr(item, data)
        tmp.replace(p)

        convs = [{"match_text": "Rn = B log2(1 + x)",
                  "latex": r"R_n = B \log_2(1+x)"}]
        res = convert_text_equations(str(p), {"conversions": convs, "apply": True})
        assert res["ok_count"] == 1 and res["changed"] is True

        root = _doc_root(p)
        para = next(q for q in root.iter(f"{W}p")
                    if next(q.iter(f"{W}object"), None) is not None)
        tabs = [(t.get(f"{W}val"), t.get(f"{W}pos"))
                for ts in para.findall(f"{W}pPr/{W}tabs") for t in ts]
        assert tabs == [("center", "4560"), ("right", "9120")], \
            f"编号制表位未落位：{tabs}"
        jc = para.find(f"{W}pPr/{W}jc")
        assert jc is None or jc.get(f"{W}val") == "left", \
            f"制表位模式下不应居中/右对齐：{jc is not None and jc.get(f'{W}val')}"
        kinds = []
        for r in para.findall(f"{W}r"):
            if r.find(f"{W}tab") is not None:
                kinds.append("tab")
            elif r.find(f"{W}object") is not None:
                kinds.append("object")
            else:
                kinds.append("text:" + "".join(t.text or "" for t in r.iter(f"{W}t")))
        assert kinds == ["tab", "object", "tab", "text:(1)"], kinds

    def test_center_tab_cap_math(self):
        """限宽公式：2303 twips → 2×(2303/20 − 26.75) ≈ 176.8pt；无制表位兜底 175。"""
        from earlyz.actions.equation_dsmt4 import _center_tab_cap_pt

        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        p = etree.fromstring(
            f"<w:p {ns}><w:pPr><w:tabs>"
            '<w:tab w:val="center" w:pos="2303"/>'
            '<w:tab w:val="right" w:pos="4606"/></w:tabs></w:pPr></w:p>')
        assert abs(_center_tab_cap_pt(p) - 176.8) < 0.2
        p2 = etree.fromstring(f"<w:p {ns}><w:pPr/></w:p>")
        assert _center_tab_cap_pt(p2) == 175.0


class TestEquationLeader:
    """2026-10-07 用户定案：公式—编号点线引导（set_equation_leader）。

    默认不加（模板口径），用户点名才由 agent 调用；只动公式段右制表位的
    leader 属性——TOC 等非公式段的右制表位绝不能碰。
    """

    _EQ_PARA = (
        "<w:p><w:pPr>"
        '<w:tabs><w:tab w:val="center" w:pos="2303"/>'
        '<w:tab w:val="right" w:pos="4606"/></w:tabs>'
        '<w:jc w:val="left"/></w:pPr>'
        "<w:r><w:tab/></w:r>"
        '<w:r><w:t xml:space="preserve">{body} </w:t></w:r>'
        "<w:r><w:tab/></w:r>"
        '<w:r><w:t xml:space="preserve">({num})</w:t></w:r>'
        "</w:p>")

    def _mk(self, tmp_path: Path) -> Path:
        p = tmp_path / "t.docx"
        toc = ("<w:p><w:pPr><w:tabs>"
               '<w:tab w:val="right" w:pos="4606"/></w:tabs></w:pPr>'
               '<w:r><w:t xml:space="preserve">第一章 绪论概况与背景说明</w:t></w:r>'
               "<w:r><w:tab/></w:r>"
               '<w:r><w:t xml:space="preserve">5</w:t></w:r></w:p>')
        plain = '<w:p><w:r><w:t xml:space="preserve">x = y^2</w:t></w:r></w:p>'
        body = (self._EQ_PARA.format(body="R_n = B log₂(1 + x)", num="1")
                + self._EQ_PARA.format(body="E = mc^2", num="2")
                + toc + plain)
        _mk_docx(p, ["placeholder"])
        tmp = p.with_suffix(".tmp.docx")
        with zipfile.ZipFile(p) as zin, \
                zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.namelist():
                data = zin.read(item)
                if item == "word/document.xml":
                    data = _DOC_TMPL.format(body=body).encode("utf-8")
                zout.writestr(item, data)
        tmp.replace(p)
        return p

    def _para_by_text(self, path: Path, needle: str):
        root = _doc_root(path)
        for q in root.iter(f"{W}p"):
            if needle in "".join(t.text or "" for t in q.iter(f"{W}t")):
                return q
        raise AssertionError(f"找不到段落：{needle}")

    def _leader_of_right_tab(self, para):
        tabs = para.find(f"{W}pPr/{W}tabs")
        right = [t for t in tabs if t.get(f"{W}val") == "right"]
        assert right, "右制表位不见了"
        return right[0].get(f"{W}leader")

    def test_dot_default_targets_only_equations(self, tmp_path):
        from earlyz.actions.equation_text import (set_equation_leader,
                                                  verify_equation_leader)

        p = self._mk(tmp_path)
        res = set_equation_leader(str(p), {"style": "dot"})
        assert res["changed"] is True and res["styled"] == 2, res
        assert res["skipped_no_right_tab"] == 1, res  # x = y^2 无右制表位
        # 公式段：右制表位 leader=dot；制表位结构不动
        f1 = self._para_by_text(p, "log₂")
        assert self._leader_of_right_tab(f1) == "dot"
        assert len(f1.find(f"{W}pPr/{W}tabs")) == 2
        # TOC 段：右制表位不许被碰
        toc = self._para_by_text(p, "第一章")
        assert self._leader_of_right_tab(toc) is None
        assert verify_equation_leader(str(p), {"style": "dot"}) is True

        # 幂等：再调一次 → changed=false
        res2 = set_equation_leader(str(p), {"style": "dot"})
        assert res2["changed"] is False and res2["unchanged"] == 2, res2

        # 去掉：leader 属性清除，dot 校验转 False
        res3 = set_equation_leader(str(p), {"style": "none"})
        assert res3["changed"] is True and res3["cleared"] == 2, res3
        assert self._leader_of_right_tab(self._para_by_text(p, "log₂")) is None
        assert verify_equation_leader(str(p), {"style": "none"}) is True
        assert verify_equation_leader(str(p), {"style": "dot"}) is False

    def test_style_required_and_match_filter(self, tmp_path):
        from earlyz.actions.equation_text import set_equation_leader

        p = self._mk(tmp_path)
        # style 必填：缺/非法 → 显式 error，不落盘
        res = set_equation_leader(str(p), {})
        assert res["changed"] is False and "style" in res.get("error", "")
        res = set_equation_leader(str(p), {"style": "dotted"})
        assert res["changed"] is False and "style" in res.get("error", "")

        # match_text 过滤：只点名单条公式（无右制表位的 x = y^2 同样被过滤）
        res = set_equation_leader(str(p),
                                  {"style": "dot", "match_text": "E = mc"})
        assert res["changed"] is True and res["styled"] == 1, res
        assert res["skipped_filtered"] == 2, res
        assert self._leader_of_right_tab(self._para_by_text(p, "E = mc")) == "dot"
        assert self._leader_of_right_tab(self._para_by_text(p, "log₂")) is None
class TestInlineConvert:
    """A5（2026-10-08）：行文内编号公式原位转对象（句内式命中形态）。"""

    _INLINE_PARA = "本地执行时延为 T_n^loc = C_n / f_n^loc。 (4)"
    _INLINE_CONV = {"match_text": "T_n^loc = C_n / f_n^loc",
                    "latex": r"T^{loc}_n = C_n / f^{loc}_n"}

    def test_preview_inline_mode_no_write(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, [self._INLINE_PARA, "第二段。"])
        res = convert_text_equations(str(p), {"conversions": [self._INLINE_CONV],
                                              "apply": False})
        row = res["conversions"][0]
        assert row["mode"] == "inline" and row["ok"] is True
        assert row["span"], "预览应带命中跨度片段"
        # 预览不得落盘（内容级：原文一字不动、零对象）
        root = _doc_root(p)
        assert _paras_text(root) == [self._INLINE_PARA, "第二段。"]
        assert len(list(root.iter(f"{W}object"))) == 0

    def test_apply_inline_converts_in_place_keeps_number(self, tmp_path):
        from earlyz.actions.equation_text import (convert_text_equations,
                                                  verify_convert_text_equations)

        p = tmp_path / "t.docx"
        _mk_docx(p, [self._INLINE_PARA, "第二段。"])
        res = convert_text_equations(str(p), {"conversions": [self._INLINE_CONV],
                                              "apply": True})
        row = res["conversions"][0]
        assert res["changed"] is True and row["applied"] is True
        assert row["mode"] == "inline"
        root = _doc_root(p)
        texts = _paras_text(root)
        # 句内原位：正文前缀保留、公式文本消失、句号与编号留在原位
        assert texts[0].startswith("本地执行时延为")
        assert "T_n^loc" not in texts[0]
        assert "。 (4)" in texts[0]
        assert texts[1] == "第二段。"
        assert len(list(root.iter(f"{W}object"))) == 1
        with zipfile.ZipFile(p) as z:
            assert sum(1 for n in z.namelist()
                       if n.startswith("word/embeddings/oleObject")) == 1
        assert verify_convert_text_equations(
            str(p), {"conversions": [self._INLINE_CONV], "apply": True}) is True

    def test_inline_multi_occurrence_rejected(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, ["由 A = B 可知 A = B 成立。"])
        res = convert_text_equations(str(p), {
            "conversions": [{"match_text": "A = B", "latex": "A = B"}],
            "apply": True})
        row = res["conversions"][0]
        assert row["applied"] is False and "2 次" in row["error"]
        assert res["changed"] is False

    def test_inline_split_runs_reported_not_broken(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, [["本地执行时延为 T_n^loc =", " C_n / f_n^loc。 (4)"]])
        before = _paras_text(_doc_root(p))
        res = convert_text_equations(str(p), {"conversions": [self._INLINE_CONV],
                                              "apply": True})
        row = res["conversions"][0]
        assert row["applied"] is False and row["error"]
        # 如实上报、文件文本零变化（对象未创建）
        root = _doc_root(p)
        assert _paras_text(root) == before
        assert len(list(root.iter(f"{W}object"))) == 0

    def test_not_found_reported(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, ["正文。"])
        res = convert_text_equations(str(p), {
            "conversions": [{"match_text": "X = Y", "latex": "X = Y"}],
            "apply": True})
        row = res["conversions"][0]
        assert row["applied"] is False and "未在文档中找到" in row["error"]

    def test_display_mode_still_classified(self, tmp_path):
        from earlyz.actions.equation_text import convert_text_equations

        p = tmp_path / "t.docx"
        _mk_docx(p, ["Rn = B log2(1 + x) (1)"])
        res = convert_text_equations(str(p), {
            "conversions": [{"match_text": "Rn = B log2(1 + x)",
                             "latex": r"R_n = B \log_2(1+x)"}],
            "apply": False})
        assert res["conversions"][0]["mode"] == "display"
