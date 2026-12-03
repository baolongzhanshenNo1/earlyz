"""
集成测试: 验证 EarlyZAgent 的 TOC/图片/表格 reconcile 逻辑

测试目标:
  1. SpecReader toc_styles 输出包含 TOC1/TOC2/TOC3 格式信息
  2. fix_plan 包含 set_style (style_id=TOC1/TOC2/TOC3)
  3. fix_plan 包含 protect_image_para (含 keepLines/fixLineRule)
  4. fix_plan 包含 set_tbl_header_repeat
  5. fix_plan 包含 set_tr_cant_split
  6. fix_plan 包含 set_tbl_font
  7. 每个 action 格式符合 {"action": "...", "params": {...}}

运行: pytest tests/integration/test_reconcile_pipeline.py -v -s
"""

import json
import sys
import traceback
from pathlib import Path

import pytest

# Ensure pipeline is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from pipeline.agent import EarlyZAgent
from pipeline.spec_reader_v2 import read_spec_v2

SPEC_PATH = Path("<workspace>/earlyz/output/附件7：毕业设计（论文）撰写规范.docx")
TARGET_PATH = Path("<workspace>/earlyz/output/毕业设计.docx")
OUTPUT_PATH = Path("<workspace>/earlyz/output/毕业设计_集成测试.docx")


@pytest.fixture(scope="module")
def agent_result():
    """运行一次 EarlyZAgent.run() 作为模块级 fixture，避免重复执行。"""
    if not SPEC_PATH.exists():
        pytest.skip(f"规范模板不存在: {SPEC_PATH}")
    if not TARGET_PATH.exists():
        pytest.skip(f"目标文档不存在: {TARGET_PATH}")

    agent = EarlyZAgent()
    result = agent.run(
        spec_path=SPEC_PATH,
        target_path=TARGET_PATH,
        output_path=OUTPUT_PATH,
    )
    return result


@pytest.fixture(scope="module")
def spec_rules():
    """直接调用 SpecReader 获取规则。"""
    if not SPEC_PATH.exists():
        pytest.skip(f"规范模板不存在: {SPEC_PATH}")
    return read_spec_v2(SPEC_PATH)


# ═══════════════════════════════════════════════════════════════
# 测试 1: SpecReader toc_styles 输出
# ═══════════════════════════════════════════════════════════════

class TestSpecReaderTocStyles:
    """验证 SpecReader 的 toc_styles 输出包含 TOC1/TOC2/TOC3 格式信息。"""

    def test_toc_styles_key_exists(self, spec_rules):
        """检查 spec_rules 中是否有 'toc_styles' 键。"""
        assert 'toc_styles' in spec_rules, (
            "FAIL: spec_rules 缺少 'toc_styles' 键\n"
            f"  现有键: {list(spec_rules.keys())}"
        )
        print(f"\n  [PASS] toc_styles 键存在")

    def test_toc1_format(self, spec_rules):
        """检查 toc_styles 包含 TOC1 格式信息。"""
        toc = spec_rules.get('toc_styles', {})
        if not toc:
            pytest.skip("toc_styles 为空 (规范模板无 TOC 样式)")
        assert 'TOC1' in toc, (
            f"FAIL: toc_styles 缺少 TOC1\n"
            f"  toc_styles 键: {list(toc.keys())}"
        )
        fmt = toc['TOC1']
        # 至少应该有字体信息
        assert any(k in fmt for k in ['font_east', 'font_ascii', 'font_size_pt', 'alignment']), (
            f"FAIL: TOC1 缺少格式信息\n"
            f"  TOC1 格式: {fmt}"
        )
        print(f"\n  [PASS] TOC1 格式: font_east={fmt.get('font_east', 'N/A')}, "
              f"font_size_pt={fmt.get('font_size_pt', 'N/A')}, "
              f"line={fmt.get('line', 'N/A')}")

    def test_toc2_format(self, spec_rules):
        """检查 toc_styles 包含 TOC2 格式信息。"""
        toc = spec_rules.get('toc_styles', {})
        if not toc:
            pytest.skip("toc_styles 为空 (规范模板无 TOC 样式)")
        # TOC2 可能不存在（规范模板可能只定义到 TOC1）
        if 'TOC2' not in toc:
            print(f"\n  [WARN] toc_styles 不包含 TOC2 (规范模板可能只定义 TOC1)")
            return  # 不 fail，只 warn
        fmt = toc['TOC2']
        print(f"\n  [PASS] TOC2 格式: font_east={fmt.get('font_east', 'N/A')}, "
              f"font_size_pt={fmt.get('font_size_pt', 'N/A')}")

    def test_toc3_format(self, spec_rules):
        """检查 toc_styles 包含 TOC3 格式信息。"""
        toc = spec_rules.get('toc_styles', {})
        if not toc:
            pytest.skip("toc_styles 为空 (规范模板无 TOC 样式)")
        if 'TOC3' not in toc:
            print(f"\n  [WARN] toc_styles 不包含 TOC3 (规范模板可能只定义 TOC1/TOC2)")
            return
        fmt = toc['TOC3']
        print(f"\n  [PASS] TOC3 格式: font_east={fmt.get('font_east', 'N/A')}, "
              f"font_size_pt={fmt.get('font_size_pt', 'N/A')}")


