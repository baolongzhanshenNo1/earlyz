"""
EarlyZ_Rename_UI 表格操作 OOXML 级验证
测试: set_tbl_header_repeat, set_tr_cant_split, set_tbl_font
"""
import shutil
import zipfile
from pathlib import Path
from lxml import etree

# ── 常量 ──
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DOCX = PROJECT_ROOT / "output" / "毕业设计.docx"
TEST_DIR = PROJECT_ROOT / "tests" / "_table_test_output"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# 导入 writer 模块
import sys
sys.path.insert(0, str(PROJECT_ROOT))
from earlyz.engine.writer import apply_fixes

# ── 准备 ──
TEST_DIR.mkdir(parents=True, exist_ok=True)
results = []

def test(name: str, condition: bool, detail: str = ""):
    """记录测试结果"""
    status = "✅ PASS" if condition else "❌ FAIL"
    msg = f"{status}: {name}"
    if detail:
        msg += f" — {detail}"
    results.append(msg)
    print(msg)


# ═══════════════════════════════════════════════════
# 测试 A: 原始文档基线
# ═══════════════════════════════════════════════════

print("=" * 70)
print("测试 A: 原始文档基线 — 确认修改前无 tblHeader/cantSplit")
print("=" * 70)

baseline_path = TEST_DIR / "baseline.docx"
shutil.copy2(SOURCE_DOCX, baseline_path)

with zipfile.ZipFile(baseline_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))

body = doc_xml.find(f"{{{W}}}body")
tables = list(body.iter(f"{{{W}}}tbl"))

# 检查 table 0 是否已有 tblHeader
tbl0 = tables[0]
tr0 = tbl0.find(f"{{{W}}}tr")
trPr0 = tr0.find(f"{{{W}}}trPr") if tr0 is not None else None
has_tbl_header = trPr0 is not None and trPr0.find(f"{{{W}}}tblHeader") is not None
test("A1: Table 0 修改前无 <w:tblHeader/>", not has_tbl_header)

# 检查 table 10 是否已有 tblHeader
tbl10 = tables[10]
tr10 = tbl10.find(f"{{{W}}}tr")
trPr10 = tr10.find(f"{{{W}}}trPr") if tr10 is not None else None
has_tbl_header_10 = trPr10 is not None and trPr10.find(f"{{{W}}}tblHeader") is not None
test("A2: Table 10 修改前无 <w:tblHeader/>", not has_tbl_header_10)

# 检查 table 0 所有行是否有 cantSplit
cant_split_count_0 = sum(
    1 for tr in tbl0.iter(f"{{{W}}}tr")
    if tr.find(f"{{{W}}}trPr") is not None
    and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None
)
test("A3: Table 0 修改前无 <w:cantSplit/>", cant_split_count_0 == 0)

# 检查 table 10 所有行是否有 cantSplit
cant_split_count_10 = sum(
    1 for tr in tbl10.iter(f"{{{W}}}tr")
    if tr.find(f"{{{W}}}trPr") is not None
    and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None
)
test("A4: Table 10 修改前无 <w:cantSplit/>", cant_split_count_10 == 0)

# ── 打印行数 ──
rows_0 = len(list(tbl0.iter(f"{{{W}}}tr")))
rows_10 = len(list(tbl10.iter(f"{{{W}}}tr")))
print(f"   Table 0 行数: {rows_0}, Table 10 行数: {rows_10}")


# ═══════════════════════════════════════════════════
# 测试 B: 对 Table 0 执行 set_tbl_header_repeat
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试 B: Table 0 — set_tbl_header_repeat(tbl_index=0)")
print("=" * 70)

test_b_path = TEST_DIR / "test_b_tbl_header.docx"
shutil.copy2(SOURCE_DOCX, test_b_path)

