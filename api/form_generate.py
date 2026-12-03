"""表单 Word 生成：根据单元格拓扑 + OCR 文字 + LLM 分类，生成镜像原表结构的 docx。

生成的 Word 表格完全保留原表格的行列数、列宽比例、合并单元格。
"""
from __future__ import annotations

from pathlib import Path


def _is_auto_header_row(ri: int, texts: list[list[str]], nrows: int, ncols: int) -> bool:
    """自动检测多行表的表头行（不依赖 LLM 分类）：
    行内 ≥3 个非空格格，且紧邻下一行全空（= 表头下方是待填数据行）。
    例：家庭成员表"姓 名|年龄|与本人关系|工作或学习单位" + 下方空行。
    主表的标签-值行（如 R0 姓名|性别|男|出生年月）下一行非空 → 不误判。
    """
    non_empty = [ci for ci in range(ncols) if texts[ri][ci].strip()]
    if len(non_empty) < 3:
        return False
    if ri + 1 >= nrows:
        return False
    return all(not texts[ri + 1][cc].strip() for cc in range(ncols))


_tnr_hmtx = None


def _tnr_advance(ch: str) -> float:
    """Times New Roman 字符宽度（units，2048em）。字体文件缺失时按 0.5em 近似。"""
    global _tnr_hmtx
    if _tnr_hmtx is None:
        try:
            from fontTools.ttLib import TTFont
            f = TTFont(r"C:\Windows\Fonts\times.ttf")
            _tnr_hmtx = {k: v[0] for k, v in f["hmtx"].metrics.items()}
        except Exception:
            _tnr_hmtx = {}
    h = _tnr_hmtx.get(ch)
    return h if h else 1024.0


def _text_width_pt(text: str, size_pt: float) -> float:
    """估算文本宽度(pt)：中文=1em，ASCII=Times New Roman 比例度量，
    空格=宋体度量 0.5em（Word 空格属 ASCII 用 ascii 字体，生成时空格 run 全设宋体）。"""
    w = 0.0
    for ch in text:
        if ch == " ":
            w += size_pt * 0.5
        elif ord(ch) < 128:
            w += _tnr_advance(ch) * size_pt / 2048.0
        else:
            w += size_pt
    return w


def _simulate_wrap_lines(text: str, size_pt: float, avail_w_pt: float) -> int:
    """贪心逐字断行模拟（Word CJK 逐字可断）→ 所需行数。"""
    if avail_w_pt <= 1 or not text:
        return 1
    lines = 1
    cur = 0.0
    for ch in text:
        cw = _text_width_pt(ch, size_pt)
        if cur + cw > avail_w_pt and cur > 0:
            lines += 1
            cur = cw
        else:
            cur += cw
    return lines


def _fit_font_size(text: str, base_pt: float, avail_w_pt: float, avail_h_pt: float,
                   min_pt: float = 8.0) -> float:
    """表格大小间距固定，内容放不下 → 缩小字号直到放下（下限 8pt）。

    不缩的条件（任一）：
    - 2 行内放下（模板信息行常态——"政治面貌"标签即 10.5pt 两行竖排）
    - 内容总高 ≤ 单元格可用高（跨行合并格如"家庭经济情况"3 行高足够）
    目标缩到 2 行，行高需求按单倍行距 1.3×字号估算。
    """
    size = float(base_pt)
    for _ in range(6):
        lines = _simulate_wrap_lines(text, size, avail_w_pt)
        need_h = lines * size * 1.3
        if lines <= 2 or need_h <= avail_h_pt or size <= min_pt:
            break
        size = max(min_pt, size * 2.0 / lines)
    return size


def _insert_body_before_signature(orig: str, body: str) -> str:
    """把正文（申请理由内容）插入到意见区文本的签名/公章段之前。

    原文本形如"申请理由 申请人签名： 年  月  日"（标题+签名同格），
    正文应排在签名之前（模板版式：标题+空段+正文+签名右下）。
    无签名段时直接追加。
    """
    import re
    m = re.search(r"(申请人签名|（公章）|\(公章\))", orig)
    if m:
        head = orig[: m.start()].rstrip()
        return (head + "\n" + body + "\n" + orig[m.start() :]) if head else (
            body + "\n" + orig[m.start():])
    return (orig.rstrip() + "\n" + body) if orig.strip() else body


