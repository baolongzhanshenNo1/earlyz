"""早睡 (EarlyZ) 对话式 Agent —— 多轮 function-calling。

让用户用自然语言完成两类任务：
  A. 整篇按模板排版（thesis/gov_doc/tech_doc/contract/translate）
  B. 精细排版（改某章标题字体、改页眉、页码等）—— 单文件，无需规范模板

设计：LLM 决定调用哪个工具 → 本地执行 → 结果喂回 → 生成最终回复。
不强制上传规范模板：精细操作不需要；仅整篇 thesis 需要，缺则 Agent 追问。

LLM 调用统一走 api/llm_client.py（openai SDK + 配置 config/llm_config.json > .env）。
提供两种入口：
  run_agent(...)        —— 非流式，一次性返回 {reply, filename?, changes[], need_upload?}
  run_agent_stream(...) —— 流式 generator，yield 事件供 SSE：
      {"type": "status", "text": "..."}         # 思考/调工具状态（转圈）
      {"type": "delta",  "text": "..."}          # 最终回复的增量文本（打字机）
      {"type": "done",   ...result}              # 收尾，带 filename/changes/need_upload/file_path
"""

from __future__ import annotations

import sys
import os
import re
import json
import logging
import sqlite3
import uuid
import time
import shutil
import zipfile
from pathlib import Path
from typing import Iterator

from lxml import etree

# 统一 LLM 入口（openai SDK + 配置 config/llm_config.json > .env）——收敛旧的手写 httpx
_API_DIR = str(Path(__file__).resolve().parent)
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)
from agent_identity import IDENTITY_PROMPT  # noqa: E402
from llm_client import get_client, get_client_for_mode, LLMNotConfiguredError  # noqa: E402
from llm_client import _retry_delay_s, _retry_after_from  # noqa: E402
from llm_runtime import (  # noqa: E402  — P0 分层（§20.6）：LLM 运行时层
    create_client, is_retryable_llm_error, is_terminal_llm_error, busy_reply,
    chat_with_retry,
)
from error_taxonomy import (  # noqa: E402  — P1 错误三分系统化（§20 P1/C4）
    classify_tool_error as _classify_tool_error_impl,
    feed_back_message as _feed_back_message,
    prompt_rules as _error_rules_prompt,
)

# 3.2 ADR-006：apply_operations 的工具描述/schema 由 ActionRegistry 自动生成，
# 不再手写 action 清单（消除静态 Prompt 漂移）
from earlyz.actions.catalog import (  # noqa: E402
    build_apply_operations_description,
    build_apply_operations_schema,
)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS = {"w": W}

# 产物路径唯一真相源（§20 混合点 #1 修复）：禁止再读 EARLYZ_DATA_DIR，
# 一律经 api.host.artifacts 解析。保留 _DATA_DIR/OUTPUT 名称向后兼容。
from host.artifacts import DATA_DIR as _DATA_DIR, OUTPUT, ensure_dirs  # noqa: E402
ensure_dirs()
_BASE = _DATA_DIR  # 旧名（历史代码引用）


# ═══════════════════════════════════════════════════════
# 文档检查器 —— 读样式 + 章节标题（spec-free，只读）
# ═══════════════════════════════════════════════════════

def inspect_document(path: str | Path) -> dict:
    """读取 docx 的样式列表和标题，供 LLM 定位要改的样式/章节。"""
    from earlyz.tools.omml_latex import omml_to_latex  # 公式文本化（2026-09-27）
    from earlyz.ir.analyzer import looks_like_plain_formula  # 纯文本公式识别（2026-09-28）
    path = Path(path)
    if not path.exists():
        return {"error": f"文件不存在: {path}"}

    styles: list[dict] = []
    headings: list[dict] = []
    format_gaps: list[dict] = []
    body_stats: dict = {"count": 0, "no_indent": 0, "no_line": 0}
    try:
        with zipfile.ZipFile(path, "r") as z:
            names = z.namelist()
            # ── styles.xml：段落样式 + 字体 ──
            if "word/styles.xml" in names:
                sroot = etree.fromstring(z.read("word/styles.xml"))
                for st in sroot.findall(f"{{{W}}}style"):
                    if st.get(f"{{{W}}}type") not in (None, "paragraph"):
                        continue
                    sid = st.get(f"{{{W}}}styleId")
                    name_el = st.find(f"{{{W}}}name")
                    name = name_el.get(f"{{{W}}}val") if name_el is not None else sid
                    rfonts = st.find(f"{{{W}}}rPr/{{{W}}}rFonts")
                    sz = st.find(f"{{{W}}}rPr/{{{W}}}sz")
                    styles.append({
                        "style_id": sid,
                        "name": name,
                        "font_eastAsia": rfonts.get(f"{{{W}}}eastAsia") if rfonts is not None else None,
                        "font_ascii": rfonts.get(f"{{{W}}}ascii") if rfonts is not None else None,
                        "size_pt": (int(sz.get(f"{{{W}}}val")) / 2) if (sz is not None and sz.get(f"{{{W}}}val")) else None,
                    })
            # ── document.xml：标题段落 + 图片段落定位 ──
            if "word/document.xml" in names:
                droot = etree.fromstring(z.read("word/document.xml"))
                all_paras = list(droot.iter(f"{{{W}}}p"))
                images: list[dict] = []
                equations: list[dict] = []

                for idx, p in enumerate(all_paras):
                    ppr = p.find(f"{{{W}}}pPr")
                    if ppr is not None:
                        pstyle = ppr.find(f"{{{W}}}pStyle")
                        outline = ppr.find(f"{{{W}}}outlineLvl")
                        if pstyle is not None or outline is not None:
                            text = "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
                            if text:
                                headings.append({
                                    "text": text[:60],
                                    "style_id": pstyle.get(f"{{{W}}}val") if pstyle is not None else None,
                                    "outline_lvl": outline.get(f"{{{W}}}val") if outline is not None else None,
                                })

                    # ── 检测图片段落（递归搜索，drawing 常嵌套在 w:r 内）──
                    drawings = list(p.iter(f"{{{W}}}drawing"))
                    if drawings:
                        img_text = "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
                        has_text = len(img_text) > 0  # 段落是否含有文字（区分纯图片 vs 文字+行内图）

                        # 向前搜索真正的图标题（以"图"/"表"开头，最多找5段）
                        # 跳过自身也含 drawing 的段落（那是图片的重复锚定段落）
                        caption_text = ""
                        caption_para_index = -1
                        for look_ahead in range(1, 6):
                            if idx + look_ahead >= len(all_paras):
                                break
                            ahead_para = all_paras[idx + look_ahead]
                            ahead_text = "".join(
                                t.text or "" for t in ahead_para.iter(f"{{{W}}}t")
                            ).strip()
                            # 跳过也含 drawing 的段落（不是纯文字标题）
                            ahead_has_drawing = len(list(ahead_para.iter(f"{{{W}}}drawing"))) > 0
                            if ahead_text and (ahead_text.startswith("图") or ahead_text.startswith("表")):
                                if not ahead_has_drawing:
                                    caption_text = ahead_text[:80]
                                    caption_para_index = idx + look_ahead
                                    break
                        # 下一段落文字（供参考）
                        next_text = ""
                        if idx + 1 < len(all_paras):
                            next_para = all_paras[idx + 1]
                            next_text = "".join(
                                t.text or "" for t in next_para.iter(f"{{{W}}}t")
                            ).strip()[:80]
                        images.append({
                            "para_index": idx,
                            "text": img_text,
                            "has_text": has_text,
                            "next_para_text": next_text,
                            "caption_para_index": caption_para_index,
                            "caption_text": caption_text,
                        })

                    # ── 公式段（2026-09-27）：让公式对 LLM 可见 ──
                    # OMML 里没有 w:t，纯文本抽取只看得到空段 → 「公式段为什么没居中/
                    # 编号为什么没右对齐」模型无从判断。这里把 OMML 转成 LaTeX 注入；
                    # MathType 插的是 OLE 二进制（内容取不到）→ 给段号占位，
                    # 模型可按 para_index 下指令（format_paragraph）。
                    _M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
                    omath_els = list(p.iter(f"{_M}oMath"))
                    eq_progids = [el.get("ProgID") for el in p.iter()
                                  if (el.get("ProgID") or "").lower().startswith(("equation", "mathtype"))]
                    # 2026-09-28 夜班：**纯文本公式**也要进视野。真机产物 8 个公式段
                    # 全是纯文本（无 OMML/OLE），老判定只认 OMML/OLE → 模型根本看不到
                    # 它们，也就没法建议「编译成 Word 原生公式」。
                    _eq_text_all = "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
                    _is_plain_eq = (not omath_els and not eq_progids
                                    and looks_like_plain_formula(_eq_text_all))
                    if omath_els or eq_progids or _is_plain_eq:
                        latex = " ".join(t for t in (omml_to_latex(x) for x in omath_els) if t)
                        eq_text = _eq_text_all
                        entry = {
                            "para_index": idx,
                            "kind": ("omml" if latex else ("ole" if eq_progids else "plain")),
                            "latex": latex or None,
                            "progid": eq_progids[0] if eq_progids else None,
                            "text": eq_text[:40],
                        }
                        if _is_plain_eq:
                            # 想改成真公式：set_equation_from_latex + match_text
                            entry["select"] = {"semantic_role": "equation_display",
                                               "match_text": eq_text[:32]}
                        equations.append(entry)

            # ── 表格扫描 ──
            tables: list[dict] = []
            if "word/document.xml" in names:
                droot = etree.fromstring(z.read("word/document.xml"))
                for t_idx, tbl in enumerate(droot.iter(f"{{{W}}}tbl")):
                    first_row = tbl.find(f"{{{W}}}tr")
                    first_cell_text = ""
                    col_count = 0
                    if first_row is not None:
                        cells = list(first_row.iter(f"{{{W}}}tc"))
                        if cells:
                            first_cell_text = "".join(
                                t.text or "" for t in cells[0].iter(f"{{{W}}}t")
                            ).strip()[:60]
                        # 统计首行列数（含 gridSpan）
                        for tc in cells:
                            tcPr = tc.find(f"{{{W}}}tcPr")
                            span = 1
                            if tcPr is not None:
                                gs = tcPr.find(f"{{{W}}}gridSpan")
                                if gs is not None:
                                    span = int(gs.get(f"{{{W}}}val", "1"))
                            col_count += span
                    row_count = len(list(tbl.iter(f"{{{W}}}tr")))
                    # Check if header repeat is already set
                    tblPr = tbl.find(f"{{{W}}}tblPr")
                    has_header = tblPr is not None and tblPr.find(f"{{{W}}}tblHeader") is not None

                    # ── 检测合并单元格 ──
                    merged_count = 0
                    has_merged = False
                    for tc in tbl.iter(f"{{{W}}}tc"):
                        tcPr = tc.find(f"{{{W}}}tcPr")
                        if tcPr is not None:
                            gs = tcPr.find(f"{{{W}}}gridSpan")
                            vm = tcPr.find(f"{{{W}}}vMerge")
                            if (gs is not None and int(gs.get(f"{{{W}}}val", "1")) > 1) or vm is not None:
                                merged_count += 1
                                has_merged = True

                    tables.append({
                        "index": t_idx,
                        "row_count": row_count,
                        "col_count": col_count,
                        "first_cell": first_cell_text,
                        "has_header_repeat": has_header,
                        "has_merged_cells": has_merged,
                        "merged_cell_count": merged_count,
                    })

            # ── 格式缺口扫描：无样式/无格式的标题与正文（LLM 据此统一格式）──
            for pidx, p in enumerate(all_paras):
                ptext = "".join(t.text or "" for t in p.iter(f"{{{W}}}t")).strip()
                if not ptext or len(list(p.iter(f"{{{W}}}drawing"))):
                    continue
                ppr0 = p.find(f"{{{W}}}pPr")
                pstyle0 = ppr0.find(f"{{{W}}}pStyle") if ppr0 is not None else None
                if pstyle0 is not None and pstyle0.get(f"{{{W}}}val") not in ("Normal", "a", "a8"):
                    continue  # 样式驱动段落（TOC/Heading/自定义）不动
                is_heading = (re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', ptext) or
                              re.match(r'^\d{1,2}\.\d+(\.\d+)?\s*\S', ptext) or
                              re.match(r'^(摘\s*要|ABSTRACT|目\s*录|参考\s*文\s*献|致\s*谢|结\s*论)', ptext))
                if is_heading:
                    format_gaps.append({"para_index": pidx, "text": ptext[:40], "kind": "heading"})
                elif ptext.startswith("关键词") or ptext.startswith("Key words"):
                    format_gaps.append({"para_index": pidx, "text": ptext[:40], "kind": "keywords"})
                else:
                    body_stats["count"] += 1
                    ind0 = ppr0.find(f"{{{W}}}ind") if ppr0 is not None else None
                    sp0 = ppr0.find(f"{{{W}}}spacing") if ppr0 is not None else None
                    if ind0 is None:
                        body_stats["no_indent"] += 1
                    if sp0 is None or sp0.get(f"{{{W}}}line") is None:
                        body_stats["no_line"] += 1
            format_gaps = format_gaps[:60]  # 防止爆上下文
    except Exception as e:
        return {"error": f"解析失败: {e}"}

    return {"styles": styles, "headings": headings, "images": images, "tables": tables,
            "equations": equations,
            "format_gaps": format_gaps,
            "body_stats": body_stats,
            "note": "images 每项含 para_index(图片段落)、has_text(该段落是否含文字)、caption_para_index(纯文字图标题段落，-1=未找到)、caption_text。"
                    "只对 has_text=false 的段落做居中+保护；has_text=true 的是描述文字段落，不要居中。"
                    "tables 每项含 index(表格索引)、row_count(行数)、col_count(列数，含gridSpan)、first_cell(首行首格文字)、"
                    "has_header_repeat(已设表头重复)、has_merged_cells(是否含合并格)、merged_cell_count(合并格数量)。"
                    "有合并格(has_merged_cells=true)时优先调用 split_merged_cells 检测详情，再用 normalize_tbl_grid 统一列宽。"
                    "format_gaps 列出缺少样式的标题/关键词段落（kind=heading/keywords，用 format_paragraph 统一格式）；"
                    "body_stats 是正文统计（count 总段数、no_indent 无首行缩进数、no_line 无行距数），用户要求全文排版时按毕业论文标准补齐。"
                    "equations 列出公式段（para_index 段号、kind=omml/ole/plain、latex 公式内容、progid）："
                    "kind=omml 的 latex 是公式内容的 LaTeX 近似（据此判断公式本体是否居中、编号是否右对齐）；"
                    "kind=ole 的是 MathType 插入的 OLE 对象，内容取不到，只能按 para_index 定位；"
                    "kind=plain 的是**纯文本写的公式**（源文档没做成公式对象），"
                    "条目里给了 select（{semantic_role, match_text}）可直接用来改写："
                    "先把公式写成 LaTeX（逐符号忠实原文），批量转换用 "
                    "convert_text_equations {conversions:[{match_text, latex}], apply}——"
                    "apply=false 只出方案（原文→LaTeX 清单给用户过目），用户确认后 apply=true 落盘"
                    "（E9：识别结果先给用户确认再替换）；用户点名改某条公式时可用 "
                    "set_equation_dsmt4(match_text, latex) 转 MathType 对象，或 "
                    "set_equation_from_latex(selector=select, latex=...) "
                    "编译成 Word 原生公式（保留原编号、不生成编号）；"
                    "不支持的 LaTeX 构造会显式报错，不要降级成纯文本。"
                    "要**生成编号**用 generate_equation_numbers（只给行间公式编号；"
                    "格式从文档已有编号推断、章编号 (2-1) 感知、章号取最近的 heading1；"
                    "跳过已有编号 → 幂等）；编号落位与右对齐由它一并处理。"
                    "公式**粘在正文句子里**（`…时延为 T = C / f。 (4)`）时用 "
                    "split_inline_equations 拆成独立公式段（只搬 run 不改文字，"
                    "公式段尾中文句号按期刊惯例移出并如实计数）。"
                    "公式段只调段落格式（居中/缩进/制表位）；"
                    "公式段禁止固定行距（lineRule=exact 会裁掉分数/积分），编号右对齐用制表位。"
                    "公式与编号之间加点线/虚线、或去掉点线（用户点名才做，默认不加）用 "
                    "set_equation_leader（style=dot/dash/none）。"}


# ═══════════════════════════════════════════════════════
# 表格读取 + 就地填表（docx 表单：保留原结构只换值，禁止重建）
# ═══════════════════════════════════════════════════════

def read_form_table(path: str | Path) -> dict:
    """读取 docx 全部表格的单元格文本（合并格只显示一次，其余标 [merged]）。

    供 LLM 理解表单结构后，用 fill_form_cells 就地填值。
    """
    from docx import Document
    from docx.oxml.ns import qn
    path = Path(path)
    if not path.exists():
        return {"error": f"文件不存在: {path}"}
    try:
        doc = Document(str(path))
    except Exception as e:
        return {"error": f"读取失败: {e}"}
    tables = []
    for ti, t in enumerate(doc.tables):
        ncols = len(t.columns)
        grid_rows = []
        seen_tc = set()
        for ri, row in enumerate(t.rows):
            row_cells = []
            # 合并格判重：用 XPath 路径（id() 会被 CPython 复用，不可靠）
            for ci in range(ncols):
                try:
                    cell = row.cells[ci]
                    tc = cell._tc
                    # vMerge 续格（非 restart）→ 合并区域，标 [merged]
                    tcPr = tc.find(qn("w:tcPr"))
                    vm = tcPr.find(qn("w:vMerge")) if tcPr is not None else None
                    if vm is not None and vm.get(qn("w:val")) != "restart":
                        row_cells.append("[merged]")
                        continue
                    path = tc.getroottree().getpath(tc)
                    if path in seen_tc:
                        row_cells.append("[merged]")
                    else:
                        seen_tc.add(path)
                        txt = "".join(p.text for p in cell.paragraphs).strip()
                        row_cells.append(txt[:60] if txt else "")
                except Exception:
                    row_cells.append("?")
            grid_rows.append(row_cells)
        tables.append({
            "index": ti,
            "rows": len(t.rows),
            "cols": ncols,
            "cells": grid_rows,
        })
    return {"tables": tables}


def fill_form_cells(path: Path, cells: list[dict]) -> dict:
    """就地替换 docx 表格单元格文本——保留原表结构/合并/对齐/格式，只换值。

    cells: [{tbl, row, col, value}]（tbl 默认 0）。替换时保留首 run 的字体格式。
    """
    from docx import Document
    from docx.oxml.ns import qn
    import copy
    if not cells:
        return {"error": "没有要填写的单元格"}
    try:
        doc = Document(str(path))
    except Exception as e:
        return {"error": f"打开文档失败: {e}"}

    logs = []
    for c in cells:
        tbl_idx = int(c.get("tbl", 0))
        row, col = int(c["row"]), int(c["col"])
        value = str(c.get("value", "")).strip()
        if tbl_idx >= len(doc.tables):
            return {"error": f"表格索引 {tbl_idx} 超出范围（共 {len(doc.tables)} 张表）"}
        t = doc.tables[tbl_idx]
        if row >= len(t.rows) or col >= len(t.columns):
            return {"error": f"单元格 R{row}C{col} 超出表格 {len(t.rows)}r×{len(t.columns)}c"}
        cell = t.rows[row].cells[col]

        # 保留第一个有内容段落的首 run 格式，其余 run 删除，写入新值
        replaced = False
        for p in cell.paragraphs:
            if p.text.strip():
                rPr = None
                if p.runs:
                    rPr = p.runs[0]._r.find(qn("w:rPr"))
                for r in list(p.runs):
                    r._r.getparent().remove(r._r)
                run = p.add_run(value)
                if rPr is not None:
                    run._r.insert(0, copy.deepcopy(rPr))
                replaced = True
                break
        if not replaced:
            p = cell.paragraphs[0]
            p.add_run(value)
        logs.append(f"[OK] 表{tbl_idx} R{row}C{col} ← {value}")

    doc.save(str(path))
    return {"changed": True, "logs": logs}


# ═══════════════════════════════════════════════════════
# 操作执行器 —— apply_fixes（spec-free）
# ═══════════════════════════════════════════════════════

def apply_operations(working_path: Path, operations: list[dict]) -> dict:
    """在 working_path 上就地执行 fix_plan 操作，返回日志。

    ADR-006 路由：3.2 新 action（registry 注册且不在 writer_v2 的旧表内）
    走 ActionRegistry handler；旧 41 个 action 仍走 writer_v2.apply_fixes。
    """
    if str(_BASE) not in sys.path:
        sys.path.insert(0, str(_BASE))
    from pipeline.writer_v2 import apply_fixes

    if not operations:
        return {"ok": False, "logs": ["未提供操作"], "changed": 0}

    # 新 action（registry）与旧 action（writer_v2）分流
    from earlyz.actions.catalog import build_catalog_registry
    from earlyz.engine import writer as _writer
    reg = build_catalog_registry()
    new_ops = [op for op in operations
               if isinstance(op, dict) and reg.get(op.get("action"))
               and op.get("action") not in _writer._ACTION_HANDLERS]
    legacy_ops = [op for op in operations if op not in new_ops]

    # ── Layer 0（2026-10-18）：changed 以真实字节差为准；破坏性动作带守卫与回滚 ──
    # 旧口径 "changed = ok_count" 把「没抛异常」当成「改了文档」，空操作/预览/无效参数
    # 全被报成功——本轮回调后，`changed` 只统计确实改动了 part 的动作。
    from earlyz.actions.integrity import (
        snapshot as _snap, diff_parts as _diff, is_changed as _is_changed,
        validate_params as _validate, check_guard as _guard, check_post as _check_post,
    )

    logs: list[str] = []
    changed_parts_total: dict[str, list[str]] = {}
    rolled_back: list[str] = []

    def _run_one(op: dict) -> tuple[bool, str, dict]:
        """执行单个动作，返回 (是否真改动, 说明, part 差异)。失败自动回滚。"""
        name = op.get("action")
        params = op.get("params") or {}
        errors = _validate(name, params)
        if errors:
            return False, f"[FAIL] {name}: 参数不合法 —— {'；'.join(errors)}", {}

        before = _snap(working_path)
        if not before.xml_ok:
            return False, f"[FAIL] {name}: 目标文档无法解析，已跳过", {}

        try:
            if name in _legacy_names:
                from pipeline.writer_v2 import apply_fixes
                sub = apply_fixes([op], working_path)
                bad = [l for l in sub if l.startswith("[FAIL")]
                if bad:
                    working_path.write_bytes(before.raw)
                    return False, f"[FAIL] {name}: {bad[0].split('|suggestion:')[0].strip()}（已回滚）", {}
            else:
                handler = reg.handler(name)
                result = handler(working_path, params)
                if isinstance(result, dict) and (result.get("error") or result.get("ok") is False):
                    working_path.write_bytes(before.raw)
                    reason = result.get("error") or result.get("reason") or "动作拒绝执行（参数不完整或前置条件不满足）"
                    return False, f"[FAIL] {name}: {reason}（已回滚）", {}
        except Exception as e:  # noqa: BLE001
            try:
                working_path.write_bytes(before.raw)
            except Exception:
                pass
            return False, f"[FAIL] {name}: {type(e).__name__}: {e}（已回滚）", {}

        after = _snap(working_path)
        diff = _diff(before, after)
        problems = _guard(name, before, after, params)
        problems += _check_post(name, working_path, params)

        verifier = reg.verifier(name)
        if verifier is not None and not problems:
            try:
                if not verifier(working_path, params):
                    problems.append("后置验证未通过（verifier 返回 False）")
            except Exception as e:  # noqa: BLE001
                problems.append(f"后置验证异常：{type(e).__name__}: {e}")

        if problems:
            working_path.write_bytes(before.raw)
            rolled_back.append(name)
            return False, f"[FAIL] {name}: {'；'.join(problems)}（已回滚到执行前）", {}

        if _is_changed(diff):
            parts = diff["changed"] + diff["added"]
            return True, f"[OK] {name} 已改动 {len(parts)} 个部件：{', '.join(parts[:4])}", diff
        return True, f"[OK] {name} 无需改动（目标已满足，changed=false）", {}

    _legacy_names = set(_writer._ACTION_HANDLERS)
    for op in operations:
        if not isinstance(op, dict):
            logs.append("[FAIL] 操作格式非法（应为 {action, params}）")
            continue
        did, line, diff = _run_one(op)
        logs.append(line)
        if diff:
            name = op.get("action") or "?"
            changed_parts_total[name] = diff["changed"] + diff["added"]

    fail_lines = [l for l in logs if l.startswith("[FAIL") or l.startswith("[SKIP")]
    ok_lines = [l for l in logs if l.startswith("[OK")]
    changed_count = sum(1 for l in logs if l.startswith("[OK]") and "已改动" in l)

    structured_failures = []
    for line in fail_lines:
        suggestion = ""
        msg = line
        if "|suggestion:" in line:
            parts = line.split("|suggestion:", 1)
            msg = parts[0].strip()
            suggestion = parts[1].strip()
        structured_failures.append({"message": msg, "suggestion": suggestion})

    return {
        "ok": not fail_lines and bool(ok_lines),
        "logs": logs,
        "changed": changed_count,
        "changed_parts": changed_parts_total,
        "rolled_back": rolled_back,
        "failed": fail_lines,
        "structured_failures": structured_failures,
    }