logs = apply_fixes(
    [{"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}}],
    test_b_path
)
print(f"   Writer 日志: {logs}")

with zipfile.ZipFile(test_b_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))

body = doc_xml.find(f"{{{W}}}body")
tables = list(body.iter(f"{{{W}}}tbl"))
tbl = tables[0]

# 验证 1: tblHeader 出现在第一行 trPr 中
tr = tbl.find(f"{{{W}}}tr")
trPr = tr.find(f"{{{W}}}trPr")
tbl_header_el = trPr.find(f"{{{W}}}tblHeader") if trPr is not None else None
test("B1: Table 0 第一行 trPr 中存在 <w:tblHeader/>", tbl_header_el is not None)

# 验证 2: 其他表格不受影响
tbl1 = tables[1]
tr1 = tbl1.find(f"{{{W}}}tr")
trPr1 = tr1.find(f"{{{W}}}trPr") if tr1 is not None else None
has_header_on_tbl1 = trPr1 is not None and trPr1.find(f"{{{W}}}tblHeader") is not None
test("B2: Table 1（相邻表）不受影响，仍无 tblHeader", not has_header_on_tbl1)

# 验证 3: tblHeader 只在第一行
header_count = len(list(tbl.iter(f"{{{W}}}tblHeader")))
test("B3: Table 0 中 <w:tblHeader/> 只出现在第一行（不扩散到其他行）", header_count == 1)

# 验证 4: 写入日志应为 OK
test("B4: Writer 返回 [OK] 日志", "[OK" in logs[0] and "set_tbl_header_repeat" in logs[0])


# ═══════════════════════════════════════════════════
# 测试 C: 对 Table 0 继续执行 set_tr_cant_split
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试 C: Table 0 — set_tr_cant_split(tbl_index=0, skip_header=True)")
print("=" * 70)

test_c_path = TEST_DIR / "test_c_tr_cant_split.docx"
shutil.copy2(SOURCE_DOCX, test_c_path)

logs = apply_fixes([
    {"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}},
    {"action": "set_tr_cant_split", "params": {"tbl_index": 0, "skip_header": True}},
], test_c_path)
for l in logs:
    print(f"   Writer 日志: {l}")

with zipfile.ZipFile(test_c_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))

body = doc_xml.find(f"{{{W}}}body")
tables = list(body.iter(f"{{{W}}}tbl"))
tbl = tables[0]

# 验证: cantSplit 出现在数据行中（跳过第一行表头）
all_rows = list(tbl.iter(f"{{{W}}}tr"))
data_rows = all_rows[1:]  # skip header
header_row = all_rows[0]

cant_split_in_data = sum(
    1 for tr in data_rows
    if tr.find(f"{{{W}}}trPr") is not None
    and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None
)
test(f"C1: 数据行（除表头外 {len(data_rows)} 行）全部有 <w:cantSplit/>",
     cant_split_in_data == len(data_rows),
     f"{cant_split_in_data}/{len(data_rows)} 行有 cantSplit")

# 验证: 表头行不应有 cantSplit（skip_header=True）
head_trPr = header_row.find(f"{{{W}}}trPr")
head_has_cantsplit = head_trPr is not None and head_trPr.find(f"{{{W}}}cantSplit") is not None
test("C2: 表头行（skip_header=True）无 <w:cantSplit/>", not head_has_cantsplit)

# 验证: cantSplit 属性值确认为 "true"
sample_tr = data_rows[0]
sample_cs = sample_tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit")
test("C3: <w:cantSplit w:val=\"true\"/> 属性值正确",
     sample_cs.get(f"{{{W}}}val") == "true",
     f'val="{sample_cs.get(f"{{{W}}}val")}"')


# ═══════════════════════════════════════════════════
# 测试 D: Table 10 — 完整操作
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试 D: Table 10（测试用例表）— 完整操作")
print("=" * 70)

test_d_path = TEST_DIR / "test_d_table10.docx"
shutil.copy2(SOURCE_DOCX, test_d_path)

logs = apply_fixes([
    {"action": "set_tbl_header_repeat", "params": {"tbl_index": 10}},
    {"action": "set_tr_cant_split", "params": {"tbl_index": 10, "skip_header": True}},
], test_d_path)
for l in logs:
    print(f"   Writer 日志: {l}")

with zipfile.ZipFile(test_d_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))

body = doc_xml.find(f"{{{W}}}body")
tables = list(body.iter(f"{{{W}}}tbl"))
tbl = tables[10]

# 验证: tblHeader
tr = tbl.find(f"{{{W}}}tr")
trPr = tr.find(f"{{{W}}}trPr")
tbl_header = trPr.find(f"{{{W}}}tblHeader") if trPr is not None else None
test("D1: Table 10 第一行有 <w:tblHeader/>", tbl_header is not None)

# 验证: cantSplit 在数据行
all_rows_10 = list(tbl.iter(f"{{{W}}}tr"))
data_rows_10 = all_rows_10[1:]
header_row_10 = all_rows_10[0]

data_cant_split = sum(
    1 for tr in data_rows_10
    if tr.find(f"{{{W}}}trPr") is not None
    and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None
)
test(f"D2: Table 10 数据行全部有 <w:cantSplit/> ({len(data_rows_10)}行)",
     data_cant_split == len(data_rows_10),
     f"{data_cant_split}/{len(data_rows_10)} 行有 cantSplit")

# 验证: 表头行无 cantSplit
head_trPr_10 = header_row_10.find(f"{{{W}}}trPr")
head_has_cs_10 = head_trPr_10 is not None and head_trPr_10.find(f"{{{W}}}cantSplit") is not None
test("D3: Table 10 表头行无 <w:cantSplit/>", not head_has_cs_10)


