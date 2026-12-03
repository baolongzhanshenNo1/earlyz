"""格式检测报告（M1）测试：解析器 / 标点归一 / 页码字号 / 引用核查 / 修复流。

夹具 = 程序化生成的最小「维普风格」批注 docx（comments.xml + 评论范围 + 页脚
PAGE 域），不依赖外部样本。
"""
import zipfile

import pytest

from earlyz.actions import report_fixes as rf
from earlyz.reports import detect_format_report, parse_format_report
from earlyz.reports.checks import check_reference_citations
from earlyz.reports.remediate import MODE_AUTO, MODE_CHECK, plan
from earlyz.tools.report_tools import fix_format_report_issues, read_format_report

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
NS = f'xmlns:w="{W_NS}" xmlns:r="{R_NS}"'
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"

_SUMMARY = ("检测结果：检测模板：《测试大学 学位论文模板》检测错误数：2，"
            "万字差错率：1.50严重错误：0，一般错误：2，提醒：1")
_ISSUE_FOOTER = "页面设置-页码问题-字号问题：小四，规范：五号"
_ISSUE_PUNCT = ("正文文本内容-提醒-标点符号问题：使用了半角英文标点符号“,(英文)”，"
                "规范：应使用全角中文标点符号“，(中文)”")
_ISSUE_CITE = ("参考文献内容-文后引用问题：未找到该引用序号，"
               "规范：正文内的引用标记（如 [1]）需以上标形式标注")


def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _make_report_docx(path) -> None:
    """最小批注版 docx：正文（含中文括号/代码行/参考文献区/英文摘要区）+ 页脚 + 3 条批注。"""
    body = (
        # ① 正文：中文括号(示例) + 公式引用(4.1) + 引用标记 [1]
        '<w:p>'
        '<w:commentRangeStart w:id="1"/>'
        '<w:r><w:t>这是正文，含中文括号(示例)与公式(4.1)引用[1]。</w:t></w:r>'
        '<w:commentRangeEnd w:id="1"/>'
        '<w:r><w:commentReference w:id="1"/></w:r>'
        '</w:p>'
        # ② 类代码段：不得被标点动作触碰
        + _p('@AuditLog(module = "赛事管理", action = "更新状态") public void update()')
        # ③ 英文语境 / SQL 类型：保守保留
        + _p('英文语境保持 (Design) 与 (OpenAI) 展示不动。')
        + _p('列类型 VARCHAR(50) 说明（数据库定义表单元格）。')
        # ④ 参考文献区（保护区）
        + _p('参考文献')
        + _p('[1] 某某. 测试文献[J]. 测试期刊, 2024, 1(1): 1-9.')
        # ⑤ 附录（结束参考文献区）
        + _p('附  录')
        + _p('附录A 测试。')
    )
    comments = (
        f'<w:comments {NS}>'
        f'<w:comment w:id="0" w:author="检测平台" w:initials="VP"><w:p><w:r><w:t>{_SUMMARY}</w:t></w:r></w:p></w:comment>'
        f'<w:comment w:id="1" w:author="检测平台" w:initials="VP"><w:p><w:r><w:t>{_ISSUE_FOOTER}</w:t></w:r></w:p></w:comment>'
        f'<w:comment w:id="2" w:author="检测平台" w:initials="VP"><w:p><w:r><w:t>{_ISSUE_PUNCT}</w:t></w:r></w:p></w:comment>'
        f'<w:comment w:id="3" w:author="检测平台" w:initials="VP"><w:p><w:r><w:t>{_ISSUE_CITE}</w:t></w:r></w:p></w:comment>'
        f'</w:comments>'
    )
    # 页脚：PAGE 域段，某 run 小四（sz=24）
    footer = (
        f'<w:ftr {NS}><w:p>'
        '<w:r><w:t xml:space="preserve">第 </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:rPr><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr><w:t>1</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '</w:p></w:ftr>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.comments+xml"/>'
                   '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.footer+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId201" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/footer" Target="footer1.xml"/>'
                   '<Relationship Id="rId301" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/comments" Target="comments.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}"
                   '<w:sectPr><w:footerReference w:type="default" r:id="rId201"/></w:sectPr>'
                   "</w:body></w:document>")
        z.writestr("word/comments.xml", f'<?xml version="1.0"?>{comments}')
        z.writestr("word/footer1.xml", f'<?xml version="1.0"?>{footer}')


@pytest.fixture()
def report_docx(tmp_path):
    p = tmp_path / "report.docx"
    _make_report_docx(p)
    return p


# ── 解析器 ──────────────────────────────────────────────────

def test_detect_and_parse(report_docx):
    sig = detect_format_report(report_docx)
    assert sig and sig["platform"] == "vpcs"
    assert sig["issue_comment_count"] == 3
    rep = parse_format_report(report_docx)
    assert rep["template_name"] == "测试大学 学位论文模板"
    assert rep["summary"]["error_count"] == 2
    assert rep["summary"]["normal"] == 2 and rep["summary"]["reminder"] == 1
    assert len(rep["issues"]) == 3
    it1, it2, it3 = rep["issues"]
    assert (it1["group"], it1["sub"], it1["name"]) == ("页面设置", "页码问题", "字号问题")
    assert it1["current"] == "小四" and it1["standard"] == "五号"
    assert it2["severity"] == "提醒"
    assert it3["current"] == "未找到该引用序号"
    assert "这是正文" in rep["issues"][0]["anchor"]
    assert rep["parse_warnings"] == []


def test_detect_negative(tmp_path):
    p = tmp_path / "plain.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {NS}><w:body/></w:document>')
    assert detect_format_report(p) is None


