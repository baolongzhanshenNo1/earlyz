"""§22.5 P2 建议层执行链路（apply_suggested_fixes）测试。"""

from pathlib import Path

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt

from earlyz.actions.catalog import build_catalog_registry
from earlyz.tools.suggest_fixes import execute_suggested_fixes


@pytest.fixture(scope="module")
def registry():
    reg = build_catalog_registry()
    assert reg.consistency_report().consistent
    return reg


def _toc_doc(path: Path, page_num: str = "2", toc1_text: str = "第1章 绪论") -> Document:
    """含目录条目（hyperlink + PAGEREF 域, result 数字未加粗）的测试文档。"""
    doc = Document()
    doc.add_paragraph("正文占位")
    # 目录条目段：hyperlink 文字 + PAGEREF 域（begin/instr/separate/result/end）
    # TOC1 章标题条目与 TOC2 节标题条目（各自单根，parse_xml 要求）
    xml_toc1 = f"""<w:p {nsdecls('w')}>
      <w:pPr><w:pStyle w:val="TOC1"/></w:pPr>
      <w:hyperlink w:anchor="_Toc1">
        <w:r><w:t>{toc1_text}</w:t></w:r>
      </w:hyperlink>
      <w:r><w:fldChar w:fldCharType="begin"/></w:r>
      <w:r><w:instrText xml:space="preserve"> PAGEREF _Toc1 \\h </w:instrText></w:r>
      <w:r><w:fldChar w:fldCharType="separate"/></w:r>
      <w:r><w:t>{page_num}</w:t></w:r>
      <w:r><w:fldChar w:fldCharType="end"/></w:r>
    </w:p>"""
    xml_toc2 = f"""<w:p {nsdecls('w')}>
      <w:pPr><w:pStyle w:val="TOC2"/></w:pPr>
      <w:hyperlink w:anchor="_Toc2">
        <w:r><w:t>1.1 研究背景</w:t></w:r>
      </w:hyperlink>
      <w:r><w:fldChar w:fldCharType="begin"/></w:r>
      <w:r><w:instrText xml:space="preserve"> PAGEREF _Toc2 \\h </w:instrText></w:r>
      <w:r><w:fldChar w:fldCharType="separate"/></w:r>
      <w:r><w:t>1</w:t></w:r>
      <w:r><w:fldChar w:fldCharType="end"/></w:r>
    </w:p>"""
    doc.element.body.append(parse_xml(xml_toc1))
    doc.element.body.append(parse_xml(xml_toc2))
    doc.save(str(path))
    return doc


def _read_doc(docx_path: Path) -> str:
    import zipfile
    with zipfile.ZipFile(docx_path) as z:
        return z.read("word/document.xml").decode("utf-8")


# ── bold_toc_page_numbers（新 R1 action） ───────────────────────

def test_bold_toc_page_numbers_applies_bold(tmp_path):
    docx = tmp_path / "t.docx"
    _toc_doc(docx)
    from earlyz.actions.new_actions_suggest import bold_toc_page_numbers
    r = bold_toc_page_numbers(docx, {})
    assert r["page_numbers_bolded"] == 1  # 只加粗 TOC1（章级），TOC2 节级不加
    xml = _read_doc(docx)
    # result 数字 run 带 b（w:b 元素）——TOC1 的 result（第1章 绪论条目）
    assert "<w:b" in xml and "w:val=\"1\"" in xml
    # TOC2 节条目（1.1 研究背景）的 result **不加粗**（2026-08-26 用户纠错）
    assert "<w:t>1.1 研究背景</w:t></w:r></w:hyperlink><w:r><w:fldChar" in xml.replace(" ", "").replace("\n", "") or "TOC2" in xml
    # 精确验证：TOC2 段落里没有 w:b
    import re
    parts = xml.split('<w:pStyle w:val="TOC2"/>')
    assert len(parts) == 2
    toc2_seg = parts[1].split("</w:p>")[0]
    assert "<w:b" not in toc2_seg


