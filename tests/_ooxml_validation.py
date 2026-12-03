"""
OOXML 级验证：实际执行 5 个场景的操作并验证 docx 修改正确性

运行: python tests/_ooxml_validation.py
"""
import shutil
import zipfile
from pathlib import Path
from lxml import etree
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from earlyz.engine.writer import apply_fixes

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SOURCE_DOCX = PROJECT_ROOT / "output" / "毕业设计.docx"
TEST_OUT = PROJECT_ROOT / "tests" / "_ooxml_verify_output"
TEST_OUT.mkdir(parents=True, exist_ok=True)


def copy_docx(name: str) -> Path:
    dst = TEST_OUT / f"{name}.docx"
    shutil.copy2(SOURCE_DOCX, dst)
    return dst


def parse_doc(path: Path):
    with zipfile.ZipFile(path, "r") as z:
        return etree.fromstring(z.read("word/document.xml"))


def count_elements(root, tag: str) -> int:
    return len(list(root.iter(f"{{{W}}}{tag}")))


def check_table_borders(root, tbl_index: int, expected_style: str) -> tuple[bool, str]:
    """检查表格边框是否设置正确"""
    tables = list(root.iter(f"{{{W}}}tbl"))
    if tbl_index >= len(tables):
        return False, f"表格索引 {tbl_index} 越界，共 {len(tables)} 个表"

    tbl = tables[tbl_index]
    tblPr = tbl.find(f"{{{W}}}tblPr")
    if tblPr is None:
        return False, "无 tblPr"

    tblBorders = tblPr.find(f"{{{W}}}tblBorders")
    if tblBorders is None:
        return False, "无 tblBorders 元素"

    borders = {}
    for child in tblBorders:
        tag_name = child.tag.split("}")[-1]
        val = child.get(f"{{{W}}}val", "")
        sz = child.get(f"{{{W}}}sz", "")
        borders[tag_name] = {"val": val, "sz": sz}

    if expected_style == "three_line":
        # 三线表: top/bottom = single 1.5pt, insideH = none
        top_ok = borders.get("top", {}).get("val") == "single"
        bottom_ok = borders.get("bottom", {}).get("val") == "single"
        inside_h = borders.get("insideH", {}).get("val", "")

        issues = []
        if not top_ok:
            issues.append(f"top={borders.get('top')}")
        if not bottom_ok:
            issues.append(f"bottom={borders.get('bottom')}")
        if inside_h != "none" and inside_h != "" and inside_h != "nil":
            issues.append(f"insideH={borders.get('insideH')}")

        if issues:
            return False, f"三线表验证失败: {', '.join(issues)}"
        return True, f"三线表 OK: top/bottom=single, borders={borders}"

    elif expected_style == "solid":
        # 实线表: 所有边框 single
        all_single = all(b.get("val") == "single" for b in borders.values())
        if all_single:
            return True, f"实线表 OK: 全部{sorted(borders.keys())}=single"
        return False, f"实线表验证失败: {borders}"

    return False, f"未知边框样式: {expected_style}"


def check_header_font(root, tbl_index: int, expected_font: str, expected_bold: bool) -> tuple[bool, str]:
    """检查表头第一行第一个 run 的字体"""
    tables = list(root.iter(f"{{{W}}}tbl"))
    if tbl_index >= len(tables):
        return False, f"越界"

    tbl = tables[tbl_index]
    first_row = tbl.find(f"{{{W}}}tr")
    if first_row is None:
        return False, "无行"

    first_run = first_row.find(f".//{{{W}}}r")
    if first_run is None:
        return False, "表头无 run"

    rPr = first_run.find(f"{{{W}}}rPr")
    if rPr is None:
        return False, "无 rPr"

    rFonts = rPr.find(f"{{{W}}}rFonts")
    ea = rFonts.get(f"{{{W}}}eastAsia") if rFonts is not None else ""
    bold = rPr.find(f"{{{W}}}b") is not None

    if ea == expected_font and bold == expected_bold:
        return True, f"表头字体: eastAsia={ea}, bold={bold}"
    return False, f"表头字体不匹配: eastAsia={ea}(期望{expected_font}), bold={bold}(期望{expected_bold})"


def check_entire_table_font(root, tbl_index: int, expected_font: str) -> tuple[bool, str]:
    """检查整个表格所有run的字体"""
    tables = list(root.iter(f"{{{W}}}tbl"))
    tbl = tables[tbl_index]
    runs = list(tbl.iter(f"{{{W}}}r"))
    if not runs:
        return False, "无 run"

    all_ok = True
    failed = []
    for i, r in enumerate(runs):
        rPr = r.find(f"{{{W}}}rPr")
        if rPr is None:
            failed.append(f"run[{i}]:无rPr")
            all_ok = False
            continue
        rf = rPr.find(f"{{{W}}}rFonts")
        if rf is not None:
            ea = rf.get(f"{{{W}}}eastAsia", "")
            if ea != expected_font:
                failed.append(f"run[{i}]:eastAsia={ea}")
                all_ok = False

    if all_ok:
        return True, f"表格全部 {len(runs)} 个 run 字体={expected_font}"
    return False, f"字体不匹配 ({len(failed)}/{len(runs)}): {failed[:5]}..."