# ── 标点归一动作用例 ─────────────────────────────────────────

def test_punctuation_scan_and_convert(report_docx):
    scan = rf.scan_cjk_punctuation(report_docx)
    kinds = [c["kind"] for c in scan["convertible"]]
    # (示例)=中文括号；(4.1)=公式引用
    assert kinds.count("paren_cn") == 1 and kinds.count("formula_ref") == 1
    # 代码段与参考文献区被跳过
    assert scan["zone_skips"].get("code", 0) >= 1
    assert scan["zone_skips"].get("refs", 0) >= 1
    # 保守保留：英文语境括号不入转换
    kept_samples = " ".join(k["sample"] for k in scan["kept"])
    assert "(Design)" in kept_samples

    out = rf.normalize_cjk_punctuation(report_docx, {})
    assert out["changed"] == 2
    # 幂等 + 复查
    assert rf.normalize_cjk_punctuation(report_docx, {})["changed"] == 0
    assert rf.verify_normalize_cjk_punctuation(report_docx, {}) is True
    # 代码段原文未动
    with zipfile.ZipFile(report_docx) as z:
        doc = z.read("word/document.xml").decode("utf-8")
    assert '@AuditLog(module = "赛事管理", action = "更新状态")' in doc
    assert "（示例）" in doc and "（4.1）" in doc


# ── 页脚页码字号 ─────────────────────────────────────────────

def test_footer_font_fix(report_docx):
    sizes = rf.footer_page_number_sizes(report_docx)
    assert sizes and sizes[0]["part"] == "word/footer1.xml"
    out = rf.set_footer_page_number_font(report_docx, {"cn_size": "五号"})
    assert out["half_points"] == 21 and out["changed"] == 1
    assert rf.verify_footer_page_number_font(report_docx, {"cn_size": "五号"}) is True
    after = rf.footer_page_number_sizes(report_docx)
    assert after[0]["sizes"] == [21] * 6


def test_footer_font_empty_params_rejected(report_docx):
    with pytest.raises(ValueError):
        rf.set_footer_page_number_font(report_docx, {})
    with pytest.raises(ValueError):
        rf.set_footer_page_number_font(report_docx, {"cn_size": "字号X"})


# ── 引用核查 ─────────────────────────────────────────────────

def test_citation_check(report_docx):
    res = check_reference_citations(report_docx)
    assert res["markers_total"] == 1
    assert res["not_superscript_total"] == 1  # [1] 未上标
    assert res["ref_entries"] == 1
    assert res["cited_count"] == 1
    assert res["over_total"] == 0


# ── 处置计划 + 修复流 ────────────────────────────────────────

def test_plan_and_fix_flow(report_docx, tmp_path):
    rep = parse_format_report(report_docx)
    planned = plan(rep, report_docx, with_preview=True)
    modes = {i["id"]: i["capability"]["mode"] for i in planned["issues"]}
    assert modes[1] == MODE_AUTO and modes[2] == MODE_AUTO and modes[3] == MODE_CHECK
    assert planned["issues"][0]["capability"]["params"] == {"cn_size": "五号"}

    out = read_format_report(report_docx)
    assert out["report"]["auto_fixable_ids"] == [1, 2]

    fix = fix_format_report_issues(report_docx, report_docx)
    assert fix["failed"] == 0
    assert fix["fixed"] == 2 and fix["reported_only"] == 1
    statuses = {r["id"]: r["status"] for r in fix["rows"]}
    assert statuses == {1: "fixed", 2: "fixed", 3: "reported_only"}
    # 产物：标点已归一 + 页脚字号 21
    from pathlib import Path
    result = Path(fix["result_path"])
    assert result.exists()
    assert rf.verify_normalize_cjk_punctuation(result, {}) is True
    assert rf.verify_footer_page_number_font(result, {"cn_size": "五号"}) is True
    # 原文件不动（页脚仍是 24 / 未归一）
    assert rf.verify_footer_page_number_font(report_docx, {"cn_size": "五号"}) is False
    assert len(rf.scan_cjk_punctuation(report_docx)["convertible"]) == 2


# ── export_pdf 参数面 ────────────────────────────────────────

def test_export_pdf_missing_file(tmp_path):
    from earlyz.tools.export_pdf import export_pdf
    with pytest.raises(FileNotFoundError):
        export_pdf(tmp_path / "nope.docx", tmp_path)


def test_punctuation_seq_no(tmp_path):
    """中文语境数字括号（内联序号 (1)(2)(3)）→ 全角（2026-10-08「序号没处理」修复）。"""
    p = tmp_path / "seqno.docx"
    doc = (f'<?xml version="1.0"?><w:document {NS}><w:body>'
           + _p('本文主要工作包括：(1) 建立模型；(2) 提出方法；(3) 验证有效性。')
           + _p('英文行 (1) stays and O(1) 复杂度与 max(1, 2) 不动。')
           + '</w:body></w:document>')
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc)
    scan = rf.scan_cjk_punctuation(p)
    kinds = [c["kind"] for c in scan["convertible"]]
    assert kinds.count("seq_no") == 3, scan["convertible"]
    out = rf.normalize_cjk_punctuation(p, {})
    assert out["changed"] == 3, out["changes"]
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    assert "（1）" in xml and "（2）" in xml and "（3）" in xml
    assert "(1) stays" in xml      # 英文语境（空格邻接）不动
    assert "O(1)" in xml and "max(1, 2)" in xml
    assert rf.verify_normalize_cjk_punctuation(p, {}) is True
