"""扫描表单提取（v3）：OpenCV 线检测 → 单元格拓扑 → LLM 语义 → Word 生成。

架构：
  table_detect.extract_table_structure → 网格 + 合并单元格（确定性像素级）
  scan_form.OcrV6 → OCR 文字
  table_detect.assign_ocr_to_cells → 文字填入格子
  cell_classify.classify_cells → LLM 逐格分类（label/value/header/empty）
  form_generate.generate_form_docx → 镜像原表 docx（行列+合并+列宽）

关键：结构来自线检测（形态学过滤后线段），不是二值图、不是空间聚类。
"""
from __future__ import annotations

import time
from pathlib import Path

from ocr_providers import predict_ocr
import table_detect as _td
import cell_classify as _cc
import form_generate as _fg


def scan_form(img_path: str | Path, llm_client, title: str | None = None,
              config: dict | None = None) -> dict:
    """完整流程：线检测 → OCR → 单元格填充 → LLM 分类。

    config: §20 P2 capability 配置（ocr_provider 选择）；None → env/默认链。

    Returns:
      {
        "success": True/False,
        "title": str,
        "fields": [{key, value}, ...],
        "topology": {...},             # 网格拓扑（含合并格）
        "cell_texts": [[str]],         # OCR 文字矩阵
        "cell_types": [[str]],         # LLM 分类矩阵
        "merged_cells": [...],
      }
    """
    t0 = time.time()
    img_path = Path(img_path)

    # 1. 线检测 → 表格结构
    structure = _td.extract_table_structure(img_path)

    if not structure["topologies"]:
        # 无框线表 → 回退到旧版空间聚类
        import scan_form as _old
        r = _old.scan_form(img_path, llm_client, title, config=config)
        r["v3_fallback"] = True
        return r

    topo = structure["topologies"][0]
    merged = structure["merged_cells"][0] if structure["merged_cells"] else []

    # 2. OCR（provider seam：会话缓存，模型只加载一次）
    lines = predict_ocr(img_path, config=config)
    ocr_time = time.time() - t0

    # 3. OCR 文字 → 单元格
    cell_texts = _td.assign_ocr_to_cells(lines, topo, merged)

    # 4. LLM 分类
    cell_types = _cc.classify_cells(cell_texts, llm_client)

    # 4b. 字号换算：OCR 文字高度 → pt（假设图片宽 = 21cm A4）
    try:
        from statistics import median
        heights = [
            (max(p[1] for p in r["box"]) - min(p[1] for p in r["box"]))
            for r in lines if r.get("box")
        ]
        med_h = median(heights) if heights else 12
        img_w = topo.get("img_width") or 818
        px_per_cm = 21.0 / img_w
        font_pt = max(8.0, min(12.0, med_h * px_per_cm / 0.0353))
        topo["font_pt"] = round(font_pt, 1)
    except Exception:
        pass

    # 5. 字段提取（label 行 → key=label, value=同行值）
    fields = _cc.extract_fields(cell_texts, cell_types)

    # 5b. 多行表区域检测（表头行 + 数据行），供 LLM 用 row/col 精确填表
    data_tables = detect_data_tables(cell_texts, merged)

    # 标题：从第一行取最长文本
    if title is None:
        title = "扫描表单提取"
        if cell_texts:
            for t in cell_texts[0]:
                if len(t.strip()) >= 4:
                    title = t.strip()
                    break

    return {
        "success": True,
        "title": title,
        "fields": fields,
        "data_tables": data_tables,
        "topology": topo,
        "cell_texts": cell_texts,
        "cell_types": cell_types,
        "merged_cells": merged,
        "ocr_time_s": round(ocr_time, 1),
    }