def test_bold_toc_page_numbers_idempotent(tmp_path):
    docx = tmp_path / "t.docx"
    _toc_doc(docx)
    from earlyz.actions.new_actions_suggest import bold_toc_page_numbers
    bold_toc_page_numbers(docx, {})
    r2 = bold_toc_page_numbers(docx, {})
    assert r2["page_numbers_bolded"] == 0  # 已有 bold 跳过


def test_verify_toc_page_numbers(tmp_path):
    from earlyz.actions.new_actions_suggest import (
        bold_toc_page_numbers, verify_toc_page_numbers,
    )
    docx = tmp_path / "t.docx"
    _toc_doc(docx)
    assert not verify_toc_page_numbers(docx, {})  # 加粗前 false
    bold_toc_page_numbers(docx, {})
    assert verify_toc_page_numbers(docx, {})      # 加粗后 true


# ── execute_suggested_fixes（工具核心，工作副本语义） ────────────

def test_suggest_fixes_r1_auto_executes(tmp_path, registry):
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    before = docx.read_bytes()
    res = execute_suggested_fixes(docx, [{
        "action": "set_paragraph_format",
        "params": {"selector": {"semantic_role": "body"},
                   "properties": {"font_size_pt": 14.0}},
    }], registry)
    assert res["applied"][0]["status"] == "ok"
    assert res["pending_confirm"] == [] and res["rejected"] == []
    # 工作副本语义：原文件字节未变，result_path 存在且是副本
    assert docx.read_bytes() == before
    assert res.get("result_path")
    assert Path(res["result_path"]) != docx
    assert Path(res["result_path"]).exists()


def test_suggest_fixes_original_untouched_when_locked(tmp_path, registry):
    """原文件被占用（Word 锁定场景模拟：刻意不写原文件）也应成功——只读副本。"""
    import os
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    os.chmod(docx, 0o444)  # 只读=模拟锁定（写入必失败）
    try:
        res = execute_suggested_fixes(docx, [{
            "action": "set_paragraph_format",
            "params": {"selector": {"semantic_role": "body"},
                       "properties": {"font_size_pt": 16.0}},
        }], registry)
        assert res["applied"][0]["status"] == "ok"
        assert res.get("result_path")
        # 副本上修改生效（字号 16pt → rFonts sz=32）
        import zipfile
        with zipfile.ZipFile(res["result_path"]) as z:
            assert "w:sz w:val=\"32\"" in z.read("word/document.xml").decode("utf-8")
    finally:
        os.chmod(docx, 0o644)


def test_suggest_fixes_r3_pending_then_confirm(tmp_path, registry):
    docx = tmp_path / "d.docx"
    _toc_doc(docx)
    actions = [{
        "action": "clean_heading_text",
        "params": {"para_index": 1, "text_snippet": "第1章绪论"},
    }]
    # 显式 confirm_all=False：保留确认分级（机制保留，默认已改 True）
    res = execute_suggested_fixes(docx, actions, registry, confirm_all=False)
    assert len(res["pending_confirm"]) == 1
    assert res["pending_confirm"][0]["action"] == "clean_heading_text"
    assert res["applied"] == []
    # 默认（用户明确指令即授权，2026-08-25 拍板）：R3 直接执行
    res2 = execute_suggested_fixes(docx, actions, registry)
    assert res2["applied"][0]["status"] == "ok"
    assert res2["pending_confirm"] == []


def test_clean_heading_text_snippet_only(tmp_path, registry):
    """§21.5 兼容：无 para_index 只有 text_snippet（建议层实测 KeyError 修复）→ 双空格压缩。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("第1章  绪论 研究背景")
    doc.save(str(docx))
    registry.handler("clean_heading_text")(docx, {"text_snippet": "第1章绪论"})
    from docx import Document as D2
    d = D2(str(docx))
    txt = d.paragraphs[0].text
    assert "第1章  绪论" not in txt.replace("\t", "")  # 双空格消失
    assert "第1章 绪论" in txt or "第1章绪论" in txt


def test_clean_heading_text_snippet_with_spaces(tmp_path, registry):
    """2026-08-26 真机：LLM 从 inspect 抄 snippet 带空格（「第1章  绪论」）——
    _snip_match 未归一化 → 不匹配 → clean 空转假成功。修复后带空格 snippet 也命中。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("第1章  绪论 研究背景")
    doc.save(str(docx))
    registry.handler("clean_heading_text")(docx, {"text_snippet": "第1章  绪论"})
    from docx import Document as D2
    d = D2(str(docx))
    assert "第1章  绪论" not in d.paragraphs[0].text.replace("\t", "")


