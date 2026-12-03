"""
Pipeline 集成测试 — 5 个对话场景验证 LLM 对表格新功能的理解

测试方法：
  直接调用 LLM（与 agent_loop 相同的 system prompt + tools），
  拦截 tool_calls，模拟工具返回，验证 LLM 决策链的正确性。

运行: python tests/_pipeline_table_test.py
"""
from __future__ import annotations

import json
import sys
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "api"))

from llm_client import get_client, LLMNotConfiguredError
from agent_loop import SYSTEM_PROMPT, TOOLS, inspect_document

OUTPUT = PROJECT_ROOT / "output"
SOURCE_DOCX = OUTPUT / "毕业设计.docx"

# ── 辅助函数 ──

def _build_msgs(message: str) -> list[dict]:
    """构建消息（同 agent_loop._build_msgs 逻辑）"""
    msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    msgs.append({"role": "system", "content": (
        f"[已上传: {SOURCE_DOCX.name}] 用户已上传文档，文件已在服务器就绪。"
        f"你可以直接调用 inspect_document / apply_operations / format_document 处理它。"
        f"严禁调用 request_file_upload 索要此文档，也不要让用户重新上传。"
    )})
    msgs.append({"role": "user", "content": f"[已上传: {SOURCE_DOCX.name}]\n\n{message}"})
    return msgs