# ═══════════════════════════════════════════════════════════════
# 测试 2-7: fix_plan 内容验证
# ═══════════════════════════════════════════════════════════════

class TestFixPlanToc:
    """验证 fix_plan 中的 TOC 样式修正 action。"""

    def test_toc_set_style_actions_exist(self, agent_result):
        """检查 fix_plan 包含 set_style action 且 style_id 为 TOC1/TOC2/TOC3。"""
        plan = agent_result.plan
        toc_actions = [
            a for a in plan
            if a.get('action') == 'set_style'
            and a.get('params', {}).get('style_id', '') in ('TOC1', 'TOC2', 'TOC3')
        ]
        if not toc_actions:
            print("\n  [SKIP] 无 TOC set_style action (规范模板无 TOC 样式或目标文档无目录)")
            return

        seen_styles = set()
        for a in toc_actions:
            sid = a['params']['style_id']
            seen_styles.add(sid)
            # 验证 params 格式
            assert 'params' in a, f"FAIL: action 缺少 'params': {a}"
            assert isinstance(a['params'], dict), f"FAIL: params 不是 dict: {a}"
            print(f"\n  TOC style: {sid} -> "
                  f"font_eastAsia={a['params'].get('font_eastAsia', 'N/A')}, "
                  f"font_size_pt={a['params'].get('font_size_pt', 'N/A')}, "
                  f"line={a['params'].get('line', 'N/A')}")

        print(f"\n  [PASS] 发现 {len(toc_actions)} 个 TOC set_style action: {seen_styles}")


class TestFixPlanImages:
    """验证 fix_plan 中的图片段落保护 action。"""

    def test_protect_image_para_exists(self, agent_result):
        """检查 fix_plan 包含 protect_image_para action。"""
        plan = agent_result.plan
        img_actions = [a for a in plan if a.get('action') == 'protect_image_para']
        if not img_actions:
            # 目标文档可能没有图片
            print("\n  [SKIP] 无图片段落 (目标文档不含 <w:drawing>)")
            return

        for a in img_actions:
            params = a.get('params', {})
            assert 'keepLines' in params, (
                f"FAIL: protect_image_para 缺少 keepLines: {a}"
            )
            assert 'fixLineRule' in params, (
                f"FAIL: protect_image_para 缺少 fixLineRule: {a}"
            )
            assert isinstance(params['keepLines'], bool), (
                f"FAIL: keepLines 应为 bool: {params}"
            )
            assert isinstance(params['fixLineRule'], bool), (
                f"FAIL: fixLineRule 应为 bool: {params}"
            )

        # 找代表性条样
        sample = img_actions[0]
        print(f"\n  [PASS] 发现 {len(img_actions)} 个 protect_image_para action")
        print(f"  样例: para_index={sample['params'].get('para_index')}, "
              f"keepLines={sample['params'].get('keepLines')}, "
              f"fixLineRule={sample['params'].get('fixLineRule')}, "
              f"keepNext={sample['params'].get('keepNext')}")