def test_clean_heading_text_snippet_all_matches(tmp_path, registry):
    """2026-08-26 真机：用户指令=全文语义——snippet 命中**所有**匹配段
    （目录条目+正文标题都应修正，此前只处理第一个=正文漏修）。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("第1章  绪论1")   # 目录条目（模拟）
    doc.add_paragraph("第1章  绪论")    # 正文标题（模拟）
    doc.save(str(docx))
    registry.handler("clean_heading_text")(docx, {"text_snippet": "第1章绪论"})
    from docx import Document as D2
    d = D2(str(docx))
    texts = [p.text for p in d.paragraphs]
    assert all("第1章  绪论" not in t.replace("\t", "") for t in texts)  # 两段都修


def test_bold_toc_page_numbers_roman_bold(tmp_path):
    """2026-08-26 用户拍板：致  谢/摘  要/ABSTRACT 是章标题——罗马页码（I/II/III）
    同样加粗（isdigit 过滤移除：TOC1 条目非空 result 即加粗）。"""
    docx = tmp_path / "d.docx"
    _toc_doc(docx, page_num="I")
    from earlyz.actions.new_actions_suggest import bold_toc_page_numbers
    r = bold_toc_page_numbers(docx, {})
    assert r.get("page_numbers_bolded") == 1  # 罗马 I 已加粗
    import zipfile
    assert "<w:b w:val=\"1\"/>" in zipfile.ZipFile(docx).read("word/document.xml").decode("utf-8")


def test_clean_heading_text_preserves_toc_entry(tmp_path, registry):
    """2026-08-26 真机事故 tx_62650de733f4：clean 在目录条目（TOC1）上拆了
    hyperlink、删了 PAGEREF 域——「第1章 绪论」被正文化+页码被删。
    修复：目录条目只压缩空格，hyperlink/页码域/制表符全保留。"""
    docx = tmp_path / "d.docx"
    _toc_doc(docx, toc1_text="第1章  绪论")
    registry.handler("clean_heading_text")(docx, {"text_snippet": "第1章绪论"})
    import zipfile
    xml = zipfile.ZipFile(docx).read("word/document.xml").decode("utf-8")
    assert "<w:hyperlink" in xml           # hyperlink 保留（未被拆）
    assert "PAGEREF" in xml                # 页码域保留（未被删）
    assert 'w:val="TOC1"' in xml           # 目录样式保留
    assert "第1章  绪论" not in xml         # 双空格已压缩
    assert "第1章 绪论" in xml              # 单空格


def test_normalize_cjk_spacing_keeps_single_space(tmp_path, registry):
    """2026-08-25 语义修正：CJK-CJK 单空格保留（「第1章 绪论」），双空格压缩为单。"""
    import zipfile
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("第1章  绪论 与 1.1 研究背景 AAA 和 BBB")
    doc.save(str(docx))
    registry.handler("normalize_cjk_spacing")(docx, {})
    with zipfile.ZipFile(docx) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    assert "第1章 " in xml  # CJK-CJK 单空格保留
    assert "第1章  绪论" not in xml  # 双空格已压缩
    assert "1.1 研究背景" in xml  # 数字-中文单空格保留
    assert "AAA 和" not in xml  # 拉丁字母-中文边界空格清除（动作本职）


def test_suggest_fixes_naked_para_index_rejected(tmp_path, registry):
    docx = tmp_path / "d.docx"
    _toc_doc(docx)
    res = execute_suggested_fixes(docx, [{
        "action": "set_paragraph_format",
        "params": {"para_index": 0, "properties": {"bold": True}},
    }], registry)
    assert res["rejected"] and res["rejected"][0]["reason"] == "naked_para_index"


def test_suggest_fixes_clean_without_selector_rejected(tmp_path, registry):
    """2026-08-26 真机实证：LLM 传空 params 的 clean_heading_text 被 handler
    静默跳过（假成功）——校验层拦截为 rejected（missing_params，参数表统一治理）。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("第1章  绪论 内容")
    doc.save(str(docx))
    res = execute_suggested_fixes(docx, [{"action": "clean_heading_text", "params": {}}],
                                  registry)
    assert res["applied"] == []
    assert res["rejected"][0]["reason"] == "missing_params"