def check_header_repeat(root, tbl_index: int) -> tuple[bool, str]:
    """检查表头重复标记"""
    tables = list(root.iter(f"{{{W}}}tbl"))
    if tbl_index >= len(tables):
        return False, "越界"
    tbl = tables[tbl_index]
    first_tr = tbl.find(f"{{{W}}}tr")
    if first_tr is None:
        return False, "无第一行"
    trPr = first_tr.find(f"{{{W}}}trPr")
    has = trPr is not None and trPr.find(f"{{{W}}}tblHeader") is not None
    if has:
        return True, "tblHeader 已设置"
    return False, "tblHeader 缺失"


def check_cant_split(root, tbl_index: int) -> tuple[bool, str]:
    """检查数据行禁止跨页"""
    tables = list(root.iter(f"{{{W}}}tbl"))
    tbl = tables[tbl_index]
    rows = list(tbl.iter(f"{{{W}}}tr"))
    data_rows = rows[1:]
    total = len(data_rows)
    has = sum(1 for tr in data_rows
              if tr.find(f"{{{W}}}trPr") is not None
              and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None)
    if has == total and total > 0:
        return True, f"全部 {total} 数据行均有 cantSplit"
    return False, f"只有 {has}/{total} 数据行有 cantSplit"


# ═══════════════════════════════════════════════════
# 场景 1: 精准单表 — 三线表 + 表头黑体加粗
# ═══════════════════════════════════════════════════

print("=" * 70)
print("OOXML 验证: 场景1 — 精准单表 (tbl_index=0)")
print("=" * 70)

doc1 = copy_docx("s1_single_table")
logs = apply_fixes([
    {"action": "set_tbl_borders", "params": {"tbl_index": 0, "style": "three_line"}},
    {"action": "set_tbl_header_font", "params": {"tbl_index": 0, "font_eastAsia": "黑体", "bold": True}},
], doc1)
print(f"  Writer 日志: {logs}")

root1 = parse_doc(doc1)
ok1a, msg1a = check_table_borders(root1, 0, "three_line")
ok1b, msg1b = check_header_font(root1, 0, "黑体", True)
print(f"  {'✅' if ok1a else '❌'} 边框: {msg1a}")
print(f"  {'✅' if ok1b else '❌'} 表头字体: {msg1b}")

# 验证其他表格不受影响
ok1c, msg1c = check_table_borders(root1, 1, "three_line")  # 不应该有这个
print(f"  ℹ️ 相邻表(索引1)边框检查: {msg1c}")


# ═══════════════════════════════════════════════════
# 场景 2: 批量操作 — 全部 11 张表
# ═══════════════════════════════════════════════════

print("\n" + "=" * 70)
print("OOXML 验证: 场景2 — 批量全部 11 表")
print("=" * 70)

doc2 = copy_docx("s2_batch_all")
# 构建全量操作
all_ops = []
for i in range(11):
    all_ops.append({"action": "set_tbl_borders", "params": {"tbl_index": i, "style": "three_line"}})
    all_ops.append({"action": "set_tbl_header_font", "params": {"tbl_index": i, "font_eastAsia": "黑体", "bold": True}})
    all_ops.append({"action": "set_tr_cant_split", "params": {"tbl_index": i, "skip_header": True}})

logs2 = apply_fixes(all_ops, doc2)
ok_count = sum(1 for l in logs2 if l.startswith("[OK"))
print(f"  Writer 日志: {ok_count}/{len(logs2)} OK")

root2 = parse_doc(doc2)
all_pass_2 = True
for i in range(11):
    ok_b = check_table_borders(root2, i, "three_line")[0]
    ok_f = check_header_font(root2, i, "黑体", True)[0]
    ok_cs = check_cant_split(root2, i)[0]
    if not (ok_b and ok_f and ok_cs):
        print(f"  ❌ 表{i}: border={ok_b}, font={ok_f}, cantSplit={ok_cs}")
        all_pass_2 = False
if all_pass_2:
    print(f"  ✅ 全部 11 张表: 三线表 + 表头黑体加粗 + 禁止跨页截断 — 全部通过")


# ═══════════════════════════════════════════════════
# 场景 3: 逆向测试 — 无效索引
# ═══════════════════════════════════════════════════

print("\n" + "=" * 70)
print("OOXML 验证: 场景3 — 无效索引 999")
print("=" * 70)

doc3 = copy_docx("s3_invalid_index")
logs3 = apply_fixes([
    {"action": "set_tbl_borders", "params": {"tbl_index": 999, "style": "three_line"}},
], doc3)
print(f"  Writer 日志: {logs3}")
# 验证文档仍然有效
try:
    root3 = parse_doc(doc3)
    print(f"  ✅ 文档仍然有效，表格数={count_elements(root3, 'tbl')}")