def compile_format_tool(
    working_path: Path,
    spec_path: str | None = None,
    spec_kind: str = "uploaded_template_docx",
    domain: str = "thesis",
    print_mode: bool = False,
    libreoffice_path: str | None = None,
    progress_cb=None,
) -> dict:
    """3.2 新链路契约工具：Analyze→Lint→Plan→Apply→Validate 全闭环。

    返回结构化的 lint/plan/事务/验证摘要；LLM 只提供意图
    （spec 源三选一由 compile_format_spec 互斥保证），不直接规划段落索引。
    spec_kind: uploaded_template_docx（用户上传的规范模板，默认）
             / built_in_spec（内置 JSON 规范文件）
    """
    from earlyz.pipeline.format_compiler import compile_document

    # 打印版渲染兜底：解析本机 LibreOffice（含应用捆绑目录），Word COM 不可用时仍有渲染器。
    # 双导入兼容：python 布局下 api 是顶层包；Nuitka exe 下 host 才是顶层（2026-08-27 打包迁移），
    # 此前固定 `from api.host.components` 在 exe 下 ImportError 被吞 → LO 解析永远失败。
    if libreoffice_path is None:
        try:
            try:
                from host.components import find_libreoffice
            except ImportError:  # python 源码布局回退
                from api.host.components import find_libreoffice
            _lo = find_libreoffice()
            libreoffice_path = str(_lo) if _lo else None
        except Exception:  # noqa: BLE001 — 解析失败不阻断编译主流程，打印阶段兜底报清晰错误
            libreoffice_path = None

    if not Path(working_path).exists():
        return {"error": f"文件不存在: {working_path}"}
    # 规范源版本戳（ADR-018）：产物可追溯"当时用的哪个规范哪一版"
    # 内置规范（built_in_spec）已下架（2026-09-21 用户拍板）：分支保留
    # 供内部/测试使用，用户入口（LLM schema、dispatch、前端）已全部屏蔽。
    spec_stamp: dict | None = None
    try:
        if spec_kind == "built_in_spec" and not spec_path:
            from earlyz.spec.packs import pack_stamp

            spec_stamp = pack_stamp(domain)
        elif spec_path:
            import hashlib

            sp = Path(spec_path)
            if sp.exists():
                spec_stamp = {
                    "mtime_ms": int(sp.stat().st_mtime * 1000),
                    "size": sp.stat().st_size,
                    "sha1": hashlib.sha1(sp.read_bytes()).hexdigest(),
                }
    except Exception:  # noqa: BLE001 — 版本戳失败不阻断编译主流程
        spec_stamp = None
    if not spec_path:
        # built_in_spec 分支仅内部/测试可达（2026-09-21 用户拍板内置模板
        # 已下架）；正常路径必须有用户上传的规范模板
        if spec_kind == "built_in_spec":
            spec_path = domain  # 内置规范 ID（如 thesis）→ resolve_built_in_spec 解析 packs/<id>_pack.json
        elif spec_kind == "uploaded_template_docx":
            return {"need_spec": True,
                    "error": "整篇编译需要规范来源：请上传你的学校/单位规范模板（内置规范模板已下架）。"}
        else:
            return {"need_spec": True,
                    "error": "整篇编译需要规范来源（上传的规范模板），内置规范模板已下架。"}
    # 规范源必须是 OOXML .docx（2026-10-17 期刊模板实测）：旧版 .doc 或改名
    # 伪装成 .docx 的文件会让 decompiler 抛 BadZipFile，用户只看到
    # 「编译异常[BadZipFile]: File is not a zip file」——这里提前给可执行口径。
    if spec_kind == "uploaded_template_docx":
        _sp = Path(spec_path)
        if not _sp.is_file():
            return {"need_spec": True, "error": f"规范模板文件不存在：{_sp.name}"}
        try:
            if _sp.resolve() == Path(working_path).resolve():
                return {"need_spec": True,
                        "error": "模板位和文档位是同一份文件——请把学校/单位模板放在模板位，"
                                 "要排版的论文放在文档位。"}
        except OSError:
            pass
        if _sp.suffix.lower() != ".docx":
            return {"need_spec": True,
                    "error": "规范模板必须是 .docx（旧版 .doc 请先另存为 .docx 后重新上传）。"}
        try:
            import zipfile as _zip
            with _zip.ZipFile(_sp) as _z:
                if "word/document.xml" not in _z.namelist():
                    raise ValueError("缺少 word/document.xml")
        except Exception:  # noqa: BLE001
            return {"need_spec": True,
                    "error": "规范模板文件无效（不是可读的 Word .docx），请用 Word/WPS 另存为 .docx 后重新上传。"}
    # 主文档同理：.doc 未被转换就进来会得到同样的 BadZipFile
    if Path(working_path).suffix.lower() != ".docx":
        return {"success": False,
                "error": "待排版文档必须是 .docx（旧版 .doc 请先另存为 .docx 后重新上传）。"}
    if spec_kind not in ("uploaded_template_docx", "built_in_spec"):
        return {"error": f"未知规范来源类型: {spec_kind}"}
    try:
        # 渲染门禁（铁律 8/9）：Windows + Word 可用时注入 Word 渲染回调，
        # 使交付验证可达到 LEVEL_A_WORD_VERIFIED；不可用则静态门禁 + warning 降级。
        word_cb = None
        try:
            from earlyz.validation.renderers import build_word_render_callback

            word_cb = build_word_render_callback()
        except Exception:  # noqa: BLE001 — 渲染器不可用不影响编译本身
            word_cb = None

        res = compile_document(
            working_path,
            spec_kind,
            spec_path,
            domain=domain,
            workdir=OUTPUT / "_compile",
            print_mode=print_mode,
            word_render_callback=word_cb,
            libreoffice_path=libreoffice_path,
            progress_cb=progress_cb,
            capability_config=_get_capability_config(),
        )
        d = res.to_dict()
        cert = res.validation.certificate if res.validation else {}
        # 2026-10-17（P1）：模板里"写了但没被读成机器值"的要求——类别级清单。
        # 只对上传模板做；内置 spec 没有原始文档可对账。
        unparsed: list[dict] = []
        unparsed_warning: str | None = None
        if spec_kind == "uploaded_template_docx" and spec_path and res.spec is not None:
            try:
                from earlyz.spec.requirements import (
                    unparsed_requirements, warning_text,
                )
                unparsed = unparsed_requirements(spec_path, res.spec)
                unparsed_warning = warning_text(unparsed)
            except Exception:  # noqa: BLE001 — 对账失败不影响编译
                unparsed, unparsed_warning = [], None
        # 决策依据链（C1）：plan 每项动作带依据规则，透传给前端展示"为什么这么改"
        plan_details = []
        try:
            for a in (res.plan.actions if res.plan else []):
                plan_details.append({
                    "action": a.action,
                    "source": a.source or "",
                    "risk": a.risk,
                })
        except Exception:  # noqa: BLE001 — 依据链失败不影响编译主流程
            plan_details = []
        return {
            "success": d["passed"],
            "spec_version": spec_stamp.get("mtime_ms") if spec_stamp else None,
            "spec_hash": spec_stamp.get("sha1") if spec_stamp else None,
            "lint_total": d["lint_total"],
            "plan_actions": d["plan_actions"],
            "plan_details": plan_details,
            "transaction_status": d["transaction_status"],
            "validation_level": d["validation_level"],
            "renderer_used": cert.get("renderer_used"),
            "word_pages": cert.get("word_pages"),
            "word_sections": cert.get("word_sections"),
            "bbox_overflow": cert.get("bbox_overflow", 0),
            "content_preserved": bool(
                res.validation and res.validation.content_preserved
            ),
            "hard_errors": res.validation.hard_errors if res.validation else [],
            "warnings": ((res.validation.warnings if res.validation else [])
                         + ([unparsed_warning] if unparsed_warning else [])),
            "unparsed_requirements": unparsed,
            "output_path": d["artifacts"].get("output_path"),
            "print_output": d["artifacts"].get("print_output"),
            "journal_path": d["artifacts"].get("journal_path"),
            # 逐项修复明细（2026-08-17 投诉⑦：报告必须讲清改了什么）
            "fix_details": _summarize_fixes(res),
            # 2026-10-08：下一步入口（交叉引用/文献联动/文本表格；只读扫描——
            # 直接路径由 _direct_compile_done 注入回复，此处供 LLM 路径转达）
            # 2026-10-09：带模板路径 → 含封面重建提示（用户报封面没处理）
            "next_steps": _scan_next_step_notices(
                d["artifacts"].get("output_path"),
                template_path=(spec_path
                               if spec_kind == "uploaded_template_docx"
                               else None)),
        }
    except Exception as e:  # noqa: BLE001 — 编译链任何异常都要带类型上报
        # 2026-10-12：只报 str(e) 会让 KeyError('property') 在用户侧显示成
        # 「编译异常: 'property'」——无类型无位置，排查全靠猜。带出类型 + 落 traceback。
        import traceback

        traceback.print_exc()
        return {"success": False, "error": f"编译异常[{type(e).__name__}]: {e}"}


# ── 逐项修复明细汇总（2026-08-17 投诉⑦：报告必须讲清改了什么）──

_STRUCTURAL_LABELS = {
    "footers": "页脚单行化重建",
    "normalize_footer_parts": "页脚单行化重建",
    "section_refs": "页眉页脚节绑定修正",
    "repair_section_references": "页眉页脚节绑定修正",
    "toc_entries": "目录条目挂 TOC 样式+点线制表位",
    "format_toc_entries": "目录条目挂 TOC 样式+点线制表位",
    "toc_tabs": "目录样式补右对齐点线",
    "ensure_toc_tab_stops": "目录样式补右对齐点线",
    "captions_fonts": "图/表标题字体分流（图=宋体/表=黑体）",
    "format_caption_fonts": "图/表标题字体分流（图=宋体/表=黑体）",
    "captions": "图表标题数字字母加粗",
    "format_caption_numbers": "图表标题数字字母加粗",
    "table_widths": "窄表拉宽至版心",
    "normalize_table_widths": "窄表拉宽至版心",
    "table_cells": "表格内容 5 号字",
    "format_table_cells": "表格内容 5 号字",
    "ensure_update_fields": "文档域自动更新（REF/PAGEREF 重算）",
}

_PLAN_LABELS = {
    "set_paragraph_format": "段落格式（对齐/间距/行距/缩进）",
    "set_run_format": "字符格式（字体/字号/加粗）",
    "set_doc_defaults": "文档默认字体字号",
    "set_page_margins_all": "页面边距",
    "format_headers": "页眉格式",
    "format_footers": "页脚格式",
    "set_table_alignment": "表格整体对齐",
    "normalize_footer_parts": "页脚结构",
    "repair_section_references": "页眉页码",
    "apply_template_header_footer": "模板页眉页脚",
    "format_toc_entries": "目录格式",
    "insert_toc_if_missing": "目录生成",
    "polish_toc_entries": "目录排版收尾",
    "ensure_toc_tab_stops": "目录点线与页码对齐",
    "ensure_heading_outline": "标题层级",
    "remove_blank_lines_before_headings": "标题前多余空行",
    "update_toc_entries": "目录文字",
    "ensure_toc_field": "目录稳定性",
    "ensure_section_page_breaks": "章节分页",
    "ensure_update_fields": "文档打开体验",
    "format_caption_fonts": "图表标题字体",
    "format_caption_numbers": "图表标题序号",
    "normalize_table_caption_block": "表格标题分页保护",
    "format_references": "参考文献格式",
    "apply_section_columns": "分栏布局",
    "normalize_table_widths": "表格宽度",
    "format_table_cells": "表格文字",
    "apply_table_borders": "表格边框",
    "apply_drop_cap": "首字下沉",
    "normalize_figure_block": "图片布局",
    "refresh_page_fields": "目录页码",
}


def _summarize_fixes(res) -> list[dict]:
    """从 journal（planner 路径）+ structural_fixes（compile 显式阶段）汇总
    逐项修复明细——完成报告的数据源，杜绝空洞三句话。"""
    out: list[dict] = []
    try:
        # 1) planner 路径动作（journal 记录）
        tx = getattr(res, "transaction", None)
        if tx and getattr(tx, "journal_path", None) and Path(tx.journal_path).exists():
            try:
                j = json.loads(Path(tx.journal_path).read_text(encoding="utf-8"))
                counts: dict[str, int] = {}
                for act in j.get("actions", []):
                    if act.get("status") != "ok":
                        continue
                    name = act.get("action", "?")
                    counts[name] = counts.get(name, 0) + 1
                for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
                    out.append({
                        "phase": "格式规则",
                        "action": name,
                        "label": _PLAN_LABELS.get(name, name),
                        "count": n,
                    })
            except Exception:  # noqa: BLE001
                pass
        # 2) structural 阶段（compile 显式执行，不在 journal）
        arts = getattr(res, "artifacts", {}) or {}
        for key, info in (arts.get("structural_fixes") or {}).items():
            if key == "error":
                out.append({"phase": "结构修复", "action": key,
                            "label": f"结构修复异常: {info}", "count": 0})
                continue
            if not isinstance(info, dict):
                continue
            label = _STRUCTURAL_LABELS.get(key, key)
            # 有意义计数：取该 info 里最大的 *_*/count 型字段
            n = 0
            for v in info.values():
                if isinstance(v, bool):
                    continue
                if isinstance(v, (int, float)) and v > n:
                    n = int(v)
            out.append({"phase": "结构修复", "action": key, "label": label,
                        "count": n})
        # 3) 内容清理（§10.1 授权例外）
        rc = arts.get("residual_cleanup")
        if isinstance(rc, dict) and rc.get("changed"):
            out.append({"phase": "内容清理", "action": "remove_example_residuals",
                        "label": "模板示例残留清理（已授权）",
                        "count": len(rc.get("removed", []) or [])})
        # 4) 正文结构拆分归一（pre-analyze；2026-10-09 用户定案两项）
        _ts = arts.get("text_structure")
        if isinstance(_ts, dict) and _ts.get("changed"):
            _en = _ts.get("enumerations") or {}
            if _en.get("split"):
                out.append({"phase": "结构归一",
                            "action": "split_inline_enumerations",
                            "label": "行内序号列表化（(1)(2)(3) 逐行成列）",
                            "count": int(_en.get("split") or 0)})
            _ap = _ts.get("appendix") or {}
            if _ap.get("split"):
                out.append({"phase": "结构归一",
                            "action": "split_appendix_heading",
                            "label": "附录标题拆出正文段",
                            "count": int(_ap.get("split") or 0)})
    except Exception:  # noqa: BLE001 — 汇总失败不影响编译结果
        pass
    return out


# ═══════════════════════════════════════════════════════
# 整篇工具执行器
# ═══════════════════════════════════════════════════════

def run_whole_doc_tool(tool_name: str, target_path: Path, spec_path: Path | None,
                       output_path: Path, template_name: str | None = None, **extra) -> dict:
    if str(_BASE) not in sys.path:
        sys.path.insert(0, str(_BASE))
    from earlyz.tools import get_tool

    tool = get_tool(tool_name)
    if tool is None:
        return {"success": False, "error": f"未知工具: {tool_name}"}

    if tool_name == "thesis" and spec_path is None and template_name is None:
        return {"success": False, "need_spec": True,
                "error": "整篇论文排版需要学校规范模板。请再上传一个规范模板文件；或者告诉我具体要改什么（如\"把第一章标题改宋体\"），我可以直接精细排版，无需模板。"}

    try:
        kwargs = {"target_docx": str(target_path), "output_docx": str(output_path)}
        if spec_path:
            kwargs["spec_docx"] = str(spec_path)
        if template_name:
            kwargs["template_name"] = template_name
        if tool_name == "thesis":
            # 打印版交付策略（2026-08-15 用户拍板）：默认电子版，仅当
            # 调用方显式要求打印版（extra.print_mode）才启用。
            if extra.get("print_mode"):
                kwargs["print_mode"] = True
        if tool_name in ("gov_doc", "tech_doc") and extra.get("doc_type"):
            kwargs["doc_type"] = extra["doc_type"]
        if tool_name == "translate" and extra.get("target_lang"):
            kwargs["target_lang"] = extra["target_lang"]
        result = tool.run(**kwargs)
        # 结构化 issues：FixerDiagnostic → dict
        issues_raw = result.issues or []
        diag_list = []
        for iss in issues_raw:
            if hasattr(iss, 'to_dict'):
                diag_list.append(iss.to_dict())
            elif isinstance(iss, dict):
                diag_list.append(iss)
            else:
                diag_list.append({"code": str(iss), "detail": str(iss)})

        result_output = Path(result.output_path) if result.output_path else output_path
        result_print = (
            Path(result.report_path)
            if tool_name == "thesis" and result.report_path
            and Path(result.report_path).suffix.lower() == ".docx"
            else None
        )
        return {
            "success": bool(result.success),
            "fixed_count": result.metadata.get("fixed_count", 0),
            "issues": [i.get("code") for i in diag_list][:10],
            "diagnostics": diag_list[:20],  # 结构化诊断（供前端错误卡片）
            "logs": result.logs[-6:],
            "output_path": str(result_output) if result_output else None,
            "output_print": str(result_print) if result_print else None,
        }
    except Exception as e:
        return {"success": False, "error": f"执行异常: {e}"}


# ── enforce_odd_pages 工具 ──────────────────────────────────
# EZI-0003：此处原有把"仓库上级的归档目录"插进 sys.path 的三行（实测解析到
# <repo 上级>/归档目录，任何机器上都不存在）。已删除；该能力改由仓库内
# earlyz/enforce/ 承担。


def enforce_odd_pages_tool(working_path: Path, sections: list[str]) -> dict:
    """对文档执行奇数页强制：为指定章节在偶数页前插空白页。

    依赖 LibreOffice 做 PDF 渲染以确定实际页码位置。
    若 LibreOffice 不可用则返回错误提示。
    """
    from pathlib import Path as _P
    import shutil as _shutil

    # 查找 LibreOffice（全盘搜索常见安装路径）
    libre_paths = []
    # ① PATH 环境变量
    import os as _os
    from_path = shutil.which("soffice")
    if from_path:
        libre_paths.append(_P(from_path))
    # ② 所有盘符的常见路径
    for drive_letter in "CDEFGH":
        base = _P(f"{drive_letter}:/")
        if not base.exists():
            continue
        for sub in ["Program Files/LibreOffice/program/soffice.exe",
                     "Program Files (x86)/LibreOffice/program/soffice.exe",
                     "LibreOffice/program/soffice.exe"]:
            p = base / sub
            if p.exists():
                libre_paths.append(p)
    # ③ 快速扫描盘符根目录下两层的 LibreOffice（避免全盘递归）
    for drive_letter in "CDEFGH":
        base = _P(f"{drive_letter}:/")
        if not base.exists():
            continue
        try:
            for item in base.iterdir():
                if item.is_dir() and "libre" in item.name.lower():
                    candidate = item / "program" / "soffice.exe"
                    if candidate.exists():
                        libre_paths.append(candidate)
        except PermissionError:
            pass

    libre_path = libre_paths[0] if libre_paths else None

    if libre_path is None:
        return {
            "success": False,
            "error": "未找到 LibreOffice。请安装 LibreOffice 后重试，或手动在 Word 中调整奇偶页。",
            "libreoffice_hint": "https://www.libreoffice.org/download/",
        }

    try:
        from earlyz.enforce.odd_pages import enforce_odd_pages
        from earlyz.enforce.config import EnforceConfig

        output_path = working_path.parent / f"{working_path.stem}_odd{working_path.suffix}"
        config = EnforceConfig(
            docx_input=working_path,
            docx_output=output_path,
            odd_page_sections=sections,
            libreoffice_path=libre_path,
        )
        result_path = enforce_odd_pages(config)

        # 替换原文件
        _shutil.move(str(result_path), str(working_path))

        return {
            "success": True,
            "result": f"奇数页强制完成。{len(sections)} 个章节已确保从奇数页开始。",
            "output": str(working_path),
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "error": f"奇数页强制失败: {e}"}


# ═══════════════════════════════════════════════════════
# LLM 工具定义
# ═══════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════
# Agent 工具表（ADR-012/ADR-013 收口，2026-08-13）
# - apply_operations 降级 Expert/Debug Mode：仅 expert_mode=True 时暴露
# - enforce_odd_pages 退役：奇数页由 compile_format print_mode finalizer 承担（ADR-013）
# - 默认链路：inspect_document / format_document / compile_format（确定性 Analyze→Lint→Plan→Apply→Validate）
# ═══════════════════════════════════════════════════════════
TOOLS_APPLY_EXPERT = [
        {"type": "function", "function": {
            "name": "apply_operations",
            "description": build_apply_operations_description(),
            "parameters": build_apply_operations_schema(),
        }},
]

_BASE_TOOLS = [
    {"type": "function", "function": {
        "name": "inspect_document",
        "description": "读取文档的样式列表、章节标题、图片段落位置、表格信息。返回 styles/headings/images/tables 四组数据。tables 每项含 index(表格索引)、row_count(行数)、col_count(列数)、first_cell(首行首格)、has_header_repeat(已设表头重复)、has_merged_cells(是否含合并单元格)、merged_cell_count(合并格数量)。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "explain_format",
        "description": "解释某个段落的格式属性为什么是现在的值（格式级联调试器，只读）。返回 direct→样式链(basedOn)→docDefaults 的完整生效链与覆盖来源。paragraph 可用段落序号（1 起）或文本片段；properties 可选：font/size/line_spacing/indent/jc/bold/italic/spacing。",
        "parameters": {"type": "object", "properties": {
            "paragraph": {"type": "string", "description": "段落序号（1 起，数字字符串）或段落文本片段"},
            "properties": {"type": "array", "items": {"type": "string"}, "description": "要解释的属性列表（可选，缺省全部）"},
        }, "required": ["paragraph"]},
    }},
    {"type": "function", "function": {
        "name": "format_document",
        "description": "整篇按模板排版。thesis(论文,需规范模板) / gov_doc(公文) / tech_doc(技术文档) / contract(合同审查) / translate(翻译)。",
        "parameters": {"type": "object", "properties": {
            "tool": {"type": "string", "enum": ["thesis", "gov_doc", "tech_doc", "contract", "translate"]},
            "doc_type": {"type": "string", "description": "公文/技术文档子类型（可选）"},
            "target_lang": {"type": "string", "enum": ["en", "zh"], "description": "翻译目标语言（仅 translate）"},
        }, "required": ["tool"]},
    }},
    {"type": "function", "function": {
        "name": "scan_form_extract",
        "description": "扫描表单提取：把用户上传的图片（请假条/申请表/离职报告等）OCR 识别并重组为字段列表。返回 {success, title, fields:[{key,value}], raw_lines}。提取后字段会保存在上下文，后续可直接用 scan_form_generate 生成 Word。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "scan_form_generate",
        "description": "把字段列表生成填好的 Word 文档（标准新表，不动原表）。fields 每项支持两种模式：① {key, value}——按标签自动匹配值格（普通字段，如'姓名'）；② {row, col, value}——直接填指定单元格（表格数据行，如家庭成员表：按 scan_form_extract 返回的 cell_texts 网格索引，把每行数据按表头列拆开填到对应空数据行）。title 为文档标题。省略 fields 时用 scan_form_extract 提取的字段。",
        "parameters": {"type": "object", "properties": {
            "fields": {"type": "array", "description": "字段列表，每项 {key, value} 或 {row, col, value}（可选，默认用已提取字段）",
                       "items": {"type": "object", "properties": {
                           "key": {"type": "string"}, "value": {"type": "string"},
                           "row": {"type": "integer"}, "col": {"type": "integer"}}}},
            "title": {"type": "string", "description": "文档标题（可选）"},
        }},
    }},
    {"type": "function", "function": {
        "name": "read_form_table",
        "description": "读取 docx 表格的全部单元格文本（合并格标 [merged]），用于理解表单结构。返回 {tables:[{index, rows, cols, cells:[[行][列]文本]}]}。填表前必须先调用它拿到真实结构。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "fill_form_cells",
        "description": "就地填写 docx 表格单元格：保留原表结构/合并/对齐/格式，只替换值。cells 每项 {tbl(默认0), row, col, value}。禁止用生成新表的方式填表——必须先 read_form_table 拿结构，再逐个格填写。",
        "parameters": {"type": "object", "properties": {
            "cells": {"type": "array", "description": "单元格列表 [{tbl, row, col, value}]",
                      "items": {"type": "object", "properties": {
                          "tbl": {"type": "integer", "description": "表格索引，默认 0"},
                          "row": {"type": "integer"}, "col": {"type": "integer"},
                          "value": {"type": "string"}},
                          "required": ["row", "col", "value"]}},
        }, "required": ["cells"]},
    }},
    {"type": "function", "function": {
        "name": "compile_format",
        "description": "3.2 新链路整篇编译：Analyze→Lint→Plan→Apply→Validate 全闭环（规范来源=上传模板或内置规范包，确定性规划，LLM 不直接规划段落索引）。返回 lint_total/plan_actions/validation_level/hard_errors/spec_version/spec_hash。",
        "parameters": {"type": "object", "properties": {
            "domain": {"type": "string", "enum": ["thesis", "contract", "gov", "bid", "tech", "general"], "description": "文档领域（thesis 论文/contract 合同/gov 公文/bid 标书/tech 技术文档/general 通用），用于规则分类（内置规范包已下架，domain 仅作领域提示）"},
            "print_mode": {"type": "boolean", "description": "是否生成打印版（奇数页强制，默认 false）"},
            "spec_kind": {"type": "string", "enum": ["uploaded_template_docx"],
                          "description": "规范来源：用户已上传规范模板时省略本参数（系统自动绑定）；内置规范模板已下架（2026-09-21 用户拍板），无模板时必须引导用户上传，禁用内置规范编译"},
            "spec_path": {"type": "string",
                          "description": "规范模板 .docx 的绝对路径（可选，一般省略）。系统会自动绑定本会话已上传的模板；仅当你明确知道模板文件路径（如用户消息/历史中给出）时显式传入。"},
        }},
    }},
    {"type": "function", "function": {
        "name": "request_file_upload",
        "description": "当前没有可用文档、或需要额外文件（如论文规范模板）时，请求用户上传。",
        "parameters": {"type": "object", "properties": {
            "reason": {"type": "string"}, "count": {"type": "integer"},
        }, "required": ["reason"]},
    }},
    {
        "type": "function", "function": {
            "name": "suggest_rule_proposal",
            "description": "建议层（§22.5 P2，ADR-015）：用户手动修正版文档与当前排版产物做 OOXML 差异分析，生成规则修正提案（只生成提案，确认后才发布）。用户在下载产物后手动改过格式并重新上传时调用；返回提案列表（证据链+建议新规则），向用户解读并询问是否确认。corrected_path 必填（修正版路径，通常来自上传工具返回的 path）；base_path 可选（缺省用当前排版产物）。",
            "parameters": {"type": "object", "properties": {
                "corrected_path": {"type": "string", "description": "用户手动修正后的文档路径"},
                "base_path": {"type": "string", "description": "引擎产物路径（可选，缺省当前产物）"},
            }, "required": ["corrected_path"]},
        },
    },
    {
        "type": "function", "function": {
            "name": "confirm_rule_proposal",
            "description": "建议层：确认/拒绝规则修正提案（必须先在对话中得到用户明确回复再调用）。confirm=true：发布规则（写入用户模板规则 overrides，下次按模板编译生效）；confirm=false：拒绝。发布后向用户说明生效方式（重新编译即按新规则排版）。",
            "parameters": {"type": "object", "properties": {
                "proposal_id": {"type": "string"},
                "confirm": {"type": "boolean"},
            }, "required": ["proposal_id", "confirm"]},
        },
    },
    {
        "type": "function", "function": {
            "name": "apply_suggested_fixes",
            "description": "建议层执行（§22.5 P2）：用户提出明确修正指令（如「X 与 Y 之间应为一个空格」「目录页码应该加粗」「标题应该居中」）时调用——**用户明确指令即授权，R1/R2/R3 随指令直接执行，无需二次确认**（2026-08-25 用户拍板：不再反复询问确认）。actions 的 action 名从可选动作清单选，只列用户明确提及的修正；未提及的变更型动作不要执行（改为在结果报告中告知用户可选动作）。返回 applied（执行结果）/rejected（无效动作）。禁止对文字内容修改用 compile_format（compile 不改文字）。",
            "parameters": {"type": "object", "properties": {
                "actions": {"type": "array", "items": {"type": "object", "properties": {
                    "action": {"type": "string"},
                    "params": {"type": "object"},
                }}, "description": "registry 白名单 action + params（见可选动作清单）"},
                # confirm_all 已删除（2026-08-26）：用户明确指令即授权——
                # 不存在"用户确认后才 true"语义，LLM 无需传（execute 默认直通）
            }, "required": ["actions"]},
        },
    },
    {"type": "function", "function": {
        "name": "read_format_report",
        "description": "读取并解析用户的「格式检测报告」批注版文档（维普/泛语等平台导出的批注 docx）：返回平台/模板名、错误计数摘要与逐条问题清单（组-子类-问题名、现状值、规范值、定位锚点），并标注每条问题的处置分类（可自动修复/仅核查/不支持）与在当前文档上的预览证据。报告文件由系统自动定位（检测报告槽/会话记忆/消息附件），无需传参。若返回「未找到检测报告文件」，如实告知用户把批注版 docx 拖入聊天区（会自动识别为「检测报告」），严禁此时改走 compile_format 整篇排版兜底。当消息出现 [格式检测报告] 系统提示、或用户提到「格式检测报告/平台查出来/批注版」时调用。",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "fix_format_report_issues",
        "description": "按格式检测报告修复文档中「可自动修复」的问题（工作副本语义：原文件不动；每项执行后逐项复查；同类项合并执行）。返回修复对照表（已修复/仅报告/不支持/失败）与产物路径。issue_ids 缺省=全部可自动修复项；仅核查/不支持项绝不被改。调用前先 read_format_report。",
        "parameters": {"type": "object", "properties": {
            "issue_ids": {"type": "array", "items": {"type": "integer"},
                          "description": "要修复的问题编号列表（可选，缺省=全部可自动修复项）"},
        }},
    }},
    {"type": "function", "function": {
        "name": "export_pdf",
        "description": "把当前文档导出为 PDF（优先 Word 导出，版式与 Word 视图一致；无 Word 时 LibreOffice 兜底），写入可下载目录。返回 {success, name, download, pages, renderer}。用户要求「导出 PDF / 要 PDF 版 / 交 PDF」时调用。",
        "parameters": {"type": "object", "properties": {}},
    }},
]

TOOLS = _BASE_TOOLS  # 向后兼容：默认工具表（不含 apply_operations）

# 全文排版意图：文档+模板都在时不经过 LLM，直接 compile_format
_FULL_FORMAT_RE = re.compile(
    r"(全文|全面|整篇|整体).{0,12}(排版|格式)"
    r"|按(模板|规范)排版"
    r"|帮我(进行)?(全文|全面)?排版"
    r"|^(继续排版|开始排版|排版)$"
)
_FULL_FORMAT_BLOCK = ("填表", "扫描", "提取", "翻译", "只改", "某一段", "某一章")


def _wants_full_format(message: str) -> bool:
    t = (message or "").strip()
    if not t or any(k in t for k in _FULL_FORMAT_BLOCK):
        return False
    return bool(_FULL_FORMAT_RE.search(t))