def test_suggest_fixes_required_params_rejected(tmp_path, registry):
    """2026-08-26 Action 自查：需参数 action 空参 → rejected（不静默假成功）。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    for act in ("apply_template_header_footer", "set_page_margins",
                "set_paragraph_format", "format_footers"):
        res = execute_suggested_fixes(docx, [{"action": act, "params": {}}], registry)
        assert res["applied"] == []
        assert res["rejected"][0]["reason"] == "missing_params", act


def test_suggest_fixes_no_param_action_allowed(tmp_path, registry):
    """合法无参动作（参数表标记「（无参」）不被拦截。"""
    docx = tmp_path / "d.docx"
    _toc_doc(docx)
    res = execute_suggested_fixes(docx, [{"action": "bold_toc_page_numbers", "params": {}}],
                                  registry)
    assert res["rejected"] == []
    assert res["applied"][0]["status"] == "ok"


def test_changed_signal_true_when_modified(tmp_path, registry):
    """2026-08-26 22:45 绕圈根因修复：真修改 → changed=true。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("标题")
    doc.save(str(docx))
    out = execute_suggested_fixes(docx, [{
        "action": "set_paragraph_alignment",
        "params": {"para_index": 0, "text_snippet": "标题", "alignment": "center"},
    }], registry)
    assert out["changed"] is True
    assert out.get("result_path"), "真改动必须产出产物指针（交付卡来源）"


def test_changed_signal_false_when_noop(tmp_path, registry):
    """已满足（已是居中）→ changed=false（no-op）——LLM 收到后一句话答复不绕圈。"""
    docx = tmp_path / "d.docx"
    doc = Document()
    p = doc.add_paragraph("标题")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.save(str(docx))
    out = execute_suggested_fixes(docx, [{
        "action": "set_paragraph_alignment",
        "params": {"para_index": 0, "text_snippet": "标题", "alignment": "center"},
    }], registry)
    assert out["changed"] is False
    assert out["applied"][0]["status"] == "ok"
    assert not out.get("result_path"), "no-op 不得产出产物指针（2026-10-08 修）"


def test_work_copy_strips_old_stamps(tmp_path):
    """2026-10-08 命名回归（两轮）：uid 前缀链 + 历史时间戳链全部剥离，尾挂
    单段紧凑戳（-MMDD-HHMMSS）、基线截 40 字符——名称长度不随轮次增长
    （否则 render.pdf 全路径越过 MAX_PATH 卡死 Word 预览；用户亦报「文件名
    太长」）。"""
    import re

    from earlyz.tools.suggest_fixes import _work_copy
    docx = tmp_path / ("a1b2c3d4_e5f6a7b8_"
                       + "论文-护肤产品电商管理系统设计与实现分析" * 4
                       + "-suggest-20261001-010101-suggest-20261007-185532.docx")
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    copy, _ = _work_copy(docx)
    assert "-suggest-" not in copy.name and "a1b2c3d4" not in copy.name, copy.name
    assert len(copy.name) <= 60, (copy.name, len(copy.name))
    assert re.search(r"-\d{4}-\d{6}(-\d+)?\.docx$", copy.name), copy.name
    # 二轮稳定：新式名再清洗 → 基线不变（仅换戳）
    copy2, _ = _work_copy(copy)
    base = lambda n: re.sub(r"-\d{4}-\d{6}(-\d+)?$", "", Path(n).stem)  # noqa: E731
    expected = ("论文-护肤产品电商管理系统设计与实现分析" * 4)[:40]
    assert base(copy.name) == base(copy2.name) == expected


def test_suggest_fixes_unknown_action_rejected(tmp_path, registry):
    docx = tmp_path / "d.docx"
    _toc_doc(docx)
    res = execute_suggested_fixes(docx, [{"action": "llm_hallucinated", "params": {}}],
                                  registry)
    assert res["rejected"][0]["reason"] == "unknown_action"