def detect_data_tables(cell_texts: list[list[str]], merged_cells: list[dict] | None = None) -> list[dict]:
    """检测多行表区域：表头行（≥3 非空格 + 紧邻下行全空）+ 下方连续空数据行。

    返回 [{header_row, data_rows:[...], columns:[{col, header}]}]，
    供 LLM 用 {row, col, value} 模式按表头列精确填表。
    columns 排除纵向标签列（如"家庭成员情况"vMerge 起点——它不是数据列）。
    """
    nrows = len(cell_texts)
    if nrows == 0:
        return []
    ncols = len(cell_texts[0])
    merge_start = {}
    for mc in merged_cells or []:
        if mc["span_rows"] > 1:
            merge_start[(mc["row"], mc["col"])] = mc
    tables = []
    for ri in range(nrows):
        non_empty = [ci for ci in range(ncols) if cell_texts[ri][ci].strip()]
        if len(non_empty) < 3 or ri + 1 >= nrows:
            continue
        if not all(not cell_texts[ri + 1][cc].strip() for cc in range(ncols)):
            continue
        # 表头行确认 → 收集下方连续全空数据行
        data_rows = []
        for rr in range(ri + 1, nrows):
            if all(not cell_texts[rr][cc].strip() for cc in range(ncols)):
                data_rows.append(rr)
            else:
                break
        if not data_rows:
            continue
        # 列映射：排除纵向标签列（vMerge 起点格，如"家庭成员情况"）
        columns = []
        for ci in non_empty:
            if (ri, ci) in merge_start:
                continue
            columns.append({"col": ci, "header": cell_texts[ri][ci].strip()})
        if not columns:
            continue
        tables.append({
            "header_row": ri,
            "data_rows": data_rows,
            "columns": columns,
        })
    return tables