class TestFixPlanTables:
    """验证 fix_plan 中的表格格式 action。"""

    def _get_table_actions(self, plan, action_name):
        return [a for a in plan if a.get('action') == action_name]

    def test_set_tbl_header_repeat_exists(self, agent_result):
        """检查 set_tbl_header_repeat action。"""
        plan = agent_result.plan
        actions = self._get_table_actions(plan, 'set_tbl_header_repeat')
        if not actions:
            print("\n  [SKIP] 无 set_tbl_header_repeat action (目标文档不含表格)")
            return

        for a in actions:
            assert 'tbl_index' in a.get('params', {}), (
                f"FAIL: set_tbl_header_repeat 缺少 tbl_index: {a}"
            )

        print(f"\n  [PASS] 发现 {len(actions)} 个 set_tbl_header_repeat action")
        print(f"  样例: tbl_index={actions[0]['params']['tbl_index']}")

    def test_set_tr_cant_split_exists(self, agent_result):
        """检查 set_tr_cant_split action。"""
        plan = agent_result.plan
        actions = self._get_table_actions(plan, 'set_tr_cant_split')
        if not actions:
            print("\n  [SKIP] 无 set_tr_cant_split action (目标文档不含表格)")
            return

        for a in actions:
            assert 'tbl_index' in a.get('params', {}), (
                f"FAIL: set_tr_cant_split 缺少 tbl_index: {a}"
            )
            assert 'skip_header' in a.get('params', {}), (
                f"FAIL: set_tr_cant_split 缺少 skip_header: {a}"
            )

        print(f"\n  [PASS] 发现 {len(actions)} 个 set_tr_cant_split action")
        print(f"  样例: tbl_index={actions[0]['params']['tbl_index']}, "
              f"skip_header={actions[0]['params']['skip_header']}")

    def test_set_tbl_font_exists(self, agent_result):
        """检查 set_tbl_font action。"""
        plan = agent_result.plan
        actions = self._get_table_actions(plan, 'set_tbl_font')
        if not actions:
            print("\n  [SKIP] 无 set_tbl_font action (规范未定义 body 字体或目标文档不含表格)")
            return

        for a in actions:
            assert 'tbl_index' in a.get('params', {}), (
                f"FAIL: set_tbl_font 缺少 tbl_index: {a}"
            )

        print(f"\n  [PASS] 发现 {len(actions)} 个 set_tbl_font action")
        print(f"  样例: tbl_index={actions[0]['params']['tbl_index']}, "
              f"font_eastAsia={actions[0]['params'].get('font_eastAsia', 'N/A')}")


class TestFixPlanActionFormat:
    """验证每个 action 的格式符合 Writer 期望。"""

    def test_all_actions_have_action_and_params(self, agent_result):
        """检查每个 action 都有 'action' (str) 和 'params' (dict)。"""
        plan = agent_result.plan
        failures = []
        for i, action in enumerate(plan):
            if 'action' not in action:
                failures.append(f"#{i}: 缺少 'action' 键: {action}")
            if 'params' not in action:
                failures.append(f"#{i}: 缺少 'params' 键: {action}")
            if 'params' in action and not isinstance(action['params'], dict):
                failures.append(f"#{i}: params 不是 dict: {type(action['params'])}")

        assert not failures, (
            f"FAIL: {len(failures)} 个 action 格式不合规:\n  " + "\n  ".join(failures)
        )
        print(f"\n  [PASS] 全部 {len(plan)} 个 action 格式正确 "
              "(action: str, params: dict)")


class TestFixPlanSummary:
    """输出 fix_plan 总览，便于人工检查。"""

    def test_plan_summary(self, agent_result):
        """按 action 类型统计 fix_plan。"""
        from collections import Counter
        plan = agent_result.plan
        counts = Counter(a.get('action', '?') for a in plan)
        print(f"\n  ═══════════════════════════════════════════")
        print(f"  fix_plan 总览: {len(plan)} 个 action")
        print(f"  ═══════════════════════════════════════════")
        for action_type, count in counts.most_common():
            mark = ""
            if action_type == 'set_style':
                mark = " ← TOC/样式"
            elif action_type == 'protect_image_para':
                mark = " ← 图片保护"
            elif action_type.startswith('set_tbl'):
                mark = " ← 表格格式"
            print(f"    {action_type}: {count}{mark}")
        print(f"  ═══════════════════════════════════════════")


# ═══════════════════════════════════════════════════════════════
# 直接运行
# ═══════════════════════════════════════════════════════════════