def test_suggest_fixes_backup_created(tmp_path, registry):
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    execute_suggested_fixes(docx, [{
        "action": "set_paragraph_format",
        "params": {"selector": {"semantic_role": "body"},
                   "properties": {"font_size_pt": 14.0}},
    }], registry)
    hist = list((docx.parent / ".earlyz_history").glob("d_suggest_*"))
    assert len(hist) == 1


def test_suggest_fixes_missing_target(registry):
    res = execute_suggested_fixes("C:/nope/nope.docx", [{"action": "x"}], registry)
    assert "error" in res


# ── dispatch 级 ────────────────────────────────────────────────

def test_dispatch_apply_suggested_fixes(tmp_path, monkeypatch):
    from api.agent_loop import _AgentCtx, _dispatch_tool
    from earlyz.tools import suggest_fixes
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    ctx = _AgentCtx(docx, None, None, task_id="t-suggest")
    calls = {}
    result_path = str(tmp_path / "d-suggest-20260825-000000.docx")

    def _fake_execute(target, actions, reg, *, confirm_all=False, allow_empty=False):
        calls["target"] = str(target)
        calls["confirm_all"] = confirm_all
        return {"applied": [{"action": "set_paragraph_format", "status": "ok"}],
                "pending_confirm": [], "rejected": [], "result_path": result_path,
                "changed": True}

    monkeypatch.setattr(suggest_fixes, "execute_suggested_fixes", _fake_execute)
    out = _dispatch_tool("apply_suggested_fixes",
                         {"actions": [{"action": "set_paragraph_format", "params": {}}]},
                         ctx, client=None)
    assert out["applied"][0]["status"] == "ok"
    assert calls["target"] == str(docx)
    assert calls["confirm_all"] is True  # 指令即授权：dispatch 固定 True（2026-08-25 拍板）
    # 产物指针切换：ctx.working 指向 result_path，result_filename 同步（前端下载入口）
    assert str(ctx.working) == result_path
    assert ctx.result_filename == Path(result_path).name


def test_dispatch_preview_not_exposed_as_product(tmp_path, monkeypatch):
    """2026-10-08 用户报「需要用户确认却输出了产物」：预览/幂等（changed=false）
    即使动作 ok、工具返回了 result_path，也不切换产物指针、不透传下载入口
    ——界面不得出现下载卡（真机：msg150 回复「没有生成新文件」却挂了产物卡）。"""
    from api.agent_loop import _AgentCtx, _dispatch_tool
    from earlyz.tools import suggest_fixes
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    ctx = _AgentCtx(docx, None, None, task_id="t-suggest-preview")
    result_path = str(tmp_path / "d-suggest-20261008-000000.docx")

    def _fake_execute(target, actions, reg, *, confirm_all=False, allow_empty=False):
        return {"applied": [{"action": "generate_cross_references", "status": "ok"}],
                "pending_confirm": [], "rejected": [],
                "result_path": result_path, "changed": False}

    monkeypatch.setattr(suggest_fixes, "execute_suggested_fixes", _fake_execute)
    out = _dispatch_tool("apply_suggested_fixes",
                         {"actions": [{"action": "generate_cross_references", "params": {}}]},
                         ctx, client=None)
    assert out["applied"][0]["status"] == "ok"
    assert ctx.working is None
    assert ctx.result_filename is None


# ── 动作返回值透传（2026-10-07 封面事故回归）──────────────────────

class _FakeReg:
    """最小 registry 协议（execute_suggested_fixes 只用到 get/handler/verifier）。"""

    def __init__(self, handler, verifier=None):
        self._handler = handler
        self._verifier = verifier

    def get(self, name):
        from earlyz.actions.registry import RiskLevel

        class _Spec:
            risk = RiskLevel.R2

        return _Spec()

    def handler(self, name):
        return self._handler

    def verifier(self, name):
        return self._verifier


def _plain_doc(tmp_path):
    docx = tmp_path / "d.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.save(str(docx))
    return docx