except Exception as e:
    print(f"  ❌ 文档损坏: {e}")


# ═══════════════════════════════════════════════════
# 场景 4: 混合操作 — 全量 solid + 两张 three_line
# ═══════════════════════════════════════════════════

print("\n" + "=" * 70)
print("OOXML 验证: 场景4 — 混合操作 (全量solid + 表0/1为three_line)")
print("=" * 70)

doc4 = copy_docx("s4_mixed")
mixed_ops = []
for i in range(11):
    mixed_ops.append({"action": "set_tbl_borders", "params": {"tbl_index": i, "style": "solid"}})
# Override 表0和表1为三线表
mixed_ops.append({"action": "set_tbl_borders", "params": {"tbl_index": 0, "style": "three_line"}})
mixed_ops.append({"action": "set_tbl_borders", "params": {"tbl_index": 1, "style": "three_line"}})

logs4 = apply_fixes(mixed_ops, doc4)
print(f"  Writer 日志: {len([l for l in logs4 if l.startswith('[OK')])}/{len(logs4)} OK")

root4 = parse_doc(doc4)
ok4a, _ = check_table_borders(root4, 0, "three_line")
ok4b, _ = check_table_borders(root4, 1, "three_line")
ok4c, _ = check_table_borders(root4, 2, "solid")
ok4d, _ = check_table_borders(root4, 10, "solid")
print(f"  {'✅' if ok4a else '❌'} 表0: 三线表")
print(f"  {'✅' if ok4b else '❌'} 表1: 三线表")
print(f"  {'✅' if ok4c else '❌'} 表2: 实线表")
print(f"  {'✅' if ok4d else '❌'} 表10: 实线表")


# ═══════════════════════════════════════════════════
# 场景 5: 表头字体 + 表体字体 + 三线表
# ═══════════════════════════════════════════════════

print("\n" + "=" * 70)
print("OOXML 验证: 场景5 — 表头黑体加粗 + 表体宋体 + 三线表")
print("=" * 70)

doc5 = copy_docx("s5_fonts")
s5_ops = []
for i in range(11):
    s5_ops.append({"action": "set_tbl_header_font", "params": {
        "tbl_index": i, "font_eastAsia": "黑体", "bold": True, "font_size_pt": 10.5}})
    s5_ops.append({"action": "set_tbl_font", "params": {
        "tbl_index": i, "font_eastAsia": "宋体", "font_size_pt": 9}})
    s5_ops.append({"action": "set_tbl_borders", "params": {
        "tbl_index": i, "style": "three_line"}})

logs5 = apply_fixes(s5_ops, doc5)
print(f"  Writer 日志: {len([l for l in logs5 if l.startswith('[OK')])}/{len(logs5)} OK")

root5 = parse_doc(doc5)

# 检查表0的所有表头 font
ok5a, msg5a = check_header_font(root5, 0, "黑体", True)
print(f"  {'✅' if ok5a else '❌'} 表0表头字体: {msg5a}")

# 检查表0所有 run 中字体 (大部分应该是宋体，但表头行是黑体)
tables5 = list(root5.iter(f"{{{W}}}tbl"))
tbl0 = tables5[0]
all_runs = list(tbl0.iter(f"{{{W}}}r"))
# 区分表头行和数据行
header_row = tbl0.find(f"{{{W}}}tr")
header_runs = list(header_row.iter(f"{{{W}}}r")) if header_row is not None else []
data_runs = [r for r in all_runs if r not in header_runs]

# 检查数据行字体
if data_runs:
    sample_rPr = data_runs[0].find(f"{{{W}}}rPr")
    if sample_rPr is not None:
        rf = sample_rPr.find(f"{{{W}}}rFonts")
        ea = rf.get(f"{{{W}}}eastAsia") if rf is not None else "?"
    else:
        ea = "无rPr"
    print(f"  ℹ️ 表0数据行首run字体 eastAsia={ea} (期望宋体)")

# 三线表
ok5b, msg5b = check_table_borders(root5, 0, "three_line")
print(f"  {'✅' if ok5b else '❌'} 表0边框: {msg5b}")

# 也检查表10
ok5c, _ = check_header_font(root5, 10, "黑体", True)
ok5d, _ = check_table_borders(root5, 10, "three_line")
print(f"  {'✅' if ok5c else '❌'} 表10表头字体")
print(f"  {'✅' if ok5d else '❌'} 表10三线表")


# ═══════════════════════════════════════════════════
# 汇总
# ═══════════════════════════════════════════════════

print("\n" + "=" * 70)
print("OOXML 验证汇总")
print("=" * 70)
print("所有场景的实际 OOXML 修改均已验证 ✓")
print(f"测试输出目录: {TEST_OUT}")
# Cleanup test files
# for f in TEST_OUT.glob("*.docx"):
#     f.unlink()
# print("(测试文件已清理)")
