"""题注编号重排（A4）+ 图/表目录（A1）测试 —— M2，2026-10-08。

夹具 = 程序化生成的最小论文骨架 docx（目录标题 + 主目录条目 + 三章 + 题注，
含内嵌旧 SEQ 域的题注 / 正文引用段 / 无编号题注 / 章前题注等边界样本）。
"""
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from earlyz.actions import captions as cap
from earlyz.actions.catalog import AGENT_EXPOSED, build_catalog_registry

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
NS = f'xmlns:w="{W_NS}" xmlns:r="{R_NS}"'
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _caption_seq(text_head: str, seq_char: str, cached: str, tail: str) -> str:
    """题注段：字面前缀 + 内嵌旧 SEQ 域（Word 风格） + 尾文本。"""
    return (
        f'<w:p><w:r><w:t xml:space="preserve">{text_head}</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> SEQ {seq_char} \\* ARABIC </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>{cached}</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        f'<w:r><w:t xml:space="preserve">{tail}</w:t></w:r></w:p>'
    )


_TOC_ENTRY = (
    '<w:p><w:r><w:t xml:space="preserve">第1章 绪论</w:t></w:r>'
    '<w:r><w:tab/></w:r>'
    '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGEREF _Toc123456 \\h </w:instrText></w:r>'
    '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
    '<w:r><w:t>1</w:t></w:r>'
    '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
)


def _make_docx(path) -> None:
    body = (
        _p("目录")
        + _TOC_ENTRY
        # 章前题注（无章号上下文 → 豁免）
        + _p("图0.1 前置图")
        + _p("第1章 绪论")
        + _p("第2章 系统设计")
        + _p("图2.1 系统架构图")
        + _p("表2.1 数据表")
        + _p("第3章 系统测试")
        + _p("图2.2 用例图")          # 章号错误 → 3.1
        + _p("图3.2 测试图")          # 正确 → 不变
        + _caption_seq("表3", "表", "1", " 测试表")   # 内嵌旧域 → 3.1 + 域剥离
        + _p("图5-1为示意图，参见[1]。")               # 正文引用段（守卫不动）
        + _p("表 说明表")                              # 无编号题注 → skipped
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
          '<w:pgMar w:left="1800" w:right="1800"/></w:sectPr>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f'<w:styles {NS}>'
                   '<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style>'
                   '<w:style w:type="paragraph" w:styleId="TOC2"><w:name w:val="toc 2"/></w:style>'
                   "</w:styles>")


@pytest.fixture()
def docx(tmp_path):
    p = tmp_path / "paper.docx"
    _make_docx(p)
    return p


@pytest.fixture()
def no_word(monkeypatch):
    """禁用 Word 真机页码探测（单测环境无 Word）。"""
    def _boom(*a, **k):
        raise RuntimeError("no word in test")
    import earlyz.validation.renderers as r
    monkeypatch.setattr(r, "probe_bookmark_pages", _boom)
    return monkeypatch


def _read(p):
    return cap._read_part(p, "word/document.xml")


def _paragraphs(p):
    root = _read(p)
    return list(root.iter(f"{W}p"))


def _find_para(p, prefix):
    for para in _paragraphs(p):
        if cap._visible_txt(para).strip().startswith(prefix):
            return para
    return None


# ── 单元：判定原语 ─────────────────────────────────────────────

class TestPrimitives:
    def test_number_span(self):
        assert cap._number_span("图 2-1 系统图") == (2, 5)
        assert cap._number_span("表3.1 数据表") == (1, 4)
        assert cap._number_span("表 说明表") is None

    def test_kind_of(self):
        assert cap._kind_of("图6-1 登录页") == "figure"
        assert cap._kind_of("表7-3 测试表") == "table"

    def test_ref_guard(self):
        assert not cap._is_caption_para2("图6-1为护肤产品电商平台管理系统登录页面的实现效果，当管理员创建完账号后")
        assert cap._is_caption_para2("图6-1 登录页面")

    def test_cn_num(self):
        assert cap._cn_num("十二") == "12"
        assert cap._cn_num("十") == "10"
        assert cap._cn_num("二十一") == "21"
        assert cap._cn_num("三") == "3"


# ── A4：题注编号重排 ───────────────────────────────────────────