def expand_data_rows(
    cell_texts: list[list[str]],
    topology: dict,
    merged_cells: list[dict],
    flat_fields: list[dict] | None,
    data_tables: list[dict] | None,
) -> tuple[list[list[str]], dict, list[dict]]:
    """多行表数据行不足时自动加行（模仿人：差几行加几行）。

    触发：fields 中 {row, col, value} 的行号超过某个多行表区域的
    最后空数据行（如家庭成员表 data_rows=[9..13]，LLM 填 row=14 表示
    第 6 个成员）→ 在数据区末尾插入同等规格的空行
    （列宽/行高/边框继承区域规格，纵向合并标签自动延长），
    下方行号整体下移。
    """
    nrows = topology.get("rows", 0)
    ncols = topology.get("cols", 0)
    if nrows == 0 or ncols == 0:
        return cell_texts, topology, merged_cells
    # 拷贝：原地 insert 会污染调用方上下文（ctx.scan_cell_texts）
    cell_texts = [row[:] for row in cell_texts]
    topology = dict(topology)

    # 每个多行表区域需要追加的行数
    inserts: list[tuple[int, int]] = []  # (insert_at, need)
    dt_headers = {dt.get("header_row") for dt in (data_tables or [])}
    for dt in data_tables or []:
        d_rows = dt.get("data_rows") or []
        if not d_rows:
            continue
        d_start, d_end = d_rows[0], d_rows[-1]
        # 该区域可填的列（表头列映射）——row 扩展必须是"数据行按列填"，
        # 意见区/标签的 row/col（col 不在列映射）不触发加行
        dt_cols = {c.get("col") for c in dt.get("columns", [])}
        rows_used = []
        for f in flat_fields or []:
            if f.get("row") is None:
                continue
            try:
                r = int(f["row"])
            except (TypeError, ValueError):
                continue
            c = f.get("col")
            try:
                c = int(c) if c is not None else -1
            except (TypeError, ValueError):
                c = -1
            if r > d_end and r >= d_start and c in dt_cols:
                rows_used.append(r)
        if rows_used:
            need = max(0, max(rows_used) - d_end)
            if need > 0:
                inserts.append((d_end + 1, need))

    if not inserts:
        return cell_texts, topology, merged_cells

    # 按插入位置从后往前处理（避免位置偏移）
    inserts.sort(key=lambda x: -x[0])
    for insert_at, need in inserts:
        ref_row = insert_at - 1  # 参考行：复制其行内 gridSpan 合并结构
        # 参考行的行内合并（span_cols>1 的横向合并，如值格 C3-C4/C5-C7；
        # 不筛 span_rows——缩短前的延伸合并也在此行起点）
        ref_row_merges = [
            mc for mc in merged_cells
            if mc["row"] == ref_row and mc["span_cols"] > 1
        ]
        # 插入空行
        for _ in range(need):
            cell_texts.insert(insert_at, [""] * ncols)
        # 合并格：插入点及之后的行号 +need；跨插入点的纵向合并格处理：
        # 表头行的标签列 vMerge（如"家庭成员情况"）→ 延长覆盖新行；
        # 数据行值格向下延伸（如最后一行值格拉长到底）→ 缩短到插入点，
        # 让新行获得独立值格（模仿人加行：原拉长值格变普通行）
        new_merged = []
        for mc in merged_cells:
            m_row, m_span = mc["row"], mc["span_rows"]
            if m_row >= insert_at:
                mc2 = dict(mc)
                mc2["row"] = m_row + need
            elif m_row + m_span >= insert_at:
                mc2 = dict(mc)
                if m_row in dt_headers:
                    mc2["span_rows"] = m_span + need
                else:
                    mc2["span_rows"] = max(1, insert_at - m_row)
            else:
                mc2 = mc
            new_merged.append(mc2)
        # 新行复制参考行的行内横向合并（值格宽度一致，视觉无差异）
        for rm in ref_row_merges:
            for i in range(need):
                new_merged.append({
                    "row": insert_at + i, "col": rm["col"],
                    "span_cols": rm["span_cols"], "span_rows": 1,
                })
        merged_cells = new_merged
        # 行高线：新行高度 = 区域最后一行高度（继承规格）
        h_ys = list(topology.get("h_lines_y") or [])
        if len(h_ys) > insert_at + 1:
            step = max(1, h_ys[insert_at + 1] - h_ys[insert_at])
        elif len(h_ys) >= 2:
            step = max(1, h_ys[-1] - h_ys[-2])
        else:
            step = 10
        new_h_ys = h_ys[: insert_at + 1]
        for i in range(1, need + 1):
            new_h_ys.append(new_h_ys[-1] + step)
        new_h_ys.extend(h_ys[insert_at + 1 :])
        topology["h_lines_y"] = new_h_ys
        topology["rows"] = len(cell_texts)

    return cell_texts, topology, merged_cells


def generate_docx(
    sections_data: dict | None,
    flat_fields: list[dict],
    out_path: str | Path,
    title: str = "扫描表单提取",
    topology: dict | None = None,
    cell_texts: list[list[str]] | None = None,
    cell_types: list[list[str]] | None = None,
    merged_cells: list[dict] | None = None,
    # 向后兼容参数（v2 空间聚类路径）
    section_topos: list[dict] | None = None,
    all_cell_texts: list[list[list[str]]] | None = None,
    all_cell_types: list[list[list[str]]] | None = None,
    sections: list[dict] | None = None,
    v_lines_x: list[int] | None = None,
    data_tables: list[dict] | None = None,
) -> Path:
    """生成 docx：优先 v3 网格拓扑（topology+cell_texts+cell_types）。"""
    if topology and topology.get("rows", 0) > 0 and cell_texts:
        # 多行表数据行不足时自动加行（差几行加几行，模仿人）
        if flat_fields:
            cell_texts, topology, merged_cells = expand_data_rows(
                cell_texts, topology, merged_cells, flat_fields, data_tables
            )
        return _fg.generate_form_docx(
            topology=topology,
            cell_texts=cell_texts,
            cell_types=cell_types or [],
            merged_cells=merged_cells or [],
            out_path=out_path,
            title=title,
            flat_fields=flat_fields,
        )
    # 回退：旧版（sections_data 路径）
    import scan_form as _old
    return _old.generate_docx(sections_data, flat_fields, out_path, title)