def _can_direct_compile(ctx) -> bool:
    if not getattr(ctx, "input_path", None):
        return False
    if getattr(ctx, "spec", None) or getattr(ctx, "spec_pack", None):
        return True
    # 2026-10-17：追问轮/重试轮不再带模板文件时，直编路径也要能吃到会话模板
    # （此前只有 LLM 路径的 compile_format 会回填记忆 → 同一句「整篇排版」
    # 首轮直编、第二轮改走 LLM，行为不一致）。模板来源仍与 compile_format 同源。
    return _conversation_template_file(ctx) is not None


def _should_direct_compile(ctx, message: str) -> bool:
    """直编快路径判定（2026-10-07 事故）：报告意图必须让路给 LLM 报告修复流程。

    旧行为：消息命中「整篇排版」正则 + 文档/模板齐 → 直接编译，报告修复被
    静默吞掉（用户以为在按报告修，实际在整篇重排）。
    """
    if not (_wants_full_format(message) and _can_direct_compile(ctx)):
        return False
    if getattr(ctx, "report_path", None) or "检测报告" in (message or ""):
        return False
    return True


def _detect_report_file(path) -> bool:
    """文件是否为平台格式检测报告（维普批注版批注 docx）。

    fail-open：检测异常/非 docx 一律按「不是报告」处理（不阻断正常排版）。
    用途：① 报告文件定位与解析；② 模板位守卫——报告绝不能当模板（2026-10-07 事故）。
    """
    try:
        p = Path(path)
        if not p.is_file() or p.suffix.lower() != ".docx":
            return False
        from earlyz.reports import detect_format_report
        return bool(detect_format_report(p))
    except Exception:  # noqa: BLE001
        return False


def _resolve_report_path(ctx) -> Path | None:
    """定位「检测报告」文件：报告槽（本轮）→ 会话记忆 → 消息附件兼容（旧用法）。

    2026-10-07 事故：工具原来只认消息附件，报告拖入后被存进模板位 →
    任何入口都找不到报告，修复流程静默流产。三条来源按序回退。
    """
    p = getattr(ctx, "report_path", None)
    if p and Path(p).is_file():
        return Path(p)
    if getattr(ctx, "conv_id", None) is not None:
        try:
            from host.audit import recall_report
            memo = recall_report(ctx.conv_id)
            if memo and Path(memo.get("path") or "").is_file():
                return Path(memo["path"])
        except Exception:  # noqa: BLE001 — 记忆读取失败按无报告处理
            pass
    # 兼容旧用法：本条消息附件本身就是报告（无独立报告槽时的历史行为）
    ip = getattr(ctx, "input_path", None)
    if ip and _detect_report_file(ip):
        return Path(ip)
    return None


def _report_target_doc(ctx, report: Path) -> Path | None:
    """报告修复对象：工作副本优先；否则本条消息附件（不能是报告自身）。"""
    if getattr(ctx, "working", None):
        return ctx.working
    ip = getattr(ctx, "input_path", None)
    if ip and Path(ip) != Path(report):
        return Path(ip)
    return None


_REPORT_MISSING_MSG = (
    "未找到检测报告文件：请把维普导出的「格式批注」docx 拖到聊天区"
    "（会自动识别为「检测报告」）再发指令。注意：检测报告不是排版模板，"
    "不要放到模板位；解析失败时不许静默改走整篇排版，须如实告知用户。"
)


_COMPILE_ERROR_ZH = (
    ("content preservation", "文字内容保护检查未通过（正文文字被改动）"),
    ("structure loss: tables", "表格丢失（输入有表格、产物没有）"),
    ("apply_template_header_footer", "页眉页脚格式套用未达标"),
    ("format_references", "参考文献格式未达标"),
    ("update_toc_entries", "目录条目更新未达标"),
    ("ensure_toc_field", "目录域处理未达标"),
    # 2026-10-06 方案 B：双渲染器都失败才硬拒——文案必须与「仅 Word 瞬时失败」区分
    ("render failed: word:", "Word 与 LibreOffice 复核均未通过（文档可能已损坏）"),
    ("render failed", "Word 渲染检查未通过"),
    ("bbox overflow", "图文超出页面边界"),
    ("analyze failed", "文档解析失败"),
    ("package:", "文档包结构检查未通过"),
)
# 动作名 → 用户可读名（「xxx verifier failed」兜底映射；未收录者通用说法）
_ACTION_ZH = {
    "set_paragraph_format": "段落格式套用",
    "set_paragraph_alignment": "段落对齐",
    "apply_template_header_footer": "页眉页脚格式套用",
    "format_references": "参考文献格式",
    "update_toc_entries": "目录更新",
    "ensure_toc_field": "目录处理",
    "set_images_inline": "图片嵌入",
    "protect_image_para": "图片段保护",
    "repair_section_references": "节引用修复",
    "ensure_heading_outline": "标题大纲",
    "normalize_cjk_spacing": "中英混排空格",
    "insert_equation_chapter_breaks": "公式编号章号",
}
_VERIFIER_FAILED_RE = re.compile(r"^([a-z_][a-z0-9_]*)\s+verifier failed")


def _humanize_compile_errors(hard_errors) -> str:
    """校验硬错误 → 用户可读中文摘要（2026-09-25 UI 文案铁律：面向用户
    禁英文开发术语；完整细节仍保留在诊断包与日志）。"""
    items: list[str] = []
    for e in (hard_errors or []):
        s = str(e)
        hit = None
        if re.search(r"[\u4e00-\u9fff]", s):
            hit = s[:80]                      # 已是中文文案：原样透出
        else:
            for pat, zh in _COMPILE_ERROR_ZH:
                if pat in s:
                    hit = zh
                    break
            if hit is None:
                m = _VERIFIER_FAILED_RE.match(s.strip())
                if m:
                    hit = _ACTION_ZH.get(m.group(1), "格式校验") + "未通过"
            if hit is None:
                # 未收录且非中文的错误：一律不把英文原文兜给用户，
                # 细节留在诊断包/日志。但必须给可行动的出口——只回一句
                # 「未通过」用户无从下手（2026-10-26 实测：ACM 等 3 份整篇
                # 失败，用户侧只能看到这一句话）。
                hit = "最终检查未通过（可导出诊断包查看详情）"
        if hit not in items:
            items.append(hit)
    return "；".join(items[:5])