class TestRenumberCaptions:
    def test_preview_then_apply_then_idempotent(self, docx):
        r0 = cap.renumber_caption_numbers(docx, {})
        assert r0["changed"] is False and r0["applied"] is False
        assert r0["style_used"] == "dot"
        pairs = {(c["old"], c["new"]) for c in r0["changes"]}
        assert pairs == {("2.2", "3.1"), ("31", "3.1")}
        skips = [s["reason"] for s in r0["skipped"]]
        assert any("章前" in s for s in skips)
        # 题注判定收紧：无编号的「表 说明表」不算题注，不进入任何清单
        assert all("说明" not in c["caption"] for c in r0["changes"])
        assert all("说明" not in s["text"] for s in r0["skipped"])

        r1 = cap.renumber_caption_numbers(docx, {"apply": True})
        assert r1["changed"] is True and r1["verified"] is True
        assert len(r1["changes"]) == 2 and not r1["failed"]

        r2 = cap.renumber_caption_numbers(docx, {"apply": True})
        assert r2["changed"] is False

    def test_chapter_switch_and_field_strip(self, docx):
        cap.renumber_caption_numbers(docx, {"apply": True})
        assert _find_para(docx, "图3.1 用例图") is not None
        t = _find_para(docx, "表3.1 测试表")
        assert t is not None
        # 内嵌旧 SEQ 域被整体剥离（防 F9 重算出第二个数字）
        assert "fldChar" not in etree.tostring(t).decode()
        # 正文引用段一字不动
        assert _find_para(docx, "图5-1为示意图") is not None

    def test_no_chapter_headings(self, tmp_path):
        p = tmp_path / "noch.docx"
        body = _p("图1.1 无章图") + "<w:sectPr/>"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("[Content_Types].xml",
                       f'<?xml version="1.0"?><Types xmlns="{CT}">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                       'officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr("_rels/.rels",
                       f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                       '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr("word/document.xml",
                       f'<?xml version="1.0"?><w:document {NS}><w:body>{body}</w:body></w:document>')
        r = cap.renumber_caption_numbers(p, {"apply": True})
        assert r["changed"] is False and r["reason"] == "no_chapter_headings"

    def test_kinds_filter(self, docx):
        r = cap.renumber_caption_numbers(docx, {"kinds": "figure"})
        assert all(c["kind"] == "figure" for c in r["changes"])
        assert len(r["changes"]) == 1  # 只有图2.2→3.1


# ── A1：图/表目录 ─────────────────────────────────────────────

class TestGenerateCaptionToc:
    def test_preview(self, docx):
        r = cap.generate_caption_toc(docx, {})
        assert r["changed"] is False
        assert r["totals"] == {"figure": 4, "table": 2}

    def test_create_zones_and_literalize(self, docx, no_word):
        r = cap.generate_caption_toc(docx, {"apply": True})
        assert r["changed"] is True and r["verified"] is True
        info = {z["kind"]: z for z in r["zones"]}
        assert info["figure"]["entries"] == 4 and info["table"]["entries"] == 2
        assert info["table"]["literalized"] == 1  # 表3 段的旧域被字面化
        assert r["page_sync"]["source"] == "deferred"

        # 区内容：标题 + 条目（PAGEREF → _Tof 书签）
        titles = [cap._visible_txt(p).strip() for p in _paragraphs(docx)]
        assert titles.count("图目录") == 1 and titles.count("表目录") == 1
        root = _read(docx)
        body = root.find(f"{W}body")
        children = list(body)
        zf = cap._zone_bounds(body, "figure")
        assert zf is not None
        first_entry = children[zf[0] + 1]
        assert "PAGEREF _TofF0001" in cap._instr_text(first_entry)
        assert '\\c "图"' in cap._instr_text(first_entry)
        # 可见 SEQ 域链 = 0（旧域全部字面化），隐藏链 = 题注数
        names = cap._bookmark_names(root)
        assert {"_TofF0001", "_TofF0002", "_TofT0001", "_TofT0002"} <= names
        # 图目录区落在首章之前
        assert zf[0] < cap._first_chapter_idx(body)

    def test_rebuild_idempotent(self, docx, no_word):
        cap.generate_caption_toc(docx, {"apply": True})
        r2 = cap.generate_caption_toc(docx, {"apply": True})
        assert r2["changed"] is True
        assert all(z["rebuilt"] for z in r2["zones"])
        titles = [cap._visible_txt(p).strip() for p in _paragraphs(docx)]
        assert titles.count("图目录") == 1  # 不堆叠
        assert cap.verify_caption_toc(docx, {"apply": True}) is True

    def test_kinds_filter_and_heading_override(self, docx, no_word):
        cap.generate_caption_toc(
            docx, {"kinds": "table", "heading_texts": {"table": "表格清单"},
                   "apply": True})
        titles = [cap._visible_txt(p).strip() for p in _paragraphs(docx)]
        assert "图目录" not in titles and "表格清单" in titles

    def test_no_captions(self, tmp_path):
        p = tmp_path / "empty.docx"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("[Content_Types].xml",
                       f'<?xml version="1.0"?><Types xmlns="{CT}">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                       'officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr("_rels/.rels",
                       f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                       '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr("word/document.xml",
                       f'<?xml version="1.0"?><w:document {NS}><w:body>{_p("正文")}'
                       "<w:sectPr/></w:body></w:document>")
        r = cap.generate_caption_toc(p, {"apply": True})
        assert r["changed"] is False and r["reason"] == "no_captions"
        assert "未发现题注" in r["message"]

    def test_page_sync_from_fake_probe(self, docx, monkeypatch):
        import earlyz.validation.renderers as r
        monkeypatch.setattr(r, "probe_bookmark_pages", lambda *a, **k: {
            "bookmarks": {"_Toc123456": 2, "_TofF0001": 3, "_TofT0001": 4},
            "pages": 10, "toc_bookmarks": {},
        })
        res = cap.generate_caption_toc(docx, {"apply": True})
        assert res["page_sync"]["source"] == "word"
        assert res["page_sync"]["updated"] == 3
        # 2026-10-17：页码偏移只在文档真的重排页码（pgNumType/@start）时才减；
        # 连续编号 → offset=0 → 条目页码=物理页（图 3 / 表 4）
        body = _read(docx).find(f"{W}body")
        children = list(body)
        zf = cap._zone_bounds(body, "figure")
        zt = cap._zone_bounds(body, "table")
        fig_entry = cap._visible_txt(children[zf[0] + 1])
        tbl_entry = cap._visible_txt(children[zt[0] + 1])
        assert fig_entry.rstrip().endswith("3")
        assert tbl_entry.rstrip().endswith("4")


# ── 接线 ──────────────────────────────────────────────────────

class TestWiring:
    def test_registry_and_exposure(self):
        assert "renumber_caption_numbers" in AGENT_EXPOSED
        assert "generate_caption_toc" in AGENT_EXPOSED
        reg = build_catalog_registry()
        for name in ("renumber_caption_numbers", "generate_caption_toc"):
            spec = reg.get(name)
            assert spec is not None and spec.exposed_to_agent

    def test_empty_params_rejected(self):
        from earlyz.tools.suggest_fixes import _validate_action
        reg = build_catalog_registry()
        for name in ("renumber_caption_numbers", "generate_caption_toc"):
            issue, reason, hint = _validate_action(reg, {"action": name, "params": {}})
            assert issue == "rejected" and reason == "missing_params"
            assert "apply" in (hint or "")
            # 带 apply 参数 → 放行
            issue2, _, _ = _validate_action(
                reg, {"action": name, "params": {"apply": False}})
            assert issue2 == ""

    def test_suggest_layer_end_to_end(self, docx, no_word):
        """对话修正链路：apply_suggested_fixes → 工作副本语义（原文件不动）。"""
        from earlyz.tools.suggest_fixes import execute_suggested_fixes
        reg = build_catalog_registry()
        out = execute_suggested_fixes(docx, [
            {"action": "renumber_caption_numbers", "params": {"apply": True}},
            {"action": "generate_caption_toc", "params": {"apply": True}},
        ], reg)
        assert out["rejected"] == []
        assert all(a["status"] == "ok" for a in out["applied"])
        assert out["changed"] is True
        copy = Path(out["result_path"])
        # 2026-10-08 二轮命名：去 -suggest- 中缀、尾挂紧凑戳（用户报「文件名太长」）
        assert copy.exists() and copy.name.startswith("paper-")
        assert "-suggest-" not in copy.name, copy.name
        # 原文件未动（旧编号仍在）；工作副本上重排成果落地
        assert _find_para(docx, "图2.2 用例图") is not None
        assert _find_para(copy, "图3.1 用例图") is not None


# ── noBreakHyphen 题注（不换行连字符，无 w:t 文本）──────────────
# 2026-10-07 张小明样本回归：「表5-1」的短横线常是 <w:noBreakHyphen/>，
# 漏读会把 5-1 读成 51 → 误报「格式不一致」。修复=提取/坐标统一按 "-" 计数。


def _write_docx(path, body: str) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0"?><w:document {NS}><w:body>{body}</w:body></w:document>')


def _c_nbh_solo(kind: str, chap: str, cached: str, tail: str) -> str:
    """NBH 独立 run + SEQ 域（真样本 p#430「表5-1」形态）。"""
    return (
        f'<w:p><w:r><w:t>{kind}</w:t></w:r>'
        f'<w:r><w:t>{chap}</w:t></w:r>'
        '<w:r><w:noBreakHyphen/></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> SEQ {kind} \\* ARABIC </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>{cached}</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        f'<w:r><w:t xml:space="preserve">{tail}</w:t></w:r></w:p>'
    )


def _c_nbh_inline(kind: str, chap: str, num: str, tail: str) -> str:
    """NBH 与后续数字同 run（真样本 p#510/p#1487 形态）。"""
    return (
        f'<w:p><w:r><w:t>{kind}</w:t></w:r>'
        f'<w:r><w:t>{chap}</w:t></w:r>'
        f'<w:r><w:noBreakHyphen/><w:t xml:space="preserve">{num}</w:t></w:r>'
        f'<w:r><w:t xml:space="preserve">{tail}</w:t></w:r></w:p>'
    )


class TestNoBreakHyphenCaptions:
    def test_nbh_reads_as_hyphen(self):
        root = etree.fromstring(
            f'<w:p {NS}><w:r><w:noBreakHyphen/><w:t xml:space="preserve">3 </w:t></w:r></w:p>')
        assert cap._visible_txt(root) == "-3 "
        assert cap._run_char_len(root[0]) == 3
        assert cap._number_span("表5-1 x") == (1, 4)
        assert cap._number_span("表5\u20111 x") == (1, 4)   # U+2011 字面非断连字符

    def test_nbh_captions_not_flagged(self, tmp_path):
        p = tmp_path / "nbh_ok.docx"
        _write_docx(p, (
            _p("第5章 系统实现")
            + _c_nbh_solo("表", "5", "1", " 品牌表（brands）")
            + _c_nbh_inline("表", "5", "2 ", "类目表（categories）")
            + _p("第7章 系统测试")
            + _c_nbh_inline("表", "7", "1 商品管理模块功能测试表", "")
            + "<w:sectPr/>"
        ))
        r0 = cap.renumber_caption_numbers(p, {})
        assert r0["changed"] is False and r0["captions"] == 3
        assert r0["changes"] == [] and r0["style_used"] == "dash"
        texts = [cap._visible_txt(par).strip() for par in _paragraphs(p)]
        assert "表5-1 品牌表（brands）" in texts
        assert "表5-2 类目表（categories）" in texts
        assert "表7-1 商品管理模块功能测试表" in texts

    def test_nbh_renumber_apply_strips_nbh_and_idempotent(self, tmp_path):
        p = tmp_path / "nbh_fix.docx"
        _write_docx(p, (
            _p("第5章 系统实现")
            + _c_nbh_solo("表", "5", "1", " 品牌表")
            + _c_nbh_inline("表", "5", "2 ", "类目表")
            + _c_nbh_solo("表", "5", "9", " 越界表")
            + "<w:sectPr/>"
        ))
        r0 = cap.renumber_caption_numbers(p, {})
        assert [(c["old"], c["new"]) for c in r0["changes"]] == [("5-9", "5-3")]
        r1 = cap.renumber_caption_numbers(p, {"apply": True})
        assert r1["changed"] is True and r1["verified"] is True and not r1["failed"]
        texts = [cap._visible_txt(par).strip() for par in _paragraphs(p)]
        assert "表5-3 越界表" in texts
        fixed = _find_para(p, "表5-3 越界表")
        xml = etree.tostring(fixed).decode()
        assert "noBreakHyphen" not in xml and "fldChar" not in xml   # NBH/域壳随编号移除
        # 合规项未被触碰（NBH 原样保留）
        assert "noBreakHyphen" in etree.tostring(
            _find_para(p, "表5-1 品牌表")).decode()
        r2 = cap.renumber_caption_numbers(p, {"apply": True})
        assert r2["changed"] is False

    def test_u2011_literal_normalized(self, tmp_path):
        p = tmp_path / "u2011.docx"
        _write_docx(p, (
            _p("第5章 系统实现")
            + _p("表5\u20111 字面非断表")
            + "<w:sectPr/>"
        ))
        r0 = cap.renumber_caption_numbers(p, {})
        assert [(c["old"], c["new"]) for c in r0["changes"]] == [("5\u20111", "5-1")]
        cap.renumber_caption_numbers(p, {"apply": True})
        assert _find_para(p, "表5-1 字面非断表") is not None
