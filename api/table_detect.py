"""表格结构检测：OpenCV 线检测 → 单元格拓扑 → 合并检测。

替换 scan_form.py 中的 spatial_cluster()——从启发式坐标聚类
变为像素级框线检测，适用于任何有框线的表单。
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np


# ══════════════════════════════════════════════════════════
# 预处理：纠偏 + 二值化
# ══════════════════════════════════════════════════════════

def _load_image(img_path: str | Path) -> np.ndarray:
    """加载图片（支持中文路径）。"""
    raw = np.fromfile(str(img_path), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"无法加载图片: {img_path}")
    return img


def _deskew(img: np.ndarray) -> np.ndarray:
    """自动纠偏：检测最长直线角度，旋转校正。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, 100)
    if lines is None:
        return img

    angles = []
    for rho_theta in lines:
        rho, theta = rho_theta[0]
        angle = np.rad2deg(theta)
        # 只考虑接近水平/竖直的线（偏差 < 15°）
        angle = angle % 180
        if angle > 90:
            angle -= 180
        if abs(angle) < 15:
            angles.append(angle)

    if not angles:
        return img

    median_angle = np.median(angles)
    if abs(median_angle) < 0.5:  # 偏差太小，不旋转
        return img

    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), median_angle, 1.0)
    rotated = cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
    return rotated


def preprocess(img_path: str | Path, deskew: bool = True) -> np.ndarray:
    """预处理：加载 → 纠偏 → 灰度 → 自适应二值化。
    Returns: 二值图（0=黑/文字/框线, 255=白/背景）
    """
    img = _load_image(img_path)
    if deskew:
        img = _deskew(img)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # Otsu 二值化：自动阈值，对浅色表格框线效果好
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return binary


# ══════════════════════════════════════════════════════════
# 线检测：形态学操作提取水平线/竖直线
# ══════════════════════════════════════════════════════════

def detect_lines(
    binary: np.ndarray,
    min_line_length_ratio: float = 0.3,
) -> tuple[np.ndarray, np.ndarray, list[tuple[int, int, int, int]], list[tuple[int, int, int, int]]]:
    """从二值图提取水平线和竖直线。

    Args:
        binary: 二值图（0=黑, 255=白）
        min_line_length_ratio: 最小线长占图片宽/高的比例

    Returns:
        (h_lines_img, v_lines_img, h_segments, v_segments)
        h_segments: [(x1, y, x2, y), ...] 水平线段
        v_segments: [(x, y1, x, y2), ...] 竖直线段
    """
    h, w = binary.shape[:2]
    scale = max(h, w) / 1000.0  # 归一化到 ~1000px
    min_h_len = max(int(w * min_line_length_ratio), 20)
    min_v_len = max(int(h * min_line_length_ratio), 20)

    # h_kernel_len 按图片宽度缩放（典型表格线占页面 30%+）
    h_kernel_len = max(int(50 / scale), 15)
    # v_kernel_len 固定 15：竖线常为短段（如 23px 的行内分隔线），
    # 按 scale 缩放会超过短线长度导致漏检 → 该行格子全部误合并
    v_kernel_len = 15

    # 提取水平线：用横向细长核做开运算
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_kernel_len, 1))
    h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel)

    # 提取竖直线
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_kernel_len))
    v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)

    # 提取线段坐标
    h_segments = _extract_line_segments(h_lines, axis="h")
    v_segments = _extract_line_segments(v_lines, axis="v")

    return h_lines, v_lines, h_segments, v_segments