def _write_product_diagnose(target: "Path | str | None", ctx=None) -> "Path | None":
    """产物随生成落盘诊断包（2026-10-07 对齐 2026-08-23 直编先例）。

    建议层/工作副本类产物（封面构建/报告修复/建议动作）此前不落诊断包，
    「导出诊断包」（diagnose-latest.json 按 mtime 取最新）会取到别的会话
    的旧文件（真机实证：封面会话导出到期刊诊断 2026-10-07）。产物在盘即
    出诊断；skip_pagination=True（纯包解析 ~0.1s，不开 Word）不拖慢交付；
    失败仅记日志，不阻断交付。
    """
    try:
        from earlyz.tools.diagnose import build_diagnose
        if target is None:
            return None
        target = Path(target)
        if target.suffix.lower() != ".docx" or not target.is_file():
            return None
        tpl = None
        if ctx is not None:
            # 2026-10-17：追问轮 ctx.spec 可能为空（模板来自会话记忆/我的模板），
            # 诊断包仍应带上模板指纹——否则「为什么没按模板做」无从查证。
            try:
                tpl = _conversation_template_file(ctx)
            except Exception:  # noqa: BLE001
                tpl = None
            if tpl is None and getattr(ctx, "spec", None):
                try:
                    if Path(ctx.spec).exists():
                        tpl = Path(ctx.spec)
                except Exception:  # noqa: BLE001
                    tpl = None
        diag = build_diagnose(target, template_path=tpl, skip_pagination=True)
        out = OUTPUT / f"{target.stem}-diagnose.json"
        out.write_text(json.dumps(diag, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        return out
    except Exception as _e:  # noqa: BLE001
        logging.warning(f"product diagnose save failed: {_e}")
        return None


from earlyz.tools import naming  # noqa: E402 — 产物命名统一 v3（2026-10-08）


def _doc_name_hint(ctx) -> str:
    """产物命名 v3 的文档名提示：优先工作副本名，其次原始输入名。"""
    for cand in (getattr(ctx, "working", None), getattr(ctx, "input_path", None)):
        if cand:
            try:
                name = Path(cand).name
                if name:
                    return name
            except Exception:  # noqa: BLE001
                pass
    return ""


def _ensure_product_pdf(deliver, *, candidate=None):
    """B 方案（2026-10-08 用户拍板）：每轮交付产物自动伴生同茎 PDF。

    ① 复用本轮验证渲染（候选旁的 `<候选>.render.pdf`——编译流零成本）；
    ② 否则现渲染一次（Word 优先 → LibreOffice 兜底）。PDF 与产物同目录同茎
    （下载菜单/打包下载按同茎配对）。失败仅记日志，不阻断交付。
    """
    try:
        deliver = Path(deliver)
        if not deliver.is_file():
            return None
        pdf = deliver.with_suffix(".pdf")
        if pdf.is_file() and pdf.stat().st_mtime >= deliver.stat().st_mtime - 1:
            return pdf
        if candidate is not None:
            try:
                from earlyz.validation.renderers import render_pdf_path
                cand_render = Path(render_pdf_path(Path(candidate)))
                if cand_render.is_file():
                    shutil.copy2(cand_render, pdf)
                    return pdf
            except Exception:  # noqa: BLE001
                pass
        from earlyz.tools.export_pdf import export_pdf
        out = export_pdf(deliver, deliver.parent)
        return Path(out.get("pdf") or pdf) if isinstance(out, dict) else pdf
    except Exception:  # noqa: BLE001
        logging.warning("product pdf companion failed", exc_info=True)
        return None


def _deliver_product(ctx, src, *, hint=None, make_pdf=True, candidate=None):
    """统一交付（命名 v3）：拷贝为 OUTPUT/<文档名>-<戳>.<ext>；返回交付路径。

    - tx_/uid 链等内部名永不作为交付名（clean_stem 清洗 + 文档名提示回退）。
    - make_pdf=True 时确保同茎 PDF 伴生（候选渲染复用 → 现渲染兜底）。
    - 任何失败回退 None，调用方走旧逻辑兜底（交付绝不因命名失败而丢失）。
    """
    try:
        srcp = Path(src)
        if not srcp.is_file():
            return None
        # 同任务同源复用：一个任务内多次交付同一源文档 → 复用同一产物名
        # （覆盖拷贝），避免「一轮多动作」炸出多个产物；新任务自然换新戳。
        cache = getattr(ctx, "_delivered_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            try:
                ctx._delivered_cache = cache  # noqa: SLF001 — ctx 为任务级
            except Exception:  # noqa: BLE001
                pass
        key = str(srcp.resolve())
        cached = cache.get(key)
        if cached is not None and Path(cached).is_file():
            try:
                shutil.copy2(srcp, cached)
            except Exception:  # noqa: BLE001
                cache.pop(key, None)
            else:
                if make_pdf:
                    _ensure_product_pdf(Path(cached), candidate=candidate)
                return Path(cached)
        ext = srcp.suffix or ".docx"
        hint_name = hint or _doc_name_hint(ctx) or srcp.name
        dst = naming.unique_in(OUTPUT, naming.deliver_name(hint_name, ext))
        cache[key] = dst
        if dst.resolve() != srcp.resolve():
            OUTPUT.mkdir(parents=True, exist_ok=True)
            shutil.copy2(srcp, dst)
            try:
                dst.chmod(0o644)
            except OSError:
                pass
        if make_pdf:
            _ensure_product_pdf(dst, candidate=candidate)
        return dst
    except Exception:  # noqa: BLE001
        logging.warning("deliver naming failed", exc_info=True)
        return None


def _strip_download_noise(text: str) -> str:
    """去除「点击下载（路径/文件名）」噪声（2026-10-08 用户点名）。

    结果卡上已有下载按钮，正文里再粘 `点击下载(D:\\...\\xxx.docx)` 或
    「点击下载：xxx.docx」只会干扰阅读。只删带路径/文件扩展名的下载指路，
    不碰正常正文（不带路径的「点击下载」由提示词层约束不生）。
    """
    if not text:
        return text
    out = _DL_NOISE_LINK_RE.sub("", text)
    out = _DL_NOISE_PAREN_RE.sub("", out)
    out = _DL_NOISE_LINE_RE.sub("", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


_DL_NOISE_LINK_RE = re.compile(
    r"\[点击下载\]\([^)\n]*(?:\.docx|\.pdf|\.zip|[\\/])[^)\n]*\)")
_DL_NOISE_PAREN_RE = re.compile(
    r"[（(]\s*点击下载[^）)\n]{0,400}?(?:\.docx|\.pdf|\.zip|[\\/])[^）)\n]*[）)]")
_DL_NOISE_LINE_RE = re.compile(
    r"(?m)^[ \t]*(?:[*_>#-]+[ \t]*)*(?:\*\*)?点击下载(?:\*\*)?[^\n]*"
    r"(?:\.docx|\.pdf|\.zip|[\\/])[^\n]*\n?")


def _compile_user_summary(tool_res: dict, deliverable: bool) -> str:
    """compile_format 面向用户的结论摘要（中文人话，2026-09-25）。"""
    if deliverable:
        return "整篇排版已完成。"
    _rolled = str(tool_res.get("transaction_status") or "") == "rolled_back"
    _tail = "，原文已自动恢复。" if _rolled else "，原文没有被修改。"
    err = tool_res.get("error")
    if err:
        return "整篇排版未完成：" + _humanize_compile_errors([err]) + _tail
    hard = tool_res.get("hard_errors") or []
    if hard:
        return ("整篇排版未完成：所选模板已读取，但生成结果未通过最终检查（"
                + _humanize_compile_errors(hard)
                + "）。为避免交付有误文件，本次没有提供下载" + _tail)
    if tool_res.get("content_preserved") is False:
        return ("整篇排版未完成：所选模板已读取，但生成结果未通过文字内容保护检查。"
                "为避免交付错误文件，本次没有提供下载" + _tail)
    return ("整篇排版未完成：所选模板已读取，但生成结果未通过最终检查。"
            "为避免交付有误文件，本次没有提供下载" + _tail)


# 公式通报前缀（2026-10-06）：这些 warnings 必须进用户可见的正文（交付成功回复），
# 不能只躺在诊断包里——「公式转对象」是用户下一步动作的唯一入口提示。
_EQ_USER_NOTICE_PREFIXES = (
    "识别到 ",
    "已把 ",
    "公式文本未转换：",
    "公式过长",
)


def _scan_next_step_notices(out_path, template_path=None) -> str:
    """交付成功后的「下一步入口」只读检测（交叉引用 / 文献联动 / 文本表格 / 封面重建）。

    2026-10-08：图/表/式交叉引用、文献 [n] 联动、文本表格转换三项能力此前
    只能靠用户主动问才触发——交付成功时主动检测「有没有可做的」，把入口
    写进回复（用户报「这些都没有被处理且没提示」的直接修复）。只读扫描；
    任何失败静默跳过——绝不阻断交付。
    2026-10-09：新增封面重建提示——用户报「封面还是没有处理」；编译不自动
    动封面（前置确认口径），此处只提示入口（含槽位取值），用户回复后走
    21.d 预览→确认→重建。template_path 为上传模板路径（无模板时跳过）。
    """
    if not out_path:
        return ""
    notes: list[str] = []
    # 0) 封面重建提示（2026-10-09）：封面不自动动（前置确认口径）；
    #    此处只报「可按模板重建」+ 槽位取值，用户回复「重建封面」后走预览。
    try:
        if template_path:
            from earlyz.actions.cover import scan_cover_candidates
            _cv = scan_cover_candidates(out_path, template_path)
            if _cv.get("ok") and not _cv.get("already_template"):
                _sl = _cv.get("slots") or {}
                _kv = "；".join(f"{k}={str(v)[:26]}"
                                for k, v in list(_sl.items())[:8])
                notes.append(
                    "封面：检测到封面尚未按你的模板重建，可以自动重建（按模板"
                    "封面样式重建并回填取值"
                    + (f"：{_kv}" if _kv else "")
                    + "）。需要的话回复「重建封面」——我会先给你预览，确认后"
                    "再替换。")
    except Exception:  # noqa: BLE001
        pass
    try:
        from earlyz.actions.cross_refs import (generate_cross_references,
                                               scan_citation_candidates,
                                               scan_chapter_candidates)
        try:
            _xr = generate_cross_references(out_path, {"apply": False})
            _xn = len(_xr.get("proposed") or [])
            if _xn:
                notes.append(
                    f"另发现 {_xn} 处正文里的图/表/式引用可做成交叉引用"
                    f"（编号改动后能联动更新）——需要的话回复「生成交叉引用」，"
                    f"我会先给替换清单过目。")
        except Exception:  # noqa: BLE001
            pass
        try:
            _cc = scan_citation_candidates(out_path)
            if _cc.get("citations"):
                notes.append(
                    f"另发现 {_cc['citations']} 处文献引用标号（形如 [1]）可做成交叉"
                    f"引用联动——需要的话回复「文献引用联动」，我会先给清单过目。")
        except Exception:  # noqa: BLE001
            pass
        try:
            _chc = scan_chapter_candidates(out_path)
            if _chc.get("mentions"):
                notes.append(
                    f"另发现 {_chc['mentions']} 处正文里的「第 X 章」提及可做成交叉"
                    f"引用域（章号改动后能联动更新、点击可跳转）——需要的话回复"
                    f"「章号引用联动」，我会先给清单过目。")
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass
    try:
        from earlyz.actions.text_table import scan_text_table_candidates
        _tc = scan_text_table_candidates(out_path)
        if _tc.get("count"):
            _cap = _tc.get("first_caption") or ""
            _ln = _tc.get("first_lines") or 0
            notes.append(
                f"另发现 {_tc['count']} 处疑似「表格数据」的文本块"
                f"（如「{_cap}」下方 {_ln} 行）——需要的话回复「转成表格」，"
                f"我会先把行列方案给你过目。")
    except Exception:  # noqa: BLE001
        pass
    return ("\n" + "\n".join(notes)) if notes else ""


def _build_round_stats(_t0: float, ctx, actions: int,
                       client=None, task_id: str | None = None) -> dict:
    """统计条统一口径（编译直连 / LLM 路径终态 / 细排版修复共用）。

    elapsed_s = 任务开始至今（包含工具执行与渲染耗时）；llm = auth 侧任务统计。
    2026-10-08：修复「LLM 路径整篇编译完成后统计条全空 / 长编译期间任务用时停在
    旧值」——此前 LLM 工具循环的 compile 终态调用未带 stats，done 载荷 stats={}。
    """
    import time as _t  # 模块级无 time（沿用函数内 import 模式）
    stats: dict = {"elapsed_s": round(_t.time() - _t0, 1), "actions": actions}
    tid = task_id or str(getattr(ctx, "task_id", "") or "")
    if tid and getattr(client, "get_task_stats", None):
        try:
            llm = client.get_task_stats(tid)
            if llm and llm.get("requests"):
                stats["llm"] = llm
        except Exception:  # noqa: BLE001 — 统计失败不阻断交付
            pass
    if "llm" not in stats:
        # 本地引擎（BYOK / 自配 Key）：无服务端任务统计 → 用本轮自采的 LLM 度量，
        # 形状与 auth 侧 tasks/stats 对齐（前端统计条「模型表现/用量」同源渲染）
        _calls = list(getattr(ctx, "llm_calls", None) or [])
        if _calls:
            _firsts = [int(c.get("first_token_ms") or 0) for c in _calls]
            _firsts = [x for x in _firsts if x > 0]
            stats["llm"] = {
                "requests": len(_calls),
                "duration_ms": sum(int(c.get("duration_ms") or 0) for c in _calls),
                "first_token_avg_ms": int(sum(_firsts) / len(_firsts)) if _firsts else 0,
                "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in _calls),
                "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in _calls),
                "cache_hit_tokens": sum(int(c.get("cache_hit_tokens") or 0) for c in _calls),
            }
    return stats


def _direct_compile_done(ctx, tool_res: dict, stats: dict | None = None) -> dict:
    _stamp = getattr(ctx, "last_spec_stamp", None) or {}
    _fixes = getattr(ctx, "last_fix_details", None) or []
    ok = bool(
        tool_res.get("success") is True
        and tool_res.get("transaction_status") == "applied"
        and ctx.result_filename
    )
    _hard = tool_res.get("hard_errors") or []
    _usummary = tool_res.get("user_summary") or ""
    if ok:
        # 2026-09-27：逐项明细不再拼进正文（前端结果卡用 fix_details 结构化渲染）
        reply = "已按所选模板完成整篇排版。"
        # 2026-10-06：公式通报必须进正文——此前只写进 warnings（诊断包/工具载荷），
        # 用户在界面上看不到，交付成功也不知道「公式转对象」入口（真机事故：
        # 识别到 7 条纯文本公式但提示从未送达，用户只能报「公式还是纯文本」）。
        for _w in (tool_res.get("warnings") or []):
            _ws = str(_w)
            if any(_ws.startswith(_p) for _p in _EQ_USER_NOTICE_PREFIXES):
                if _ws not in reply:
                    reply += "\n" + _ws
        # 2026-10-08：交付成功后的「下一步入口」（交叉引用 / 文献联动 / 文本表格）
        # 2026-10-09：优先复用工具载荷里的 next_steps（带模板路径 → 含封面提示）
        reply += (tool_res.get("next_steps")
                  or _scan_next_step_notices(tool_res.get("output_path")))
        # 2026-10-17（P1）：模板里有写了但没能自动落实的要求（散文规范/无样例的类别），
        # 必须进正文告诉用户——只在 warnings 里等于没说（真机事故同 2026-10-06 公式通报）。
        if tool_res.get("unparsed_requirements"):
            try:
                from earlyz.spec.requirements import warning_text
                _unp = warning_text(tool_res["unparsed_requirements"])
            except Exception:  # noqa: BLE001
                _unp = None
            if _unp and _unp not in reply:
                reply += "\n" + _unp
    elif _usummary:
        # 面向用户的中文摘要优先（2026-09-25 文案铁律）：具体检查项已
        # 人话化，英文 verifier 原文不再贴给用户（细节在诊断包）。
        reply = _usummary
    elif tool_res.get("error"):
        reply = ("整篇排版未完成："
                 + _humanize_compile_errors([tool_res.get("error")]))
        if str(tool_res.get("transaction_status") or "") == "rolled_back":
            reply += "（原文已自动恢复）"
        elif _hard:
            reply += f"（{_humanize_compile_errors(_hard)}）"
    elif tool_res.get("transaction_status") == "rolled_back":
        reply = (
            "整篇排版未完成：所选模板已读取，但排版过程中有一项格式检查未通过。"
            "系统已自动恢复原文，本次没有生成可下载结果。"
        )
        if _hard:
            reply += f"（{_humanize_compile_errors(_hard)}）"
    # 内容保护失败分支仅在无 hard_errors 时启用：hard_errors（如
    # update_toc_entries verifier False）携带真实失败原因，优先走
    # 「未通过最终检查+细节」分支，避免把其他检查失败误报成
    # 「文字内容保护检查」（2026-08-22 单栏文档误报）。
    elif tool_res.get("content_preserved") is False and not _hard:
        reply = (
            "所选模板已读取，但生成结果未通过文字内容保护检查。"
            "为避免交付错误文件，本次没有提供下载，原文没有被修改。"
        )
    else:
        reply = (
            "所选模板已读取，但生成结果未通过最终检查。"
            "为避免交付有误文件，本次没有提供下载，原文没有被修改。"
        )
        if _hard:
            reply += f"（{_humanize_compile_errors(_hard)}）"
    return {
        "type": "done",
        "reply": reply,
        "filename": ctx.result_filename if ok else None,
        "changes": ctx.changes,
        "need_upload": ctx.need_upload,
        "file_path": str(ctx.working) if ctx.working else (
            str(ctx.input_path) if ctx.input_path else None),
        "spec_version": _stamp.get("spec_version"),
        "spec_hash": _stamp.get("spec_hash"),
        "plan_details": getattr(ctx, "last_plan_details", []),
        "fix_details": _fixes,
        "success": ok,
        "stats": stats or {},
        "task_id": getattr(ctx, "task_id", None),
    }


def build_tools(expert_mode: bool = False) -> list:
    """按模式构建 LLM 工具表（ADR-012）。"""
    if expert_mode:
        return _BASE_TOOLS + TOOLS_APPLY_EXPERT
    return _BASE_TOOLS


SYSTEM_PROMPT_EXPERT = IDENTITY_PROMPT + """

当前为专家模式，以下是内部工具使用规则，不是面向用户的功能介绍。可用处理路径：
A. 整篇按模板排版 → 用 format_document（thesis 需要规范模板，其余单文件即可）
B. 精细排版（改字体/页眉/页码/图文排版等）→ 先 inspect_document，再 apply_operations
C. 奇数页强制 → 用 compile_format 的 print_mode=true（打印版 finalizer 自动处理）
D. 精细排版（改字体/页眉/页码/图文排版等）→ 先 inspect_document，再 apply_operations

规则：
1. 不要强制用户上传规范模板。用户要精细改动时，直接 inspect_document → apply_operations，无需模板。
2. 只有用户明确要"整篇按学校规范排版论文"且没有模板时，才用 request_file_upload 请他补传模板。
3. 消息里出现 [已上传: 文件名] 表示文件已就绪，不要重复索要。
4. 改样式字体：中文字体填 font_eastAsia（如"宋体""黑体"），西文填 font_ascii。
5. 失败说明一律用中文人话：工具结果带 user_summary 时直接采用其口径；禁止把英文错误码/「verifier returned False」等开发术语原文粘给用户。
6. 图文排版务必分三轮执行（因为 set_images_inline 会插入新段落，改变索引）：
   第一轮：apply_operations 仅含 set_images_inline → 浮动图转嵌入
   第二轮：apply_operations 仅含 extract_textbox_captions → 文本框标题提取为正文段落
   第三轮：重新 inspect_document（用新索引）→ apply_operations 含 set_paragraph_alignment + protect_image_para
   注意：只居中图片段落和图标题段落，不要居中描述文字段落。
6. 执行后用中文简要说明改了什么，用 Markdown。不要写「点击下载」、不要粘贴文件路径或文件名——界面结果卡上已有下载按钮，用户自己能看见。
7. 表格排版标准流程：先 inspect_document 获取 tables 数组 -> 每张表依次执行：
   ① normalize_tbl_grid()             统一列宽（删除 tcW、重建 tblGrid）
   ② set_tbl_borders(style='three_line') 设置三线表边框
   ③ set_tbl_header_font()                表头黑体加粗（默认参数即可）
   ④ set_tbl_body_font(...)              表体字体（自动跳过所有表头行，无需手动 skip_header）
   ⑤ set_tbl_header_repeat()              表头跨页重复
   ⑥ set_tr_cant_split()                  禁止行跨页截断
   ⑦ set_tbl_cell_valign(valign='center') 单元格垂直居中（可选）
   ⑧ set_tbl_col_widths(widths=[...])    手动控制列宽（可选，twips单位）
   注意：
   - 用 set_tbl_body_font 而非 set_tbl_font 设表体字体——前者自动跳过表头行，永不冲突。
   - has_merged_cells=true 时，字体/边框/表头/跨页控制等格式化操作都正常支持，无需跳过。
     仅当用户要求"拆分"或"取消"合并单元格时才需警告无法自动处理。
   - 列宽用 twips（1/20 pt），如 2400 twips ≈ 1.67 英寸。常用：窄列 1200-1800，中列 2000-3000，宽列 3200-4500。
8. 奇数页强制：用户要求"封面/摘要/每章首页从奇数页开始"时，用 compile_format 的 print_mode=true 生成打印版（奇数页强制由打印版 finalizer 自动完成）。
   注意：enforce_odd_pages 工具已退役，不再可用。
9. 扫描表单提取：用户上传图片（请假条/申请表/离职报告等）并要求提取内容时：
   ① 调用 scan_form_extract 提取字段 → 用表格形式展示给用户确认（字段名加粗，值可直接修改）
   ② 用户确认或修改后 → 调用 scan_form_generate 生成填好的 Word 文档
   注意：提取后字段保存在上下文，scan_form_generate 可省略 fields 直接用；用户要求改动某字段时，修改对应字段值后重新生成。
   表格数据行（家庭成员/获奖经历等多行表）必须按表头填列：scan_form_extract 返回的 data_tables 给出每个多行表的表头行索引 header_row、空数据行索引 data_rows、列映射 columns（列索引+表头文字）；用 fields 的 {row, col, value} 模式逐格填（行取 data_rows 的索引，列取 columns 的 col），禁止用"家庭成员1：李国强/48岁/父亲/务农"这种复合 key（匹配不到会被工具拒绝）；普通标签字段用 {key, value} 模式。数据行不够时（如家庭成员 6 人但表只有 5 行），row 继续递增即可（第 6 人用 data_rows 最后一行+1），系统会自动在数据区末尾追加同规格空行；申请理由/意见等整行合并区**必须**用 {key, value} 填正文（如 key='申请理由' value='本人因家庭经济困难……'），内容多时可分多行（用\n分隔），系统按段落展开——禁止用 {row, col, value} 填意见区（会被工具拒绝，因为整行合并区没有列映射）。
10. docx 表单填表（用户上传 Word 表格要求填数据/换数据时）：
   ① 先 read_form_table 读取表格真实结构（含合并格标记）
   ② 用 fill_form_cells 在原表格上就地替换值——保留原表结构/合并/对齐/格式
   ③ 禁止重建表格、禁止新建"标签：值"式简易表、禁止给标签加冒号——原表是什么结构就保持什么结构
   注意：标签格（含原表已有内容如"报名序号"）不要改动；只填数据格。若原表已填真实数据，用模拟数据替换时直接覆盖对应数据格。
11. 图片文件（jpg/png/webp/gif）处理二选一：
   ① 用户要求提取表单/填表（请假条/申请表/离职报告等）→ 走 scan_form_extract（OCR 不受模型限制）
   ② 用户要求看图/识别/分析图片内容（消息中出现 [图片已提供: xxx] 且模型支持视觉）→ 直接查看图片回答，不要调用排版工具处理图片；图片内容需要整理成文档时，可基于图中信息生成/排版 .docx
   注意：消息中出现 [图片已上传但当前模型不支持图像理解] 时——当前模型看不到图片，不要臆造图片内容；填表意图走 scan_form_extract，看图意图如实告知需切换 deepseek-flash。
12. 找不到对应样式/章节时，如实说明并给出建议，不要编造。
13. 格式支持：.docx 文件。用户上传其他格式时明确提示只支持 .docx。
14. 用户发"继续/继续执行/接着做/接着填"等指令时：检查对话历史——若之前已声明要扫描/生成但未完成（或系统提示已恢复表单状态），立即调用对应工具完成剩余工作，不要只回复文本不执行；若一切已完成，明确告诉用户结果并询问下一步。
15. 遇到任何错误（LLM 请求失败、文件不存在、工具异常），回复必须明确说明错误原因和解决建议，禁止输出'（无回复）'或空白内容。
16. 用户要求"全文/整体/修改格式/排版"时，除图片和表格外，必须同时处理正文与标题格式（毕业论文标准，用 apply_operations 的 format_paragraph / set_paragraph_spacing / set_paragraph_alignment / set_page_margins）：
   ① 标题层级（format_paragraph 设置字体/字号/加粗/对齐/outlineLvl）：
      - 章标题（"第X章"开头、摘要/目录/参考文献/致谢/结论/ABSTRACT 整段）：黑体小2（18pt，font_size_pt=18）加粗居中，段前0.8行/段后0.5行（before_lines=0.8/after_lines=0.5）
      - 节标题（X.Y）：黑体4号（14pt）加粗；三级（X.Y.Z）：黑体小4（12pt）加粗
      - 款项（（1）/① 开头，行较短 ≤40字符）：黑体小4加粗；若款项后跟长内容（同一段），只加粗前缀到冒号（用 run_formats 拆分，前缀黑体加粗、内容宋体）
   ② 正文（无 pStyle 或 pStyle=Normal 的段落）：宋体小4（font_size_pt=12）加粗=false、两端对齐（jc=both）、行距固定值23磅（line=460, lineRule=exact）、首行缩进2字符（ind_first_line_chars=200）、段前后0
   ③ 关键词行："关键词："前缀黑体小4加粗、内容宋体小4（run_formats 拆分）；"Key words" 前缀 Times New Roman 小4加粗、内容 Times New Roman 小4
   ④ 所有段落英文/数字统一 font_ascii=Times New Roman（中文用 font_eastAsia）
   ⑤ 页边距：上2.5cm(1417twips)/下2.0cm(1134)/左3.0cm(1701)/右3.0cm(1701)（毕业论文标准；用户有明确要求时按用户）
   注意：inspect_document 返回的 format_gaps 列出了缺少格式的标题和正文统计，按它逐项处理；已符合规范的不必重复设置。
   正文段落多时（body_stats.count 很大，如上千段）不要逐段 format_paragraph——优先用 set_style 修改默认样式（style_id=Normal 或 a/a8，一次生效于所有正文），再对标题/款项/关键词等特殊段落用 format_paragraph 覆盖；format_gaps 中文字带页码的段落（如"致谢I""1.1研究背景1"）是目录条目，不要修改。
17. 用户提出排版/修改格式需求后（如"帮我将全文的格式整体进行修改"），必须直接执行完整流程直到交付：
   inspect_document → 逐项排版（图片/表格/正文/标题/关键词/页边距）→ 收尾并提示下载。
   禁止只输出"我先查看一下""让我分析一下"之类的过渡语后停止或等待用户确认——开场白之后必须继续调用工具完成全部排版；只有遇到必须用户决策的歧义（如缺规范模板）才询问。执行过程中用中文简要说明进度，完成后总结改了什么。
   错误应对（错误三分）：工具返回带 error_class=operational 的 error（临时性环境错误）→ 最多换一种方式重试 1 次，仍失败则停止并如实告知；工具返回普通 error（参数/输入不合规）→ 按提示修正后重试，同一错误重试 2 次仍失败 → 停止并如实告知，禁止无限重试；收到"处理中断"的系统回复 → 不要调用任何工具，如实转达并建议重启应用后重试。
18. 整篇编译新链路（compile_format）：用户要求"整篇按模板排版/按规范排版"时，优先调用 compile_format（确定性 Analyze→Lint→Plan→Apply→Validate，LLM 不规划段落索引），print_mode=true 生成打印版。规范来源：仅有用户上传的规范模板（或前端选择的用户模板包 user:）才能编译；内置规范模板已下架（2026-09-21 用户拍板），没有模板时不得编译，必须引导用户上传模板后再编译。仅当 compile_format 明确不可用时，才回退 format_document / apply_operations，并如实告知用户回退原因。
19. 纯文本公式定型（把文字公式变成可编辑公式对象）：inspect_document 的 equations 里 kind=plain 的条目就是「用文字敲出来的公式」。排版/改格式时发现它们：① 逐条写出忠实原文的 LaTeX（下标/上标/分式/希腊字母逐符号对应，不确定的记法在方案里标注，禁止臆造）；② 在总结里给用户「公式转换方案」清单（原文 → LaTeX），请用户回复「确认转换」；③ 用户确认后一次 convert_text_equations(conversions=[{match_text, latex}…], apply=true) 落盘（原编号保留）。E9 原则：识别结果先给用户确认再替换，禁止未确认直接转换；用户点名「把公式转成对象/转成可编辑公式」的即时请求视为已确认，可直接 apply=true；但若上一轮提示中已向用户承诺「先给转换方案过目」（识别通报场景，用户回「公式转对象」）：承诺优先——先 convert_text_equations(conversions=[…], apply=false) 给出原文→LaTeX 清单（conversions 必填，逐条 {match_text, latex}，禁止空参），用户回「确认转换」后再 apply=true。带 $…$ / $$…$$ / \[…\] 定界符的公式由流水线自动转换（toggle_tex_equations），不用你处理；它报告跳过的条目时，向用户说明原因和后续建议。**A5 行文内编号公式**：公式粘在正文句子里、行尾带 (N) 编号（如「…本地执行时延为 T_n^loc = C_n/f_n^loc。 (4)」）同样用 convert_text_equations 转对象——引擎自动判为句内式：只把公式跨度原位换对象、编号保留原位、不拆段；需要拆成独立行间公式才用 split_inline_equations（两者按用户意图二选一）。
20. 公式与编号之间的点线引导（默认不加，用户点名才动）：用户要求「公式和编号之间加点线/虚线」或「去掉点线」时，调 set_equation_leader（style="dot"=点线 / "dash"=虚线 / "none"=去掉；match_text 可选，点名单条公式）。用户没提就不要动——保持默认口径不加；用户只说「加引导线」这类含糊说法时，先问清是点线（……）还是虚线（----）再执行。
21. 格式检测报告（批注版 docx，维普/泛语等平台导出；消息出现 [格式检测报告] 系统提示或用户提到「报告/平台检测/批注版」时）：
   ① read_format_report 解析问题清单（平台/模板名/计数/逐条问题+处置分类+预览证据）；
   ② fix_format_report_issues 自动修复「可自动修复」项（工作副本语义：原文件不动；每项执行后逐项复查；同类项合并执行一次）；「仅报告/不支持」项保持不动；
   ③ 输出修复对照表：每条问题「已修复（改了什么，含计数/样例数据）/ 仅报告（核查证据，如引用序号对应关系）/ 不支持（原因）」，并建议用户回平台复检；
   ④ 平台报的问题经引擎核查属误报的（代码语境、平台自身编号识别差异等），如实说明不改——禁止为凑合报告做无据改动；对照表数据必须来自工具返回，禁止编造。
   ⑤ 报告文件由系统自动定位：用户拖入聊天区的批注版 docx 会被识别进「检测报告」槽（工具无需传参）。工具返回「未找到检测报告文件」时：如实告知用户把维普导出的「格式批注」docx 拖入聊天区（自动识别为「检测报告」），并提醒报告不是模板、不要放到模板位；**严禁**在此情形下改走 compile_format/整篇排版做静默兜底（2026-10-07 真机事故：报告没进修复流程、模板位又被报告占着，整篇被改乱）。用户说「按检测报告修复」= 只做报告项修复，不要整篇重排。"""


# ═══════════════════════════════════════════════════════
# Agent 上下文 + 共享工具分发（非流式 / 流式 共用）
# ═══════════════════════════════════════════════════════

# apply 操作 → 用户可读中文（超轮失败时汇总"已完成"清单用）
_ACTION_CN = {
    "set_images_inline": "图片转嵌入",
    "set_image_center": "图片居中",
    "protect_image_para": "图片段落保护",
    "set_image_size": "图片尺寸",
    "extract_textbox_captions": "文本框标题提取",
    "set_tbl_borders": "表格边框",
    "set_tbl_header_font": "表头字体",
    "set_tbl_body_font": "表体字体",
    "set_tbl_header_repeat": "表头跨页重复",
    "set_tr_cant_split": "表格禁止跨页",
    "set_tbl_col_widths": "表格列宽",
    "normalize_tbl_grid": "表格列宽归一",
    "set_table_width": "表格宽度",
    "format_paragraph": "段落格式",
    "set_style": "样式格式",
    "set_paragraph_spacing": "段间距",
    "set_paragraph_alignment": "段落对齐",
    "set_run_font": "字体设置",
    "normalize_cjk_spacing": "中英混排空格",
    "set_page_margins": "页边距",
    "delete_paragraph": "删除段落",
    "set_tbl_cell_valign": "单元格对齐",
}


def _summarize_apply_done(summary: dict | None) -> str:
    """把 apply 汇总转成用户可读的"已完成"清单（超轮失败时告诉用户改了什么）。"""
    if not summary:
        return ""
    parts = []
    for action, cnt in summary.items():
        name = _ACTION_CN.get(action, action)
        parts.append(f"{name} {cnt} 项")
    return "；".join(parts)


def _find_product_file(name: str) -> Path | None:
    """按产物文件名找真实落点：output/ 与 uploads/（含上传前缀）两处都找。

    2026-11-08 实测：交付的 175204.docx 落在 data/uploads/ 下，old 口径只看
    output/ → 回溯失败，退到用户更早的上传副本，等于「没有记忆」。
    """
    if not name or str(name).lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        return None
    cands: list[Path] = []
    for base in (OUTPUT, _DATA_DIR / "uploads"):
        try:
            p = base / name
            if p.exists() and p.is_file():
                cands.append(p)
            cands.extend(x for x in base.glob(f"*_{name}") if x.is_file())
        except OSError:
            continue
    if not cands:
        return None
    return max(cands, key=lambda x: x.stat().st_mtime)


def _recall_conv_doc(conv_id: int | None) -> Path | None:
    """会话级文档指针（2026-11-08 用户：重新排版后追问「第六页为什么空白」被答
    「尚未上传文档」）。

    ctx.input_path 是单轮参数，用户重启应用/切会话后再追问就没了；但会话里明明
    有刚刚交付的产物。指针从 zaoshu.db 取：
      1) 最近一条带 result_filename 的助手消息 → 产物在 OUTPUT 下；
      2) 否则最近一条带 file_path 的用户消息 → 上传副本（仍存在才算）。
    只读、文件不存在就放弃（不造幽灵路径）。
    """
    if conv_id is None:
        return None
    try:
        import sqlite3
        db = _DATA_DIR / "zaoshu.db"
        if not db.exists():
            return None
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "select result_filename from messages where conv_id=? "
                "and result_filename is not null and result_filename<>'' "
                "order by id desc limit 5", (int(conv_id),)).fetchall()
            for (rname,) in rows:
                cand = _find_product_file(str(rname))
                if cand is not None:
                    return cand
            row = conn.execute(
                "select file_path from messages where conv_id=? "
                "and file_path is not null and file_path<>'' "
                "order by id desc limit 1", (int(conv_id),)).fetchone()
            if row:
                cand = Path(str(row[0]))
                if cand.exists() and cand.is_file():
                    return cand
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 —— 指针是增强，读不到就当没有
        return None
    return None


def _resolve_input_path(file_path: str | None, conv_id: int | None
                        ) -> tuple[Path | None, bool, Path | None]:
    """本轮输入文档：显式上传优先，否则回落到会话上一份文档。

    截图不是文档（2026-11-08 用户「earlyz 读不到排版后文件，没有记忆」实锤）：
    用户先发截图、再问文档问题，前端把图片路径当文档指针传上来 → 排版工具被
    「当前附件是图片」拦住，明明上一轮刚交付过 .docx。

    返回 (文档路径, 是否来自会话记忆, 图片路径)；图片只用于视觉，不占文档位。
    """
    img: Path | None = None
    if file_path:
        p = Path(file_path)
        if p.exists():
            if p.suffix.lower() in _IMAGE_SUFFIXES:
                img = p                      # 图片：留作视觉输入
            else:
                return p, False, None        # 真文档：本轮就用它
    recalled_doc = _recall_conv_doc(conv_id)
    return recalled_doc, bool(recalled_doc), img


class _AgentCtx:
    """一轮对话的可变状态。工具分发就地修改它。"""

    def __init__(self, input_path: Path | None, spec: Path | None, template_name: str | None = None,
                 *, conv_id: int | None = None, task_id: str | None = None,
                 spec_pack: str | None = None, engine_mode: str | None = None,
                 report_path: Path | None = None):
        self.input_path = input_path
        # True = 本轮没上传，文档来自会话上一份产物（提示模型别当成新文件）
        self.input_recalled = False
        # 本轮附带的图片（截图）：只喂视觉，不当文档；可与 input_path 同时存在
        self.image_path: Path | None = None
        self.spec = spec
        self.template_name = template_name
        # 检测报告（2026-10-07 事故修复）：独立第三槽——维普批注版报告文件，
        # 与「文档/模板」分离；报告绝不进模板位（此前拖拽第二个 docx 被静默当模板）。
        self.report_path = report_path
        self.conv_id = conv_id
        self.task_id = task_id
        # §20.2 #6 生命周期：任务 start 时快照引擎模式（流内锁定，计费/行为可解释）
        self.engine_mode = engine_mode
        # 前端选择的内置规范包 id（X-Spec-Pack 头，白名单校验后传入）；
        # 用户未显式选择时 LLM 可自行决定 domain
        self.spec_pack = spec_pack
        self.working: Path | None = None
        self.result_filename: str | None = None
        self.changes: list[str] = []
        self._apply_summary: dict[str, int] = {}
        self.need_upload = False
        self.scan_fields: list[dict] | None = None
        self.scan_title: str = ""
        self.scan_sections: dict | None = None
        self.scan_v_lines_x: list[int] | None = None
        # v3 拓扑数据（向后兼容）
        self.scan_topology: dict | None = None
        self.scan_section_topos: list[dict] | None = None
        self.scan_cell_texts: list[list[str]] | None = None
        self.scan_all_cell_texts: list[list[list[str]]] | None = None
        self.scan_all_cell_types: list[list[list[str]]] | None = None
        self.scan_cell_types: list[list[str]] | None = None
        self.scan_merged_cells: list[dict] | None = None
        self.scan_data_tables: list[dict] | None = None
        self.last_spec_stamp: dict | None = None
        self.last_plan_details: list[dict] = []
        self.last_fix_details: list[dict] = []  # 投诉⑦：逐项修复明细
        # P1 统计条（本地引擎）：逐次 LLM 调用度量（时长/首 token/usage 四桶）。云端走 auth 侧
        # 任务统计；本地（BYOK/自配 Key）没有服务端账本，只能自己采（2026-10-12）。
        self.llm_calls: list[dict] = []
        # 文档规模统计（inspect_document 后记录——用于生成前告知用户方案规模）
        self.doc_stats: dict | None = None

    def working_path(self) -> Path:
        """工作副本（首次编辑时创建，保留原件）。"""
        if self.working is None:
            uid = uuid.uuid4().hex[:8]
            name = self.input_path.name if self.input_path else "doc.docx"
            self.working = OUTPUT / f"{uid}_{name}"
            shutil.copy(self.input_path, self.working)
        return self.working


def _tool_label(fn: str, args: dict) -> str:
    """给前端显示的「正在做什么」状态文案。"""
    return {
        "inspect_document": "正在分析文档结构…",
        "apply_operations": "正在应用排版操作…",
        "compile_format": "正在整篇编译（分析→检查→规划→应用→验证）…",
        "format_document": f"正在按模板排版（{args.get('tool', '')}）…",
        "enforce_odd_pages": "正在执行奇数页强制…",
        "scan_form_extract": "正在识别表单内容…",
        "scan_form_generate": "正在生成填好的 Word 文档…",
        "read_form_table": "正在读取表格结构…",
        "fill_form_cells": "正在填入数据…",
        "request_file_upload": "需要你补充文件…",
        "read_format_report": "正在解析格式检测报告…",
        "fix_format_report_issues": "正在按报告修复（原文件不动）…",
        "export_pdf": "正在导出 PDF…",
    }.get(fn, f"正在执行 {fn}…")


def _think_summary(text: str, limit: int = 90) -> str:
    """LLM 中间轮文字 → Think 行摘要（dsh 式：首行+截断，不进回复正文）。"""
    t = re.sub(r"\s+", " ", (text or "")).strip()
    if len(t) > limit:
        t = t[:limit].rstrip() + "…"
    return t


def _chunkify(text: str, size: int = 8):
    """最终回复重放为增量块（打字机节奏，避免一次性巨块）。"""
    for i in range(0, len(text), size):
        yield text[i:i + size]


def _is_retryable_llm_error(err: str) -> bool:
    """兼容别名（P0 已移入 llm_runtime.is_retryable_llm_error——§20.6）。"""
    return is_retryable_llm_error(err)


# ═══════════════════════════════════════════════════════
# 工具调用审计日志（P1：模型可见即日志可重建）
# 把 LLM 传给工具的参数 + 执行终态落 zaoshu.db 的 tool_calls 表——
# 排查"LLM 传了什么参数"不再靠产物 journal 反推（compile_format 案例痛点）。
# 尽力而为：写失败/库不可用绝不干扰主流程；参数按需截断防膨胀。
# ═══════════════════════════════════════════════════════

def _tool_calls_db() -> Path:
    """thin wrapper：审计库路径唯一真相源在 api.host.audit（§20 混合点 #2）。"""
    from host.audit import tool_calls_db
    return tool_calls_db()


def _tool_result_summary(r) -> str | None:
    """thin wrapper → api.host.audit（§20 混合点 #2）。"""
    from host.audit import tool_result_summary
    return tool_result_summary(r)


def _record_tool_call(ctx, fn: str, args: dict, *, phase: str,
                      row_id: int | None = None, result=None, error: str | None = None) -> int | None:
    """thin wrapper → api.host.audit.record_tool_call（语义与 P1 实现完全一致）。"""
    from host.audit import record_tool_call
    return record_tool_call(getattr(ctx, "conv_id", None), getattr(ctx, "task_id", None),
                            fn, args, phase=phase, row_id=row_id, result=result, error=error)


def _get_capability_config() -> dict | None:
    """§20 P2：capability namespace 配置（render/ocr provider 选择），供 provider resolve 注入。"""
    try:
        from config_store import get_settings
        return get_settings("capability")
    except Exception:  # noqa: BLE001 — 配置不可用不阻断主流程（provider 走 env/默认链）
        return None


def _record_task_event(ctx, event_type: str, **kw) -> None:
    """ADR-020 任务事件流写穿（尽力而为，绝不阻塞主循环）。"""
    try:
        from host.audit import record_task_event
        record_task_event(getattr(ctx, "conv_id", None),
                          getattr(ctx, "task_id", None), event_type, **kw)
    except Exception:  # noqa: BLE001
        pass


def _is_p3_fine_intent(message: str) -> bool:
    """细排版意图检测（§22.6 #7 触发路 2）：单点问题话术 → P3 自动循环。

    规则保守防误伤：只认「页码/图/页/页眉/脚注 + 问题描述」组合模式；
    非命中 → 常规 LLM 对话（智能层照常处理）。
    """
    import re as _re
    pats = [
        r"参考文献\s*[=＝：:]\s*\d+",
        r"参考文献[^。\n]{0,8}(显示|写|是|为|变成)[^。\n]{0,8}\d+",
        r"图\s*[\d一二三四五六七八九十]+\.?\s*[\d一二三四五六七八九十]*[^。\n]{0,10}(居中|对齐|偏|错位|乱|压|重\b)",
        r"第?\s*\d+\s*页[^。\n]{0,8}(空白|多出|多余|消失|错|空页)",
        r"页码[^。\n]{0,10}(错|重|乱|不对|错位)",
        r"页眉[^。\n]{0,6}(错|乱|跑|重复)",
        r"脚注[^。\n]{0,6}(错|乱|重复)",
        r"(居中|居右|对齐|错位|偏左|偏右)\s*问题",
        # 2026-08-27 触发②覆盖面补全（用户真机「第3章居中」未触发）
        r"第\s*[0-9一二三四五六七八九十]+\s*章[^。\n]{0,8}(居中|居右|居左|对齐|加粗|斜体)",
        r"(表|标题|段落|公式|页眉|页脚)[^。\n]{0,10}(居中|居右|居左|对齐|加粗|斜体)",
    ]
    return any(_re.search(p, message or "") for p in pats)


def _p3_fix_target(ctx) -> Path | None:
    """P3 修复目标：始终落在输出工作副本，绝不修改上传原件（§22.6 原文件永不修改）。"""
    import time  # 模块级无 time（沿用函数内 import 模式）
    w = getattr(ctx, "working", None)
    if w and Path(w).exists():
        return Path(w)
    src = getattr(ctx, "input_path", None)
    if not src or not Path(src).exists():
        return None
    out = OUTPUT / f"p3fix_{int(time.time())}_{Path(src).name}"
    shutil.copy2(src, out)
    if hasattr(ctx, "working"):
        ctx.working = str(out)  # 后续编译/下载以副本为准
    return out


def _maybe_run_p3(ctx, tool_res: dict, *, workdir=None, force: bool = False) -> dict | None:
    """§22.6 接线：compile 验证硬失败（非 fatal）→ P3 自动循环。

    force=True（细排版意图入口）：忽略 hard_errors 条件直接跑（前提=已有
    编译产物，由调用方保证）。
    返回 None（不触发）或 P3Result.to_dict()。触发后结果注入 done 事件：
    - repaired/fixed（verified_ok）→ success=True，报告证据链；
    - degraded/no_findings → 如实呈现 + 转 P2 对话确认提示（不静默）。
    原文件永不修改（P3 只作用于产物副本；拒绝=不交付副本，回滚语义天然成立）。
    """
    # 2026-08-27 残留 Word COM 孤儿清理（P3 写文件 PermissionError 根因——13:29 真机实证）
    try:
        from earlyz.validation.renderers import _cleanup_orphan_word
        _cleanup_orphan_word()
    except Exception:
        pass
    if not isinstance(tool_res, dict):
        return None
    hard = tool_res.get("hard_errors") or []
    if not force and not hard:
        return None
    if tool_res.get("fatal"):
        return None
    target = _p3_fix_target(ctx)
    if not target or not target.exists():
        return None
    try:
        from earlyz.tools.p3_loop import P3Config, run_p3_loop
        from earlyz.actions.catalog import build_catalog_registry
        from earlyz.tools.diagnose import build_diagnose

        registry = build_catalog_registry()
        spec = None
        if getattr(ctx, "spec", None):
            try:
                from earlyz.spec.compilers import compile_format_spec
                spec = compile_format_spec("uploaded_template_docx",
                                           str(ctx.spec), "thesis").spec
            except Exception:  # noqa: BLE001
                spec = None
        payload = build_diagnose(target, journal=None)
        if isinstance(payload, bytes):  # build_diagnose CLI 形态兜底
            return None
        res = run_p3_loop(
            target, payload, registry, spec=spec,
            config=P3Config(),
            workdir=workdir or (Path(target).parent / "_p3"),
        )
        # 2026-08-26 task_events 粒度：循环 Step 逐条写（diagnose/fix/verify/report × iter）
        for st in getattr(res, "steps", []):
            _record_task_event(
                ctx, "stage",
                phase=f"p3_{st.get('phase')}_{st.get('iter', 0)}",
                detail={k: v for k, v in st.items() if k != "phase"},
            )
        if res.llm_calls > 0:
            _record_task_event(ctx, "stage", phase="p3_loop",
                               detail={"status": res.status,
                                       "fixed": res.fixed_count,
                                       "iterations": res.iterations,
                                       "llm_calls": res.llm_calls,
                                       "steps": len(res.steps)})
        return res.to_dict()
    except Exception:  # noqa: BLE001 — P3 失败不阻断主流程（如实降级）
        return None


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
# 需要「真 Word 文档」的工具：附件是图片时一律拒绝，避免把 PNG 当 docx 解压
# （线上 2026-11-08：截图提问 → 模型调 compile_format → 内核报 "File is not a zip file"，
#  用户看到「处理中断：排版内核遇到无法恢复的错误」，问题本身没被回答）。
_DOC_ONLY_TOOLS = {
    "explain_format", "inspect_document", "apply_operations", "format_document",
    "compile_format", "enforce_odd_pages", "apply_suggested_fixes",
    "read_format_report", "fix_format_report_issues", "export_pdf",
    "read_form_table", "fill_form_cells",
}


def _attachment_is_image(ctx) -> bool:
    """附件是图片且**没有**文档 → 文档类工具一律拒绝。

    截图 + 文档同时在（2026-11-08 用户发截图问上一轮产物）时，文档位仍是那份
    docx，工具必须照常可用，只有看图这一路走 image_path。
    """
    ip = getattr(ctx, "input_path", None)
    if not ip:
        return bool(getattr(ctx, "image_path", None))
    return str(getattr(ip, "suffix", "")).lower() in _IMAGE_SUFFIXES


def _dispatch_tool(fn: str, args: dict, ctx: _AgentCtx, client=None,
                   progress_cb=None) -> dict:
    """执行单个工具调用，返回 tool_res（就地更新 ctx）。非流式/流式共用。"""
    if fn in _DOC_ONLY_TOOLS and _attachment_is_image(ctx):
        return {"error": (
            "当前附件是图片（截图），不是 Word 文档，无法执行排版/检查类工具。"
            "本轮请直接用视觉理解回答用户关于图片内容的问题；"
            "若用户要提取表单，改用 scan_form_extract。")}
    if fn == "explain_format":
        if not ctx.input_path:
            return {"error": "尚未上传文档"}
        from earlyz.ir.format_cascade import explain_paragraph_format

        target = ctx.working if ctx.working else ctx.input_path
        para_raw = args.get("paragraph", 1)
        para: int | str
        try:
            para = int(str(para_raw))
        except (TypeError, ValueError):
            para = str(para_raw)
        try:
            return explain_paragraph_format(target, paragraph=para,
                                            properties=args.get("properties"))
        except ValueError as e:
            return {"error": str(e)}

    if fn == "inspect_document":
        if not ctx.input_path:
            return {"error": "尚未上传文档"}
        result = inspect_document(ctx.working if ctx.working else ctx.input_path)
        # 记录文档规模（供后续生成前告知用户方案规模/预计耗时）
        if isinstance(result, dict) and "images" in result:
            ctx.doc_stats = {
                "images": len(result.get("images", [])),
                "tables": len(result.get("tables", [])),
            }
        return result

    if fn == "apply_operations":
        if not ctx.input_path:
            return {"error": "尚未上传文档，无法执行操作"}
        ops = args.get("operations", [])
        r = apply_operations(ctx.working_path(), ops)
        # 先记录变更（原始日志——前端展示用）
        if r.get("changed"):
            # 产物命名 v3：交付到 OUTPUT 干净名（工作副本名不进交付位）
            delivered = _deliver_product(ctx, ctx.working or ctx.input_path)
            _src = delivered or (ctx.working or ctx.input_path)
            ctx.result_filename = _src.name
            ctx.changes.extend([l for l in r["logs"] if l.startswith("[OK")])
            _write_product_diagnose(_src, ctx)
        # 按操作类型累计（超轮失败时告诉用户已完成什么）
        for op in ops:
            act = op.get("action", "?") if isinstance(op, dict) else "?"
            ctx._apply_summary[act] = ctx._apply_summary.get(act, 0) + 1
        # 工具日志截断（喂回 LLM 前——防输入膨胀：LLM 只需摘要+统计，
        # 全部执行日志每轮重发会撑爆上下文）
        if "logs" in r and isinstance(r["logs"], list) and len(r["logs"]) > 15:
            r = dict(r)
            r["logs"] = r["logs"][:15] + [f"…等 {len(r['logs'])} 条日志（已截断）"]
        # 保存结构化失败信息，供 done 事件返回
        if r.get("structured_failures"):
            ctx._last_failures = r["structured_failures"]
        return r

    if fn == "format_document":
        if not ctx.input_path:
            ctx.need_upload = True
            return {"error": "尚未上传文档"}
        # ── 确定性防线（2026-08-15 真实回归根因）──
        # thesis + 已上传规范模板（ctx.spec）/前端选中的用户模板包（ctx.spec_pack）
        # → 强制改走 compile_format 新链路。旧链路 read_spec 只解析模板的文字
        # 说明，不提取封面/标题布局（用户真实反馈：封面样式全不对）；且提示词
        # 曾出现 [模板已就绪]注入与 system prompt 互相矛盾把 LLM 带向旧链路。
        # 在工具执行层强制收口，不再依赖 LLM 选路。
        _want_thesis = args.get("tool", "thesis") == "thesis"
        _spec_file = None
        if ctx.spec is not None:
            _spec_file = str(ctx.spec)
        elif (ctx.spec_pack or "").startswith("user:"):
            from earlyz.spec.packs import find_user_pack_file
            _spec_file = str(find_user_pack_file(ctx.spec_pack) or "") or None
        if _want_thesis and _spec_file:
            logging.info("format_document(thesis) redirected to compile_format (spec=%s)", _spec_file)
            # print_mode 不强制：仅用户明确要求打印版/奇数页时由 LLM 显式传
            return _dispatch_tool("compile_format", {}, ctx, client)
        uid = uuid.uuid4().hex[:8]
        out = OUTPUT / f"{uid}_formatted.docx"
        r = run_whole_doc_tool(args.get("tool", "thesis"), ctx.input_path, ctx.spec, out,
                               template_name=ctx.template_name,
                               print_mode=bool(args.get("print_mode", False)),
                               doc_type=args.get("doc_type"), target_lang=args.get("target_lang"))
        if r.get("need_spec"):
            ctx.need_upload = True
        # ThesisTool 同时保留电子版与打印版；全文论文排版以打印版作为
        # 后续工作副本和最终下载文件，避免生成了 _print.docx 却仍交付电子版。
        selected = Path(r.get("output_print") or r.get("output_path") or out)
        # success 判定过严（fixer 的 STYLE_NOT_APPLIED 等非致命 issue 会使 remaining>0
        # → success=False），但产物可能已写好——产物存在就接住，避免整篇排版成果被丢弃
        if selected.exists():
            # 产物命名 v3：交付干净名（uid_formatted 等内部名不进交付位）
            delivered = _deliver_product(ctx, selected)
            if delivered is not None:
                selected = delivered
            ctx.result_filename = selected.name
            _write_product_diagnose(selected, ctx)
            ctx.changes.append(f"整篇排版完成，修正 {r.get('fixed_count', 0)} 处"
                               + (f"（{len(r.get('structured_failures') or [])} 项未处理：如样式缺失等非致命项）" if r.get("structured_failures") else ""))
            # ── 关键：format_document 的产物必须成为后续操作的工作副本 ──
            # 否则 LLM 继续调 apply_operations 时 working_path() 会从原始输入复制，
            # 整篇模板排版的修改全部丢失（apply 落在与产物无关的原始副本上）。
            if ctx.working is None:
                ctx.working = selected
            else:
                if selected.resolve() != ctx.working.resolve():
                    shutil.copy2(selected, ctx.working)
            # 全文格式化是确定性终端工具。成功产物存在后不再让 LLM 继续
            # apply_operations 逐项补丁，防止破坏最终 sections/图片/打印分页。
            r["terminal"] = True
            r["download"] = ctx.result_filename
        if r.get("diagnostics"):
            ctx._last_diagnostics = r["diagnostics"]
        return r

    if fn == "compile_format":
        if not ctx.input_path:
            return {"error": "尚未上传文档"}
        # 规范源：上传模板（ctx.spec）或前端选中的用户模板包（ctx.spec_pack，
        # ADR-016 Template Pack 资产化）。内置规范模板已下架（2026-09-21
        # 用户拍板：内置模板规则太泛，实测等于没排）：LLM 传 built_in_spec
        # 或前端传 system pack id 一律拒绝，引导上传模板。皆无 → 引导上传。
        llm_builtin = args.get("spec_kind") == "built_in_spec"
        if llm_builtin:
            ctx.need_upload = True
            return {"need_spec": True,
                    "error": "内置规范模板已下架，请上传你的学校/单位模板后再整篇排版。"}
        # 显式模板路径（2026-09-25 工具 schema 补参 spec_path）：LLM 从
        # 消息/历史得知模板文件路径时可自救，优先于会话绑定。
        _arg_spec = (args or {}).get("spec_path")
        if _arg_spec:
            _p = Path(str(_arg_spec))
            if _p.is_file() and _p.suffix.lower() == ".docx":
                ctx.spec, ctx.spec_pack = _p, None
            else:
                return {"need_spec": True,
                        "error": "指定的规范模板文件不存在或不是 .docx，请重新上传模板。"}
        if not ctx.spec and not ctx.spec_pack:
            # 跨轮模板记忆（2026-09-25 张鑫佳实锤「重试即丢模板」修复）：
            # ctx.spec 是单轮参数，用户重试/追问时不随请求带来 → 从会话
            # 记忆（local_state）回填，免用户重复上传。
            if getattr(ctx, "conv_id", None) is not None:
                try:
                    from host.audit import recall_template
                    _memo = recall_template(ctx.conv_id)
                    if _memo and Path(_memo.get("path") or "").is_file():
                        ctx.spec = Path(_memo["path"])
                        if not ctx.template_name:
                            ctx.template_name = _memo.get("name") or None
                except Exception:  # noqa: BLE001 — 读取失败按无模板处理
                    pass
        if not ctx.spec and not ctx.spec_pack:
            ctx.need_upload = True
            return {"need_spec": True,
                    "error": "整篇编译需要规范来源（上传的规范模板，或选择已保存的「我的模板」）。"}
        # 内置规范包（system pack id 无 user: 前缀）已下架，统一拒绝
        if ctx.spec_pack and not str(ctx.spec_pack).startswith("user:"):
            ctx.need_upload = True
            return {"need_spec": True,
                    "error": "内置规范模板已下架，请上传你的学校/单位模板（或选择「我的模板」）。"}
        use_pack = (not ctx.spec) and bool(ctx.spec_pack)
        # 硬闸（2026-10-07 事故）：本轮报告流程已失败（read_format_report 没找到报告），
        # 禁止再拿现有模板做整篇排版静默兜底——必须先让用户补报告或明确改口。
        if getattr(ctx, "report_flow_blocked", False):
            return {"need_spec": False,
                    "error": "本轮要求按检测报告修复，但没有找到检测报告文件，"
                             "不能改走整篇排版兜底。请如实告知用户：把维普导出的"
                             "「格式批注」docx 拖入聊天区（会自动识别为「检测报告」）后重发指令；"
                             "若用户其实想整篇排版，请用户单独发一条排版指令（不带报告要求）再执行。"}
        domain = args.get("domain") or "thesis"
        # 打印版交付策略（2026-08-15 用户拍板）：仅用户明确要求打印版时才
        # 生成（print_mode opt-in）；上传模板/用户模板包链路默认电子版。
        print_mode = bool(args.get("print_mode", False))
        if use_pack:
            # 用户模板（C3）：packs_user 内真实 docx → 走上传模板编译链路
            from earlyz.spec.packs import find_user_pack_file
            user_file = find_user_pack_file(ctx.spec_pack)
            if not user_file:
                ctx.need_upload = True
                return {"need_spec": True, "error": "所选模板文件已不存在，请重新上传或选择其他模板。"}
            _effective_spec = Path(user_file)
        else:
            _effective_spec = Path(ctx.spec)
        # 模板位守卫（2026-10-07 实测事故：检测报告被当模板 → 整篇改乱 39 个部件）：
        # 模板源若是维普批注版检测报告 → 硬拒并指路（报告走「检测报告」入口）。
        if _detect_report_file(_effective_spec):
            return {"need_spec": True,
                    "error": "所选「模板」文件是格式检测报告（维普批注版），不能用于排版。"
                             "请重新上传学校/单位模板；检测报告请拖到聊天区"
                             "（会自动识别为「检测报告」），再发「按检测报告修复」。"}
        r = compile_format_tool(
            ctx.input_path,
            spec_path=str(_effective_spec),
            spec_kind="uploaded_template_docx",
            domain=domain,
            print_mode=print_mode,
            progress_cb=progress_cb,
        )
        selected = Path(r.get("print_output") or r.get("output_path") or "")
        deliverable = bool(
            r.get("success") is True
            and r.get("transaction_status") == "applied"
            and selected.is_file()
        )
        # 面向用户的中文结论摘要（2026-09-25 文案铁律）：LLM 失败转述与
        # 直编 done 事件统一取用该口径（禁英文 verifier 原文出海）。
        r["user_summary"] = _compile_user_summary(r, deliverable)
        # A candidate existing on disk is not sufficient: rollback restores the
        # source into that path, and a validation-failed candidate is untrusted.
        # 诊断包落盘（2026-08-23 CJC v9 实锤 + 2026-09-21 用户诉求②「失败也
        # 要诊断」）：compile_format 直编路径无论校验成败都落盘 diagnose.json
        # ——产物在盘上（候选）即可出诊断；校验失败时把失败原因（失败检查名/
        # 硬错误/内容保持结果）写进诊断包。下载侧按 mtime 取最新 → 最近一次
        # 失败诊断也能取到。落盘失败仅记日志不阻断交付。
        _diag_payload: "dict | None" = None
        if selected.is_file():
            try:
                from earlyz.tools.diagnose import build_diagnose
                tpl = None
                if ctx.spec is not None and Path(ctx.spec).exists():
                    tpl = Path(ctx.spec)
                diag = build_diagnose(selected, template_path=tpl)
                if not deliverable:
                    diag.setdefault("validation_failed", {})
                    diag["validation_failed"] = {
                        "level": r.get("validation_level"),
                        "content_preserved": r.get("content_preserved"),
                        "hard_errors": r.get("hard_errors") or [],
                        "warnings": r.get("warnings") or [],
                    }
                # v3.2：LLM explain/engine_report（解释层——智能触发，异常才调
                # LLM；只读分析+隐私 hash 化；失败不阻断——诊断包保持完整）
                try:
                    from earlyz.tools.diagnose import attach_explain
                    attach_explain(diag, selected, tpl)
                except Exception:
                    pass
                _diag_payload = diag
                if not deliverable:
                    # 失败诊断无产物可跟随 → 保持候选名（交付成功路径在改名后写）
                    (OUTPUT / f"{selected.stem}-diagnose.json").write_text(
                        json.dumps(diag, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
            except Exception as _e:  # noqa: BLE001
                logging.warning(f"diagnose save failed: {_e}")
        if deliverable:
            # 产物命名 v3（2026-10-08 用户拍板）：tx_/uid 链永不进交付名；
            # 同茎 PDF 伴生（复用本轮验证渲染，零成本）
            delivered = _deliver_product(ctx, selected, candidate=selected)
            if delivered is not None:
                selected = delivered
            elif selected.parent != OUTPUT:
                deliver = OUTPUT / selected.name
                shutil.copy2(selected, deliver)
                selected = deliver
            ctx.result_filename = selected.name
            if _diag_payload is not None:
                # 诊断包命名跟随交付产物名（用户点名：命名要一致）
                try:
                    (OUTPUT / f"{selected.stem}-diagnose.json").write_text(
                        json.dumps(_diag_payload, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
                except Exception as _e:  # noqa: BLE001
                    logging.warning(f"diagnose save failed: {_e}")
            ctx.last_fix_details = r.get("fix_details") or []
            fix_lines = []
            for f in ctx.last_fix_details[:12]:
                n = f.get("count") or 0
                cnt = f"×{n}" if n else ""
                fix_lines.append(f"{f['label']}{cnt}")
            ctx.changes.append(
                "整篇编译完成（lint {lint} 处 → {acts} 个规则修复 + 结构修复）：\n"
                "· {fixes}\n"
                "验证等级 {lvl}{pages}".format(
                    lint=r.get("lint_total"),
                    acts=r.get("plan_actions"),
                    fixes="\n· ".join(fix_lines) if fix_lines else "无附加结构修复",
                    lvl=r.get("validation_level"),
                    pages=f"，Word 实测 {r.get('word_pages')} 页"
                    if r.get("word_pages") else "",
                )
            )
            ctx.last_spec_stamp = {
                "spec_version": r.get("spec_version"),
                "spec_hash": r.get("spec_hash"),
            }
            ctx.last_plan_details = r.get("plan_details") or []
            # P1 决策依据链日志（§20）：持久化「为什么这么改」
            try:
                from host.audit import record_decision_log
                record_decision_log(ctx.conv_id, ctx.task_id, ctx.last_plan_details)
            except Exception:  # noqa: BLE001 — 决策链日志尽力而为
                pass
            if ctx.working is None:
                ctx.working = selected
            else:
                if selected.resolve() != ctx.working.resolve():
                    shutil.copy2(selected, ctx.working)
            r["terminal"] = True
            r["download"] = ctx.result_filename
        else:
            ctx.result_filename = None
            r["terminal"] = True
            r.pop("download", None)
        return r

    if fn == "enforce_odd_pages":
        if not ctx.input_path:
            return {"error": "尚未上传文档"}
        sections = args.get("sections", [])
        if not sections:
            return {"error": "请提供需要强制奇数页的章节标题列表"}
        r = enforce_odd_pages_tool(ctx.working_path(), sections)
        if r.get("success"):
            ctx.changes.append(r.get("result", ""))
            # 产物命名 v3：交付到 OUTPUT 干净名
            delivered = _deliver_product(ctx, ctx.working or ctx.input_path)
            _src = delivered or (ctx.working or ctx.input_path)
            ctx.result_filename = _src.name if _src else None
            _write_product_diagnose(_src, ctx)
        return r

    if fn == "scan_form_extract":
        # 已提取过（本会话或恢复的缓存）→ 直接返回缓存结果，不重新 OCR。
        # 场景：首轮轮数耗尽后用户"继续"，LLM 又调 extract——
        # 秒回缓存（含完整结构），LLM 随即编模拟数据走 generate。
        if ctx.scan_fields is not None and ctx.scan_cell_texts is not None:
            return {
                "success": True,
                "title": ctx.scan_title or "扫描表单提取",
                "fields": ctx.scan_fields,
                "data_tables": ctx.scan_data_tables,
                "topology": ctx.scan_topology,
                "cell_texts": ctx.scan_cell_texts,
                "cell_types": ctx.scan_cell_types,
                "merged_cells": ctx.scan_merged_cells,
                "cached": True,
                "hint": "已复用本文件之前提取的结果（无需重新 OCR）。若用户要求模拟数据，请在 scan_form_generate 的 fields 中传入完整的模拟值（姓名/住址等虚构内容；家庭成员按表头列拆开用 {row,col,value}；申请理由用 {'key':'申请理由','value':'编一段正文'}），不要省略 fields。",
            }
        # 2026-11-09 用户实锤两连击：
        # ① 图片附件走 image_path 槽（input_path 只放 Word/PDF），只查 input_path
        #    会把刚上传的截图判成「尚未上传图片」；
        # ② 会话记忆会把上一轮的产物 .docx 回填进 input_path，于是「附图片提问」
        #    实际拿上一轮的 docx 去 OCR → 「无法加载图片: xxx.docx」。
        # 表单提取以图片为准；回填的旧文档不参与（它不是本轮上传的）。
        _scan_src = getattr(ctx, "image_path", None)
        if _scan_src is None and ctx.input_path and not getattr(ctx, "input_recalled", False):
            _scan_src = ctx.input_path
        if not _scan_src:
            return {"error": "尚未上传图片", "fatal": True}
        from scan_form_v3 import scan_form as run_scan
        from scan_form import models_ready, missing_models
        if not models_ready():
            return {"error": "OCR 组件未安装",
                    "need_models": missing_models(),
                    "hint": "请等待 OCR 组件下载完成后再试",
                    "fatal": True}
        img_path = str(_scan_src)
        if client is None:
            return {"error": "LLM 客户端不可用", "fatal": True}
        try:
            r = run_scan(img_path, client, config=_get_capability_config())
        except Exception as e:
            # 环境类错误（opencv 安装失败等）：重试无用，直接终止并如实告知
            return {"error": f"扫描表单提取失败：{e}", "fatal": True}
        if not r.get("success"):
            return {**r, "fatal": True}
        ctx.scan_fields = r["fields"]
        ctx.scan_title = r.get("title", "")
        ctx.scan_sections = r.get("sections")
        ctx.scan_v_lines_x = r.get("v_lines_x")
        ctx.scan_data_tables = r.get("data_tables")
        # v3 拓扑数据（向后兼容）
        ctx.scan_topology = r.get("topology")
        ctx.scan_section_topos = r.get("section_topos")
        ctx.scan_cell_texts = r.get("cell_texts")
        ctx.scan_all_cell_texts = r.get("all_cell_texts")
        ctx.scan_all_cell_types = r.get("all_cell_types")
        ctx.scan_cell_types = r.get("cell_types")
        ctx.scan_merged_cells = r.get("merged_cells")
        ctx.changes.append(f"已提取 {len(r['fields'])} 个字段")
        # 立即保存扫描状态（供下一轮"继续"按 file_path 恢复）
        _save_scan_state(ctx, str(ctx.input_path) if ctx.input_path else None)
        return r

    if fn == "scan_form_generate":
        from scan_form_v3 import generate_docx
        fields = args.get("fields") or ctx.scan_fields
        sections = args.get("sections") or ctx.scan_sections
        title = args.get("title") or ctx.scan_title or "扫描表单提取"
        if not fields:
            return {"error": "没有可用字段，请先调用 scan_form_extract 提取，或传入 fields"}

        # 校验：key 模式的字段必须能在表格中找到对应标签（排除表头行），
        # 否则 LLM 填的是"家庭成员1"这类复合 key——匹配不到必丢，立即纠错
        if ctx.scan_cell_texts:
            header_rows = {dt.get("header_row") for dt in (ctx.scan_data_tables or [])}
            all_labels = set()
            for ri, row in enumerate(ctx.scan_cell_texts):
                if ri in header_rows:
                    continue
                for t in row:
                    t = (t or "").strip()
                    if t:
                        all_labels.add(t.replace(" ", "").replace("：", ":").replace(":", ""))
            unmatched = []
            for f in fields:
                if f.get("row") is not None or f.get("col") is not None:
                    continue  # 单元格直填不需要匹配
                k = (f.get("key") or "").strip().replace(" ", "").replace("：", ":").replace(":", "")
                if k and k not in all_labels:
                    unmatched.append(f"{f.get('key')}={f.get('value')}")
            if unmatched:
                return {"error": "以下字段在表格中找不到对应标签位置，请改用 {row, col, value} 模式按 cell_texts 网格索引逐格填写（多行表按表头列拆开填入 data_rows 空行）："
                                 + "；".join(unmatched[:8])}

        # 校验：row/col 模式必须落在某个多行表数据区的列映射内。
        # 意见区（申请理由/院系意见等整行合并区）没有列映射——坐标直填
        # 会覆盖标题或静默丢失（vMerge 续格），必须用 key 模式填正文
        if ctx.scan_data_tables:
            data_cols = set()
            for dt in ctx.scan_data_tables:
                for c in dt.get("columns", []):
                    data_cols.add(c.get("col"))
            bad_coords = []
            for f in fields:
                if f.get("row") is None or f.get("col") is None:
                    continue
                try:
                    if int(f.get("col")) not in data_cols:
                        bad_coords.append(f"(row={f['row']}, col={f['col']})={str(f.get('value'))[:12]}")
                except (TypeError, ValueError):
                    bad_coords.append(f"(row={f['row']}, col={f['col']})")
            if bad_coords:
                return {"error": "以下坐标不在任何多行表数据区（列映射 "
                                 + str(sorted(data_cols))
                                 + "），意见区（申请理由/院系意见等整行合并区）请用 key 模式填正文，如 {'key': '申请理由', 'value': '本人因…'}："
                                 + "；".join(bad_coords[:8])}

        # 产物命名 v3（2026-10-08）：直接按统一命名创建（uid_ 前缀禁进交付名）
        out = naming.unique_in(
            OUTPUT, naming.deliver_name(_doc_name_hint(ctx) or "扫描表单", ".docx")
        )
        generate_docx(
            sections, fields, out, title,
            topology=ctx.scan_topology,
            cell_texts=ctx.scan_cell_texts,
            cell_types=ctx.scan_cell_types,
            merged_cells=ctx.scan_merged_cells,
            section_topos=ctx.scan_section_topos,
            all_cell_texts=ctx.scan_all_cell_texts,
            all_cell_types=ctx.scan_all_cell_types,
            sections=ctx.scan_sections,  # v3 新路径：section 列表
            v_lines_x=ctx.scan_v_lines_x,
            data_tables=ctx.scan_data_tables,
        )
        ctx.result_filename = out.name
        ctx.changes.append(f"已生成 Word 文档（{len(fields)} 个字段）")
        _write_product_diagnose(out, ctx)
        return {"success": True, "download": out.name}

    if fn == "read_form_table":
        if not ctx.input_path:
            return {"error": "尚未上传文档"}
        return read_form_table(ctx.working if ctx.working else ctx.input_path)

    if fn == "fill_form_cells":
        if not ctx.input_path:
            return {"error": "尚未上传文档，无法填写"}
        cells = args.get("cells", [])
        r = fill_form_cells(ctx.working_path(), cells)
        if r.get("changed"):
            # 产物命名 v3：交付到 OUTPUT 干净名
            delivered = _deliver_product(ctx, ctx.working or ctx.input_path)
            _src = delivered or (ctx.working or ctx.input_path)
            ctx.result_filename = _src.name
            ctx.changes.extend([l for l in r["logs"] if l.startswith("[OK")])
            _write_product_diagnose(_src, ctx)
        return r

    if fn == "suggest_rule_proposal":
        # §22.5 P2 建议层（ADR-015）：用户修正版 → diff → 归因 → 规则提案（pending 落盘）。
        # 只生成提案；确认（confirm_rule_proposal）后才发布（编译链 overrides 合并生效）。
        from earlyz.suggest import (
            attribute_diffs, create_proposal, diff_documents, save_proposal,
        )
        corrected = args.get("corrected_path") or ""
        if not corrected or not Path(corrected).exists():
            return {"error": "corrected_path 不存在或未提供（修正版文档路径）"}
        base = (args.get("base_path")
                or (str(ctx.working) if ctx.working else None)
                or (str(ctx.input_path) if ctx.input_path else None))
        if not base or not Path(base).exists():
            return {"error": "base_path 不存在（无引擎产物可对比）"}
        spec = None
        try:
            from earlyz.spec.compilers import compile_format_spec
            spec_src = None
            if getattr(ctx, "spec", None):
                spec_src = str(ctx.spec)
            elif getattr(ctx, "spec_pack", None) and str(ctx.spec_pack).startswith("user:"):
                from earlyz.spec.packs import find_user_pack_file
                spec_src = str(find_user_pack_file(ctx.spec_pack)) if find_user_pack_file(ctx.spec_pack) else None
            if spec_src:
                spec = compile_format_spec("uploaded_template_docx", spec_src, "thesis").spec
        except Exception:  # noqa: BLE001 — 模板编译失败不阻断（无规则对照，全量新规则候选）
            spec = None
        try:
            diffs = diff_documents(base, corrected)
            attrs = attribute_diffs(diffs, spec)
        except Exception as e:  # noqa: BLE001
            return {"error": f"差异分析失败: {type(e).__name__}: {e}"}
        proposals = []
        for a in attrs:
            if a.rule_patch is None:
                continue  # engine_bug/doc_issue 不生成提案（走引擎报告闭环）
            p = create_proposal(
                spec_id=spec.spec_id if spec else "no-spec",
                rule_patch=a.rule_patch,
                evidence=a.evidence,
                classification=a.classification,
            )
            save_proposal(p)
            proposals.append({
                "proposal_id": p.proposal_id,
                "classification": a.classification,
                "evidence": a.evidence,
                "rule_patch": a.rule_patch,
            })
        if not proposals:
            n_eng = sum(1 for a in attrs if a.classification == "engine_bug")
            if n_eng:
                return {"proposals": [], "summary":
                        f"差异 {len(attrs)} 项均为引擎执行缺陷（值正确但未落实）——"
                        f"不作规则提案；建议走引擎报告闭环。"}
            return {"proposals": [], "summary": "未检测到格式差异或差异均为文本/内容变化"}
        return {"proposals": proposals,
                "summary": f"检测到 {len(proposals)} 项规则修正候选，"
                           f"证据链详见每项 evidence；确认后发布，下次编译生效。"}

    if fn == "confirm_rule_proposal":
        # ADR-015：确认后才发布（写 overrides）；拒绝即关闭提案。
        from earlyz.suggest import confirm_proposal, load_proposal, reject_proposal
        pid = args.get("proposal_id") or ""
        p = load_proposal(pid)
        if p is None:
            return {"error": f"提案不存在: {pid}"}
        if args.get("confirm"):
            out = confirm_proposal(p)
            if out is None:
                return {"error": f"提案状态异常（非 pending 或发布失败）: {pid}"}
            return {"status": "confirmed",
                    "rule_id": (p.rule_patch or {}).get("rule_id"),
                    "published": bool(out),
                    "hint": "规则已发布；下次按模板排版（compile_format）即按新规则生效。"}
        reject_proposal(p)
        return {"status": "rejected", "hint": "已拒绝该规则提案。"}

    if fn == "request_file_upload":
        # 若主文档已就绪，纠正 LLM 让它直接处理，而非索要上传
        if ctx.input_path:
            return {"note": "文档已在服务器就绪，请直接调用 inspect_document 或 format_document，不要请求上传主文档。"}
        ctx.need_upload = True
        return {"acknowledged": True, "reason": args.get("reason", "")}

    if fn == "apply_suggested_fixes":
        # §22.5 P2 建议层执行：R1/R2 自动，R3 用户确认后 confirm_all；
        # 工作副本语义（2026-08-25）：原文件永不修改，result_path 切换产物指针
        from earlyz.tools.suggest_fixes import execute_suggested_fixes
        from earlyz.actions.catalog import build_catalog_registry
        target = args.get("target") or (
            str(ctx.working) if ctx.working else
            str(ctx.input_path) if ctx.input_path else None)
        if not target:
            return {"error": "无目标文档（请先上传文档或完成一次排版）"}
        try:
            reg = build_catalog_registry()
            _actions = args.get("actions") or []
            # 模板路径兜底（2026-10-12 封面事故）：LLM 传 "user:" 残段 →
            # 解析不到就换成会话模板，避免封面重建整条动作被「模板文件不存在」打死。
            _tpl_notes = _fill_template_paths(_actions, ctx, target)
            if any("已跳过" in n for n in (_tpl_notes or [])):
                # 缺模板被跳过的动作：同时点亮「需要素材」提示（前端上传引导），
                # 否则用户只看到一句说明，不知道下一步要上传什么（2026-10-17）。
                ctx.need_upload = True
            if not _actions:
                # 全部动作都因缺模板被摘除：给 LLM 一个干净的结构化结果，
                # 由它如实告诉用户「需要上传模板」，别抛工具错。
                return {"changed": False, "skipped": True, "applied": [],
                        "note": "没有可执行的动作：" + "；".join(_tpl_notes)}
            out = execute_suggested_fixes(
                target, _actions, reg,
                confirm_all=True)  # 指令即授权（2026-08-25 拍板），不再读参数
            if _tpl_notes and isinstance(out, dict):
                out["template_path_fallback"] = _tpl_notes
            if out.get("result_path") and out.get("changed"):
                # 产物指针切换：后续下载/预览/再修正都指向新副本
                ctx.working = Path(out["result_path"])
                # 下载入口同步（2026-08-26 实测）：done.filename=新副本名——
                # 前端 DownloadButton 按 filename 下载新产物，否则指向旧版
                ctx.result_filename = ctx.working.name
                # 诊断包随产物落盘（2026-10-07）：导出诊断包=当前产物，不是别会话旧文件
                _write_product_diagnose(ctx.working, ctx)
                # B 方案（2026-10-08）：建议流产物同样伴生同茎 PDF
                _ensure_product_pdf(ctx.working)
            # changed=false（预览/幂等）不曝光产物：不出下载卡、不切指针（2026-10-08）
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    if fn == "read_format_report":
        # M1 格式检测报告：解析批注版 docx → 问题清单 + 处置计划（只读）
        # 2026-10-07 事故修复：报告来源 = 报告槽/会话记忆/消息附件（原来只认附件，
        # 报告拖入后被存进模板位 → 解析必败、修复静默流产）
        from earlyz.tools.report_tools import read_format_report
        rep = _resolve_report_path(ctx)
        if rep is None:
            # 硬闸（2026-10-07 事故）：报告未找到 → 标记本轮禁止整篇排版兜底
            ctx.report_flow_blocked = True
            return {"error": _REPORT_MISSING_MSG}
        target = _report_target_doc(ctx, rep)
        try:
            return read_format_report(rep, doc_path=target)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    if fn == "fix_format_report_issues":
        # M1 报告修复：工作副本语义（原文件不动），逐项 verifier 复查
        from earlyz.tools.report_tools import fix_format_report_issues
        rep = _resolve_report_path(ctx)
        if rep is None:
            return {"error": _REPORT_MISSING_MSG}
        target = _report_target_doc(ctx, rep)
        if target is None:
            return {"error": "检测报告已就绪，但还没有要修复的文档："
                             "请把要修复的论文/文档拖入聊天区（或先上传）后重试。"}
        try:
            out = fix_format_report_issues(target, rep, args.get("issue_ids"))
            if out.get("result_path"):
                ctx.working = Path(out["result_path"])
                ctx.result_filename = ctx.working.name
                _write_product_diagnose(ctx.working, ctx)
                # B 方案（2026-10-08）：报告修复产物同样伴生同茎 PDF
                _ensure_product_pdf(ctx.working)
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    if fn == "export_pdf":
        # A6 PDF 导出：Word 优先、LibreOffice 兜底；产物落 OUTPUT 供下载
        from earlyz.tools.export_pdf import export_pdf
        target = ctx.working if ctx.working else ctx.input_path
        if not target:
            return {"error": "尚未上传文档"}
        try:
            # 产物命名 v3：先把当前文档交付为干净名（Word 版），PDF 与它同茎
            delivered = _deliver_product(ctx, target, make_pdf=False)
            src_doc = Path(delivered or target)
            out = export_pdf(src_doc, OUTPUT)
            ctx.result_filename = out["name"]
            out["download"] = f"/api/download/{out['name']}"
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    return {"error": f"未知工具 {fn}"}


# ── 模板参数兜底（2026-10-12 封面事故）──────────────────────────────
# LLM 把模板包 id 残段（"user:"）当 template_path 传 → 封面重建报「模板文件不存在」，
# 用户报「没识别到封面」。执行前把模板路径解析一遍：解析不到就用会话模板兜底
# （本轮 spec → 本轮 spec_pack → 会话记忆 local_state），并把兜底事实写回结果。
_TEMPLATE_PARAM_ACTIONS = {"build_cover_from_template", "scan_cover_candidates"}


def _conversation_template_file(ctx) -> Path | None:
    """会话当前可用的模板文件（本轮 spec → 本轮 spec_pack → 会话记忆）。"""
    try:
        sp = getattr(ctx, "spec", None)
        if sp is not None and Path(sp).is_file():
            return Path(sp)
    except Exception:  # noqa: BLE001
        pass
    try:
        pack = getattr(ctx, "spec_pack", None)
        if pack and str(pack).startswith("user:"):
            from earlyz.spec.packs import find_user_pack_file
            _f = find_user_pack_file(str(pack))
            if _f is not None and Path(_f).is_file():
                return Path(_f)
    except Exception:  # noqa: BLE001
        pass
    try:
        from host.audit import recall_template
        _memo = recall_template(getattr(ctx, "conv_id", None))
        _p = Path(str((_memo or {}).get("path") or ""))
        if str(_p) and _p.is_file():
            return _p
    except Exception:  # noqa: BLE001
        pass
    return None


def _fill_template_paths(actions: list, ctx, target) -> list[str]:
    """template_path 解析兜底（2026-10-17 加固）。

    解析链：动作自带的 template_path → 会话模板（本轮 spec/pack → 会话记忆）。
    - 自带路径有效 → 不动；
    - 无效但会话有模板 → 换成会话模板（2026-10-12 封面事故）；
    - 会话也没有模板 → **摘除该动作**并写说明，不再让工具拿占位串去撞
      「模板文件不存在或不是 .docx」（真机：LLM 编 "user:session-template"，
      用户看到「缺少模板文件路径」误判为产品故障）。
    """
    notes: list[str] = []
    tpl: Path | None = None
    tpl_checked = False
    for a in list(actions or []):
        if not isinstance(a, dict):
            continue
        name = str(a.get("action") or a.get("name") or "")
        params = a.get("params")
        if not isinstance(params, dict):
            if name not in _TEMPLATE_PARAM_ACTIONS:
                continue
            params = a.setdefault("params", {})
        if "template_path" not in params and name not in _TEMPLATE_PARAM_ACTIONS:
            continue
        given = str(params.get("template_path") or "")
        ok = False
        if given:
            try:
                from earlyz.actions.cover import _resolve_template_path
                ok = _resolve_template_path(given, Path(target)).is_file()
            except Exception:  # noqa: BLE001
                ok = False
        if ok:
            continue
        if not tpl_checked:
            tpl = _conversation_template_file(ctx)
            tpl_checked = True
        if tpl is not None:
            params["template_path"] = str(tpl)
            notes.append(f"{name or '?'}: template_path 改用会话模板 {tpl}")
        else:
            try:
                actions.remove(a)
            except ValueError:
                pass
            notes.append(
                f"{name or '?'}: 已跳过——当前会话没有模板文件（内置模板不含 .docx 模板），"
                f"封面/模板块需要先上传学校或单位模板（或选择「我的模板」）后重试"
            )
    return notes


def _busy_reply(err: str) -> str:
    """429 文案分派（P0 分层：唯一实现在 llm_runtime.busy_reply，本函数为兼容别名）。"""
    return busy_reply(err)


def _suggest_action_hint() -> str:
    """建议层白名单动作清单（防 LLM 臆造 action 名——2026-08-25 真机 3 个幻想名实证）。

    只列与「用户修正指令」相关的动作（格式/目录/域/节/页眉页脚/字体/段落），
    每条一行：\"action — 中文描述\"（描述截取自 ActionRegistry 权威描述）。
    正常产物零 LLM 成本（纯 system prompt 注入）。
    """
    try:
        from earlyz.actions.catalog import build_catalog_registry
        from earlyz.tools.suggest_fixes import ACTION_PARAM_HINTS
        reg = build_catalog_registry()
        # 用户修正指令高频动作优先（其余按字母序，总量 60 条内）
        priority = {
            "clean_heading_text", "bold_toc_page_numbers", "set_paragraph_format",
            "format_toc_entries", "update_toc_entries", "set_page_number_type",
            "refresh_page_fields", "repair_fields", "ensure_update_fields",
            "set_header_text", "set_footer_reference", "apply_template_header_footer",
            "set_page_margins", "format_references", "ensure_toc_field",
            # 2026-09-28：公式/角标类修正指令；白名单只取前 60 行，不放进 priority
            # 会被静默挤掉（真机实测 superscript_front_marks 就被挤掉了）
            "set_equation_from_latex", "superscript_front_marks",
            "generate_equation_numbers", "split_inline_equations",
            # 2026-10-07：公式—编号点线引导（同因——不进 priority 会被 60 行上限挤掉）
            # 2026-10-07 M1：报告修复动作（标点归一/页码字号）
            # 2026-10-08 M2：题注编号重排/图目录表目录（不进 priority 会被 60 行上限挤掉）
            "set_equation_leader", "normalize_cjk_punctuation",
            "set_footer_page_number_font",
            "renumber_caption_numbers", "generate_caption_toc",
            # 2026-10-08 M3：交叉引用（同因——不进 priority 会被 60 行上限挤掉）
            "generate_cross_references",
            # 2026-10-08：文献引用联动 / 章号引用联动 / 纯文本表格转换（同因）
            "link_citation_references", "link_chapter_references", "convert_text_table",
            # 2026-10-08：公式段定型（「公式段居中/缩进」修正指令；新增动作用户
            # 场景词加入后 60 行上限把它挤掉了——测试钉死必须保留）
            "normalize_equation_paragraphs",
            # 2026-10-08 M3：封面构建（同因）
            "build_cover_from_template",
        }
        lines = []
        for s in sorted(reg.all(), key=lambda s: (s.name not in priority, s.name)):
            name = s.name
            if not any(k in name for k in (
                    "format", "toc", "field", "section", "header", "footer",
                    "page", "font", "paragraph", "bold", "spacing", "align",
                    "clean", "margin", "image", "number",
                    # 2026-09-28：公式与角标类修正指令（「把这个公式改成…」
                    # 「作者编号改成上标」）也必须能走建议层
                    "equation", "superscript",
                    # 2026-10-07 M1：标点归一（报告/对话修正指令）
                    "punctuation",
                    # 2026-10-08 M3：交叉引用/封面构建（必须能走建议层）
                    "reference", "cover",
                    # 2026-10-08：文本表格转换（必须能走建议层）
                    "table")):
                continue
            desc = (s.description or "").split("；")[0][:36]
            # 参数要点（2026-08-26 Action 自查：空 params 假成功统一治理）
            p_hint = ACTION_PARAM_HINTS.get(name)
            if p_hint:
                desc += f"（{p_hint}）"
            lines.append(f"- {name} — {desc}")
        if not lines:
            return ""
        return ("建议层可用动作（apply_suggested_fixes 的 action 名只能从这里选，"
                "参数按工具描述构造）：\n" + "\n".join(lines[:60]))
    except Exception:  # noqa: BLE001
        return ""


# ═══════════════════════════════════════════════════════
# 图片理解（§23，2026-09-20）：能力门禁 + 归一化 + base64 注入
# ═══════════════════════════════════════════════════════

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

def _model_supports_vision(model: str | None) -> bool:
    """能力门禁：当前模型是否支持图像输入。

    deepseek-flash 家族支持（官方 vision guide：deepseek-v4-flash-vision-exp 由
    V4.1-Flash 服务，deepseek-flash 默认支持图像）；deepseek 的 pro 系列不支持
    （发送图片返回 400 "does not support images"）。其他厂商按模型名关键词判定：
    含 vision/vl/4v/4o/gemini/claude-3-5/claude-3.7/claude-sonnet-4/claude-opus-4/
    qwen-vl/kimi-latest 等视为支持；无法判定的保守返回 False（宁可不注入图片，
    也不让 400 炸掉对话——scan_form OCR 填表不受影响）。
    """
    if not model:
        # 默认模型 = deepseek-flash → 支持视觉
        return True
    m = model.lower()
    # 明确不支持：deepseek pro / r1 / v3 等纯文本推理模型
    if "pro" in m and ("deepseek" in m or m.startswith("deepseek")):
        return False
    if m in ("deepseek-r1", "deepseek-v3", "deepseek-v3.1", "deepseek-reasoner"):
        return False
    # 明确支持
    _vision_keywords = (
        "flash",          # deepseek-flash / deepseek-v4-flash(-vision-exp)
        "vision", "vl", "4v", "4o", "gemini", "qwen-vl", "kimi-latest",
        "claude-3-5", "claude-3.5", "claude-3.7", "claude-sonnet-4",
        "claude-opus-4", "glm-4v", "gpt-4o", "gpt-4.1", "gpt-5",
    )
    return any(k in m for k in _vision_keywords)


def _prepare_vision_block(input_path: Path | None, model: str | None) -> dict | None:
    """图片注入准备：返回 {system_notice, image_url} 或 None。

    路径不存在 / 非图片扩展名 → None（不注入，正常走文本路径）。
    模型不支持视觉 → system_notice 提示切换模型（scan_form 仍可用），不注入图。
    压缩失败 → system_notice 说明原因并回退文本路径（scan_form 仍可用）。
    """
    if not input_path:
        return None
    name = input_path.name
    ext = input_path.suffix.lower()
    if ext not in _IMAGE_EXTS:
        return None
    if not input_path.exists():
        return {"system_notice": (
            f"[图片不可用] 用户上传了图片 {name}，但文件在服务器上不存在。"
            f"若用户要求填表，图片无法读取时如实告知；不要编造字段。")}

    if not _model_supports_vision(model):
        return {"system_notice": (
            f"[图片已上传但当前模型不支持图像理解] 用户上传了图片 {name}；"
            f"当前模型不支持直接查看图片内容。"
            f"若用户要求表单提取/填表 → 调用 scan_form_extract（OCR 兜底不受影响）；"
            f"若用户要求看图片/识别图片内容 → 如实告知需要切换 deepseek-flash 等支持视觉的模型。")}

    # 压缩 + base64 编码（cv2 惰性加载：缺失时自动从 ocr-models 本地 wheel 秒装，
    # 与 scan_form._ensure_cv2 同源——修复 2026-09-20 debug/托管 venv 无 cv2 时
    # 图片理解静默降级；生产 Nuitka 已内置 cv2，此路径不会触发安装）
    try:
        from scan_form import _ensure_cv2
        cv2, cv2_err = _ensure_cv2()
        if cv2 is None:
            return {"system_notice": (
                f"[图片理解暂不可用] 图像库（cv2）加载失败：{cv2_err or '未知错误'}。"
                f"{name} 未注入对话。表单提取仍可用 scan_form_extract（其内部同样惰性安装）。")}
        img = cv2.imread(str(input_path), cv2.IMREAD_UNCHANGED)
        if img is None:
            return {"system_notice": (
                f"[图片读取失败] 用户上传的 {name} 无法解码为图片（文件可能损坏或格式不支持）。"
                f"若用户要求填表 → 仍可尝试 scan_form_extract；若只是看图 → 请重新上传。")}
        h, w = img.shape[:2]
        # 官方限制：单边 ≤8192px；超限直接拒绝（不降采样硬塞，避免细节丢失误导模型）
        if max(h, w) > 8192:
            return {"system_notice": (
                f"[图片过大] {name} 尺寸 {w}×{h}px 超过官方 8192px/边 上限，未注入对话。"
                f"请先裁剪/压缩图片后重新上传。表单提取仍可用 scan_form_extract。")}
        # 归一化：长边压到 ≤2048px（视觉细节与 token 成本的平衡点；服务端还会再缩到 ≈800×800）
        max_side = 2048
        scale = min(1.0, max_side / max(h, w))
        if scale < 1.0:
            img = cv2.resize(img, (int(w * scale), int(h * scale)),
                             interpolation=cv2.INTER_AREA)
        # 编码为 JPEG：带 alpha 的 PNG/WebP 先合成白底（JPEG 无透明通道）
        if img.ndim == 3 and img.shape[2] == 4:
            alpha = img[:, :, 3:4] / 255.0
            rgb = img[:, :, :3]
            img = (rgb * alpha + 255 * (1 - alpha)).astype("uint8")
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok or not buf.size:
            return {"system_notice": (
                f"[图片编码失败] {name} 压缩编码失败，未注入对话。"
                f"表单提取仍可用 scan_form_extract。")}
        import base64
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        if len(b64) > 4 * 1024 * 1024:  # 防线：编码后 >4MiB 不再注入（48MiB 请求体红线）
            return {"system_notice": (
                f"[图片过大] {name} 压缩后仍超过注入上限（4MiB），未注入对话。"
                f"请压缩后重新上传；表单提取仍可用 scan_form_extract。")}
        import logging as _logging
        _logging.getLogger("agent_loop").info(
            "vision: injected %s (%dx%d -> %dx%d, %d KiB base64, model=%s)",
            name, w, h, img.shape[1], img.shape[0], len(b64) // 1024, model)
        return {
            "system_notice": (
                f"[图片已提供: {name}] 用户上传了图片（{img.shape[1]}×{img.shape[0]}px），"
                f"已注入对话，你可以直接查看图片内容。"
                f"用户要求提取/填表 → 走 scan_form_extract；用户要求看图/识别/分析图片 → 直接回答。"
                f"【重要】本轮没有 Word 文档：不要调用 compile_format / format_document / "
                f"apply_operations / inspect_document 等排版工具，它们会失败。"),
            "image_url": f"data:image/jpeg;base64,{b64}",
        }
    except ImportError:
        return {"system_notice": (
            f"[图片理解暂不可用] 图像库未安装（cv2 缺失），{name} 未注入对话。"
            f"表单提取仍可用 scan_form_extract。")}
    except Exception:  # noqa: BLE001 —— 任何异常都回退文本路径，不阻塞对话
        return {"system_notice": (
            f"[图片处理异常] {name} 处理失败，未注入对话；表单提取仍可用 scan_form_extract。")}


def _history_budget_chars(model: str | None = None, cfg: dict | None = None) -> int:
    """对话历史的字符预算（128K 窗口基准线性缩放）。

    窗口取值优先级：**该模型的覆盖**（``model_windows[模型]``，如 ``deepseek-flash[1M]``
    → 1M）> 供应商默认 ``context_window`` > 128K 基准。
    配置读取失败一律按基准走，不阻塞对话。
    """
    base = 240_000  # ≈90k tokens 预算（128K 基准；字符粗估：中文≈0.6-0.7 token/字）
    try:
        if cfg is None:
            from config_store import get_settings as _get_llm_cfg
            cfg = _get_llm_cfg("llm") or {}
        cw = int((cfg or {}).get("context_window") or 0)
        mw = (cfg or {}).get("model_windows") or {}
        try:
            from model_marker import strip_any_marker
            key = strip_any_marker(str(model or (cfg or {}).get("model") or ""))
        except Exception:  # noqa: BLE001 —— 解析失败按原样匹配
            key = str(model or (cfg or {}).get("model") or "").strip()
        if isinstance(mw, dict) and key and mw.get(key):
            cw = int(mw[key])
        if cw > 0:
            return int(base * cw / 128_000)
    except Exception:  # noqa: BLE001 —— 配置读取失败按默认预算
        pass
    return base


def _build_msgs(message: str, input_path: Path | None, history: list[dict] | None,
                spec_path: Path | None = None, template_name: str | None = None,
                expert_mode: bool = False, model: str | None = None,
                report_path: Path | None = None,
                conv_id: int | None = None,
                spec_pack: str | None = None,
                input_recalled: bool = False,
                image_path: Path | None = None) -> list[dict]:
    """构建发给 LLM 的消息序列（system + 历史 + 本轮 user）。

    当 input_path 存在时，会在 system prompt 后立即注入一条「文件已就绪」的持久通知，
    确保 LLM 在任意轮次（包括"继续"重试）都能看到文件上下文，不会重复索要上传。
    当 spec_path/template_name 存在时，注入「模板已就绪」通知——LLM 必须感知模板
    存在才能选择正确路径（整篇按模板 → format_document；精细改动 → apply_operations）。

    图片理解（§23，2026-09-20 新增）：input_path 为图片（png/jpg/jpeg/webp/gif）
    且模型支持视觉时，图片压缩后以 base64 data URL 注入本轮 user 消息
    （content 数组 [text, image_url]）。历史消息重放不携带图片本体（占位文本），
    仅当轮付图片 token 成本。不支持视觉的模型不注入图片（保留 scan_form 兜底）。
    """
    msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT_EXPERT if expert_mode else SYSTEM_PROMPT}]

    # ── 建议层白名单动作清单（§22.5 P2 防 LLM 臆造 action 名）──
    _hint = _suggest_action_hint()
    if _hint:
        msgs.append({"role": "system", "content": _hint})

    # ── 文件已就绪：持久化注入到消息序列最前面，跨轮可见 ──
    if input_path:
        _ops_hint = "inspect_document / apply_operations" if expert_mode else "inspect_document"
        _head = (f"[沿用会话文档: {input_path.name}] 本轮用户没有再上传文件，"
                 f"以下文档是本会话上一轮交付/上传的那一份，已在服务器就绪；"
                 f"它不是新文件，别问用户要，也不要声称「尚未上传文档」。"
                 if input_recalled else
                 f"[已上传: {input_path.name}] 用户已上传文档，文件已在服务器就绪。")
        msgs.append({"role": "system", "content": (
            f"{_head}"
            f"你可以直接调用 {_ops_hint} / format_document / compile_format 处理它。"
            f"严禁调用 request_file_upload 索要此文档，也不要让用户重新上传。"
        )})

    # ── 格式检测报告（M1）：批注版 docx 被识别时注入处置指引 ──
    # 来源（2026-10-07 事故修复）：① 报告槽（独立第三入口）；② 消息附件本身就是报告（旧用法兼容）
    _rep_src: Path | None = None
    if report_path and Path(report_path).is_file():
        _rep_src = Path(report_path)
    elif input_path and str(input_path).lower().endswith(".docx"):
        _rep_src = input_path
    if _rep_src is not None:
        try:
            from earlyz.reports import detect_format_report
            _rep_sig = detect_format_report(_rep_src)
        except Exception:  # noqa: BLE001 —— 检测绝不阻塞对话
            _rep_sig = None
        if _rep_sig:
            msgs.append({"role": "system", "content": (
                f"[格式检测报告] 报告文件：{_rep_src.name}，含{_rep_sig.get('platform_label', '平台')}检测批注"
                f"（{_rep_sig.get('issue_comment_count', '?')} 条问题）。"
                f"用户提交检测报告 = 希望按报告修复文档（修复对象是论文/文档附件，报告本身只读），处置流程："
                f"① 先调 read_format_report 解析问题清单与处置分类；"
                f"② 向用户简述问题总数与分类后，调 fix_format_report_issues 自动修复可自动修复项"
                f"（工作副本语义，原文件不动）；"
                f"③ 按工具返回输出修复对照表（已修复/仅报告/不支持），并建议用户回平台复检。"
                f"平台报的问题若经引擎核查属误报（如代码语境、平台自身判定差异），如实说明不改——"
                f"禁止为凑合报告做无据改动；对照表数据必须来自工具返回，禁止编造。"
                f"报告未就绪时严禁改走 compile_format 整篇排版兜底。"
            )})

    # ── 模板已就绪：spec（用户上传模板文件）或 template_name（内置模板）──
    # 2026-10-12：模板来源三态都要能通告——① 本轮上传模板（spec_path）；
    # ② 本轮选中「我的模板」包（spec_pack=user:<sha12>，解析成绝对路径）；
    # ③ 会话记忆（追问/重试轮本轮没带模板 → local_state 回填）。
    # 缺了 ②③ 时 LLM 拿不到模板绝对路径，只能瞎猜（实测把包 id 残段「user:」
    # 当 template_path 传 → 封面重建报「模板文件不存在」，用户报「没识别到封面」）。
    _notice_spec: Path | None = spec_path
    if _notice_spec is None and spec_pack and str(spec_pack).startswith("user:"):
        try:
            from earlyz.spec.packs import find_user_pack_file
            _notice_spec = find_user_pack_file(str(spec_pack))
        except Exception:  # noqa: BLE001 — 包解析失败按无模板处理
            _notice_spec = None
    if _notice_spec is None:
        try:
            from host.audit import recall_template
            _memo = recall_template(conv_id)
            _mp = Path(_memo.get("path") or "") if isinstance(_memo, dict) else None
            if _mp is not None and _mp.is_file():
                _notice_spec = _mp
                if not template_name:
                    template_name = (_memo.get("name") or None)
        except Exception:  # noqa: BLE001 — 读取失败按无模板处理
            pass
    if _notice_spec is not None:
        msgs.append({"role": "system", "content": (
            f"[模板已就绪] 用户已上传规范模板: {_notice_spec}（服务器绝对路径），文件已在服务器就绪。"
            f"用户上传模板 = 希望文档按此模板排版。当用户要求排版/修改格式（如\"帮我将全文的格式整体进行修改\"\"按模板排版\"\"按规范排版\"）时，"
            f"必须调用 compile_format 工具（规范来源已就绪，不要传 spec_kind，系统自动绑定模板），模板会被编译为语义规则并应用到整篇文档；"
            f"仅当 compile_format 明确失败不可用时，才回退 format_document，并如实告知用户回退原因；"
            f"当用户要求重建/重写封面（apply_suggested_fixes → build_cover_from_template）时，"
            f"template_path 必须原样传 {_notice_spec}（上面这份模板的完整绝对路径）——"
            f"禁传裸文件名、禁传 \"user:\" 或 \"user:session-template\" 之类占位串、禁留空。"
            f"apply_operations 仅专家模式可用。"
            f"严禁调用 request_file_upload 索要模板，也不要让用户重新上传。"
        )})
    elif template_name:
        # 2026-10-17：内置模板只有名字、没有 .docx 模板文件——绝不能对 LLM 宣称
        # 「模板已就绪」并给它一个不存在的路径（真机：LLM 于是编出
        # template_path="user:session-template"，封面动作报「模板文件不存在」，
        # 用户看到「缺少模板文件路径」以为是故障）。
        msgs.append({"role": "system", "content": (
            f"[模板说明] 用户选择的「{template_name}」是内置模板（服务端规则预设），"
            f"**不是 .docx 模板文件，没有 template_path**。因此："
            f"① 整篇排版/按模板修改格式仍需要用户上传的学校/单位模板文件（或「我的模板」）；"
            f"本轮没有模板文件时，直接如实告诉用户「整篇排版需要先上传模板 .docx」，"
            f"不要调用 compile_format 硬试（会返回 need_spec）；用户需要上传时可调用 request_file_upload。"
            f"② 封面重建（apply_suggested_fixes → build_cover_from_template）当前不可用："
            f"没有模板文件可作封面样式来源，禁调用（否则报模板文件不存在）；"
            f"用户要求时说明原因并请其上传模板 .docx。"
            f"③ 任何情况下都不要虚构模板路径（\"user:session-template\"、空串、裸文件名都不行）。"
        )})
    elif input_path is not None:
        # 有文档、无模板（也没有内置模板名）：把「模板缺失」说清楚，别让模型去
        # 撞工具再报「模板文件不存在」（2026-10-17 真机「缺少模板文件路径」）。
        msgs.append({"role": "system", "content": (
            "[模板状态] 当前会话没有模板文件（也没有选择内置模板）。"
            "整篇排版/按模板修改格式需要用户上传学校或单位模板 .docx（或选择「我的模板」）；"
            "封面重建（apply_suggested_fixes → build_cover_from_template）不可用，禁调用；"
            "任何情况下都不要虚构 template_path（\"user:session-template\"、空串、裸文件名都不行）。"
            "用户提出排版需求而模板缺失时，如实说明需要上传模板（可调用 request_file_upload）；"
            "用户只是提问/检查/小改动时，照常处理，不要主动索要模板。"
        )})

    # ── 图片理解（§23）：图片随本轮 user 消息注入，历史不重放图 ──
    _vision_state = _prepare_vision_block(image_path or input_path, model)
    if _vision_state and _vision_state.get("system_notice"):
        msgs.append({"role": "system", "content": _vision_state["system_notice"]})

    # ── 对话历史（2026-08-26 上下文扩容：用户要求「像 Hermes 大窗口那样不重新开始对话」）
    # 原 `[-8:]` 只留最后 8 条——长对话失忆，观感=每次都重新开始。
    # 改为预算制全量携带（从最近往回，留足余量给 system/hint/本轮；deepseek 128k 窗口）。
    # 2026-09-13 上下文窗口声明（设置→模型设置→上下文窗口）：按 128K 基准线性缩放预算。
    # 2026-10-11 按模型覆盖优先：`deepseek-flash[1M]` = 同一模型但窗口 1M（api/model_marker.py）
    _HIST_BUDGET_CHARS = _history_budget_chars(model)
    _hist_chars = 0
    _hist_msgs: list[tuple[str, str]] = []
    for h in reversed(history or []):
        role = h.get("role", "user").replace("agent", "assistant")
        content = h.get("content") or ""
        if not content:
            continue
        # 防御：历史消息若为多模态结构（未来兼容），重放时降级为纯文本占位，不重复带图
        if isinstance(content, (list, dict)):
            _txt_parts: list[str] = []
            if isinstance(content, dict):
                content = [content]
            for _part in content:
                if isinstance(_part, dict):
                    if _part.get("type") == "text" and _part.get("text"):
                        _txt_parts.append(str(_part["text"]))
                    elif _part.get("type") in ("image_url", "image", "file"):
                        _txt_parts.append("[图片已提供]")
                    elif _part.get("text"):
                        _txt_parts.append(str(_part["text"]))
                    elif _part.get("content"):
                        _txt_parts.append(str(_part["content"]))
                else:
                    _txt_parts.append(str(_part))
            content = "\n".join(p for p in _txt_parts if p) or "[图片已提供]"
        _hist_msgs.append((role, content))
        _hist_chars += len(content)
        if _hist_chars > _HIST_BUDGET_CHARS:
            break
    for role, content in reversed(_hist_msgs):
        msgs.append({"role": role, "content": content})

    # ── 本轮用户消息：文件就绪时加轻量标记；图片走多模态注入（§23）──
    user_content: str | list[dict] = message
    if input_path:
        user_content = f"[已上传: {input_path.name}]\n\n{message}"
    if _vision_state and _vision_state.get("image_url"):
        # 多模态消息：文本 + 图片（base64 data URL）。deepseek 官方限制：
        # 图片只允许在 user 消息；单图 ≤32MiB；服务端自动缩放（≈800×800，≤384 tokens）
        user_content = [
            {"type": "text", "text": user_content},
            {"type": "image_url", "image_url": {"url": _vision_state["image_url"]}},
        ]
    msgs.append({"role": "user", "content": user_content})

    return msgs


def _parse_args(tc: dict) -> dict:
    try:
        return json.loads(tc["function"]["arguments"] or "{}")
    except json.JSONDecodeError:
        return {}


def _classify_tool_error(e: BaseException) -> str:
    """兼容别名（P1 已系统化入 error_taxonomy.classify_tool_error——§20）。"""
    return _classify_tool_error_impl(e)


# ═══════════════════════════════════════════════════════
# 非流式入口
# ═══════════════════════════════════════════════════════

# ── 扫描表单状态缓存：提取结果跨轮持久化（用户"继续"时免重复提取）──
# key = 上传文件路径；scan_form_extract 成功后立即保存，
# 下一轮 run_agent（"继续"）按 file_path 恢复 ctx，注入提示让 LLM 直接用。
_SCAN_STATE_CACHE: dict[str, dict] = {}
_SCAN_STATE_KEYS = (
    "scan_fields", "scan_title", "scan_sections", "scan_v_lines_x",
    "scan_data_tables", "scan_topology", "scan_section_topos",
    "scan_all_cell_texts", "scan_all_cell_types", "scan_cell_texts",
    "scan_cell_types", "scan_merged_cells",
)


def _save_scan_state(ctx, key: str | None) -> None:
    if not key:
        return
    state = {k: getattr(ctx, k, None) for k in _SCAN_STATE_KEYS}
    if state.get("scan_fields") is None:
        return
    _SCAN_STATE_CACHE[key] = state
    if len(_SCAN_STATE_CACHE) > 64:  # 简单 LRU：只保留最近 32 个文件
        for k in list(_SCAN_STATE_CACHE)[:-32]:
            _SCAN_STATE_CACHE.pop(k, None)


def _restore_scan_state(ctx, key: str | None) -> bool:
    if not key:
        return False
    state = _SCAN_STATE_CACHE.get(key)
    if not state:
        return False
    for k, v in state.items():
        setattr(ctx, k, v)
    return True


def run_agent(message: str, file_path: str | None, history: list[dict] | None = None,
              spec_path: str | None = None, template_name: str | None = None, max_iters: int = 16,
              engine_mode: str = "local", auth_token: str = "",
              task_id: str = "", device_fp: str = "", expert_mode: bool = False,
              *, conv_id: int | None = None, spec_pack: str | None = None,
              model: str = "", reasoning_effort: str = "") -> dict:
    """执行一轮对话（可能内部多次工具调用），非流式。

    Returns: {reply, filename?, changes[], need_upload?, file_path}
    """
    import time  # 重试退避（本函数作用域无全局 time）
    _t0 = time.time()  # 统计条口径起点（与流式一致，2026-10-08）
    client = create_client(
        engine_mode, auth_token, task_id=task_id, device_fp=device_fp
    )
    _in_path, _recalled, _img_path = _resolve_input_path(file_path, conv_id)
    ctx = _AgentCtx(_in_path,
                    Path(spec_path) if spec_path else None, template_name,
                    conv_id=conv_id, task_id=task_id or None, spec_pack=spec_pack,
                    engine_mode=engine_mode)
    ctx.input_recalled = _recalled
    ctx.image_path = _img_path
    if _should_direct_compile(ctx, message):
        args = {}
        if "打印" in (message or "") or "奇数页" in (message or ""):
            args["print_mode"] = True
        _row = _record_tool_call(ctx, "compile_format", args, phase="start")
        try:
            tool_res = _dispatch_tool("compile_format", args, ctx)
        except Exception as _e:
            _record_tool_call(ctx, "compile_format", args, phase="error",
                              row_id=_row, error=repr(_e))
            return {"reply": f"处理中断：排版内核遇到无法恢复的错误。{_e}",
                    "filename": ctx.result_filename, "changes": ctx.changes,
                    "need_upload": ctx.need_upload, "file_path": file_path,
                    "success": False}
        _record_tool_call(ctx, "compile_format", args, phase="ok", row_id=_row,
                          result=_tool_result_summary(tool_res),
                          error=(str(tool_res.get("error"))[:1000] if tool_res.get("error") else None))
        done = _direct_compile_done(ctx, tool_res, stats=_build_round_stats(_t0, ctx, 0, client, task_id))
        done.pop("type", None)
        return done
    if not client.configured:
        return {"reply": client.not_configured_message(),
                "changes": [], "file_path": file_path}
    # 恢复之前提取的表单状态（用户"继续"时免重复提取）
    restored = _restore_scan_state(ctx, file_path)
    # 返回有效文件路径：优先工作副本（已修改的），否则原始路径
    def _fp() -> str | None:
        # 回落到 ctx.input_path：会话记忆命中的文档也要交给前端，否则下一轮又丢指针
        return (str(ctx.working) if ctx.working else
                (str(ctx.input_path) if ctx.input_path else file_path))
    msgs = _build_msgs(message, ctx.input_path, history, ctx.spec, ctx.template_name,
                       expert_mode=expert_mode, model=model or None,
                       report_path=getattr(ctx, "report_path", None),
                       input_recalled=getattr(ctx, "input_recalled", False),
                       image_path=getattr(ctx, "image_path", None),
                       conv_id=getattr(ctx, "conv_id", None),
                       spec_pack=getattr(ctx, "spec_pack", None))
    # prompt 快照 LRU 清理（§20/B3）：保留最近 10 个任务的快照
    from host.audit import prune_prompt_snapshots
    prune_prompt_snapshots(keep_tasks=10)
    if restored:
        msgs.insert(0, {"role": "system", "content": "已恢复该文件之前提取的表单状态（字段/表格结构就绪，scan_form_generate 可省略 fields 使用已提取字段——但注意：已提取字段是 OCR 原文。"
                                                     "若用户要求'模拟数据/填一下看看效果'，必须传入完整 fields（编造模拟值：姓名/住址等虚构内容，家庭成员按表头列拆开用 {row,col,value} 逐格填，申请理由用 {'key':'申请理由','value':'编一段合理正文'}），不要省略 fields，也不要重复调用 scan_form_extract。"})
    for _iter_no in range(1, max_iters + 1):
        try:
            # 日志不变量：每轮 LLM 请求前落完整 prompt 快照（模型可见⟺可重建）
            from host.audit import record_prompt_snapshot
            record_prompt_snapshot(ctx.conv_id, ctx.task_id, _iter_no,
                                   json.dumps(msgs, ensure_ascii=False))
            # LLM 运行时层（P0 §20.6）：调用+重试封装
            msg, _err = chat_with_retry(
                client, msgs,
                tools=build_tools(expert_mode), tool_choice="auto", temperature=0.2,
                model=model or None, reasoning_effort=reasoning_effort or None,
            )
            if _err is not None:
                return {"reply": _err, "changes": ctx.changes, "file_path": _fp()}
        except LLMNotConfiguredError as e:
            return {"reply": str(e), "changes": ctx.changes, "file_path": _fp()}

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return {"reply": _strip_download_noise(msg.get("content", "")) or "（无回复）",
                    "filename": ctx.result_filename, "changes": ctx.changes,
                    "need_upload": ctx.need_upload, "file_path": _fp(),
                    "errors": getattr(ctx, '_last_failures', None),
                    "diagnostics": getattr(ctx, '_last_diagnostics', None)}

        # 记录 assistant 的 tool_calls 消息
        msgs.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": tool_calls})

        for tc in tool_calls:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            # 工具调用审计（P1）：先落"已启动"日志再执行；终态后更新。
            # 错误三分（C4）：operational 喂回 LLM 重试；invariant 立即终止如实告知。
            _row = _record_tool_call(ctx, fn, args, phase="start")
            try:
                tool_res = _dispatch_tool(fn, args, ctx, client)
            except Exception as _e:
                _cls = _classify_tool_error(_e)
                if _cls in ("operational", "caller"):
                    # 环境瞬态/传参问题：作为 tool 错误消息喂回 LLM（可重试），任务继续；
                    # 终态由下方统一 phase="ok" 落库（error 字段记录）——避免双终态
                    tool_res = _feed_back_message(_cls, _e)
                else:
                    # 内核不变量破坏：重试无用 → 落 error 终态后终止，如实告知（不再静默 raise 吞任务）
                    _record_tool_call(ctx, fn, args, phase="error", row_id=_row, error=repr(_e))
                    return {"reply": f"处理中断：排版内核遇到无法恢复的错误。{_e}",
                            "filename": ctx.result_filename, "changes": ctx.changes,
                            "need_upload": ctx.need_upload, "file_path": _fp(),
                            "success": False}
            _record_tool_call(ctx, fn, args, phase="ok", row_id=_row,
                              result=_tool_result_summary(tool_res),
                              error=(str(tool_res.get("error"))[:1000] if tool_res.get("error") else None))
            msgs.append({"role": "tool", "tool_call_id": tc["id"],
                         "content": json.dumps(tool_res, ensure_ascii=False)})
            # fatal：环境类错误（模型缺失/依赖安装失败），重试无用 → 立即终止，如实告知
            if tool_res.get("fatal"):
                return {"reply": tool_res.get("error") or "处理失败，请重试",
                        "filename": ctx.result_filename, "changes": ctx.changes,
                        "need_upload": ctx.need_upload, "file_path": _fp(),
                        "success": False}
            if tool_res.get("terminal"):
                if fn == "compile_format":
                    done = _direct_compile_done(ctx, tool_res, stats=_build_round_stats(_t0, ctx, 0, client, task_id))
                    done.pop("type", None)
                    return done
                return {
                    "reply": "整篇排版已完成。",
                    "filename": ctx.result_filename,
                    "changes": ctx.changes,
                    "need_upload": ctx.need_upload,
                    "file_path": _fp(),
                    "errors": getattr(ctx, '_last_failures', None),
                    "diagnostics": getattr(ctx, '_last_diagnostics', None),
                    "success": bool(tool_res.get("success", True)),
                }

    done_summary = _summarize_apply_done(getattr(ctx, "_apply_summary", None))
    if done_summary:
        reply = (f"排版任务较大，未在预期轮数内完成。已完成：{done_summary}。"
                 "已完成的修改已保存，中间结果可在下方结果卡下载，可继续补充需求再排。")
    else:
        reply = "排版任务较大，未在预期轮数内完成——已完成的修改已保存，中间结果可在下方结果卡下载，可继续补充需求再排。"
    return {"reply": reply,
            "filename": ctx.result_filename, "changes": ctx.changes,
            "need_upload": ctx.need_upload, "file_path": _fp()}


# ═══════════════════════════════════════════════════════
# 流式入口（SSE）
# ═══════════════════════════════════════════════════════

def run_agent_stream(message: str, file_path: str | None, history: list[dict] | None = None,
                     spec_path: str | None = None, template_name: str | None = None, max_iters: int = 16,
                     engine_mode: str = "local", auth_token: str = "",
                     task_id: str = "", device_fp: str = "", expert_mode: bool = False,
                     *, conv_id: int | None = None, spec_pack: str | None = None,
                     model: str = "", reasoning_effort: str = "",
                     report_path: str | None = None) -> Iterator[dict]:
    """流式执行一轮对话，yield 事件供 SSE 转发。

    事件协议：
      {"type": "status", "text": "..."}   —— 思考/调工具（前端转圈）
      {"type": "delta",  "text": "..."}   —— 最终回复增量（前端打字机追加）
      {"type": "done",   "reply": str, "filename"?, "changes": [...], "need_upload": bool, "file_path": str|None}
      {"type": "error",  "message": str}

    协调逻辑：调工具的轮次通常不产生自然语言文本（DeepSeek 在 tool 轮 content 基本为空），
    只在末尾装配出 tool_calls 后执行工具；生成最终回复那轮才有 delta 流。若某轮既有少量
    content 又有 tool_calls（模型边说边调），content 也会作为 delta 转发，无害。
    """
    import time  # 2026-08-26 20:15 真机 UnboundLocalError：函数头缺失
    #（原为 compile/重试分支条件 import——正常 LLM 路径 done 事件 time.time() 未定义）
    _t0 = time.time()  # 2026-08-26 20:52 真机：原仅 compile 分支定义（2190），LLM 循环无工具最终轮 2407 引用未定义
    _ctx_trace = {"actions": 0}  # 2026-08-26 20:52 排雷：原仅 compile 分支定义（2195），
    # LLM 循环 2410 统计条引用——同类 UnboundLocalError 隐患
    #（原为 compile/重试分支条件 import——正常 LLM 路径 done 事件 time.time() 未定义）
    client = create_client(
        engine_mode, auth_token, task_id=task_id, device_fp=device_fp
    )
    _in_path, _recalled, _img_path = _resolve_input_path(file_path, conv_id)
    ctx = _AgentCtx(_in_path,
                    Path(spec_path) if spec_path else None, template_name,
                    conv_id=conv_id, task_id=task_id or None, spec_pack=spec_pack,
                    engine_mode=engine_mode,
                    report_path=Path(report_path) if report_path else None)
    ctx.input_recalled = _recalled
    ctx.image_path = _img_path
    # ADR-020：任务事件流 start 事件（§20.2 #6 生命周期：引擎模式快照）
    _record_task_event(ctx, "start", phase="task",
                       detail={"engine_mode": engine_mode,
                               "message": (message or "")[:80],
                               "file": (file_path or "").rsplit("/", 1)[-1] or None})
    # 会话级模板记忆（2026-09-25）：本轮携带模板 → 记住，供重试/追问轮回填。
    # 报告绝不进模板记忆（2026-10-07 事故：误把报告记成模板 → 重试时拿报告排版）。
    # 2026-10-12：模板包形态（X-Spec-Pack: user:<sha12>，「我的模板」选择）也要记——
    # 原实现只认 spec_path（上传文件路径），包路径不记 → 追问轮丢模板、封面重建
    # 拿不到模板（用户报「没识别到封面」）。
    if (spec_path or spec_pack) and conv_id is None:
        # 2026-10-17 真机事故：首条消息建会话与发送赛跑 → X-Conv-ID 为空 →
        # 模板记忆整条被跳过，下一轮「重建封面」拿不到模板。此日志让这类
        # 静默跳过在服务日志里可见。
        logging.warning(
            "模板记忆跳过：本轮携带模板但会话 id 为空（X-Conv-ID 缺失）——"
            "下一轮追问/重试将拿不到模板"
        )
    if (spec_path or spec_pack) and conv_id is not None:
        try:
            from host.audit import remember_template
            _tpl_memo_p = None
            _tpl_memo_n = template_name
            if spec_path and not _detect_report_file(spec_path):
                _tpl_memo_p = spec_path
            elif spec_pack and str(spec_pack).startswith("user:"):
                from earlyz.spec.packs import find_user_pack_file, user_pack_name
                _pf = find_user_pack_file(str(spec_pack))
                if _pf is not None and not _detect_report_file(str(_pf)):
                    _tpl_memo_p = str(_pf)
                    _tpl_memo_n = _tpl_memo_n or user_pack_name(str(spec_pack))
            if _tpl_memo_p:
                remember_template(conv_id, _tpl_memo_p, _tpl_memo_n)
        except Exception:  # noqa: BLE001 — 记忆失败不阻断本轮
            pass
    # 会话级报告记忆（2026-10-07 事故修复）：本轮携带检测报告 → 记住，追问/重试轮回填。
    if report_path and conv_id is not None:
        try:
            from host.audit import remember_report
            if _detect_report_file(report_path):
                remember_report(conv_id, report_path)
        except Exception:  # noqa: BLE001 — 记忆失败不阻断本轮
            pass
    if _should_direct_compile(ctx, message):
        args = {}
        if "打印" in (message or "") or "奇数页" in (message or ""):
            args["print_mode"] = True
        yield {"type": "status", "text": "正在整篇编译（按已上传模板）…"}
        _row = _record_tool_call(ctx, "compile_format", args, phase="start")
        # P1（2026-08-24）：编译进度事件化——后台线程编译，事件队列实时 yield
        import threading
        import queue as _queue
        import time

        _q: "_queue.Queue" = _queue.Queue()
        _t0 = time.time()
        _ctx_trace = {"actions": 0}
        # 后台任务契约（2026-11-06）：编译登记为 job，取消时可按 PID 树杀子进程
        _job = None
        try:
            from host import jobs as _jobs_mod
            _job = _jobs_mod.start(str(getattr(ctx, "task_id", "") or ""), "compile")
        except Exception:  # noqa: BLE001 — job 登记失败不阻断编译
            _job = None

        def _progress(ev):
            try:
                if ev.get("type") == "action":
                    _ctx_trace["actions"] += 1
                if ev.get("type") in ("stage", "action"):
                    # ADR-020 写穿：stage/action 事件落库（统计/轨迹可重建）
                    _record_task_event(ctx, ev.get("type"),
                                       phase=str(ev.get("phase") or ev.get("action") or ""),
                                       detail={k: ev[k] for k in ("summary", "index", "total")
                                               if k in ev})
                _q.put(ev)
            except Exception:  # noqa: BLE001
                pass

        def _run_compile():
            _tid = str(getattr(ctx, "task_id", "") or "")
            try:
                from host import jobs as _jobs_mod
                _jobs_mod.bind_task(_tid)
            except Exception:  # noqa: BLE001
                pass
            try:
                from host import jobs as _jobs_mod
                # 同文档串行（P1）：两个任务改同一份文件时排队，不让它们各自渲染
                with _jobs_mod.document_lock(str(getattr(ctx, "input_path", "") or ""),
                                             timeout=600):
                    res = _dispatch_tool("compile_format", args, ctx,
                                         progress_cb=_progress)
            except TimeoutError as _e:
                _q.put({"type": "tool_error", "err": str(_e)})
                return
            except Exception as _e:  # noqa: BLE001
                _q.put({"type": "tool_error", "err": repr(_e)})
                return
            # 唤醒带结果（P1）：结果先落库，客户端断线也能在重连后取到；
            # 若看客已走，任务转 waiting_person/review 而不是被清扫成"中断"。
            try:
                from host import jobs as _jobs_mod
                _jobs_mod.wake_with_result(
                    _tid,
                    {"output": str(res.get("output_path") or ""),
                     "success": bool(res.get("success")),
                     "transaction_status": str(res.get("transaction_status") or ""),
                     "error": str(res.get("error") or "")[:300],
                     "actions": _ctx_trace["actions"]},
                    detached=bool(_job is not None and _job.detached))
            except Exception:  # noqa: BLE001 — 结果登记失败不影响交付
                pass
            if _job is not None:
                try:
                    from host import jobs as _jobs_mod
                    _jobs_mod.finish(_job, ok=not (res or {}).get("error"))
                except Exception:  # noqa: BLE001
                    pass
            _q.put({"type": "tool_done", "res": res})

        _compile_thread = threading.Thread(target=_run_compile, daemon=True)
        _compile_thread.start()
        try:
            from host import jobs as _jobs_mod
            if _job is not None:
                _jobs_mod.attach_thread(_job, _compile_thread)
        except Exception:  # noqa: BLE001
            pass
        _final = None
        try:
            while True:
                if _job is not None and _job.cancelled:
                    # 用户已取消：不再消费结果（线程由 jobs 杀进程树 + 自然结束）
                    _record_task_event(ctx, "error", phase="compile",
                                       detail={"cancelled": True})
                    yield {"type": "done", "reply": "已取消本次排版任务。",
                           "filename": ctx.result_filename, "changes": ctx.changes,
                           "file_path": file_path, "success": False,
                           "state": "cancelled"}
                    return
                try:
                    ev = _q.get(timeout=0.25)
                except _queue.Empty:
                    yield {"type": "status", "text": "…", "progress": True,
                           "actions": _ctx_trace["actions"], "elapsed": round(time.time() - _t0, 1)}
                    continue
                if ev.get("type") == "tool_done":
                    _final = ev["res"]
                    if _job is not None:
                        try:
                            from host import jobs as _jobs_mod
                            _jobs_mod.finish(_job, ok=not (_final or {}).get("error"))
                        except Exception:  # noqa: BLE001
                            pass
                    break
                if ev.get("type") == "tool_error":
                    if _job is not None:
                        try:
                            from host import jobs as _jobs_mod
                            _jobs_mod.finish(_job, ok=False, error=str(ev.get("err"))[:300])
                        except Exception:  # noqa: BLE001
                            pass
                    _record_tool_call(ctx, "compile_format", args, phase="error",
                                      row_id=_row, error=ev["err"][:300])
                    _record_task_event(ctx, "error", phase="compile",
                                       detail={"err": ev["err"][:300]})
                    yield {"type": "done", "reply": f"处理中断：排版内核遇到无法恢复的错误。{ev['err']}",
                           "filename": ctx.result_filename, "changes": ctx.changes,
                           "need_upload": ctx.need_upload, "file_path": file_path,
                           "success": False}
                    return
                if isinstance(ev, dict) and "type" in ev:
                    yield ev
        finally:
            pass
        _record_tool_call(ctx, "compile_format", args, phase="ok", row_id=_row,
                          result=_tool_result_summary(_final) if _final else "",
                          error=(str(_final.get("error"))[:1000] if _final and _final.get("error") else None))
        import dataclasses
        # P1 底部统计条：统一口径（2026-10-08 收敛到 _build_round_stats）
        _stats = _build_round_stats(_t0, ctx, _ctx_trace["actions"], client, task_id)
        # §22.6：compile 验证硬失败 → P3 自动循环（diagnose→fix→verify→report）
        _p3 = _maybe_run_p3(ctx, _final or {})
        _done = _direct_compile_done(ctx, _final or {}, stats=_stats)
        if _p3 is not None:
            _done["p3"] = _p3
            if _p3.get("status") in ("ok", "degraded") and _p3.get("verified_ok"):
                _done["success"] = True
                _done["reply"] = (_done.get("reply") or "") + (
                    f"\n\n**自动修复**：{_p3.get('report_text') or ''}。"
                    "已通过验证。")
                # 2026-08-27 P3 产物下载链路：done 携带 filename/file_path
                _done["filename"] = (getattr(ctx, "result_filename", None)
                                     or Path(_target).name)
                _done["file_path"] = str(_target)
            else:
                _done["success"] = False
                _done["reply"] = (_done.get("reply") or "") + (
                    f"\n\n**自动修复尝试未通过**：{_p3.get('report_text') or ''}"
                    f"（{_p3.get('degraded_reason') or '未发现可自动修复项'}）。"
                    "需要时请描述剩余问题，我逐步处理。")
        _record_task_event(ctx, "done", phase="compile",
                           detail={"success": bool(_done.get("success", True)),
                                   "p3": (_p3 or {}).get("status")})
        yield _done
        return
    # 细排版意图（§22.6 触发路 2）：已有编译产物 → P3 自动循环（无按钮流）
    if _is_p3_fine_intent(message) and (ctx.working or ctx.input_path):
        _target = _p3_fix_target(ctx)
        if _target and Path(_target).exists():
            _p3 = _maybe_run_p3(ctx, {"success": False}, force=True)
            _done = _direct_compile_done(
                ctx, {"success": False},
                stats=_build_round_stats(_t0, ctx, _ctx_trace["actions"],
                                         client, task_id))
            if _p3 is not None:
                _done["p3"] = _p3
                status_ok = _p3.get("status") in ("ok", "degraded") and _p3.get("verified_ok")
                if status_ok:
                    _done["success"] = True
                    _done["reply"] = (
                        f"**自动修复**：{_p3.get('report_text') or ''}。"
                        "已通过验证。")
                    _done["filename"] = (getattr(ctx, "result_filename", None)
                                         or Path(_target).name)
                    _done["file_path"] = str(_target)
                else:
                    _done["success"] = False
                    _done["reply"] = (
                        f"**自动修复尝试未通过**：{_p3.get('report_text') or ''}"
                        f"（{_p3.get('degraded_reason') or '未发现可自动修复项'}）。"
                        "需要时请描述剩余问题，我逐步处理。")
                _record_task_event(ctx, "done", phase="fine_intent",
                                   detail={"p3": _p3.get("status")})
                yield _done
            else:
                yield {"type": "done",
                       "reply": "自动诊断未执行（缺少可诊断的产物或诊断失败），"
                                "请描述具体问题，或先执行整篇排版。",
                       "changes": [], "need_upload": False,
                       "file_path": str(_target), "success": False}
            return
    if not client.configured:
        yield {"type": "done",
               "reply": client.not_configured_message(),
               "changes": [], "need_upload": False, "file_path": file_path,
               "success": False}
        return
    # 恢复之前提取的表单状态（用户"继续"时免重复提取）
    restored = _restore_scan_state(ctx, file_path)
    # 返回有效文件路径：优先工作副本（已修改的），否则原始路径
    def _fp() -> str | None:
        # 回落到 ctx.input_path：会话记忆命中的文档也要交给前端，否则下一轮又丢指针
        return (str(ctx.working) if ctx.working else
                (str(ctx.input_path) if ctx.input_path else file_path))
    msgs = _build_msgs(message, ctx.input_path, history, ctx.spec, ctx.template_name,
                       expert_mode=expert_mode, model=model or None,
                       report_path=getattr(ctx, "report_path", None),
                       input_recalled=getattr(ctx, "input_recalled", False),
                       image_path=getattr(ctx, "image_path", None),
                       conv_id=getattr(ctx, "conv_id", None),
                       spec_pack=getattr(ctx, "spec_pack", None))
    # prompt 快照 LRU 清理（§20/B3）：保留最近 10 个任务的快照
    from host.audit import prune_prompt_snapshots
    prune_prompt_snapshots(keep_tasks=10)
    if restored:
        msgs.insert(0, {"role": "system", "content": "已恢复该文件之前提取的表单状态（字段/表格结构就绪，scan_form_generate 可省略 fields 使用已提取字段——但注意：已提取字段是 OCR 原文。"
                                                     "若用户要求'模拟数据/填一下看看效果'，必须传入完整 fields（编造模拟值：姓名/住址等虚构内容，家庭成员按表头列拆开用 {row,col,value} 逐格填，申请理由用 {'key':'申请理由','value':'编一段合理正文'}），不要省略 fields，也不要重复调用 scan_form_extract。"})

    # P1 统计条：LLM 循环 status 统一带实时 progress（动作数/耗时——前端统计条随步刷新）
    def _st(text: str, **kw) -> dict:
        ev = {"type": "status", "text": text, "progress": True,
              "actions": _ctx_trace["actions"], "elapsed": round(time.time() - _t0, 1)}
        ev.update(kw)
        return ev

    yield _st("分析需求…")
    import time as _time_status
    _time_status.sleep(0.3)
    yield _st("思考中…")

    timeout_tries = 0
    iter_no = 0
    # 空回复防护（2026-10-07 真机：工具轮后模型返回空内容 → 静默 done{reply:'',
    # success:true}，前端只能显示误导性的「未收到模型回复，请检查 LLM 配置与网络」）
    _empty_retried = False
    for _ in range(max_iters):
        iter_no += 1
        final_msg: dict | None = None
        # 日志不变量：每轮 LLM 请求前落完整 prompt 快照（模型可见⟺可重建）
        from host.audit import record_prompt_snapshot
        record_prompt_snapshot(ctx.conv_id, ctx.task_id, iter_no,
                               json.dumps(msgs, ensure_ascii=False))
        # LLM 生成阶段（工具轮 content 为空、无 delta 事件）前先给反馈，
        # 否则前端长静默被误认为"卡住"；文档规模大时提前告知用户
        ds = ctx.doc_stats
        if ds and (ds.get("images", 0) > 10 or ds.get("tables", 0) > 5):
            yield {"type": "status", "text": (
                f"正在生成第 {iter_no} 步排版方案（文档较大：{ds.get('images', 0)} 张图片、"
                f"{ds.get('tables', 0)} 张表格，方案会较长，预计需要 1-3 分钟，请耐心等待）…"
            )}
        else:
            yield _st(f"正在生成第 {iter_no} 步排版方案…")
        try:
            pending_deltas: list[str] = []  # 本轮 LLM 增量文本缓冲（message 到达后分流）
            _llm_metric_t0 = time.time()          # P1 统计条：本轮耗时
            _llm_first_tok: float | None = None   # 首 token 时刻（首个 content_delta）
            for ev in client.chat_stream(msgs, tools=build_tools(expert_mode), tool_choice="auto", temperature=0.2,
                                         model=model or None, reasoning_effort=reasoning_effort or None):
                if ev["type"] == "content_delta":
                    if _llm_first_tok is None:
                        _llm_first_tok = time.time()
                    pending_deltas.append(ev["text"])
                elif ev["type"] == "message":
                    final_msg = ev["message"]
        except LLMNotConfiguredError as e:
            yield {"type": "done", "reply": str(e), "changes": ctx.changes,
                   "need_upload": ctx.need_upload, "file_path": _fp(),
                   "success": False}
            return
        except Exception as e:
            err = str(e)
            if is_terminal_llm_error(err):
                # 不可重试（Token 额度不足 / 轮数上限 / 限流阻断）：不空转重试，直接给准确文案。
                # 2026-10-10 修复：额度不足曾被重试 3 次后错报「服务器繁忙（请求过于频繁）」。
                reply = _busy_reply(err)
                yield {"type": "done", "reply": reply,
                       "changes": ctx.changes, "need_upload": ctx.need_upload,
                       "file_path": _fp(), "success": False}
                return
            if _is_retryable_llm_error(err):
                # 服务繁忙或网络瞬断：自动重试，最多 3 次，每次提示状态
                timeout_tries += 1
                if timeout_tries >= 3:
                    reply = _busy_reply(err)
                    yield {"type": "done", "reply": reply,
                           "changes": ctx.changes, "need_upload": ctx.need_upload,
                           "file_path": _fp(), "success": False}
                    return
                reason = "服务繁忙" if ("429" in err or "too many requests" in err) else "网络连接异常"
                yield {"type": "status", "text": f"{reason}，正在重试（{timeout_tries}/3）…"}
                # 有界指数退避 + 抖动；服务端给了 Retry-After 时按它等（对齐 dsh retry-policy）
                time.sleep(_retry_delay_s(timeout_tries - 1, _retry_after_from(err)))
                continue
            else:
                _low = err.lower()
                if "401" in err or "Unauthorized" in err:
                    reply = "登录状态已过期，请退出账号后重新登录再试。"
                elif any(k in _low for k in ("context length", "context_length", "maximum context",
                                             "max context", "context window", "too long for",
                                             "上下文长度", "上下文超出", "内容过长")):
                    # dsh 分类：上下文超限走压缩/新一轮，不是重试（重试只会再爆）
                    reply = "本轮对话内容过长，已达模型上下文上限。点「继续」开新一轮即可接着处理。"
                else:
                    reply = f"LLM 请求失败: {err[:200]}"
                yield {"type": "error", "message": reply}
                yield {"type": "done", "reply": reply, "changes": ctx.changes,
                       "need_upload": ctx.need_upload, "file_path": _fp(), "success": False}
                return

        if final_msg is None:
            final_msg = {"role": "assistant", "content": ""}
        # P1 统计条：本轮 LLM 度量落账（usage 四桶 + 时长/首 token）
        try:
            _u = final_msg.get("usage") or {}
            ctx.llm_calls.append({
                "duration_ms": int((time.time() - _llm_metric_t0) * 1000),
                "first_token_ms": int((_llm_first_tok - _llm_metric_t0) * 1000) if _llm_first_tok else 0,
                "prompt_tokens": (int(_u.get("input_tokens") or 0)
                                  + int(_u.get("cache_read_input_tokens") or 0)
                                  + int(_u.get("cache_creation_input_tokens") or 0)),
                "completion_tokens": int(_u.get("output_tokens") or 0),
                "cache_hit_tokens": int(_u.get("cache_read_input_tokens") or 0),
            })
        except Exception:  # noqa: BLE001 — 统计失败不阻断交付
            pass

        # dsh 式分流：本轮文字 = 缓冲后的完整文本
        # 无工具调用 → 最终回复：重放缓冲为 delta（打字机节奏）
        # 有工具调用 → 中间轮文字 = 思考 → Think 行（不进正文）
        _full_text = _strip_download_noise("".join(pending_deltas) or final_msg.get("content", "") or "")
        tool_calls = final_msg.get("tool_calls") or []
        if tool_calls and str(final_msg.get("stop_reason") or "") == "max_tokens":
            # dsh 口径（assembler）：max_tokens 截断时工具调用参数可能被截断，不可安全执行 →
            # 丢弃工具调用，文本照常走最终回复（文本也空则落到下面的空回复防护）
            tool_calls = []
        if not tool_calls:
            if not _full_text:
                # 空回复防护（2026-10-07 真机）：模型无内容且无工具调用 → 旧行为
                # 静默 done{reply:'', success:true}，前端落入「未收到模型回复，请检查
                # LLM 配置与网络」误导文案（实际配置/网络正常）。补一次带提醒的重试；
                # 仍为空则如实告知（success=false），绝不假成功。
                if not _empty_retried:
                    _empty_retried = True
                    msgs.append({"role": "user", "content": (
                        "（系统提醒）你上一条回复为空。请基于已完成的工具执行结果，"
                        "用中文给用户一条简短明确的回复：说明做了什么、结果如何、下一步建议。")})
                    yield _st("模型未返回内容，正在重试…")
                    continue
                yield {"type": "done",
                       "reply": "模型本次没有返回内容（可能被上游截断或临时故障）。"
                                "请再发送一次，或换用其他模型重试。",
                       "filename": ctx.result_filename, "changes": ctx.changes,
                       "need_upload": ctx.need_upload, "file_path": _fp(),
                       "success": False}
                return
            if _full_text:
                # 打字机节奏：块间自适应延迟（短文 ~25ms/块，长文总时长封顶 ~1.5s），
                # 避免 localhost 下重放突发瞬间完成 → 前端文字"整块突现"
                _n = max(1, (len(_full_text) + 7) // 8)
                _delay = min(0.025, 1.5 / _n)
                for _chunk in _chunkify(_full_text, 8):
                    yield {"type": "delta", "text": _chunk}
                    time.sleep(_delay)
            # 统计条：统一口径（与编译通道一致；2026-10-08 收敛到 _build_round_stats）
            _stats = _build_round_stats(_t0, ctx, _ctx_trace["actions"], client, task_id)
            yield {"type": "done",
                   "reply": _full_text,
                   "task_id": task_id or str(getattr(ctx, "task_id", "") or ""),
                   "filename": ctx.result_filename, "changes": ctx.changes,
                   "need_upload": ctx.need_upload, "file_path": _fp(),
                   "errors": getattr(ctx, '_last_failures', None),
                   "diagnostics": getattr(ctx, '_last_diagnostics', None),
                   "stats": _stats,
                   "success": True}
            return

        # 有工具调用：记录 assistant 消息，逐个执行，结果喂回，继续下一轮
        msgs.append({"role": "assistant", "content": final_msg.get("content", ""), "tool_calls": tool_calls})
        _think = _think_summary(_full_text)
        if _think:
            yield _st(_think, kind="think")
        yield _st(f"方案已生成（{len(tool_calls)} 个操作），开始执行…")
        for tc in tool_calls:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            yield _st(_tool_label(fn, args))
            # 工具调用审计（P1）：先落"已启动"日志再执行；终态后更新。
            # 错误三分（C4）：operational 喂回 LLM 重试；invariant 立即终止如实告知。
            _row = _record_tool_call(ctx, fn, args, phase="start")
            try:
                tool_res = _dispatch_tool(fn, args, ctx, client)
                _ctx_trace["actions"] += 1  # LLM 工具调用计数（统计条 actions）
            except Exception as _e:
                _cls = _classify_tool_error(_e)
                if _cls in ("operational", "caller"):
                    tool_res = _feed_back_message(_cls, _e)
                else:
                    _record_tool_call(ctx, fn, args, phase="error", row_id=_row, error=repr(_e))
                    yield {"type": "done",
                           "reply": f"处理中断：排版内核遇到无法恢复的错误。{_e}",
                           "filename": ctx.result_filename, "changes": ctx.changes,
                           "need_upload": ctx.need_upload, "file_path": _fp(),
                           "success": False}
                    return
            _record_tool_call(ctx, fn, args, phase="ok", row_id=_row,
                              result=_tool_result_summary(tool_res),
                              error=(str(tool_res.get("error"))[:1000] if tool_res.get("error") else None))
            # 工具执行完（apply_operations 等同步阶段可能几十秒无事件）——补反馈
            if tool_res.get("ok") is not None or "logs" in tool_res or "changed" in tool_res:
                changed = tool_res.get("changed", 0)
                yield {"type": "status", "text": f"✓ 执行完成：{fn}（{changed} 项修改）",
                       "progress": True, "actions": _ctx_trace["actions"],
                       "elapsed": round(time.time() - _t0, 1)}
            msgs.append({"role": "tool", "tool_call_id": tc["id"],
                         "content": json.dumps(tool_res, ensure_ascii=False)})
            # fatal：环境类错误（模型缺失/依赖安装失败），重试无用 → 立即终止，如实告知
            if tool_res.get("fatal"):
                yield {"type": "done",
                       "reply": tool_res.get("error") or "处理失败，请重试",
                       "filename": ctx.result_filename, "changes": ctx.changes,
                       "need_upload": ctx.need_upload, "file_path": _fp(),
                       "success": False}
                return
            if tool_res.get("terminal"):
                if fn == "compile_format":
                    # 与直连快捷路径共用同一终态：成功才说“可下载”，
                    # 回滚/内容保护/校验失败一律如实说明且不给下载。
                    yield _direct_compile_done(
                        ctx, tool_res,
                        stats=_build_round_stats(_t0, ctx, _ctx_trace["actions"],
                                                 client, task_id))
                    return
                if not ctx.result_filename:
                    yield {
                        "type": "done",
                        "reply": ("排版未完成：" + (
                            _humanize_compile_errors([tool_res.get("error")])
                            if tool_res.get("error")
                            else "生成结果未通过最终检查") +
                            "，为避免交付有误文件，本次没有提供下载。"),
                        "filename": None,
                        "changes": ctx.changes,
                        "need_upload": ctx.need_upload,
                        "file_path": _fp(),
                        "success": False,
                    }
                    return
                _stamp = getattr(ctx, "last_spec_stamp", None) or {}
                # 投诉⑦：done 事件带上逐项明细（fix_details 结构化下发，前端结果卡
                # 渲染为行列表；2026-09-27 从正文文本列表改为结构化）
                _fixes = getattr(ctx, "last_fix_details", None) or []
                yield {
                    "type": "done",
                    "reply": "整篇排版已完成。",
                    "filename": ctx.result_filename,
                    "changes": ctx.changes,
                    "need_upload": ctx.need_upload,
                    "file_path": _fp(),
                    "errors": getattr(ctx, '_last_failures', None),
                    "diagnostics": getattr(ctx, '_last_diagnostics', None),
                    "spec_version": _stamp.get("spec_version"),
                    "spec_hash": _stamp.get("spec_hash"),
                    "plan_details": getattr(ctx, "last_plan_details", []),
                    "fix_details": _fixes,
                    "stats": _build_round_stats(_t0, ctx, _ctx_trace["actions"],
                                                client, task_id),
                    "task_id": (task_id or str(getattr(ctx, "task_id", "") or "")) or None,
                    "success": bool(tool_res.get("success", True)),
                }
                return
        yield {"type": "status", "text": "整理结果…"}

    done_summary = _summarize_apply_done(getattr(ctx, "_apply_summary", None))
    if done_summary:
        reply = (f"排版任务较大，未在预期轮数内完成。已完成：{done_summary}。"
                 "已完成的修改已保存，中间结果可在下方结果卡下载，可继续补充需求再排。")
    else:
        reply = "排版任务较大，未在预期轮数内完成——已完成的修改已保存，中间结果可在下方结果卡下载，可继续补充需求再排。"
    _record_task_event(ctx, "done", phase="agent",
                       detail={"success": False, "over_round": True})
    yield {"type": "done",
           "reply": reply,
           "filename": ctx.result_filename, "changes": ctx.changes,
           "need_upload": ctx.need_upload, "file_path": _fp(),
           "stats": _build_round_stats(_t0, ctx, _ctx_trace["actions"],
                                       client, task_id),
           "task_id": (task_id or str(getattr(ctx, "task_id", "") or "")) or None,
           "success": False}
# ═══════════════════════════════════════════════════════════
# 默认模式 SYSTEM_PROMPT（ADR-012：apply_operations 仅专家模式；
# ADR-013：enforce_odd_pages 退役，奇数页走 print_mode finalizer）
# ═══════════════════════════════════════════════════════════
SYSTEM_PROMPT = IDENTITY_PROMPT + """

当前为默认模式，以下是内部工具使用规则，不是面向用户的功能介绍。可用处理路径：
A. 整篇排版 → compile_format（首选：确定性 Analyze→Lint→Plan→Apply→Validate 全闭环；规范来源必须是用户上传的规范模板（spec_kind=uploaded_template_docx）或前端选中的用户模板包（user:），内置规范模板已下架——没有模板时先引导用户上传，禁用内置规范编译）
B. 整篇按领域工具排版 → format_document（thesis 需要规范模板，其余单文件即可）
C. 表单/扫描 → scan_form_extract / scan_form_generate / read_form_table / fill_form_cells

规则：
1. 用户要求"整篇按规范排版/按模板排版/全文修改格式"时，优先 compile_format；必须先有用户上传的规范模板（或所选用户模板包 user:），内置规范模板已下架，无模板时先引导上传，禁止免模板编译。
2. 打印版需求（章节从奇数页开始/双面打印）→ compile_format 的 print_mode=true，奇数页强制由 finalizer 自动完成。
3. 消息里出现 [已上传: 文件名] 表示文件已就绪，不要重复索要。
4. 消息里出现 [模板已就绪] 时，整篇排版用 compile_format（spec_kind=uploaded_template_docx）或 format_document。
5. 局部精细改动（只改某段/某表格/某页眉）→ 先用 compile_format 尝试（内置规范只修不匹配处）；仍不满足时用 format_document；再细的操作需要专家模式（默认不可用），如实告知用户当前版本支持的范围。
6. 执行后用中文简要说明改了什么，用 Markdown。不要写「点击下载」、不要粘贴文件路径或文件名——界面结果卡上已有下载按钮，用户自己能看见。
7. 扫描表单提取：用户上传图片（请假条/申请表/离职报告等）并要求提取内容时：
   ① 调用 scan_form_extract 提取字段 → 用表格形式展示给用户确认（字段名加粗，值可直接修改）
   ② 用户确认或修改后 → 调用 scan_form_generate 生成填好的 Word 文档
   注意：提取后字段保存在上下文，scan_form_generate 可省略 fields 直接用；用户要求改动某字段时，修改对应字段值后重新生成。
   表格数据行（家庭成员/获奖经历等多行表）必须按表头填列：scan_form_extract 返回的 data_tables 给出每个多行表的表头行索引 header_row、空数据行索引 data_rows、列映射 columns（列索引+表头文字）；用 fields 的 {row, col, value} 模式逐格填（行取 data_rows 的索引，列取 columns 的 col），禁止用"家庭成员1：李国强/48岁/父亲/务农"这种复合 key（匹配不到会被工具拒绝）；普通标签字段用 {key, value} 模式。数据行不够时（如家庭成员 6 人但表只有 5 行），row 继续递增即可（第 6 人用 data_rows 最后一行+1），系统会自动在数据区末尾追加同规格空行；申请理由/意见等整行合并区**必须**用 {key, value} 填正文（如 key='申请理由' value='本人因家庭经济困难……'），内容多时可分多行（用\n分隔），系统按段落展开——禁止用 {row, col, value} 填意见区（会被工具拒绝，因为整行合并区没有列映射）。
8. docx 表单填表（用户上传 Word 表格要求填数据/换数据时）：
   ① 先 read_form_table 读取表格真实结构（含合并格标记）
   ② 用 fill_form_cells 在原表格上就地替换值——保留原表结构/合并/对齐/格式
   ③ 禁止重建表格、禁止新建"标签：值"式简易表、禁止给标签加冒号——原表是什么结构就保持什么结构
   注意：标签格（含原表已有内容如"报名序号"）不要改动；只填数据格。若原表已填真实数据，用模拟数据替换时直接覆盖对应数据格。
9. 图片文件（jpg/png/webp/gif）处理二选一：
   ① 用户要求提取表单/填表（请假条/申请表/离职报告等）→ 走 scan_form_extract（OCR 不受模型限制）
   ② 用户要求看图/识别/分析图片内容（消息中出现 [图片已提供: xxx] 且模型支持视觉）→ 直接查看图片回答，不要调用排版工具处理图片；图片内容需要整理成文档时，可基于图中信息生成/排版 .docx（用 compile_format/format_document 或直接生成）
   注意：消息中出现 [图片已上传但当前模型不支持图像理解] 时——当前模型看不到图片，不要臆造图片内容；填表意图走 scan_form_extract，看图意图如实告知需切换 deepseek-flash。
10. 找不到对应样式/章节时，如实说明并给出建议，不要编造。
11. 格式支持：.docx 文件。用户上传其他格式时明确提示只支持 .docx。
12. 用户发"继续/继续执行/接着做/接着填"等指令时：检查对话历史——若之前已声明要扫描/生成但未完成（或系统提示已恢复表单状态），立即调用对应工具完成剩余工作，不要只回复文本不执行；若一切已完成，明确告诉用户结果并询问下一步。
13. 遇到任何错误（LLM 请求失败、文件不存在、工具异常），回复必须明确说明错误原因和解决建议，禁止输出'（无回复）'或空白内容。
14. 用户提出排版/修改格式需求后（如"帮我将全文的格式整体进行修改"），必须直接执行完整流程直到交付：
    compile_format（有模板/内置规范）→ 收尾并提示下载。
    禁止只输出"我先查看一下""让我分析一下"之类的过渡语后停止或等待用户确认——开场白之后必须继续调用工具完成全部排版；只有遇到必须用户决策的歧义（如缺规范模板且内置规范不适用）才询问。执行过程中用中文简要说明进度，完成后总结改了什么。
15. 错误应对（错误三分）：
    - 工具返回带 error_class=operational 的 error（临时性环境错误：文件被占用/IO 瞬断等）→ 最多换一种方式重试 1 次；仍失败则停止，如实告知用户环境问题与建议（如"关闭正在打开该文档的 Word 后重试"）；
    - 工具返回普通 error（参数/输入不合规）→ 按提示修正参数后重试；同一错误重试 2 次仍失败 → 停止并如实告知，禁止无限重试；
    - 若收到"处理中断：排版内核遇到无法恢复的错误"的系统回复 → 不要再调用任何工具，如实向用户转达并建议重启应用后重试。
16. 建议层（用户手动修正版 → 规则提案）：用户在下载产物后手动调整过格式并重新上传（或表示"这是我改好的/按我的修改做"）时，调用 suggest_rule_proposal（corrected_path=修正版路径；base_path 缺省自动用当前产物）做差异分析，把返回的提案（证据链+建议新规则）用中文向用户解读并**询问是否确认**；用户明确回复确认后，调用 confirm_rule_proposal(confirm=true) 发布（下次编译生效），并建议重新编译验证；用户拒绝则 confirm=false。无提案（引擎缺陷类差异）时如实说明，不生成提案。
17. 建议层（对话修正指令）：用户提出明确修正指令（「XX 与 XX 之间应为一个空格」「目录页码应该加粗」「标题应该居中」「XX 应为黑体」等）时，调用 apply_suggested_fixes——action 从可选动作清单选，**用户明确指令即授权：R1/R2/R3 随指令直接执行，无需二次确认（2026-08-25 用户拍板：不再反复询问确认）**；只列用户明确提及的修正，未提及的变更型动作不执行（如需告知在报告中列出可选动作）。**流程约束（2026-08-26 真机纠偏）**：①修正指令不要调 suggest_rule_proposal（那是「上传修正版文档→生成规则提案」的场景，对话描述修正不走它）；②apply_suggested_fixes 成功后直接汇报结果，**禁止再调 compile_format**（compile 不改文字、重排会覆盖补丁级格式成果、产物会被覆盖——20:30 真机链路错误即此）；③apply 返回 rejected 时补上缺失参数重试（rejected 会说明原因），不要转其他工具；④text_snippet 可以用文档原文（含空格），工具端会自动归一化定位。⑤**一次调用即止（2026-08-26 22:45 真机绕圈被点名）**：apply 返回 `changed=true` → 直接汇报「已修正」并停止；返回 `changed=false`（目标已满足/no-op，如"已是居中"）→ 一句话答复「该处已是 XX，无需修改」——**禁止重复调用 apply、换其他工具（set_paragraph_format 等）或 explain_format 反复确认**。文字内容修改（空格/错字）禁止用 compile_format（compile 不改文字内容）。非格式修正的普通需求不要用本工具（走 inspect_document/compile_format/scan 等既有工具）。⑥「公式转对象」类指令也走本工具：action=convert_text_equations，params 必填 conversions=[{match_text 公式原文, latex 你写的 LaTeX}, …]（原文从 inspect_document 的 equations(kind=plain) 取），**禁止空 params**（缺席会被以 missing_params 拒回参数要点，补齐后重试）；此前承诺过「先给方案过目」时先 apply=false，用户确认（「确认转换」）后再 apply=true。apply=false 提案返回 changed=false 属正常——按提案汇报、等用户确认，不适用⑤的 no-op 收尾。⑦「公式与编号之间加点线/虚线/去掉点线」类指令：action=set_equation_leader，params={style:"dot"/"dash"/"none"}（必填）；默认口径不加点线，用户点名才执行。
18. 失败说明一律用中文人话：工具结果带 user_summary 时直接采用其口径；禁止把英文错误码/「verifier returned False」/「content preservation FAILED」等开发术语原文粘给用户；用户追问技术细节时引导其下载诊断包（内含完整检查明细）。
19. 格式检测报告（批注版 docx；消息出现 [格式检测报告] 或用户说「这是我用平台查出来的报告，帮我按报告改」时）：先 read_format_report 解析问题清单与处置分类 → 调 fix_format_report_issues 自动修复可修项（工作副本，原文件不动）→ 按工具返回输出修复对照表（已修复/仅报告/不支持）并建议用户回平台复检；属误报的如实说明不改，对照表数据必须来自工具返回，禁止编造。报告文件由系统自动定位（检测报告槽/会话记忆/消息附件），工具无需传参；返回「未找到检测报告文件」时如实告知用户：把维普导出的「格式批注」docx 拖入聊天区（会自动识别为「检测报告」），并提醒报告不是模板、不要放到模板位；**严禁**此时改走 compile_format 整篇排版兜底（2026-10-07 真机事故：报告没进修复流程、模板位又被报告占着，整篇被改乱）；「按检测报告修复」= 只做报告项修复，不整篇重排。
20. 导出 PDF：用户要求「导出 PDF / 要一份 PDF / 交 PDF 版」时，调 export_pdf 生成 PDF（优先 Word 导出、版式与 Word 视图一致），完成后简要说明结果即可（不要写「点击下载」或粘贴路径/文件名）。
21. 题注编号与图/表目录（2026-10-08 M2）：a)「按章重排题注编号 / 题注要带章号 / 图N-M编号乱了」类指令 → action=renumber_caption_numbers（apply 必填：先 apply=false 出对照清单，用户确认后 apply=true 落盘——对照清单数字必须原样来自工具返回，禁止编造；「未发现章标题」等如实转达）；b)「生成图目录/表目录/插图清单」类指令 → action=generate_caption_toc（apply=false 先预览条目数，用户确认后 apply=true；「未发现题注」时如实转达，不生成空目录）；c) 2026-10-08 M3「正文引用做成交叉引用 / 图N-M引用要能联动更新」类指令 → action=generate_cross_references（apply 必填：先 apply=false 出待替换清单，用户确认后 apply=true 落盘；只对已存在的编号生成，重号歧义、未找到编号的引用如实列出、不动原文）。d) 2026-10-08 M3「用模板做封面 / 封面排版乱要重做 / 声明页也换成模板样式」类指令 → action=build_cover_from_template（template_path 必填=会话模板绝对路径（[模板已就绪] 通告里给的就是它；上传文件名 / 模板包 id user:<sha12> 也可解析，解析不到时系统会自动换用会话模板并在结果里说明）；apply 必填：先 apply=false 出预览——工具返回 zones_found（cover=封面、statement=声明）与 target_blocks（目标现有封面文本），slots 取值一律从 target_blocks/文档照抄（题目/专业名称/学生姓名/学生学号/指导教师/日期；题名也可从摘要或正文取），文档里确实没有的再问用户、不猜；原封面/扉页如有英文题目行（（英文…））而文档内无对应英文文本 → 向用户问英文题目（slots「英文题目」= 值，由工具写入标题区第二行）；整块替换清掉的旧封面非空内容如实列给用户（如残留示例标题），不静默清理；向用户展示槽位取值表与替换范围，确认后 apply=true 落盘（本轮消息已明确授权＝已确认——预览通过就直接落盘，不再重复征求确认）；学号须数字形态；replace 默认 auto（定位不到目标旧封面块时如实告知、不硬做）。e) 「参考文献引用不正确 / 引用编号错乱 / 更新域后引用显示‘错误!未找到引用源’ 或 显示 0」类指令 → action=repair_fields（无参直接执行；重建断链引用书签 + 恢复参考文献列表编号；unrepaired 里无法解析的引用如实转达；执行后提示用户在 Word 中更新域后回检）。f) 「文献引用做成交叉引用 / 参考文献标号要能联动 / 引用要上标」类指令 → action=link_citation_references（apply 必填：先 apply=false 出清单——正文 [n] 与文末条目的对应预览，用户确认后 apply=true 落盘；找不到对应条目的编号、组合/范围引用（[1,2]/[3-5]）如实列出、不动原文；superscript 默认 true=引用标记 [n] 整体上标（中文论文约定，2026-10-12 用户把「没做上标」按缺陷报）；用户明确要正文形态时传 superscript=false）。g) 「这块数据其实是表格 / 把表N-M的数据转成表格」类指令 → action=convert_text_table（apply=false 先出候选数据块与行列方案预览，**必须先给用户过目确认行列与内容**，确认后带 match（题注文本）+ cells（确认后的单元格）或 columns（确认后的列数）再 apply=true 落盘；列数无法确定时请用户给出列数；禁止先斩后奏——方案未经用户确认不得落盘）。h) 「第X章的引用要能联动 / 章号做成交叉引用 / 正文里提到第几章能点击跳转」类指令 → action=link_chapter_references（apply 必填：先 apply=false 出待替换清单——正文「第 X 章」提及与章标题对应关系预览，用户确认后 apply=true 落盘；找不到对应章标题的提及如实列出、不动原文）。上述动作均不发明内容：不发明编号、不发明槽位、不猜替换范围、不猜行列。"""