# ═══════════════════════════════════════════════════
# 测试 E: 边界情况
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试 E: 边界情况")
print("=" * 70)

# ── E1: tbl_index=999（不存在）→ 静默跳过，不崩溃 ──
test_e1_path = TEST_DIR / "test_e1_bad_index.docx"
shutil.copy2(SOURCE_DOCX, test_e1_path)

try:
    logs = apply_fixes([
        {"action": "set_tbl_header_repeat", "params": {"tbl_index": 999}},
        {"action": "set_tr_cant_split", "params": {"tbl_index": 999}},
    ], test_e1_path)
    no_crash = True
    for l in logs:
        print(f"   Writer 日志: {l}")
    test("E1: tbl_index=999（不存在）→ 静默跳过，不崩溃", no_crash)

    # 验证文件仍然可读
    with zipfile.ZipFile(test_e1_path, 'r') as z:
        doc_xml = etree.fromstring(z.read('word/document.xml'))
    test("E1b: 操作后文件仍为有效 docx", True)
except Exception as e:
    test("E1: tbl_index=999（不存在）→ 崩溃（BUG）", False, str(e))


# ── E2: 对已设 tblHeader 的表再执行一次 → 不重复添加 ──
test_e2_path = TEST_DIR / "test_e2_duplicate_header.docx"
shutil.copy2(SOURCE_DOCX, test_e2_path)