def _flatten_value(v) -> str:
    """把 LLM 给的值压成单行。

    2026-11-09 用户实锤「内容是竖排的」：模型给的 value 里带换行
    （"请假时间：自\\n2025\\n年\\n3\\n月…"、"☑事假\\n\\n☐病假…"），
    而整行合并格按换行切段落 → 每个碎片各占一行，预览里就成了逐字换行。
    """
    import re
    s = str(v or "")
    s = re.sub(r"[ \t]*\r?\n[ \t]*", " ", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    return s.strip()


def _merge_label_cell(orig: str, val: str, key: str) -> str:
    """整行合并的标签格（请假类别/请假时间/请假事由/批准领导）填值。

    2026-11-09 用户实锤「预览里每行都重复了一次」：
    模型给的 value 自带标签（"请假事由：因感冒…"），而这里做的是
    `orig + "
" + body` 追加 → 产物变成「请假事由：请假事由：因感冒…」，
    预览里看着就像整行重复了一遍。

    规则：
      · value 里重复的标签先剥掉；只剩标签（无内容）→ 原样不动；
      · 勾选项行 / 时间句式 → 同类整行替换（不是追加）；
      · 其余（事由、意见这类长文本）→ 作为正文插到签名段之前。
    """
    import re
    label = re.split(r"[：:]", orig, 1)[0].strip() or key
    rest = (val or "").strip()
    m = re.match(r"^\s*" + re.escape(label) + r"\s*[：:]\s*", rest)
    if m:
        rest = rest[m.end():].strip()
    elif rest.startswith(label):
        rest = rest[len(label):].strip(" ：:")
    if not rest:
        return orig
    if "□" in orig or "☑" in orig or "□" in rest or "☑" in rest:
        return label + "：" + rest
    # 占位句式（"自  年  月  日至…"）OCR 出来带空格，先压掉空格再判
    if re.search(r"年月日", re.sub(r"\s+", "", orig)) and re.search(r"\d", rest):
        return label + "：" + rest
    return _insert_body_before_signature(orig, rest)


def generate_form_docx(
    topology: dict,
    cell_texts: list[list[str]],
    cell_types: list[list[str]],
    merged_cells: list[dict],
    out_path: str | Path,
    title: str = "表单",
    flat_fields: list[dict] | None = None,
) -> Path:
    """从表格拓扑生成 docx。

    Args:
        topology: build_cell_topology 的输出
        cell_texts: OCR 文字映射结果 [ri][ci]
        cell_types: LLM 分类结果 [ri][ci]
        merged_cells: 合并单元格列表
        out_path: 输出路径
        title: 文档标题
        flat_fields: 用户/LLM 确认的字段 [{key, value}]——按标签格匹配，
            把 value 填入标签右侧（或下方）的值格；未匹配的 key 忽略。
            值格已有 OCR 原文时被覆盖（fields 是最终值）。
    """
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor, Twips
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    out_path = Path(out_path)
    doc = Document()

    # ── 页面：A4 + 统一页边距 2.54cm（python-docx 默认模板是 Letter！）──
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.54)
    sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(2.54)
    sec.right_margin = Cm(2.54)

    # ── 全局字体 ──
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Times New Roman"
    font.size = Pt(11)
    font.color.rgb = RGBColor(0, 0, 0)
    rpr = style.element.get_or_add_rPr()
    rFonts = rpr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), "宋体")

    # 标题：黑体 22pt 居中黑色（模板规范：方正小标宋简体 22pt，用黑体近似）
    h = doc.add_paragraph()
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h_run = h.add_run(title)
    h_run.font.name = "Times New Roman"
    h_run.font.size = Pt(22)
    h_run.font.bold = True
    h_run.font.color.rgb = RGBColor(0, 0, 0)
    h_rpr = h_run._r.get_or_add_rPr()
    h_rFonts = h_rpr.find(qn("w:rFonts"))
    if h_rFonts is None:
        h_rFonts = h_rpr.makeelement(qn("w:rFonts"), {})
        h_rpr.insert(0, h_rFonts)
    h_rFonts.set(qn("w:eastAsia"), "黑体")
    # 标题后留一点空间
    h.paragraph_format.space_after = Pt(12)

    nrows = topology["rows"]
    ncols = topology["cols"]
    if nrows == 0 or ncols == 0:
        doc.save(str(out_path))
        return out_path

    # ── 按原图像素比例换算尺寸 ──
    # 表格总宽对齐模板规范：17.3cm（模板 tblGrid=9823twips，占页宽82%）。
    # 用 15.92cm(A4可用宽) 会让所有列等比窄 8.8%——窄列标签
    # （"本人情况"列）从"能放2字"退化为"只放1字"逐字换行。
    page_w_cm = 17.3
    page_h_cm = 24.62

    v_xs = topology["v_lines_x"]
    h_ys = topology["h_lines_y"]
    col_widths = [v_xs[ci + 1] - v_xs[ci] for ci in range(ncols)]
    row_heights = [h_ys[ri + 1] - h_ys[ri] for ri in range(nrows)]
    total_w = sum(col_widths)
    total_h = sum(row_heights)
    if total_w <= 0 or total_h <= 0:
        doc.save(str(out_path))
        return out_path

    # 表格总高：数据驱动 = 表格像素/图片像素 × 页面全高(29.7cm)
    # （图片=整页扫描/拍照，818px 图片对应 29.7cm 页面全高）
    # 下限 20.2cm（模板规范：表格占可用高 82%，保证意见区书写空间）
    # 上限 23.4cm（页面可用 24.62 - 标题 1.2）
    img_height = topology.get("img_height", 0) or 0
    if img_height and h_ys:
        table_ratio = (h_ys[-1] - h_ys[0]) / img_height
    else:
        table_ratio = 0.82
    # 2026-11-08 用户实锤（请假条被撑到两页，第 5 行掉到第 2 页）：
    # 老实现无条件把表格拉到 20.2cm（那是「审批表意见区」的模板规范），
    # 对 5 行的小表单等于凭空补 6cm 空白 → 必然溢出。改成按原图比例走，
    # 只保留一个「别塌成一条」的下限（8cm），行高比例本身已来自图片。
    table_h_cm = min(23.4, max(table_ratio * 29.7, 8.0))

    # 比例 → 厘米（保留 2 位小数）
    col_cm = [round(w / total_w * page_w_cm, 2) for w in col_widths]

    # 行高：信息行固定 0.8cm（模板规范 454twips），
    # 意见区行（整行合并）行高上限 2.5cm（模板 1442/1406twips），
    # 剩余空间靠单元格内空段落撑高（模板同款机制，不靠调行高）
    MIN_ROW_CM = 0.8
    FULL_ROW_MAX_CM = 2.5
    full_row_set = set()
    for mc in merged_cells:
        if mc["span_cols"] >= ncols - 1 and mc["span_rows"] == 1:
            full_row_set.add(mc["row"])
    normal_count = nrows - len(full_row_set)
    remaining_h = table_h_cm - normal_count * MIN_ROW_CM
    full_px = sum(row_heights[ri] for ri in full_row_set) if full_row_set else 1
    row_cm = []
    extra_paras = {}  # 意见区行 → 需补的空段落数（撑高差额）
    for ri in range(nrows):
        if ri in full_row_set:
            target = remaining_h * row_heights[ri] / full_px
            base = min(target, FULL_ROW_MAX_CM)
            row_cm.append(round(base, 2))
            # 差额用空段落撑高（每段约 0.45cm）
            diff = target - base
            if diff > 0.2:
                extra_paras[ri] = max(2, int(round(diff / 0.45)))
        else:
            row_cm.append(MIN_ROW_CM)

    # ── 构建合并单元格映射 ──
    merge_map: dict[tuple[int, int], dict] = {}
    for mc in merged_cells:
        for dr in range(mc["span_rows"]):
            for dc in range(mc["span_cols"]):
                merge_map[(mc["row"] + dr, mc["col"] + dc)] = mc

    # ── 字段合并：flat_fields 填入对应单元格 ──
    # 两种模式（优先级：单元格直填 > 标签格匹配）：
    #   {row, col, value}：直接写 cell_texts[row][col]（表格数据行按行列填）
    #   {key, value}：按标签格匹配，value 填入标签右侧第一个独立格
    # OCR 原文被 fields 覆盖——fields 是用户/LLM 确认的最终值
    if flat_fields:
        texts = [row[:] for row in cell_texts]  # 副本，不污染 ctx
        key_map = {}
        for f in flat_fields:
            k = (f.get("key") or "").strip().replace(" ", "").replace("：", ":").replace(":", "")
            v = _flatten_value(f.get("value") or "")
            if k:
                key_map[k] = v
        for f in flat_fields:
            # 模式1：单元格直填
            if f.get("row") is not None and f.get("col") is not None:
                try:
                    r, c = int(f["row"]), int(f["col"])
                except (TypeError, ValueError):
                    continue
                if 0 <= r < nrows and 0 <= c < ncols:
                    texts[r][c] = _flatten_value(f.get("value") or "")
        # 模式2：标签格匹配
        for ri in range(nrows):
            for ci in range(ncols):
                # 表头行保护：cell_types 标记的 header，或自动检测的表头行
                # （行内 ≥3 非空格 + 紧邻下一行全空 = 多行表的表头行，
                #   如家庭成员表"姓 名|年龄|与本人关系|工作或学习单位"）
                if cell_types and ri < len(cell_types) and ci < len(cell_types[ri]) \
                        and cell_types[ri][ci] in ("header",):
                    continue
                if _is_auto_header_row(ri, cell_texts, nrows, ncols):
                    continue
                raw = texts[ri][ci].strip()
                norm = raw.replace(" ", "").replace("：", ":").replace(":", "")
                # 精确匹配优先；否则前缀匹配（意见区 OCR 文本形如
                # "申请理由申请人签名：年月日"，key="申请理由" 应命中）
                matched_key = None
                if norm in key_map:
                    matched_key = norm
                else:
                    for k in key_map:
                        if len(k) >= 2 and norm.startswith(k):
                            matched_key = k
                            break
                if matched_key is None:
                    continue
                val = key_map[matched_key]
                if not val:
                    continue
                # 标签格自身是整行合并（意见区：申请理由/院系意见）→
                # 值作为正文段落插入到签名/公章段之前（模仿人：内容往下扩）
                mc_self = merge_map.get((ri, ci))
                if mc_self and mc_self["span_cols"] >= ncols - 1 and mc_self["span_rows"] == 1:
                    texts[ri][ci] = _merge_label_cell(texts[ri][ci], val, matched_key)
                    continue
                # 目标值格：标签格右侧第一个独立格（跨过标签自身的合并格）
                target = None
                for cc in range(ci + 1, ncols):
                    mc2 = merge_map.get((ri, cc))
                    if mc2 is None or mc2.get("col") == cc:
                        target = (ri, cc)
                        break
                if target is None and ri + 1 < nrows:
                    target = (ri + 1, ci)
                if target:
                    r2, c2 = target
                    # 值格原有 OCR 原文（如"男"）被 fields 覆盖——fields 是最终值
                    texts[r2][c2] = val
        cell_texts = texts

    # ── 生成表格 ──
    table = doc.add_table(rows=nrows, cols=ncols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    # 字号：固定 10.5pt（模板规范，替代 OCR 换算——OCR box 高度含行距偏大）
    font_pt = 10.5
    font_size = Pt(font_pt)

    # 表格布局固定 + tblGrid 列宽（twips：1cm = 567）
    tbl = table._tbl
    tblPr = tbl.tblPr
    tblLayout = tblPr.find(qn("w:tblLayout"))
    if tblLayout is None:
        tblLayout = tblPr.makeelement(qn("w:tblLayout"), {})
        tblPr.append(tblLayout)
    tblLayout.set(qn("w:type"), "fixed")
    tblGrid = tbl.find(qn("w:tblGrid"))
    if tblGrid is not None:
        for ci, gc in enumerate(tblGrid.findall(qn("w:gridCol"))):
            gc.set(qn("w:w"), str(int(col_cm[ci] * 567)))

    # 设置列宽（每个 cell 的 tcW）
    for ri in range(nrows):
        for ci in range(ncols):
            table.cell(ri, ci).width = Cm(col_cm[ci])

    # 设置行高（按原图比例）
    for ri in range(nrows):
        table.rows[ri].height = Cm(max(row_cm[ri], 0.5))
        table.rows[ri].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST

    # 处理合并单元格
    for mc in merged_cells:
        try:
            mr, mc_col = mc["row"], mc["col"]
            cell_a = table.cell(mr, mc_col)
            cell_b = table.cell(
                mr + mc["span_rows"] - 1,
                mc_col + mc["span_cols"] - 1,
            )
            cell_a.merge(cell_b)
        except Exception:
            pass  # 合并失败时跳过

    # ── 填充单元格内容 ──
    # 空格由 OCR 层按原图空隙推断（table_detect.assign_ocr_to_cells），
    # 这里原样输出——"姓  名"有空格、"性别"无空格（模板同款）

    # 年月日之间补空格 + 签名/盖章线区域（模板："申请人签名："+11空格+"年"）
    def _format_date_spacing(text: str) -> str:
        import re
        t = text
        # 冒号/括号后的"年"前补 11 空格（签名线/盖章线，模板同款）
        t = re.sub(r"([:：）)])\s*年", r"\1          年", t)
        # 年月日之间补空格（模板："年    月    日"）
        t = re.sub(r"年\s*", "年    ", t)
        t = re.sub(r"月\s*", "月    ", t)
        return t

    for ri in range(nrows):
        for ci in range(ncols):
            # 跳过合并单元格的子格
            key = (ri, ci)
            if key in merge_map:
                mc = merge_map[key]
                if ri != mc["row"] or ci != mc["col"]:
                    continue  # 由合并格左上角统一填充

            cell = table.cell(ri, ci)
            text = cell_texts[ri][ci].strip() if ri < len(cell_texts) and ci < len(cell_texts[ri]) else ""
            ctype = cell_types[ri][ci] if ri < len(cell_types) and ci < len(cell_types[ri]) else "empty"

            # 判断是否为合并格（拿到合并信息）
            mc_info = merge_map.get(key)
            is_full_row = False
            if mc_info:
                span_cols = mc_info["span_cols"]
                span_rows = mc_info["span_rows"]
                # 整行合并（意见区：申请理由/院系意见/学校审核意见）
                if span_cols >= ncols - 1 and span_rows == 1:
                    is_full_row = True

            # 意见区：标题左上 + 空段落撑高 + 正文段落（fields 填入的申请理由等）
            # + 签名/公章段（首行缩进推右，模板同款）
            if is_full_row:
                # 意见区不垂直居中（模板 vAlign=default 顶部对齐）
                # 分段：\n 分隔（fields 填充后正文/签名分行）；
                # 无 \n 的旧格式（"申请理由 申请人签名： 年月日"）按空格拆
                raw_parts = [p for p in text.split("\n") if p.strip()]
                if not raw_parts:
                    continue  # 空意见区（无 OCR 内容）
                if len(raw_parts) == 1 and " " in raw_parts[0] \
                        and ("签名" in raw_parts[0] or "公章" in raw_parts[0]):
                    # 2026-11-09 用户实锤「内容是竖排的」：这里原先只要文本里有空格就按空格
                    # 拆段 —— 「请假时间：自 2025 年 3 月 10 日」会被拆成 6 段，每段占一行，
                    # 预览里就是逐字竖排。旧格式的按空格拆只针对「标题 + 签名/公章」那种
                    # 意见区文本，其余必须保持单段（自然换行交给 Word 排版）。
                    raw_parts = raw_parts[0].split(" ")
                # 尾段 = 含"签名"/"公章"的段及其后（拼接）
                tail_idx = next((i for i, p in enumerate(raw_parts)
                                 if "签名" in p or "公章" in p), None)
                if tail_idx is not None:
                    tail_part = " ".join(raw_parts[tail_idx:])
                    head_parts = raw_parts[:tail_idx]
                else:
                    tail_part = None
                    head_parts = raw_parts
                title_part = head_parts[0] if head_parts else raw_parts[0]
                body_parts = head_parts[1:] if head_parts else []
                cp = cell.paragraphs[0]
                cp.alignment = WD_ALIGN_PARAGRAPH.LEFT
                _add_text_runs(cp, title_part, font_size)
                # 正文段落紧跟标题（用户要求：申请理由直接从下一行开始写）
                for body_text in body_parts:
                    cp_b = cell.add_paragraph()
                    _add_text_runs(cp_b, body_text, font_size)
                # 空段落撑高（模板机制：行高只给基准，空间靠空段，
                # 空段在正文之后、签名之前把签名推到下方）
                n_para = max(2, extra_paras.get(ri, 3))
                blank = max(1, n_para - len(body_parts))
                for _ in range(blank):
                    cell.add_paragraph()
                # 尾段：签名/公章，首行缩进 4515twips≈8cm 推右（模板同款）
                if tail_part is not None:
                    cp2 = cell.add_paragraph()
                    cp2.paragraph_format.first_line_indent = Cm(8)
                    _add_text_runs(cp2, _format_date_spacing(tail_part), font_size)
                    # 签名/公章段下方补 1 个空行（模板 P6/P7：签名行下有空白行）
                    cell.add_paragraph()
                continue

            # 普通格：左右垂直居中（模板信息格 vAlign=center + 水平居中）
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

            if not text:
                continue

            cp = cell.paragraphs[0]
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER

            # 长内容自动缩小字号：表格大小间距固定（行高不撑高），
            # 内容放不下 → 缩字体（模仿人：字小一点也要放进格子里）
            use_size = font_size
            try:
                mc2 = merge_map.get(key)
                span_c = mc2["span_cols"] if mc2 else 1
                span_r = mc2["span_rows"] if mc2 else 1
                # 可用宽 = 合并格跨列宽 - 左右边距(0.19cm×2)；
                # 可用高 = 合并格跨行高 - 上下边距(0.05cm×2)
                w_pt = sum(col_cm[ci + k] for k in range(span_c) if ci + k < ncols) * 28.35 - 10.8
                h_pt = sum(row_cm[ri + k] for k in range(span_r) if ri + k < nrows) * 28.35 - 2.8
                if w_pt > 10 and h_pt > 5:
                    use_size = Pt(_fit_font_size(text, font_size.pt, w_pt, h_pt))
            except Exception:
                pass

            # 自然排版：文字直接放入，窄格由 Word 自动换行
            # （模板同款："本人情况"→本人/情况 两行两字；放得下则一行）
            _add_text_runs(cp, text, use_size)

    doc.save(str(out_path))
    return out_path


def _set_run_font(run, size, bold=False):
    """设置 run 字体：英文/数字 TNR，中文宋体（模板规范：不加粗）。"""
    from docx.shared import RGBColor
    from docx.oxml.ns import qn
    run.font.name = "Times New Roman"
    run.font.size = size
    run.font.color.rgb = RGBColor(0, 0, 0)
    if bold:
        run.bold = True
    rpr2 = run._r.get_or_add_rPr()
    rFonts2 = rpr2.find(qn("w:rFonts"))
    if rFonts2 is None:
        rFonts2 = rpr2.makeelement(qn("w:rFonts"), {})
        rpr2.insert(0, rFonts2)
    rFonts2.set(qn("w:eastAsia"), "宋体")


def _set_space_run_font(run, size):
    """空格 run 专用：ascii/eastAsia 都设宋体——Word 中空格 U+0020 归 ascii
    字体渲染；模板空格无显式字体时回退 eastAsia(宋体) 度量(0.5em)，
    若 ascii=TNR 会被压成 0.25em 导致'姓  名'间距减半（实测 5.3pt vs 10.6pt）。"""
    from docx.oxml.ns import qn
    run.font.size = size
    rpr2 = run._r.get_or_add_rPr()
    rFonts2 = rpr2.find(qn("w:rFonts"))
    if rFonts2 is None:
        rFonts2 = rpr2.makeelement(qn("w:rFonts"), {})
        rpr2.insert(0, rFonts2)
    rFonts2.set(qn("w:ascii"), "宋体")
    rFonts2.set(qn("w:hAnsi"), "宋体")
    rFonts2.set(qn("w:eastAsia"), "宋体")


def _add_text_runs(cp, text, font_size, bold=False):
    """按空白拆 run：非空白用 TNR+宋体，空白段用宋体度量（模板同款间距）。"""
    import re
    for seg in re.split(r"(\s+)", text):
        if not seg:
            continue
        run = cp.add_run(seg)
        if seg.isspace():
            _set_space_run_font(run, font_size)
        else:
            _set_run_font(run, font_size, bold)


def _force_black(para):
    """强制段落颜色为黑色（XML 层面）。"""
    from docx.oxml.ns import qn
    for run in para.runs:
        rPr = run._r.get_or_add_rPr()
        color = rPr.find(qn("w:color"))
        if color is None:
            color = rPr.makeelement(qn("w:color"), {qn("w:val"): "000000"})
            rPr.append(color)
        else:
            color.set(qn("w:val"), "000000")


def generate_form_docx_multi(
    section_topos: list[dict],
    all_cell_texts: list[list[list[str]]],
    all_cell_types: list[list[list[str]]],
    merged_cells: list[dict],
    out_path: str | Path,
    title: str = "表单",
) -> Path:
    """生成多 section 的 docx——每个 section 独立一个表格。"""
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn

    out_path = Path(out_path)
    doc = Document()

    # 全局字体
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Times New Roman"
    font.size = Pt(11)
    font.color.rgb = RGBColor(0, 0, 0)
    rpr = style.element.get_or_add_rPr()
    rFonts = rpr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), "宋体")

    h = doc.add_heading(title, level=1)
    h.alignment = 1
    _force_black(h)

    page_w = Cm(16)

    for si, (sec_topo, ct, ctypes) in enumerate(zip(section_topos, all_cell_texts, all_cell_types)):
        nrows = sec_topo["rows"]
        ncols = sec_topo["cols"]
        if nrows == 0 or ncols == 0:
            continue

        v_xs = sec_topo["v_lines_x"]
        col_widths = [v_xs[ci + 1] - v_xs[ci] for ci in range(ncols)]
        total_w = sum(col_widths)

        table = doc.add_table(rows=nrows, cols=ncols)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False

        for ci in range(ncols):
            ratio = col_widths[ci] / max(total_w, 1)
            cw = int(page_w * ratio)
            for ri in range(nrows):
                table.cell(ri, ci).width = cw

        for ri in range(nrows):
            for ci in range(ncols):
                cell = table.cell(ri, ci)
                text = ct[ri][ci].strip() if ri < len(ct) and ci < len(ct[ri]) else ""
                ctype = ctypes[ri][ci] if ri < len(ctypes) and ci < len(ctypes[ri]) else "empty"

                cp = cell.paragraphs[0]
                # 填模拟数据：label 类型填名字+值，空值填占位符
                if ctype == "label" and text:
                    display = text
                    # 找到同 section 下一列的 value
                    for vci in range(ci + 1, ncols):
                        if ri < len(ct) and vci < len(ct[ri]):
                            vtext = ct[ri][vci].strip()
                            vtype = ctypes[ri][vci] if ri < len(ctypes) and vci < len(ctypes[ri]) else ""
                            if vtype == "value" and vtext:
                                display = f"{text}：{vtext}"
                                break
                    run = cp.add_run(display)
                    run.bold = True
                elif text:
                    run = cp.add_run(text)
                else:
                    continue  # 空单元格不留标记

                run.font.name = "Times New Roman"
                run.font.size = Pt(10.5)
                run.font.color.rgb = RGBColor(0, 0, 0)
                if ctype in ("label", "header"):
                    run.bold = True
                rpr2 = run._r.get_or_add_rPr()
                rFonts2 = rpr2.find(qn("w:rFonts"))
                if rFonts2 is None:
                    rFonts2 = rpr2.makeelement(qn("w:rFonts"), {})
                    rpr2.insert(0, rFonts2)
                rFonts2.set(qn("w:eastAsia"), "宋体")

        doc.add_paragraph()  # section 间间距

    doc.save(str(out_path))
    return out_path