def test_result_payload_passthrough(tmp_path):
    """动作返回载荷必须透传到 applied[].result——封面/题注/交叉引用等预览类
    动作的 zones_found、槽位值、对照清单全在返回值里；旧实现丢弃返回值 →
    LLM 只见 status=ok，整条「先预览」流程盲飞（2026-10-07 真机事故）。"""

    def h(path, params):
        return {"changed": False, "zones_found": [{"name": "cover"}],
                "message": "预览（未落盘）"}

    res = execute_suggested_fixes(
        _plain_doc(tmp_path),
        [{"action": "fake_preview", "params": {"apply": False}}],
        _FakeReg(h))
    entry = res["applied"][0]
    assert entry["status"] == "ok"
    assert entry["result"]["zones_found"][0]["name"] == "cover"
    assert "message" in entry["result"]


def test_result_error_promoted_to_failed(tmp_path):
    """动作返回 dict 内的 error 必须提升为 failed——「模板不存在」曾被建议层
    静默吞成 ok，LLM 无从得知失败原因（失败必须响亮，2026-10-07）。"""

    def h(path, params):
        return {"changed": False, "error": "模板文件不存在或不是 .docx：x.docx"}

    res = execute_suggested_fixes(
        _plain_doc(tmp_path),
        [{"action": "fake_cover", "params": {"template_path": "x.docx"}}],
        _FakeReg(h))
    entry = res["applied"][0]
    assert entry["status"] == "failed"
    assert "模板文件不存在" in entry["error"]
    # 全失败 → 工作副本被清理、不返回产物指针
    assert res.get("result_path") is None


def test_partial_success_still_delivers(tmp_path):
    """2026-10-09 真机事故回归：批内部分成功（7 条公式 6 成 1 败 → verifier 整批
    False → ok_any=False）时，旧逻辑连已落盘的改动一起丢弃（不返回 result_path +
    工作副本 unlink）→ 用户端「到最后没有下载卡、没有生成文档、产物里也没有」。
    修正后：changed=True 即有真实改动 → 必须返回产物指针、保留副本。"""

    def h(path, params):
        # 真实改动：追加一段（模拟 6/7 条公式已转换落盘）
        doc = Document(path)
        doc.add_paragraph("已转换的公式对象")
        doc.save(path)
        return {"changed": True, "ok_count": 6, "total": 7}

    res = execute_suggested_fixes(
        _plain_doc(tmp_path),
        [{"action": "fake_convert", "params": {"apply": True}}],
        _FakeReg(h, verifier=lambda p, params: False))  # 失败条目令整批 verifier False
    entry = res["applied"][0]
    assert entry["status"] == "failed"          # 失败必须响亮（明细仍透传）
    assert res["changed"] is True
    assert res.get("result_path"), "部分成功也必须产出产物指针（交付卡来源）"
    assert res.get("partial_failed") == 1
    # 工作副本必须保留（6 条已落盘改动不得被清理）
    from pathlib import Path as _P
    assert _P(res["result_path"]).is_file()


def test_all_failed_no_change_still_cleans(tmp_path):
    """全失败且包内无改动 → 仍清理工作副本（2026-10-08 口径：不污染产物目录）。"""

    def h(path, params):
        return {"changed": False, "error": "boom"}

    res = execute_suggested_fixes(
        _plain_doc(tmp_path),
        [{"action": "fake_fail", "params": {}}],
        _FakeReg(h))
    assert res.get("result_path") is None
    assert res["applied"][0]["status"] == "failed"


def test_result_payload_jsonable_sanitized(tmp_path):
    """透传净化：Path/bytes 等非 JSON 类型不得炸严格序列化链路（SSE/消息 json.dumps）。"""
    import json as _json

    def h(path, params):
        return {"changed": False, "p": Path("x.docx"), "blob": b"1234",
                "nested": [{"q": Path("y")}]}

    res = execute_suggested_fixes(
        _plain_doc(tmp_path),
        [{"action": "fake_misc", "params": {"k": 1}}],
        _FakeReg(h))
    entry = res["applied"][0]
    _json.dumps(entry["result"])  # 不抛 TypeError
    assert entry["result"]["blob"] == "<4 bytes>"
    assert isinstance(entry["result"]["p"], str)
    assert isinstance(entry["result"]["nested"][0]["q"], str)