# 第一次
apply_fixes([{"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}}], test_e2_path)

with zipfile.ZipFile(test_e2_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))
tbl = list(doc_xml.find(f"{{{W}}}body").iter(f"{{{W}}}tbl"))[0]
count_before = len(list(tbl.iter(f"{{{W}}}tblHeader")))
print(f"   第一次操作后 tblHeader 计数: {count_before}")

# 第二次
apply_fixes([{"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}}], test_e2_path)

with zipfile.ZipFile(test_e2_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))
tbl = list(doc_xml.find(f"{{{W}}}body").iter(f"{{{W}}}tbl"))[0]
count_after = len(list(tbl.iter(f"{{{W}}}tblHeader")))
print(f"   第二次操作后 tblHeader 计数: {count_after}")

test("E2: 对已设 tblHeader 的表再执行 → tblHeader 不重复添加", count_after == 1,
     f"count_before={count_before}, count_after={count_after}")


# ── E3: set_tr_cant_split 对空表（0行）→ 不崩溃 ──
# 手动创建一个 0 行表格很难走正常代码路径，这里测试 skip_header=False
test_e3_path = TEST_DIR / "test_e3_no_skip_header.docx"
shutil.copy2(SOURCE_DOCX, test_e3_path)

try:
    logs = apply_fixes([
        {"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}},
        {"action": "set_tr_cant_split", "params": {"tbl_index": 0, "skip_header": False}},
    ], test_e3_path)

    with zipfile.ZipFile(test_e3_path, 'r') as z:
        doc_xml = etree.fromstring(z.read('word/document.xml'))
    tbl = list(doc_xml.find(f"{{{W}}}body").iter(f"{{{W}}}tbl"))[0]
    all_rows = list(tbl.iter(f"{{{W}}}tr"))

    all_have_cs = sum(
        1 for tr in all_rows
        if tr.find(f"{{{W}}}trPr") is not None
        and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None
    )
    test(f"E3: skip_header=False → 所有行（含表头）均有 cantSplit ({len(all_rows)}行)",
         all_have_cs == len(all_rows),
         f"{all_have_cs}/{len(all_rows)} 行有 cantSplit")
except Exception as e:
    test("E3: skip_header=False 不崩溃", False, str(e))


# ── E4: set_tbl_font 测试 ──
test_e4_path = TEST_DIR / "test_e4_tbl_font.docx"
shutil.copy2(SOURCE_DOCX, test_e4_path)

try:
    logs = apply_fixes([
        {"action": "set_tbl_font", "params": {
            "tbl_index": 0,
            "font_eastAsia": "黑体",
            "font_ascii": "Courier New",
            "font_size_pt": 10.5,
        }},
    ], test_e4_path)
    print(f"   Writer 日志: {logs}")

    with zipfile.ZipFile(test_e4_path, 'r') as z:
        doc_xml_after = etree.fromstring(z.read('word/document.xml'))

    # 确认没报错
    test("E4a: set_tbl_font 不崩溃", "[OK" in logs[0])

    # 验证 table 0 中第一个 run 的字体
    tbl = list(doc_xml_after.find(f"{{{W}}}body").iter(f"{{{W}}}tbl"))[0]
    first_run = next(tbl.iter(f"{{{W}}}r"), None)
    if first_run is not None:
        rPr = first_run.find(f"{{{W}}}rPr")
        if rPr is not None:
            rf = rPr.find(f"{{{W}}}rFonts")
            if rf is not None:
                ea = rf.get(f"{{{W}}}eastAsia", "")
                asc = rf.get(f"{{{W}}}ascii", "")
                sz = rPr.find(f"{{{W}}}sz")
                sz_val = sz.get(f"{{{W}}}val", "") if sz is not None else ""
                test("E4b: set_tbl_font 字体生效",
                     ea == "黑体" and asc == "Courier New",
                     f"eastAsia={ea}, ascii={asc}")
                test("E4c: set_tbl_font 字号生效 (10.5pt → half-pts=21)",
                     sz_val == "21",
                     f"sz.val={sz_val}")
            else:
                test("E4b: rFonts 存在", False, "rPr 中无 rFonts")
        else:
            test("E4b: rPr 存在", False, "无 rPr")
    else:
        test("E4b: first run 存在", False, "表格无 run")
except Exception as e:
    test("E4: set_tbl_font 崩溃", False, str(e))


# ── E5: set_tbl_font tbl_index=999 → 静默跳过 ──
test_e5_path = TEST_DIR / "test_e5_font_bad_index.docx"
shutil.copy2(SOURCE_DOCX, test_e5_path)

try:
    logs = apply_fixes([
        {"action": "set_tbl_font", "params": {"tbl_index": 999, "font_eastAsia": "黑体"}},
    ], test_e5_path)
    test("E5: set_tbl_font tbl_index=999 → 静默跳过不崩溃", "[OK" in logs[0])
except Exception as e:
    test("E5: set_tbl_font tbl_index=999 → 崩溃（BUG）", False, str(e))


# ═══════════════════════════════════════════════════
# 测试 F: 验证两种操作同时执行不互相干扰
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试 F: 两个操作同时执行 — 不互相干扰")
print("=" * 70)

test_f_path = TEST_DIR / "test_f_combined.docx"
shutil.copy2(SOURCE_DOCX, test_f_path)

logs = apply_fixes([
    {"action": "set_tbl_header_repeat", "params": {"tbl_index": 0}},
    {"action": "set_tr_cant_split", "params": {"tbl_index": 0, "skip_header": True}},
    {"action": "set_tbl_font", "params": {"tbl_index": 0, "font_eastAsia": "宋体", "font_size_pt": 10}},
], test_f_path)
for l in logs:
    print(f"   Writer 日志: {l}")

with zipfile.ZipFile(test_f_path, 'r') as z:
    doc_xml = etree.fromstring(z.read('word/document.xml'))

tbl = list(doc_xml.find(f"{{{W}}}body").iter(f"{{{W}}}tbl"))[0]

# 验证 tblHeader
has_th = False
first_tr = tbl.find(f"{{{W}}}tr")
if first_tr is not None:
    trp = first_tr.find(f"{{{W}}}trPr")
    has_th = trp is not None and trp.find(f"{{{W}}}tblHeader") is not None
test("F1: 组合操作后 tblHeader 存在", has_th)

# 验证 cantSplit 在数据行
all_rows_f = list(tbl.iter(f"{{{W}}}tr"))
data_rows_f = all_rows_f[1:]
data_cs = sum(1 for tr in data_rows_f
              if tr.find(f"{{{W}}}trPr") is not None
              and tr.find(f"{{{W}}}trPr").find(f"{{{W}}}cantSplit") is not None)
test(f"F2: 组合操作后数据行全部有 cantSplit", data_cs == len(data_rows_f),
     f"{data_cs}/{len(data_rows_f)}")

# 验证字体
first_run = next(tbl.iter(f"{{{W}}}r"), None)
font_ok = False
if first_run is not None:
    rPr = first_run.find(f"{{{W}}}rPr")
    if rPr is not None:
        rf = rPr.find(f"{{{W}}}rFonts")
        if rf is not None:
            font_ok = rf.get(f"{{{W}}}eastAsia") == "宋体"
test("F3: 组合操作后字体修改生效", font_ok)


# ═══════════════════════════════════════════════════
# 汇总
# ═══════════════════════════════════════════════════

print()
print("=" * 70)
print("测试汇总")
print("=" * 70)
passed = sum(1 for r in results if r.startswith("✅"))
failed = sum(1 for r in results if r.startswith("❌"))
total = len(results)
print(f"总计: {total} 项 | ✅ PASS: {passed} | ❌ FAIL: {failed}")
if failed > 0:
    print("\n❌ 失败项:")
    for r in results:
        if r.startswith("❌"):
            print(f"   {r}")
print()

# 返回退出码（仅在直接运行时；模块被 import 时不得调用 exit——
# 否则 pytest 收集整目录会 INTERNALERROR / SystemExit 崩掉全量套件）
if __name__ == "__main__":
    exit(1 if failed > 0 else 0)
