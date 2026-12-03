import re
from pathlib import Path

import pytest

from api import agent_loop
from earlyz.tools.base import ToolResult


pytestmark = pytest.mark.com


class _FakeThesisTool:
    def __init__(self):
        self.kwargs = None

    def run(self, **kwargs):
        self.kwargs = kwargs
        output = Path(kwargs["output_docx"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"electronic")
        output_print = output.with_name(f"{output.stem}_print.docx")
        output_print.write_bytes(b"print")
        return ToolResult(
            success=True,
            tool_name="thesis",
            output_path=output,
            report_path=output_print,
            metadata={"fixed_count": 7, "remaining": 0},
            issues=[],
            logs=["done"],
        )


def test_whole_thesis_tool_enables_print_and_returns_both_outputs(tmp_path, monkeypatch):
    fake = _FakeThesisTool()
    monkeypatch.setattr("earlyz.tools.get_tool", lambda name: fake)

    target = tmp_path / "target.docx"
    spec = tmp_path / "spec.docx"
    output = tmp_path / "formatted.docx"
    target.write_bytes(b"target")
    spec.write_bytes(b"spec")

    result = agent_loop.run_whole_doc_tool("thesis", target, spec, output)

    # 2026-08-15 用户拍板：默认电子版，仅显式 extra.print_mode 才启用打印版
    assert "print_mode" not in fake.kwargs
    assert result["output_path"] == str(output)
    assert result["output_print"] == str(output.with_name("formatted_print.docx"))


def test_format_document_thesis_with_spec_redirects_to_compile_format(tmp_path, monkeypatch):
    """thesis + 已上传规范模板 → 确定性改走 compile_format（2026-08-15 回归根因）。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    target = tmp_path / "target.docx"
    spec = tmp_path / "spec.docx"
    target.write_bytes(b"target")
    spec.write_bytes(b"spec")

    calls = []

    def fake_compile(working_path, spec_path=None, spec_kind="uploaded_template_docx",
                     domain="thesis", print_mode=False, libreoffice_path=None,
                     progress_cb=None):
        calls.append({"spec_path": spec_path, "spec_kind": spec_kind, "print_mode": print_mode})
        out = tmp_path / "compiled_print.docx"
        out.write_bytes(b"compiled")
        return {"success": True, "lint_total": 3, "plan_actions": 2,
                "validation_level": "LEVEL_A", "output_path": str(out),
                "print_output": str(out)}

    monkeypatch.setattr(agent_loop, "compile_format_tool", fake_compile)
    ctx = agent_loop._AgentCtx(target, spec)

    result = agent_loop._dispatch_tool("format_document", {"tool": "thesis"}, ctx)

    assert len(calls) == 1
    assert calls[0]["spec_path"] == str(spec)
    assert calls[0]["spec_kind"] == "uploaded_template_docx"
    assert calls[0]["print_mode"] is False  # 2026-08-15 拍板：默认电子版
    assert result["terminal"] is True


def test_format_document_thesis_without_spec_keeps_legacy_path(tmp_path, monkeypatch):
    """无 spec（如 gov_doc 或 thesis 未传模板）→ 旧链路不变。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    target = tmp_path / "target.docx"
    target.write_bytes(b"target")

    def fake_run(tool_name, target_path, spec_path, output_path, **kwargs):
        output_path.write_bytes(b"electronic")
        print_path = output_path.with_name(f"{output_path.stem}_print.docx")
        print_path.write_bytes(b"print")
        return {
            "success": True,
            "fixed_count": 3,
            "issues": [],
            "diagnostics": [],
            "logs": ["done"],
            "output_path": str(output_path),
            "output_print": str(print_path),
        }

    monkeypatch.setattr(agent_loop, "run_whole_doc_tool", fake_run)
    ctx = agent_loop._AgentCtx(target, None)

    result = agent_loop._dispatch_tool(
        "format_document", {"tool": "gov_doc"}, ctx
    )

    assert result["terminal"] is True
    assert ctx.working is not None
    # 2026-10-08 命名 v3（用户拍板）：交付出口统一重命名——uid_formatted_print
    # 等内部名不进交付位；交付名 = <文档名>-MMDD-HHMMSS.docx（同文档多轮靠时间戳）
    assert re.fullmatch(r"target-\d{4}-\d{6}\.docx", ctx.working.name), ctx.working.name
    assert ctx.working.parent == tmp_path
    assert ctx.result_filename == ctx.working.name
    assert ctx.working.read_bytes() == b"print"


def test_compile_format_deliverable_copied_to_output_root_and_print_mode_default(tmp_path, monkeypatch):
    """2026-08-15 真机回归：compile_format 产物在 output/_compile/ 子目录，
    /api/download 只服务 output/ 顶层 → 404「文件不存在」。且 LLM 直调不传
    print_mode 时 thesis 必须默认打印版（对齐旧链路交付物一致性）。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    target = tmp_path / "target.docx"
    spec = tmp_path / "spec.docx"
    target.write_bytes(b"target")
    spec.write_bytes(b"spec")

    calls = []

    def fake_compile(working_path, spec_path=None, spec_kind="uploaded_template_docx",
                     domain="thesis", print_mode=False, libreoffice_path=None,
                     progress_cb=None):
        calls.append({"print_mode": print_mode})
        # 模拟真实 compile：产物写在 workdir（output/_compile/ 子目录）
        subdir = tmp_path / "_compile"
        subdir.mkdir(exist_ok=True)
        out = subdir / "tx_deadbeef1234-print.docx"
        out.write_bytes(b"print-result")
        return {"success": True, "transaction_status": "applied",
                "lint_total": 1, "plan_actions": 1,
                "validation_level": "LEVEL_A",
                "output_path": str(subdir / "tx_deadbeef1234-candidate.docx"),
                "print_output": str(out)}

    monkeypatch.setattr(agent_loop, "compile_format_tool", fake_compile)
    ctx = agent_loop._AgentCtx(target, spec)

    result = agent_loop._dispatch_tool("compile_format", {}, ctx)

    assert calls[0]["print_mode"] is False, "2026-08-15 拍板：thesis 直调不传 print_mode 默认电子版"
    assert result["terminal"] is True
    # 2026-10-08 命名 v3（用户拍板）：产物仍交付到 output/ 顶层（供 /api/download），
    # 但用统一命名 <文档名>-MMDD-HHMMSS.docx——tx_/候选名不进交付位（真机事故：
    # tx_170962199a08-candidate.docx 曾直达产物列表）
    delivered = [p for p in tmp_path.glob("target-*.docx")]
    assert len(delivered) == 1, f"应恰好一个交付产物: {[p.name for p in delivered]}"
    deliver = delivered[0]
    assert re.fullmatch(r"target-\d{4}-\d{6}\.docx", deliver.name), deliver.name
    assert deliver.read_bytes() == b"print-result"
    assert ctx.result_filename == deliver.name
    assert ctx.working is not None and ctx.working.name == deliver.name


def _patch_audit_data_dir(tmp_path, monkeypatch):
    """把 audit 的落盘目录补到代码实际会导入的 host.audit 上。

    运行时代码以 api/ 为根做 `from host.audit import …`（惰性导入）；pytest
    里若 api/ 不在 sys.path，要么 ImportError（被吞）要么落到另一个模块
    对象，会话记忆读不到。此处显式补 sys.path 并覆盖 `host.audit` 与
    `api.host.audit` 两个模块对象（同源文件的两种解析路径）。
    """
    import importlib
    import sys

    api_dir = str(Path(agent_loop.__file__).resolve().parent)
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)

    mods = []
    for name in ("host.audit", "api.host.audit"):
        try:
            mods.append(importlib.import_module(name))
        except Exception:  # noqa: BLE001
            pass
    for m in mods:
        monkeypatch.setattr(m, "DATA_DIR", tmp_path / "dv")
    return mods


def _fake_compile_recorder(tmp_path, seen):
    def fake_compile(working_path, spec_path=None, spec_kind="uploaded_template_docx",
                     domain="thesis", print_mode=False, libreoffice_path=None,
                     progress_cb=None):
        seen["spec_path"] = spec_path
        subdir = tmp_path / "_compile"
        subdir.mkdir(exist_ok=True)
        out = subdir / "tx_mem0001-candidate.docx"
        out.write_bytes(b"r")
        return {"success": True, "transaction_status": "applied", "lint_total": 1,
                "plan_actions": 1, "validation_level": "LEVEL_A",
                "output_path": str(out), "print_output": None}
    return fake_compile


def test_compile_retry_recalls_template_from_session_memory(tmp_path, monkeypatch):
    """2026-09-25 张鑫佳「重试即丢模板」回归：重试轮 ctx.spec 为空（前端
    不再携带模板），会话记忆（local_state）自动回填 → 不再误报 need_spec
    把锅推给用户「请重新上传模板」。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    mods = _patch_audit_data_dir(tmp_path, monkeypatch)
    assert mods, "host.audit 不可导入"
    mods[0].remember_template(77, str(tmp_path / "tpl.docx"), "学校模板.docx")

    src = tmp_path / "doc.docx"
    tpl = tmp_path / "tpl.docx"
    src.write_bytes(b"t")
    tpl.write_bytes(b"s")
    seen: dict = {}
    monkeypatch.setattr(agent_loop, "compile_format_tool",
                        _fake_compile_recorder(tmp_path, seen))

    ctx = agent_loop._AgentCtx(src, None, conv_id=77)  # 重试轮：模板参数丢失

    result = agent_loop._dispatch_tool("compile_format", {}, ctx)

    assert result.get("need_spec") is not True
    assert ctx.need_upload is False
    assert ctx.spec == tpl
    assert str(seen.get("spec_path")) == str(tpl)


def test_compile_without_template_or_memory_still_asks_upload(tmp_path, monkeypatch):
    """无模板且无会话记忆 → 仍走 need_spec 引导上传（守卫未被弱化）。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    _patch_audit_data_dir(tmp_path, monkeypatch)
    src = tmp_path / "doc.docx"
    src.write_bytes(b"t")

    ctx = agent_loop._AgentCtx(src, None, conv_id=88)

    result = agent_loop._dispatch_tool("compile_format", {}, ctx)

    assert result.get("need_spec") is True
    assert ctx.need_upload is True


def test_compile_explicit_spec_path_argument_wins(tmp_path, monkeypatch):
    """工具 schema 新增 spec_path 显式入参：LLM 知道模板路径时可自救。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    _patch_audit_data_dir(tmp_path, monkeypatch)
    src = tmp_path / "doc.docx"
    tpl = tmp_path / "explicit.docx"
    src.write_bytes(b"t")
    tpl.write_bytes(b"s")
    seen: dict = {}
    monkeypatch.setattr(agent_loop, "compile_format_tool",
                        _fake_compile_recorder(tmp_path, seen))

    ctx = agent_loop._AgentCtx(src, None, conv_id=99)  # 无会话记忆

    result = agent_loop._dispatch_tool(
        "compile_format", {"spec_path": str(tpl)}, ctx)

    assert result.get("need_spec") is not True
    assert ctx.spec == tpl
    assert str(seen.get("spec_path")) == str(tpl)


def test_compile_explicit_spec_path_missing_file_asks_again(tmp_path, monkeypatch):
    """显式传了不存在的模板路径 → 明确报错引导重传（不静默）。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    _patch_audit_data_dir(tmp_path, monkeypatch)
    src = tmp_path / "doc.docx"
    src.write_bytes(b"t")

    ctx = agent_loop._AgentCtx(src, None, conv_id=100)

    result = agent_loop._dispatch_tool(
        "compile_format", {"spec_path": str(tmp_path / "nope.docx")}, ctx)

    assert result.get("need_spec") is True
    assert "不存在" in str(result.get("error"))


def test_wants_full_format_intent():
    assert agent_loop._wants_full_format("帮我进行全面排版")
    assert agent_loop._wants_full_format("帮我进行全文排版")
    assert agent_loop._wants_full_format("按模板排版")
    assert agent_loop._wants_full_format("继续排版")
    assert not agent_loop._wants_full_format("只改第三章标题")
    assert not agent_loop._wants_full_format("帮我填表")
    assert not agent_loop._wants_full_format("扫描这张表")


def test_run_agent_full_format_skips_llm(tmp_path, monkeypatch):
    """文档+模板+全文排版意图 → 不经 LLM，直接 compile_format。"""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    monkeypatch.setattr(agent_loop, "_record_tool_call", lambda *a, **k: 1)

    class Dummy:
        configured = False

    monkeypatch.setattr(agent_loop, "get_client_for_mode", lambda *a, **k: Dummy())
    target = tmp_path / "paper.docx"
    spec = tmp_path / "tpl.docx"
    target.write_bytes(b"t")
    spec.write_bytes(b"s")
    compiled = tmp_path / "compiled.docx"
    compiled.write_bytes(b"out")
    calls = []

    def fake_compile(working_path, spec_path=None, spec_kind="uploaded_template_docx",
                     domain="thesis", print_mode=False, libreoffice_path=None,
                     progress_cb=None):
        calls.append({"spec_path": spec_path, "print_mode": print_mode})
        return {"success": True, "transaction_status": "applied",
                "lint_total": 0, "plan_actions": 1,
                "validation_level": "LEVEL_C", "output_path": str(compiled),
                "fix_details": [{"label": "图/表题居中", "count": 2}]}

    monkeypatch.setattr(agent_loop, "compile_format_tool", fake_compile)
    r = agent_loop.run_agent("帮我进行全面排版", str(target), spec_path=str(spec))
    assert calls == [{"spec_path": str(spec), "print_mode": False}]
    assert r.get("success") is True
    assert "已按所选模板完成整篇排版" in r["reply"]
    # LLM 未配置也不拦（直走 compile）
    assert "LLM 未配置" not in r["reply"]


def test_run_agent_rolled_back_compile_is_not_reported_as_success(tmp_path, monkeypatch):
    """A rolled-back candidate is the restored source, not a deliverable."""
    monkeypatch.setattr(agent_loop, "OUTPUT", tmp_path)
    monkeypatch.setattr(agent_loop, "_record_tool_call", lambda *a, **k: 1)

    class Dummy:
        configured = False

    monkeypatch.setattr(agent_loop, "get_client_for_mode", lambda *a, **k: Dummy())
    target = tmp_path / "paper.docx"
    spec = tmp_path / "tpl.docx"
    target.write_bytes(b"source")
    spec.write_bytes(b"template")
    restored_candidate = tmp_path / "rolled-back-candidate.docx"
    restored_candidate.write_bytes(b"source")

    def fake_compile(*args, **kwargs):
        return {
            "success": False,
            "transaction_status": "rolled_back",
            "lint_total": 1,
            "plan_actions": 2,
            "validation_level": "LEVEL_D_FAILED",
            "output_path": str(restored_candidate),
            "hard_errors": ["set_paragraph_format verifier failed; transaction rolled back"],
            "fix_details": [{"label": "段落格式", "count": 1}],
        }

    monkeypatch.setattr(agent_loop, "compile_format_tool", fake_compile)

    result = agent_loop.run_agent("帮我进行全文排版", str(target), spec_path=str(spec))

    assert result["success"] is False
    assert result.get("filename") is None
    assert "未完成" in result["reply"]
    assert "已自动恢复" in result["reply"]
    assert "verifier" not in result["reply"], "UI 文案铁律：英文开发术语不得出海"
    assert "已完成" not in result["reply"]


def test_run_agent_stream_llm_loop_failed_compile_not_reported_as_success(monkeypatch):
    """B1 回归：LLM 工具循环里 compile_format 失败（回滚/校验失败）时，
    done 事件必须如实说明未完成且不提供下载，不得再硬编码“整篇排版已完成”。"""
    monkeypatch.setattr(agent_loop, "_record_tool_call", lambda *a, **k: 1)

    class _FakeClient:
        configured = True

        def chat_stream(self, msgs, **kwargs):
            yield {
                "type": "message",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "compile_format", "arguments": "{}"},
                    }],
                },
            }

    # 2026-08-26 起 run_agent_stream 经 llm_runtime.create_client 取客户端，
    # 旧 mock 目标 get_client_for_mode 已失效（测试曾多年误报「LLM 未配置」）
    monkeypatch.setattr(agent_loop, "create_client", lambda *a, **k: _FakeClient())

    def fake_dispatch(fn, args, ctx, client=None):
        # 模拟 _dispatch_tool 的失败分支：terminal=True + 无产物
        ctx.result_filename = None
        return {
            "terminal": True,
            "success": False,
            "transaction_status": "rolled_back",
            "error": "set_paragraph_format verifier failed; transaction rolled back",
        }

    monkeypatch.setattr(agent_loop, "_dispatch_tool", fake_dispatch)

    events = list(agent_loop.run_agent_stream(
        "继续排版", None, spec_path=None, max_iters=3
    ))
    done = [e for e in events if e.get("type") == "done"]
    assert len(done) == 1
    assert done[0]["success"] is False
    assert done[0].get("filename") is None
    assert "未完成" in done[0]["reply"]
    assert "原文已自动恢复" in done[0]["reply"]
    assert "verifier" not in done[0]["reply"], "UI 文案铁律：英文开发术语不得出海"
    assert "已完成" not in done[0]["reply"]
