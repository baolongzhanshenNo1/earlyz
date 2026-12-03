"""单元格语义分类：LLM 判断每个格子是标签/值/表头/空。

职责收缩到最小：给定一个单元格的内容，返回类型标签。
不再判断表格结构——结构由 table_detect.py 的线检测确定。
"""
from __future__ import annotations

# ══════════════════════════════════════════════════════════
# 极简 Prompt：单元格级二分类
# ══════════════════════════════════════════════════════════

CLASSIFY_PROMPT = """判断以下表格单元格内容的类型。只回答一个词：label, value, header, 或 empty。

- label: 字段名（姓名、性别、学号、家庭住址、收入来源 等）
- value: 填写的具体内容（张三、男、2024001、务农 等）  
- header: 表格的表头（姓名、年龄、与本人关系、工作或学习单位）
- empty: 空白单元格

单元格内容："{text}"

类型："""


def classify_cells(
    cell_texts: list[list[str]],
    llm_client,
    batch_size: int = 20,
) -> list[list[str]]:
    """对每个单元格分类，批量发给 LLM（减少 API 调用）。

    Returns: cells_type[ri][ci] = "label" | "value" | "header" | "empty"
    """
    nrows = len(cell_texts)
    if nrows == 0:
        return []

    # 展平所有非空单元格
    flat_items = []
    for ri in range(nrows):
        for ci in range(len(cell_texts[ri])):
            text = cell_texts[ri][ci].strip()
            if text:
                flat_items.append((ri, ci, text))

    if not flat_items:
        return [[("value" if cell_texts[ri][ci].strip() else "empty")
                 for ci in range(len(cell_texts[ri]))]
                for ri in range(nrows)]

    # 批量分类
    types: dict[tuple[int, int], str] = {}
    for batch_start in range(0, len(flat_items), batch_size):
        batch = flat_items[batch_start:batch_start + batch_size]
        batch_texts = [item[2] for item in batch]

        prompt = "\n---\n".join(
            CLASSIFY_PROMPT.replace("{text}", t) for t in batch_texts
        )
        prompt += "\n\n请按顺序输出每个单元格的类型（每行一个词）："

        resp = llm_client.chat(
            [{"role": "user", "content": prompt}],
            temperature=0.0, reasoning=False,
        )
        content = (resp.get("content") or "").strip()

        # 解析：每行一个词
        answers = [a.strip().lower() for a in content.split("\n") if a.strip()]
        valid_types = {"label", "value", "header", "empty"}

        for i, (ri, ci, _text) in enumerate(batch):
            if i < len(answers) and answers[i] in valid_types:
                types[(ri, ci)] = answers[i]
            else:
                types[(ri, ci)] = "value"  # 默认当作值

    # 重建矩阵
    result = []
    for ri in range(nrows):
        row = []
        for ci in range(len(cell_texts[ri])):
            key = (ri, ci)
            if key in types:
                row.append(types[key])
            else:
                row.append("value" if cell_texts[ri][ci].strip() else "empty")
        result.append(row)

    return result


def extract_fields(
    cell_texts: list[list[str]],
    cell_types: list[list[str]],
) -> list[dict]:
    """从分类结果中提取字段列表 [{key, value}]。

    规则：
    - label 后紧跟的第一个 value 或 header 后的第 N 个 value → 匹配
    - 同行的 label 和 value 配对
    - 表头行不产出字段
    """
    nrows = len(cell_texts)
    if nrows == 0:
        return []

    fields = []
    for ri in range(nrows):
        row_texts = cell_texts[ri]
        row_types = cell_types[ri]
        ncols = len(row_texts)

        # 检查是否是表头行：超过 50% 的单元格是 header 类型
        header_count = sum(1 for t in row_types if t == "header")
        if header_count > ncols * 0.4:
            continue  # 跳过表头行

        ci = 0
        while ci < ncols:
            t = row_types[ci]
            text = row_texts[ci].strip()
            if t == "label" and text:
                # 找下一个 value
                value = ""
                for vci in range(ci + 1, ncols):
                    if row_types[vci] in ("value", "empty") and row_texts[vci].strip():
                        value = row_texts[vci].strip()
                        ci = vci
                        break
                fields.append({"key": text, "value": value})
            elif t == "value" and text:
                # 孤立的 value（前面没有 label）
                # 尝试找同一行最近的 label
                pass
            ci += 1

    return fields