def _extract_line_segments(
    lines_img: np.ndarray, axis: str,
) -> list[tuple[int, int, int, int]]:
    """从线图中提取线段坐标。"""
    segments = []
    contours, _ = cv2.findContours(lines_img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours:
        x, y, w, h_box = cv2.boundingRect(cnt)
        if axis == "h" and w > h_box * 2:
            segments.append((x, y + h_box // 2, x + w, y + h_box // 2))
        elif axis == "v" and h_box > w * 2:
            segments.append((x + w // 2, y, x + w // 2, y + h_box))
    return segments


# ══════════════════════════════════════════════════════════
# 表格区域检测
# ══════════════════════════════════════════════════════════

def find_table_regions(
    h_lines: np.ndarray, v_lines: np.ndarray,
    min_area_ratio: float = 0.05,
) -> list[tuple[int, int, int, int]]:
    """通过水平和竖直线交点的密度检测表格区域。

    Returns: [(x, y, x2, y2), ...] 每个表格的边界框
    """
    # 合并水平线和竖直线
    combined = cv2.add(h_lines, v_lines)
    # 膨胀连接断线
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    dilated = cv2.dilate(combined, kernel, iterations=3)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = combined.shape[:2]
    min_area = h * w * min_area_ratio

    regions = []
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_area:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        regions.append((x, y, x + bw, y + bh))

    # 按 y 排序
    regions.sort(key=lambda r: r[1])
    return regions


# ══════════════════════════════════════════════════════════
# 单元格拓扑：交点 → 行列矩阵
# ══════════════════════════════════════════════════════════

def build_cell_topology(
    h_segments: list[tuple[int, int, int, int]],
    v_segments: list[tuple[int, int, int, int]],
    region: tuple[int, int, int, int],
) -> dict:
    """在表格区域内构建单元格拓扑。

    Returns:
      {
        "rows": N, "cols": M,
        "cells": [[(x, y, w, h), ...], ...],   # 每个单元格的边界
        "h_lines_y": [y1, y2, ...],             # 水平线 Y 坐标
        "v_lines_x": [x1, x2, ...],             # 竖直线 X 坐标
      }
    """
    rx1, ry1, rx2, ry2 = region

    # 收集区域内的水平线 Y 和竖直线 X
    h_ys: list[int] = []
    for x1, y, x2, y2 in h_segments:
        if rx1 <= x1 <= rx2 and ry1 <= y <= ry2:
            h_ys.append(y)

    h_ys = _merge_nearby(sorted(set(h_ys)), tolerance=8)

    # ⚠ 列边界只认「结构竖线」（2026-11-08 用户实锤，请假条表单）：
    # 老实现把区域内**每一段竖线**都当列边界，于是复选框 □ 的两条竖边、
    # 文字下划线残段全被算成列 → 实测 33 列、列宽 0.3cm，
    # 「请假类别」每个选项逐字换行、表格被撑到两页（用户看到"只剩 3 行"）。
    # 结构线的定义：它必须覆盖某个行带 ≥70% 的高度。
    # 基准网格取「边界最多的那个行带」——合并行只有左右两条边，不能当基准。
    if len(h_ys) < 2:
        return {"rows": 0, "cols": 0, "cells": [], "h_lines_y": [], "v_lines_x": []}

    band_xs: list[list[int]] = []
    for i in range(len(h_ys) - 1):
        y_top, y_bot = h_ys[i], h_ys[i + 1]
        band_h = max(1, y_bot - y_top)
        xs: list[int] = []
        for seg in v_segments:
            x, sy, _x2, ey = seg
            if not (rx1 <= x <= rx2):
                continue
            top, bot = min(sy, ey), max(sy, ey)
            overlap = min(bot, y_bot) - max(top, y_top)
            if overlap >= 0.7 * band_h:          # 覆盖行带 ≥70% 才算结构线
                xs.append(x)
        band_xs.append(_merge_nearby(sorted(set(xs)), tolerance=8))

    base = max(band_xs, key=len) if band_xs else []
    # 两侧边界必须有（区域外框）
    base = sorted(set(base) | {rx1, rx2})
    base = _merge_nearby(base, tolerance=8)
    # 出现在 ≥2 个行带里的边界也收进来（列边界随行变化的情形），但不能再引入噪声
    from collections import Counter
    votes: Counter = Counter()
    for xs in band_xs:
        for x in xs:
            votes[x] += 1
    extra = [x for x, c in votes.items() if c >= 2 and x not in base]
    v_xs = _merge_nearby(sorted(set(base) | set(extra)), tolerance=8)

    if len(v_xs) < 2:
        return {"rows": 0, "cols": 0, "cells": [], "h_lines_y": [], "v_lines_x": []}

    if len(h_ys) < 2 or len(v_xs) < 2:
        return {"rows": 0, "cols": 0, "cells": [], "h_lines_y": [], "v_lines_x": []}

    nrows = len(h_ys) - 1
    ncols = len(v_xs) - 1

    # 构建单元格矩阵
    cells = []
    for ri in range(nrows):
        row_cells = []
        y1 = h_ys[ri]
        y2 = h_ys[ri + 1]
        for ci in range(ncols):
            x1 = v_xs[ci]
            x2 = v_xs[ci + 1]
            row_cells.append((x1, y1, x2 - x1, y2 - y1))
        cells.append(row_cells)

    return {
        "rows": nrows,
        "cols": ncols,
        "cells": cells,
        "h_lines_y": h_ys,
        "v_lines_x": v_xs,
    }


def _merge_nearby(values: list[int], tolerance: int = 8) -> list[int]:
    """合并相近值（取中位数）。"""
    if not values:
        return []
    merged = [values[0]]
    for v in values[1:]:
        if v - merged[-1] <= tolerance:
            merged[-1] = (merged[-1] + v) // 2
        else:
            merged.append(v)
    return merged


# ══════════════════════════════════════════════════════════
# 合并单元格检测
# ══════════════════════════════════════════════════════════

def detect_merged_cells(
    topology: dict, h_segments: list, v_segments: list,
) -> list[dict]:
    """检测合并单元格（跨行/跨列）。

    用形态学过滤后的线段（h_segments/v_segments）判断相邻格之间
    是否存在框线——不能用原始二值图，文字像素会被误判为框线。

    - 两相邻格之间无竖线 → 水平合并
    - 两相邻格之间无横线 → 垂直合并
    """
    cells = topology["cells"]
    nrows = topology["rows"]
    ncols = topology["cols"]
    h_ys = topology["h_lines_y"]
    v_xs = topology["v_lines_x"]
    if nrows < 2 or ncols < 2:
        return []

    def _covered(segments, coord: float, lo: float, hi: float, tol: float,
                 axis: str, ratio: float = 0.85) -> bool:
        """区间 [lo, hi] 是否被共线线段**累计覆盖** ≥ratio。

        2026-11-08 实锤（请假条表单）：老实现要求「一条线段完整覆盖」才算分离线，
        而真实表格的横线常被文字/复选框打断成多段 → 判不出竖分隔线，
        于是整行被误判成跨 5 行 / 跨 3 列的大合并格（产物里 5 行表变 3 行）。
        改成按覆盖长度累加。
        """
        need = max(1.0, (hi - lo) * ratio)
        spans: list[tuple[float, float]] = []
        for seg in segments:
            if axis == "v":
                sx, sy1, _sx2, sy2 = seg
                if abs(sx - coord) > tol:
                    continue
                a, b = sorted((sy1, sy2))
            else:
                sx1, sy, sx2, _sy2 = seg
                if abs(sy - coord) > tol:
                    continue
                a, b = sorted((sx1, sx2))
            a2, b2 = max(a, lo), min(b, hi)
            if b2 > a2:
                spans.append((a2, b2))
        if not spans:
            return False
        spans.sort()
        total, cur_a, cur_b = 0.0, spans[0][0], spans[0][1]
        for a, b in spans[1:]:
            if a <= cur_b + 2:
                cur_b = max(cur_b, b)
            else:
                total += cur_b - cur_a
                cur_a, cur_b = a, b
        total += cur_b - cur_a
        return total >= need

    def _v_line_at(x, y_top, y_bottom) -> bool:
        return _covered(v_segments, x, y_top, y_bottom, 5, "v")

    def _h_line_at(y, x_left, x_right) -> bool:
        return _covered(h_segments, y, x_left, x_right, 3, "h")

    # 整行合并行（表内没有任何内部竖分隔线，如请假条的「请假类别」整行）：
    # 它不能参与纵向合并——否则上一行的某个小格会被误并到这一行里
    # （2026-11-08 实测：姓名右侧的填写格被 vMerge 到「请假类别」行）。
    full_width_rows = set()
    for ri in range(nrows):
        top, bot = h_ys[ri], h_ys[ri + 1]
        if not any(_v_line_at(v_xs[ci], top, bot) for ci in range(1, ncols)):
            full_width_rows.add(ri)

    merged = []
    visited = [[False] * ncols for _ in range(nrows)]

    for ri in range(nrows):
        for ci in range(ncols):
            if visited[ri][ci]:
                continue

            cell = cells[ri][ci]
            x, y, cw, ch = cell
            span_rows, span_cols = 1, 1

            # 向右扩展：检查 col 边界（ci+span_cols）在行带 [ri, ri+span_rows) 内是否有竖线
            while ci + span_cols < ncols:
                boundary_x = v_xs[ci + span_cols]
                # 该边界必须贯穿当前行带的所有行，才不算合并
                band_top = h_ys[ri]
                band_bottom = h_ys[ri + span_rows]
                if _v_line_at(boundary_x, band_top, band_bottom):
                    break
                span_cols += 1

            # 向下扩展：检查行边界（ri+span_rows）在列带 [ci, ci+span_cols) 内是否有横线
            while ri + span_rows < nrows:
                if ri + span_rows in full_width_rows:
                    break
                boundary_y = h_ys[ri + span_rows]
                band_left = v_xs[ci]
                band_right = v_xs[ci + span_cols]
                if _h_line_at(boundary_y, band_left, band_right):
                    break
                span_rows += 1

            if span_rows > 1 or span_cols > 1:
                merged.append({
                    "row": ri, "col": ci,
                    "span_rows": span_rows, "span_cols": span_cols,
                })
                for dr in range(span_rows):
                    for dc in range(span_cols):
                        visited[ri + dr][ci + dc] = True
            else:
                visited[ri][ci] = True

    return merged


def _has_vertical_line(binary: np.ndarray, x: int, y1: int, y2: int) -> bool:
    """检查 (x, y1)-(x, y2) 是否有竖线（区域内黑色像素比例 > 20%）。"""
    h, w = binary.shape[:2]
    x = max(0, min(w - 1, x))
    y1 = max(0, min(h - 1, y1))
    y2 = max(0, min(h - 1, y2))
    if y2 <= y1:
        return False
    roi = binary[y1:y2, max(0, x - 2):min(w, x + 3)]
    black_ratio = np.count_nonzero(roi == 0) / max(roi.size, 1)
    return black_ratio > 0.15


def _has_horizontal_line(binary: np.ndarray, x1: int, x2: int, y: int) -> bool:
    """检查 (x1, y)-(x2, y) 是否有水平线。"""
    h, w = binary.shape[:2]
    y = max(0, min(h - 1, y))
    x1 = max(0, min(w - 1, x1))
    x2 = max(0, min(w - 1, x2))
    if x2 <= x1:
        return False
    roi = binary[max(0, y - 2):min(h, y + 3), x1:x2]
    black_ratio = np.count_nonzero(roi == 0) / max(roi.size, 1)
    return black_ratio > 0.15


# ══════════════════════════════════════════════════════════
# OCR 文字 → 单元格映射
# ══════════════════════════════════════════════════════════

def assign_ocr_to_cells(
    ocr_lines: list[dict],
    topology: dict,
    merged_cells: list[dict],
) -> list[list[str]]:
    """将 OCR 识别的文字行分配到拓扑单元格中。

    Returns: cells_text[ri][ci] = 单元格内的文字
    """
    nrows = topology["rows"]
    ncols = topology["cols"]
    cells = topology["cells"]
    if nrows == 0 or ncols == 0:
        return []

    result = [[[] for _ in range(ncols)] for _ in range(nrows)]

    for ocr_item in ocr_lines:
        text = ocr_item.get("text", "")
        box = ocr_item.get("box", [])
        if not box or not text.strip():
            continue

        pts = box
        # OCR 框的包围盒
        ox1 = min(p[0] for p in pts)
        oy1 = min(p[1] for p in pts)
        ox2 = max(p[0] for p in pts)
        oy2 = max(p[1] for p in pts)
        box_w = ox2 - ox1
        box_h = max(oy2 - oy1, 1)

        # 框内空格推断（模板同款："姓  名"有空格、"性别"无）：
        # 空隙 = box宽 - 字数×字宽基准（宋体宽高比≈0.75）
        # 空隙 > 0.5 字宽 → 视为排版空格，插入 2 半角空格（原图自动决定，零硬编码）
        if len(text) >= 2:
            char_w = box_h * 0.75
            gap = box_w - len(text) * char_w
            if gap > char_w * 0.5:
                if len(text) == 2:
                    text = text[0] + "  " + text[1]
                elif len(text) == 3:
                    text = text[0] + "  " + text[1] + "  " + text[2]

        # 找到重叠面积最大的单元格
        best_cell = None
        best_overlap = 0.0
        for ri in range(nrows):
            for ci in range(ncols):
                x, y, cw, ch = cells[ri][ci]
                # 计算重叠面积
                overlap_x = max(0, min(ox2, x + cw) - max(ox1, x))
                overlap_y = max(0, min(oy2, y + ch) - max(oy1, y))
                overlap = overlap_x * overlap_y
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_cell = (ri, ci)

        if best_cell is not None and best_overlap > 0:
            ri, ci = best_cell
            # 检查是否在合并单元格内
            for mc in merged_cells:
                mr, mc_col = mc["row"], mc["col"]
                if mr <= ri < mr + mc["span_rows"] and mc_col <= ci < mc_col + mc["span_cols"]:
                    ri, ci = mr, mc_col

            # 记录 (x中心, x右缘, y中心, 文本) 供最后排序拼接
            cx = (ox1 + ox2) / 2
            cy = (oy1 + oy2) / 2
            result[ri][ci].append((cx, ox2, cy, text))

    # 拼接：同一格内多段文字排序（横排按 x，竖排按 y）
    texts = [[""] * ncols for _ in range(nrows)]
    for ri in range(nrows):
        for ci in range(ncols):
            items = result[ri][ci]
            if not items:
                continue
            # 竖排格（合并跨多行的窄标签列）：按 y 排序
            is_v = False
            for m in merged_cells:
                if m["row"] <= ri < m["row"] + m["span_rows"] and m["col"] <= ci < m["col"] + m["span_cols"]:
                    is_v = m["span_rows"] > 1 and m["span_cols"] == 1
                    break
            if is_v:
                items.sort(key=lambda t: t[2])  # y 中心
                texts[ri][ci] = "".join(t[3] for t in items)
                continue
            items.sort(key=lambda t: t[0])  # x 中心
            parts = [items[0][3]]
            prev_right = items[0][1]
            for cx, right_edge, _cy, t in items[1:]:
                if cx - prev_right < 15:
                    parts[-1] += t  # 中文连续
                else:
                    parts.append(t)
                prev_right = right_edge
            texts[ri][ci] = " ".join(parts)
    return texts


# ══════════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════════

def _split_sections_by_gaps(topology: dict) -> list[dict]:
    """按水平线间距拆分为多个 section 拓扑。

    水平线间距超过中位数 2.5 倍 → section 边界。
    Returns: [section_topo, ...]，每个含 rows 子集。
    """
    h_ys = topology["h_lines_y"]
    if len(h_ys) < 3:
        return [topology]

    # 计算间距
    gaps = [h_ys[i + 1] - h_ys[i] for i in range(len(h_ys) - 1)]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 10
    threshold = median_gap * 2.5

    # 找到断裂点
    breaks = [0]
    for i, gap in enumerate(gaps):
        if gap > threshold and gap > 20:
            breaks.append(i + 1)
    breaks.append(len(h_ys) - 1)

    sections = []
    for si in range(len(breaks) - 1):
        start_idx = breaks[si]
        end_idx = breaks[si + 1] + 1  # h_ys is inclusive of end
        if end_idx - start_idx < 2:
            continue

        sec_h_ys = h_ys[start_idx:end_idx]
        nrows = len(sec_h_ys) - 1
        if nrows < 1:
            continue

        # 取该 section 内的单元格
        cells = topology["cells"][start_idx:start_idx + nrows]
        sections.append({
            "rows": nrows,
            "cols": topology["cols"],
            "cells": cells,
            "h_lines_y": sec_h_ys,
            "v_lines_x": topology["v_lines_x"],
        })

    return sections if sections else [topology]


def extract_table_structure(img_path: str | Path) -> dict:
    """完整流程：图片 → 表格结构信息。

    Returns:
      {
        "regions": [(x, y, x2, y2), ...],
        "topologies": [topology_dict, ...],       # 每个表格的单元拓扑
        "merged_cells": [[merged_cell_dict, ...], ...],
        "cell_texts": [[[str, ...], ...], ...],   # OCR 文字映射
        "binary": binary_image,                   # 二值图（调试用）
        "h_lines_img": ...,                       # 水平线图（调试用）
        "v_lines_img": ...,                       # 竖直线图（调试用）
      }
    """
    binary = preprocess(img_path, deskew=True)
    h_lines, v_lines, h_segs, v_segs = detect_lines(binary)
    regions = find_table_regions(h_lines, v_lines)

    if not regions:
        return {
            "regions": [], "topologies": [], "merged_cells": [],
            "cell_texts": [], "binary": binary,
            "h_lines_img": h_lines, "v_lines_img": v_lines,
        }

    topologies = []
    all_merged = []
    for region in regions:
        topo = build_cell_topology(h_segs, v_segs, region)
        if topo["rows"] > 0:
            topo["img_height"] = binary.shape[0]
            topo["img_width"] = binary.shape[1]
            merged = detect_merged_cells(topo, h_segs, v_segs)
            topologies.append(topo)
            all_merged.append(merged)

    return {
        "regions": regions,
        "topologies": topologies,
        "merged_cells": all_merged,
        "cell_texts": [],  # 由调用方填充 OCR
        "binary": binary,
        "h_lines_img": h_lines,
        "v_lines_img": v_lines,
    }