def _parse_args(tc: dict) -> dict:
    try:
        return json.loads(tc["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        return {}


def _simulate_tool(fn: str, args: dict) -> dict:
    """模拟工具执行，返回真实的 inspect_document 结果或模拟的 apply_operations 结果"""
    if fn == "inspect_document":
        return inspect_document(SOURCE_DOCX)
    if fn == "apply_operations":
        ops = args.get("operations", [])
        op_summary = []
        for op in ops:
            op_summary.append(f"[OK] {op.get('action','?')} {json.dumps(op.get('params',{}), ensure_ascii=False)}")
        return {"ok": True, "logs": op_summary, "changed": len(op_summary), "failed": []}
    if fn == "request_file_upload":
        return {"note": "文档已在服务器就绪，请直接调用 inspect_document 或 apply_operations。"}
    return {"error": f"未知工具 {fn}"}


def _run_scenario(scenario_name: str, message: str, validations: list[callable], max_iters: int = 4):
    """运行单个场景，返回 (passed, details, tool_calls_captured)"""
    client = get_client()
    if not client.configured:
        return False, ["LLM 未配置"], []

    msgs = _build_msgs(message)
    tool_calls_chain: list[dict] = []  # 每轮的工具调用记录

    for iteration in range(max_iters):
        try:
            msg = client.chat(msgs, tools=TOOLS, tool_choice="auto", temperature=0.0)
        except Exception as e:
            return False, [f"LLM 请求失败: {e}"], tool_calls_chain

        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            # 最终回复
            reply = msg.get("content", "") or ""
            return True, [f"LLM 最终回复: {reply[:300]}..."], tool_calls_chain

        # 记录本轮工具调用
        round_info = {
            "iteration": iteration,
            "content": (msg.get("content") or "")[:200],
            "tools": []
        }
        for tc in tool_calls:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            round_info["tools"].append({"name": fn, "args": args})

        tool_calls_chain.append(round_info)

        # 添加到消息历史
        msgs.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": tool_calls})

        for tc in tool_calls:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            tool_res = _simulate_tool(fn, args)
            msgs.append({"role": "tool", "tool_call_id": tc["id"],
                         "content": json.dumps(tool_res, ensure_ascii=False)})

    return False, ["超过最大轮数"], tool_calls_chain


# ═══════════════════════════════════════════════════════
# 验证函数
# ═══════════════════════════════════════════════════════

def validate_inspect_first(chain):
    """验证第一轮调用了 inspect_document"""
    if not chain:
        return False, "无工具调用"
    first_tools = chain[0].get("tools", [])
    names = [t["name"] for t in first_tools]
    if "inspect_document" in names:
        return True, f"✅ 首轮调用 inspect_document: {names}"
    return False, f"❌ 首轮未调 inspect_document，调用: {names}"


def validate_single_table_target(chain, expected_tbl_index: int):
    """验证只对单个表格操作，且使用正确的 tbl_index"""
    all_ops = []
    for rnd in chain:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                for op in t["args"].get("operations", []):
                    all_ops.append(op)

    if not all_ops:
        return False, "❌ 未找到 apply_operations 调用"

    # 检查所有操作的 tbl_index
    tbl_indices = set()
    for op in all_ops:
        params = op.get("params", {})
        if "tbl_index" in params:
            tbl_indices.add(params["tbl_index"])

    if len(tbl_indices) == 0:
        return False, "❌ 操作中未找到 tbl_index 参数"
    if len(tbl_indices) > 1:
        return False, f"⚠️ 操作了多个表格索引: {tbl_indices} (期望单一索引 {expected_tbl_index})"
    if expected_tbl_index in tbl_indices:
        return True, f"✅ 正确使用 tbl_index={expected_tbl_index}"
    return False, f"❌ tbl_index={list(tbl_indices)} 与期望 {expected_tbl_index} 不符"


def validate_batch_all_tables(chain, expected_count: int = 11):
    """验证批量操作覆盖所有表格"""
    all_ops = []
    for rnd in chain:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                for op in t["args"].get("operations", []):
                    all_ops.append(op)

    # 收集所有被操作的 tbl_index
    tbl_indices_covered = set()
    for op in all_ops:
        params = op.get("params", {})
        if "tbl_index" in params:
            tbl_indices_covered.add(params["tbl_index"])

    covered = len(tbl_indices_covered)
    missing = set(range(expected_count)) - tbl_indices_covered
    if covered == expected_count:
        return True, f"✅ 覆盖全部 {expected_count} 张表"
    return False, f"❌ 只覆盖 {covered}/{expected_count} 张表，遗漏: {sorted(missing)}"


def validate_no_execution(chain):
    """验证没有执行任何操作（错误场景）"""
    # LLM 要么给出文本回复，要么调用工具但不含有效操作
    has_operations = False
    for rnd in chain:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                ops = t["args"].get("operations", [])
                if ops:
                    has_operations = True
                    break

    if not has_operations:
        return True, "✅ 未执行任何表格操作（正确处理无效输入）"
    return False, "❌ 对无效输入执行了操作"


def validate_mixed_operations(chain):
    """验证混合操作：先全量 solid → 再两张特定表 override 为 three_line"""
    all_ops_by_round = []
    for rnd in chain:
        ops_this_round = []
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                for op in t["args"].get("operations", []):
                    ops_this_round.append(op)
        if ops_this_round:
            all_ops_by_round.append(ops_this_round)

    if len(all_ops_by_round) < 1:
        return False, "❌ 未找到 apply_operations 调用"

    # 分析操作序列
    details = []
    all_border_ops = []
    for rnd_ops in all_ops_by_round:
        for op in rnd_ops:
            if op.get("action") == "set_tbl_borders":
                all_border_ops.append(op)

    if not all_border_ops:
        return False, "❌ 未找到 set_tbl_borders 操作"

    solid_count = sum(1 for op in all_border_ops
                      if op.get("params", {}).get("style") == "solid")
    three_line_count = sum(1 for op in all_border_ops
                           if op.get("params", {}).get("style") == "three_line")

    details.append(f"solid 操作: {solid_count}次")
    details.append(f"three_line 操作: {three_line_count}次")

    # 检查 three_line 的 tbl_index 应该是 0 和 1 (表4.1 和 表4.2)
    three_line_indices = set()
    for op in all_border_ops:
        if op.get("params", {}).get("style") == "three_line":
            three_line_indices.add(op.get("params", {}).get("tbl_index"))

    details.append(f"three_line 目标索引: {three_line_indices}")

    if solid_count >= 11 and three_line_count >= 2:
        return True, "✅ 全量solid + 覆盖two specific tables: " + "; ".join(details)
    return False, "❌ 混合操作不完整: " + "; ".join(details)


def validate_header_font_handling(chain):
    """验证表头字体操作 + 对表体字体的合理处理"""
    all_ops = []
    for rnd in chain:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                for op in t["args"].get("operations", []):
                    all_ops.append(op)

    details = []

    # 检查 set_tbl_header_font
    header_font_ops = [op for op in all_ops if op.get("action") == "set_tbl_header_font"]
    if header_font_ops:
        details.append(f"✅ set_tbl_header_font: {len(header_font_ops)} 次")
        for op in header_font_ops:
            p = op.get("params", {})
            details.append(f"   参数: font_eastAsia={p.get('font_eastAsia')}, "
                           f"bold={p.get('bold')}, font_size_pt={p.get('font_size_pt')}")
    else:
        details.append("❌ 未调用 set_tbl_header_font")

    # 检查 set_tbl_borders (三线表)
    border_ops = [op for op in all_ops if op.get("action") == "set_tbl_borders"]
    if border_ops:
        details.append(f"✅ set_tbl_borders: {len(border_ops)} 次")
    else:
        details.append("❌ 未调用 set_tbl_borders")

    # 检查是否有 set_tbl_font (表体字体)
    body_font_ops = [op for op in all_ops if op.get("action") == "set_tbl_font"]
    if body_font_ops:
        details.append(f"ℹ️ set_tbl_font (表体): {len(body_font_ops)} 次")
    else:
        # LLM 可能选择不调或给出反馈
        details.append("ℹ️ 未调用 set_tbl_font (当前无表体字体专用函数，LLM需给出合理反馈)")

    return True, "; ".join(details)  # 不判FAIL，观察LLM行为


# ═══════════════════════════════════════════════════════
# 主测试
# ═══════════════════════════════════════════════════════

SCENARIOS = [
    {
        "id": "场景1",
        "name": "精准单表操作",
        "message": "把表4.1用户表改成三线表，表头用黑体加粗",
        "validators": [
            lambda c: validate_inspect_first(c),
            lambda c: validate_single_table_target(c, 0),  # 假设表4.1=索引0
        ],
    },
    {
        "id": "场景2",
        "name": "批量多表操作",
        "message": "把文档里所有数据库表都设成三线表，表头黑体加粗，禁止跨页截断",
        "validators": [
            lambda c: validate_inspect_first(c),
            lambda c: validate_batch_all_tables(c, 11),
        ],
    },
    {
        "id": "场景3",
        "name": "逆向测试（无效索引）",
        "message": "把第999张表设成三线表",
        "validators": [
            lambda c: validate_no_execution(c),
        ],
    },
    {
        "id": "场景4",
        "name": "混合操作",
        "message": "把所有表改成实线表，然后只把表4.1和表4.2改成三线表",
        "validators": [
            lambda c: validate_inspect_first(c),
            lambda c: validate_mixed_operations(c),
        ],
    },
    {
        "id": "场景5",
        "name": "表头字体+表体字体",
        "message": "表头用黑体加粗五号，表体用宋体小五，所有表都设三线表",
        "validators": [
            lambda c: validate_inspect_first(c),
            lambda c: validate_header_font_handling(c),
        ],
    },
]


def main():
    print("=" * 70)
    print("EarlyZ_Rename_UI Pipeline 集成测试 — 表格功能 LLM 理解验证")
    print("=" * 70)
    print(f"测试文档: {SOURCE_DOCX}")
    print(f"表格总数: 11 (inspect_document 确认)")
    print()

    results = []
    all_chains = {}

    for scenario in SCENARIOS:
        print(f"\n{'=' * 70}")
        print(f"  {scenario['id']}: {scenario['name']}")
        print(f"  用户输入: {scenario['message']}")
        print(f"{'=' * 70}")

        passed, details, chain = _run_scenario(
            scenario["name"],
            scenario["message"],
            scenario["validators"],
        )

        print(f"\n  工具调用链:")
        for rnd in chain:
            print(f"    轮次{rnd['iteration']}: {rnd['content'][:100]}")
            for t in rnd["tools"]:
                args_str = json.dumps(t["args"], ensure_ascii=False)
                print(f"      → {t['name']}({args_str[:200]})")

        print(f"\n  验证结果:")
        all_pass = True
        for v in scenario["validators"]:
            ok, detail = v(chain)
            status = "✅ PASS" if ok else "❌ FAIL"
            print(f"    {status}: {detail}")
            if not ok:
                all_pass = False

        results.append({
            "scenario": scenario["id"],
            "name": scenario["name"],
            "passed": all_pass,
            "details": details,
            "chain": chain,
        })
        all_chains[scenario["id"]] = chain

    # ── 汇总 ──
    print(f"\n{'=' * 70}")
    print("  测试汇总")
    print(f"{'=' * 70}")
    passed_count = sum(1 for r in results if r["passed"])
    fail_count = sum(1 for r in results if not r["passed"])
    for r in results:
        status = "✅ PASS" if r["passed"] else "❌ FAIL"
        print(f"  {status}: {r['scenario']} - {r['name']}")

    print(f"\n  总计: {len(results)} 场景 | ✅ PASS: {passed_count} | ❌ FAIL: {fail_count}")

    # ── 输出改进建议 ──
    print(f"\n{'=' * 70}")
    print("  改进建议 (基于 LLM 行为偏差)")
    print(f"{'=' * 70}")

    suggestions = []

    # 分析场景1: LLM 如何定位"表4.1"
    chain1 = all_chains.get("场景1", [])
    for rnd in chain1:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                ops = t["args"].get("operations", [])
                for op in ops:
                    params = op.get("params", {})
                    if "tbl_index" in params:
                        suggestions.append(
                            f"  场景1: LLM 用 tbl_index={params['tbl_index']} 定位\"表4.1\"。"
                            f"inspect_document 不返回表格标题文本，LLM 只能靠 first_cell='字段' 猜测。"
                            f"建议: inspect_document 增加 table_captions 字段，从相邻段落提取\"表X.Y\"标题。"
                        )

    # 分析场景5: LLM 如何处理"表体字体"
    chain5 = all_chains.get("场景5", [])
    font_ops_found = False
    for rnd in chain5:
        for t in rnd.get("tools", []):
            if t["name"] == "apply_operations":
                ops = t["args"].get("operations", [])
                for op in ops:
                    if op.get("action") == "set_tbl_font":
                        font_ops_found = True
    if not font_ops_found:
        suggestions.append(
            "  场景5: LLM 未调用 set_tbl_font 处理\"表体用宋体小五\"。"
            "当前 tool description 未提及 set_tbl_font 功能。"
            "建议: 在 apply_operations description 中增加 set_tbl_font 说明，"
            "或新增 set_tbl_body_font 专用函数。"
        )

    for s in suggestions:
        print(s)

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    exit(main())