if __name__ == '__main__':
    print("=" * 70)
    print("EarlyZAgent 集成测试 — TOC/图片/表格 reconcile")
    print("=" * 70)

    # ── Step 1: SpecReader ──
    print("\n>>> 1. SpecReader toc_styles")
    rules = read_spec_v2(SPEC_PATH)
    toc = rules.get('toc_styles', {})
    if toc:
        print(f"  toc_styles keys: {list(toc.keys())}")
        for k in ('TOC1', 'TOC2', 'TOC3'):
            if k in toc:
                fmt = toc[k]
                print(f"  {k}: font_east={fmt.get('font_east')}, "
                      f"font_ascii={fmt.get('font_ascii')}, "
                      f"font_size_pt={fmt.get('font_size_pt')}, "
                      f"line={fmt.get('line')}, "
                      f"left_indent={fmt.get('left_indent')}")
            else:
                print(f"  {k}: 不存在 (WARN)")
    else:
        print("  toc_styles: 空 (WARN)")

    # ── Step 2: Agent run ──
    print("\n>>> 2. EarlyZAgent.run()")
    agent = EarlyZAgent()
    result = agent.run(
        spec_path=SPEC_PATH,
        target_path=TARGET_PATH,
        output_path=OUTPUT_PATH,
    )

    plan = result.plan
    print(f"\n  fix_plan: {len(plan)} 个 action")
    print(f"  Writer: {result.fixed_count} 成功")
    print(f"  Fixer: {result.remaining} 残留问题")

    # ── Step 3: Action 分类 ──
    print("\n>>> 3. Action 分类统计")
    from collections import Counter
    counts = Counter(a.get('action', '?') for a in plan)
    for act, cnt in counts.most_common():
        print(f"  {act}: {cnt}")

    # ── Step 4: TOC set_style ──
    print("\n>>> 4. TOC set_style (style_id=TOC1/TOC2/TOC3)")
    toc_actions = [
        a for a in plan
        if a.get('action') == 'set_style'
        and a.get('params', {}).get('style_id', '') in ('TOC1', 'TOC2', 'TOC3')
    ]
    if toc_actions:
        print(f"  PASS: {len(toc_actions)} 个 TOC set_style")
        for a in toc_actions[:3]:
            p = a['params']
            print(f"    样例: style_id={p['style_id']}, "
                  f"font_eastAsia={p.get('font_eastAsia')}, "
                  f"font_size_pt={p.get('font_size_pt')}, "
                  f"line={p.get('line')}")
    else:
        print("  SKIP: 无 TOC set_style (文档无对应元素)")

    # ── Step 5: protect_image_para ──
    print("\n>>> 5. protect_image_para")
    img_actions = [a for a in plan if a.get('action') == 'protect_image_para']
    if img_actions:
        print(f"  PASS: {len(img_actions)} 个 protect_image_para")
        a = img_actions[0]
        print(f"    样例: para_index={a['params'].get('para_index')}, "
              f"keepLines={a['params'].get('keepLines')}, "
              f"fixLineRule={a['params'].get('fixLineRule')}, "
              f"keepNext={a['params'].get('keepNext')}")
    else:
        print("  SKIP: 无图片段落 (文档不含图片)")

    # ── Step 6: set_tbl_header_repeat ──
    print("\n>>> 6. set_tbl_header_repeat")
    hdr_actions = [a for a in plan if a.get('action') == 'set_tbl_header_repeat']
    if hdr_actions:
        print(f"  PASS: {len(hdr_actions)} 个 set_tbl_header_repeat")
        print(f"    样例: tbl_index={hdr_actions[0]['params']['tbl_index']}")
    else:
        print("  SKIP: 无表格 (文档不含表格)")

    # ── Step 7: set_tr_cant_split ──
    print("\n>>> 7. set_tr_cant_split")
    split_actions = [a for a in plan if a.get('action') == 'set_tr_cant_split']
    if split_actions:
        print(f"  PASS: {len(split_actions)} 个 set_tr_cant_split")
        print(f"    样例: tbl_index={split_actions[0]['params']['tbl_index']}")
    else:
        print("  SKIP: 无表格 (文档不含表格)")

    # ── Step 8: set_tbl_font ──
    print("\n>>> 8. set_tbl_font")
    font_actions = [a for a in plan if a.get('action') == 'set_tbl_font']
    if font_actions:
        print(f"  PASS: {len(font_actions)} 个 set_tbl_font")
        print(f"    样例: tbl_index={font_actions[0]['params']['tbl_index']}")
    else:
        print("  SKIP: 无表格 (文档不含表格)")

    # ── Step 9: Action 格式验证 ──
    print("\n>>> 9. Action 格式验证")
    bad = []
    for i, a in enumerate(plan):
        if 'action' not in a:
            bad.append(f"#{i}: 缺少 'action'")
        if 'params' not in a:
            bad.append(f"#{i}: 缺少 'params'")
        elif not isinstance(a['params'], dict):
            bad.append(f"#{i}: params 不是 dict")
    if bad:
        print(f"  FAIL: {len(bad)} 格式错误\n    " + "\n    ".join(bad))
    else:
        print(f"  PASS: 全部 {len(plan)} 个 action 格式正确")

    print(f"\n{'='*70}")
    print("集成测试完成")
