"""扫描表单提取：PP-OCRv6 (ONNX) → DeepSeek 字段结构化 → Word 生成

模型文件（分发时通过现有镜像链下载到 %APPDATA%\EarlyZ\ocr-models\）：
  - PP-OCRv6_medium_det.onnx   （62MB）
  - PP-OCRv6_medium_rec_sim.onnx（76MB）
  - ppocrv6_dict.json          （字典 128KB）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

# cv2/numpy/onnxruntime 惰性导入（_ensure_deps 可自动安装 opencv——生产 venv 不带）
# 这样 models_ready/missing_models（仅查文件）不依赖任何重型库，agent 工具调用时才加载。
cv2 = np = ort = None  # 占位：_ensure_deps() 首次调用时赋值

# OCR provider seam（§20 P2——配置化而非 if-else；默认注册 ppocr_v6）
from ocr_providers import predict_ocr  # noqa: E402  (顶层 import 无环：ocr_providers 对 scan_form 延迟导入)


def _is_frozen_exe() -> bool:
    """Nuitka 编译产物判定（2026-09-20 freeze_probe 实测定案：sys.frozen 是
    PyInstaller 语义（Nuitka 不置位）；__compiled__ 在模块级 globals 不在 sys；
    sys.executable 在 Nuitka 下是 python.exe——用模块级 __compiled__ +
    sys.argv[0]==server.exe 兜底，与 components._compiled_engine_mode 同源）。"""
    if "__compiled__" in globals():
        return True
    try:
        return Path(sys.argv[0]).name.lower() == "server.exe"
    except Exception:  # noqa: BLE001
        return False


def _ensure_deps():
    """确保 cv2/numpy/onnxruntime 可用（opencv 缺失时自动 pip 安装）。

    Nuitka exe 下运行时 pip 安装不可用（无独立解释器/无
    site-packages 写入语义）——依赖必须在编译期随包分发（2026-08-27
    打包迁移：venv 预装 opencv-python-headless/numpy/onnxruntime，
    standalone 编译自动带入）。exe 下缺失 = 明确报错提示重装。
    2026-09-20：sys.frozen 是 PyInstaller 语义（Nuitka 不置位）——
    与 components._compiled_engine_mode 同源，改用 __compiled__/sys.executable 判定。
    """
    global cv2, np, ort  # noqa: PLW0603
    if cv2 is not None and np is not None and ort is not None:
        return cv2, None
    if _is_frozen_exe():
        try:
            import numpy  # noqa: PLC0415
            import onnxruntime  # noqa: PLC0415
            import cv2 as _cv2  # noqa: PLC0415
        except ImportError as e:
            return None, (
                f"OCR 运行时组件（{e.name}）未随内置引擎分发，"
                "请重新安装 早睡 (EarlyZ) 或联系支持。"
            )
        cv2, np, ort = _cv2, numpy, onnxruntime
        return cv2, None
    loaded_cv2, err = _ensure_cv2()
    if err:
        cv2 = np = ort = None
        return None, err
    try:
        import numpy  # noqa: PLC0415
        import onnxruntime  # noqa: PLC0415
        cv2, np, ort = loaded_cv2, numpy, onnxruntime
        return cv2, None
    except ImportError as e:
        cv2 = np = ort = None
        return None, f"OCR 运行时组件（numpy/onnxruntime）缺失：{e}"

# ── 模型目录 ──────────────────────────────────────────────
def model_dir() -> Path:
    """模型目录：优先环境变量 EARLYZ_OCR_MODELS，否则 %APPDATA%\EarlyZ\ocr-models"""
    env = os.environ.get("EARLYZ_OCR_MODELS")
    if env:
        return Path(env)
    base = Path(os.environ.get("APPDATA", str(Path.home())))
    return base / "EarlyZ" / "ocr-models"


def models_ready() -> bool:
    """三个模型文件是否都已就位。"""
    d = model_dir()
    return all((d / f).exists() for f in (
        "PP-OCRv6_medium_det.onnx",
        "PP-OCRv6_medium_rec_sim.onnx",
        "ppocrv6_dict.json",
    ))


def missing_models() -> list[str]:
    d = model_dir()
    return [f for f in (
        "PP-OCRv6_medium_det.onnx",
        "PP-OCRv6_medium_rec_sim.onnx",
        "ppocrv6_dict.json",
    ) if not (d / f).exists()]


def _ensure_cv2():
    """惰性加载 cv2；缺失时安装 opencv-python-headless。

    优先安装随模型一起下载到 ocr-models/ 的本地 wheel（秒装不联网）；
    无本地 wheel 时回退清华镜像在线安装。
    返回: (cv2 module | None, error | None)
    """
    try:
        import cv2  # noqa: PLC0415
        return cv2, None
    except ImportError:
        wheels = sorted(model_dir().glob("opencv_python_headless-*.whl"))
        if wheels:
            cmd = [sys.executable, "-m", "pip", "install",
                   "--quiet", "--disable-pip-version-check", str(wheels[0])]
        else:
            cmd = [sys.executable, "-m", "pip", "install",
                   "--quiet", "--disable-pip-version-check",
                   "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
                   "opencv-python-headless"]
        try:
            subprocess.check_call(cmd, timeout=600)
        except Exception as e:
            return None, f"OCR 识别组件（opencv）安装失败：{e}。请检查网络后重试。"
        try:
            import cv2  # noqa: PLC0415
            return cv2, None
        except ImportError as e:
            return None, f"OCR 识别组件（opencv）安装后仍无法加载：{e}"


# ── OCR 推理（对齐 paddlex 预处理/后处理）──────────────────
class OcrV6:
    def __init__(self, models: Path | None = None):
        _cv2, err = _ensure_deps()
        if err:
            raise RuntimeError(err)
        d = models or model_dir()
        if not models_ready():
            raise FileNotFoundError(
                f"OCR 模型未就位，缺少: {missing_models()}（目录 {d}）"
            )
        self.det_sess = ort.InferenceSession(
            str(d / "PP-OCRv6_medium_det.onnx"), providers=["CPUExecutionProvider"])
        self.rec_sess = ort.InferenceSession(
            str(d / "PP-OCRv6_medium_rec_sim.onnx"), providers=["CPUExecutionProvider"])
        self.chars: list[str] = json.loads(
            (d / "ppocrv6_dict.json").read_text(encoding="utf-8"))
        self.det_input_name = self.det_sess.get_inputs()[0].name
        self.rec_input_name = self.rec_sess.get_inputs()[0].name
        self.mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        self.std = np.array([0.229, 0.224, 0.225], dtype=np.float32)

    # ── 检测 ──
    def _det_preprocess(self, img):
        # paddlex DetResizeForTest: limit_type='min' —— 短边不足 736 才放大，大图不缩放
        h, w = img.shape[:2]
        limit = 736
        if min(h, w) < limit:
            ratio = (limit / h) if h < w else (limit / w)
        else:
            ratio = 1.0
        resize_h = max(int(round(h * ratio / 32) * 32), 32)
        resize_w = max(int(round(w * ratio / 32) * 32), 32)
        resized = cv2.resize(img, (resize_w, resize_h))
        x = resized.astype(np.float32) / 255.0
        x = (x - self.mean) / self.std  # det 用 ImageNet 归一化
        x = x.transpose(2, 0, 1)[None]
        return x.astype(np.float32), resize_h / h, resize_w / w

    def _det_postprocess(self, prob_map, ratio_h, ratio_w):
        prob = prob_map[0, 0]
        mask = (prob > 0.2).astype(np.uint8) * 255
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for c in contours:
            if cv2.contourArea(c) < 20:
                continue
            rect = cv2.minAreaRect(c)
            box = cv2.boxPoints(rect)
            box = self._unclip(box, 1.4)
            box = np.clip(box, 0, None)
            box[:, 0] = box[:, 0] / ratio_w
            box[:, 1] = box[:, 1] / ratio_h
            box = self._order_points(box)
            boxes.append(box.astype(np.float32))
        return boxes

    @staticmethod
    def _unclip(box, ratio):
        import shapely.geometry as sg
        poly = sg.Polygon(box)
        dist = cv2.contourArea(box.astype(np.float32)) * ratio / max(
            cv2.arcLength(box.astype(np.float32), True), 1e-6)
        inflated = poly.buffer(dist)
        if inflated.is_empty:
            return box
        pts = np.array(inflated.exterior.coords, dtype=np.float32)
        rect = cv2.minAreaRect(pts.astype(np.float32))
        return cv2.boxPoints(rect).astype(np.float32)

    @staticmethod
    def _order_points(pts):
        pts = pts.reshape(4, 2)
        s = pts.sum(axis=1)
        diff = np.diff(pts, axis=1).ravel()
        tl = pts[np.argmin(s)]; br = pts[np.argmax(s)]
        tr = pts[np.argmin(diff)]; bl = pts[np.argmax(diff)]
        return np.array([tl, tr, br, bl], dtype=np.float32)

    # ── 识别 ──
    def _rec_preprocess(self, img, box):
        # 对齐 paddlex get_rotate_crop_image：warp 到实际宽高（保持比例）
        tl, tr, br, bl = [np.asarray(p, dtype=np.float32) for p in box]
        w_crop = int(max(np.linalg.norm(tl - tr), np.linalg.norm(bl - br)))
        h_crop = int(max(np.linalg.norm(tl - bl), np.linalg.norm(tr - br)))
        w_crop, h_crop = max(w_crop, 1), max(h_crop, 1)
        dst = np.float32([[0, 0], [w_crop, 0], [w_crop, h_crop], [0, h_crop]])
        M = cv2.getPerspectiveTransform(np.float32([tl, tr, br, bl]), dst)
        warp = cv2.warpPerspective(img, M, (w_crop, h_crop))
        # 对齐 paddlex resize_norm_img：高 48，宽按比例（上限 3200），归一化 [-1,1]
        img_h, img_w = 48, 3200
        rw = int(img_h * w_crop / h_crop)
        if rw > img_w:
            rw = img_w
        resized = cv2.resize(warp, (rw, img_h))
        x = resized.astype(np.float32).transpose(2, 0, 1) / 255.0
        x = (x - 0.5) / 0.5
        return x[None].astype(np.float32)  # [1,3,48,rw] 动态宽

    def _rec_decode(self, logits):
        preds = logits.argmax(axis=2)[0]
        text = []
        prev = -1
        n = len(self.chars)  # 18708
        for idx in preds:
            if idx != prev and idx != 0:  # 0 = blank
                if 1 <= idx <= n:
                    text.append(self.chars[idx - 1])
            prev = idx
        return ''.join(text)

    # ── 整体 ──
    def predict(self, img_path: str | Path) -> list[dict]:
        """返回 [{text, box: [[x,y]×4]}]，按 y 排序。"""
        # Windows 下 cv2.imread 不支持中文路径（ANSI 编码）→ 用 np.fromfile + imdecode
        try:
            raw = np.fromfile(str(img_path), dtype=np.uint8)
        except Exception as e:
            raise ValueError(
                f"读取图片文件失败: {img_path}（{type(e).__name__}: {e}）"
            ) from e
        try:
            img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        except Exception as e:
            raise ValueError(
                f"图片格式解码失败: {img_path}（{type(e).__name__}: {e}）"
            ) from e
        if img is None:
            raise ValueError(f"图片格式无法解码: {img_path}")
        x, ratio_h, ratio_w = self._det_preprocess(img)
        prob = self.det_sess.run(None, {self.det_input_name: x})[0]
        boxes = self._det_postprocess(prob, ratio_h, ratio_w)
        results = []
        for box in boxes:
            rx = self._rec_preprocess(img, box)
            logits = self.rec_sess.run(None, {self.rec_input_name: rx})[0]
            text = self._rec_decode(logits)
            if text.strip():
                results.append({"text": text, "box": box.tolist()})
        results.sort(key=lambda r: (r["box"][0][1], r["box"][0][0]))
        return results


# ── 空间聚类：OCR 坐标 → 行列结构 ────────────────────────
Row = list[dict]  # 一行内的文字块列表（按 X 排序）


def _box_center(box: list) -> tuple[float, float]:
    """文字框的中心点 (cx, cy)。"""
    pts = [p for p in box]  # 4 个 [x,y]
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return cx, cy


def _box_width(box: list) -> float:
    """文字框的近似宽度。"""
    xs = [p[0] for p in box]
    return max(xs) - min(xs)


def _box_height(box: list) -> float:
    """文字框的近似高度。"""
    ys = [p[1] for p in box]
    return max(ys) - min(ys)


def spatial_cluster(lines: list[dict]) -> dict:
    """OCR 文字行 → 空间结构分析。

    返回:
      {
        "page_width": 图片宽度（估算）,
        "rows": [{"items": [...], "row_type": "fv"|"grid"|"header"|"text", "y": float}],
        "sections": [{"heading": "...", "rows": [...]}],
      }
    """
    if not lines:
        return {"page_width": 800, "rows": [], "sections": []}

    # 1. 计算每个框的中心和宽高
    items = []
    for r in lines:
        cx, cy = _box_center(r["box"])
        w = _box_width(r["box"])
        h = _box_height(r["box"])
        items.append({"text": r["text"], "box": r["box"], "cx": cx, "cy": cy, "w": w, "h": h})

    # 2. 计算图片近似宽度（取最大右边界）
    max_x = max(max(p[0] for p in it["box"]) for it in items)
    page_width = max(max_x + 40, 600)

    # 3. 按 Y 排序后，用高度中位数做行容差
    items.sort(key=lambda i: i["cy"])
    median_h = sorted(it["h"] for it in items)[len(items) // 2] if items else 30
    row_tolerance = max(median_h * 0.5, 8.0)

    # 4. 聚类成行
    rows: list[dict] = []  # {"items": [...], "y": float}
    current_row = []
    current_y_sum = 0.0
    for it in items:
        if not current_row:
            current_row.append(it)
            current_y_sum = it["cy"]
        elif abs(it["cy"] - current_y_sum / len(current_row)) <= row_tolerance:
            current_row.append(it)
            current_y_sum += it["cy"]
        else:
            rows.append({"items": sorted(current_row, key=lambda i: i["cx"]),
                         "y": current_y_sum / len(current_row)})
            current_row = [it]
            current_y_sum = it["cy"]
    if current_row:
        rows.append({"items": sorted(current_row, key=lambda i: i["cx"]),
                     "y": current_y_sum / len(current_row)})

    # 4a. 合并相邻的短文本行（OCR 可能把一个词拆成多行）
    #     用 while + 重扫描避免修改列表时索引失效
    merged = True
    while merged:
        merged = False
        for i in range(len(rows) - 1):
            r1, r2 = rows[i], rows[i + 1]
            if len(r1["items"]) != 1 or len(r2["items"]) != 1:
                continue
            it1, it2 = r1["items"][0], r2["items"][0]
            gap = r2["y"] - r1["y"]
            t1, t2 = it1["text"], it2["text"]
            # 短文本 + 间距小 → 大概率被 OCR 拆行的节标题
            if gap < row_tolerance * 2.5 and len(t1) <= 6 and len(t2) <= 6:
                r1["items"] = [{
                    **it1, "text": t1 + t2,
                    "w": max(it1["w"], it2["w"]),
                    "cx": (it1["cx"] + it2["cx"]) / 2,
                }]
                r1["y"] = (r1["y"] + r2["y"]) / 2
                rows.pop(i + 1)
                merged = True
                break  # 重新扫描

    # 5. 每行分类：header / grid / fv (field-value) / text
    for row in rows:
        n = len(row["items"])
        if n == 0:
            row["row_type"] = "empty"
            continue
        if n == 1:
            it = row["items"][0]
            w = it["w"]
            text = it["text"]
            chars = len(text)
            char_w = w / max(chars, 1) if w > 0 else 0
            # 检测策略：字符宽度大（>14px/字 = 大字号）+ 短文本（2-10字）= 节标题
            is_large_text = char_w > 14
            is_centered = abs(it["cx"] - page_width / 2) < page_width * 0.2
            is_short = 2 <= chars <= 10
            left_align = it["cx"] < page_width * 0.35  # 靠左的标签
            if is_short and (is_large_text or is_centered or left_align):
                row["row_type"] = "header"
            elif chars > 10:
                row["row_type"] = "text"
            else:
                row["row_type"] = "header"  # 短文本默认当作节标题
        elif n == 2:
            # 检查是否是宽标签（可能是拆行的节标题 + 值）
            it0 = row["items"][0]
            if len(it0["text"]) <= 10 and _box_width(it0["box"]) > page_width * 0.2:
                # 宽标签可能本身是节标题
                pass
            row["row_type"] = "fv"
        elif n >= 4:
            row["row_type"] = "grid"
        else:
            row["row_type"] = "fv"

    # 6. 按 header 分段
    sections = []
    current_section = None
    for row in rows:
        if row["row_type"] == "header":
            title = row["items"][0]["text"]
            # 合并连续短标题：如"本人"+"情况"→"本人情况"
            merged_with_prev = False
            if current_section is not None and len(title) <= 4:
                prev_heading = current_section["heading"]
                if len(prev_heading) <= 4 and not current_section["rows"]:
                    current_section["heading"] = prev_heading + title
                    merged_with_prev = True
            if not merged_with_prev:
                if current_section:
                    sections.append(current_section)
                current_section = {"heading": title, "rows": []}
        elif row["row_type"] in ("fv", "grid", "text"):
            if current_section is None:
                current_section = {"heading": "", "rows": []}
            current_section["rows"].append(row)
    if current_section:
        sections.append(current_section)

    return {"page_width": page_width, "rows": rows, "sections": sections}
# ── DeepSeek 字段结构化（简化版：只提取键值对，不判断结构） ──
STRUCTURE_PROMPT = """你是表单信息提取器。下面是一个表单图片经 OCR 识别的文字行。
请提取所有键值对字段。

规则：
1. 字段名用原表单标签，值为对应内容
2. 多人名/多行文本用逗号或分号连接
3. 长文本（如申请理由）完整保留
4. 只输出 JSON 数组，不要任何其他文字

格式：[{"key": "字段名", "value": "字段值"}]

OCR 行：
{lines}
"""


def _parse_flat_fields(content: str) -> list[dict] | None:
    """容错解析 LLM 输出的 [{key, value}] 格式。"""
    if not content:
        return None
    if "```" in content:
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
    content = content.strip()
    try:
        fields = json.loads(content)
        if isinstance(fields, list):
            return fields
    except json.JSONDecodeError:
        pass
    start, end = content.find("["), content.rfind("]")
    if start >= 0 and end > start:
        try:
            fields = json.loads(content[start:end + 1])
            if isinstance(fields, list):
                return fields
        except json.JSONDecodeError:
            pass
    return None


def _build_ocr_text(lines: list[dict]) -> str:
    """OCR 行 → 纯文本（带回退坐标）。"""
    return "\n".join(
        f"({int(r['box'][0][0])},{int(r['box'][0][1])}) {r['text']}" for r in lines)


def _assign_fields_to_sections(
    fields: list[dict], spatial: dict
) -> list[dict]:
    """将平铺字段按空间顺序分配到各个 section。"""
    sections = []
    field_idx = 0

    for sec in spatial["sections"]:
        heading = sec.get("heading", "").strip()
        sec_fields = []
        sec_rows = []
        consecutive_grid_rows = []

        for row in sec["rows"]:
            rtype = row["row_type"]
            texts = [it["text"] for it in row["items"]]

            if rtype == "grid":
                consecutive_grid_rows.append(texts)
            else:
                # 提交之前的 grid 行（可能是多列表格）
                if consecutive_grid_rows:
                    # 检查是否是表格（有标题行模式）
                    sec_rows.extend(consecutive_grid_rows)
                    consecutive_grid_rows = []

                # 键值对：从 LLM 字段中匹配
                for text in texts:
                    matched = False
                    for f in fields[field_idx:]:
                        fk = str(f.get("key", "")).strip()
                        fv = str(f.get("value", "")).strip()
                        if fk and (fk in text or text in fk or fk == text):
                            sec_fields.append({"key": fk, "value": fv})
                            field_idx = fields.index(f) + 1
                            matched = True
                            break
                    if not matched and len(texts) >= 2:
                        # 回退：直接使用 OCR 文本
                        pass

        # 处理剩余的 grid 行
        if consecutive_grid_rows:
            sec_rows.extend(consecutive_grid_rows)

        sections.append({
            "heading": heading,
            "fields": sec_fields,
            "rows": sec_rows,
        })

    return sections


def structure_sections(
    lines: list[dict], llm_client,
) -> tuple[list[dict], dict | None]:
    """OCR → 空间聚类(定结构) + LLM(填值) → 分层数据。

    Returns: (flat_fields, sections_data)
    """
    spatial = spatial_cluster(lines)
    ocr_text = _build_ocr_text(lines)
    prompt = STRUCTURE_PROMPT.replace("{lines}", ocr_text)

    last_err = ""
    flat_fields = []
    for attempt in range(3):
        resp = llm_client.chat([{
            "role": "user",
            "content": prompt,
        }], temperature=0.1, reasoning=False)
        content = (resp.get("content") or "").strip()
        parsed = _parse_flat_fields(content)
        if parsed is not None:
            flat_fields = [{"key": str(f.get("key", "")).strip(),
                            "value": str(f.get("value", "")).strip()} for f in parsed]
            break
        last_err = content[:200]
        prompt = (STRUCTURE_PROMPT.replace("{lines}", ocr_text)
                  + "\n\n严格只输出 JSON 数组 [{key, value}]，不要任何解释。")
    else:
        raise ValueError(f"LLM 输出不是合法 JSON: {last_err}")

    # 空间结构 → sections（含字段分配）
    sections = _assign_fields_to_sections(flat_fields, spatial)
    sections_data = {"title": flat_fields[0]["value"] if flat_fields and flat_fields[0].get("key") == "title" else "",
                     "sections": sections}

    return flat_fields, sections_data


# ── Word 生成 ────────────────────────────────────────────
def generate_docx(
    sections_data: dict | None,
    flat_fields: list[dict],
    out_path: str | Path,
    title: str = "扫描表单提取",
) -> Path:
    """分层结构 + 平铺字段 → 多布局 .docx。"""
    from docx import Document
    from docx.shared import Pt, Inches, Cm, RGBColor
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn

    out_path = Path(out_path)
    doc = Document()

    # ── 全局默认字体 ──
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Times New Roman"
    font.size = Pt(11)
    font.color.rgb = RGBColor(0, 0, 0)
    # 东亚字体设为宋体
    rpr = style.element.get_or_add_rPr()
    rFonts = rpr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), "宋体")

    # ── 辅助函数 ──
    def _force_black_heading(para):
        """强制标题颜色为黑色（XML 层面，确保覆盖主题色）。"""
        for run in para.runs:
            rPr = run._r.get_or_add_rPr()
            color = rPr.find(qn("w:color"))
            if color is None:
                color = rPr.makeelement(qn("w:color"), {qn("w:val"): "000000"})
                rPr.append(color)
            else:
                color.set(qn("w:val"), "000000")

    def _set_cell_font(cell, bold=False):
        """设置单元格默认字体。"""
        for p in cell.paragraphs:
            for run in p.runs:
                run.font.name = "Times New Roman"
                run.font.size = Pt(10.5)
                run.font.color.rgb = RGBColor(0, 0, 0)
                if bold:
                    run.bold = True
                rpr = run._r.get_or_add_rPr()
                rFonts2 = rpr.find(qn("w:rFonts"))
                if rFonts2 is None:
                    rFonts2 = rpr.makeelement(qn("w:rFonts"), {})
                    rpr.insert(0, rFonts2)
                rFonts2.set(qn("w:eastAsia"), "宋体")

    # 标题（强制黑色）
    h = doc.add_heading(title, level=1)
    h.alignment = 1
    _force_black_heading(h)

    page_w = Cm(16)  # 表格统一宽度

    if sections_data and sections_data.get("sections"):
        for sec in sections_data["sections"]:
            heading = sec.get("heading", "").strip()
            has_fields = bool(sec.get("fields"))
            has_rows = bool(sec.get("rows"))

            if heading and heading != title:  # 跳过与文档标题重复的节标题
                sh = doc.add_heading(heading, level=2)
                _force_black_heading(sh)

            if has_fields:
                t = doc.add_table(rows=0, cols=2)
                t.style = "Table Grid"
                t.alignment = WD_TABLE_ALIGNMENT.CENTER
                t.autofit = False
                # 设置列宽：标签列 35%，值列 65%
                for row_obj in t.rows:
                    row_obj.cells[0].width = int(page_w * 0.35)
                    row_obj.cells[1].width = int(page_w * 0.65)
                for f in sec["fields"]:
                    k = str(f.get("key", "")).strip()
                    v = str(f.get("value", "")).strip()
                    row = t.add_row()
                    kc, vc = row.cells
                    kc.width = int(page_w * 0.35)
                    vc.width = int(page_w * 0.65)
                    # 标签
                    kp = kc.paragraphs[0]
                    if k:
                        kr = kp.add_run(k)
                        kr.bold = True
                        kp.add_run("：")
                    # 值（空值也保留空 Run 避免残留段落标记）
                    vp = vc.paragraphs[0]
                    if v:
                        vp.add_run(v)
                    _set_cell_font(kc, bold=bool(k))
                    _set_cell_font(vc)
                doc.add_paragraph()

            if has_rows:
                row_list = sec["rows"]
                if row_list:
                    ncols = len(row_list[0])
                    t = doc.add_table(rows=len(row_list), cols=ncols)
                    t.style = "Table Grid"
                    t.alignment = WD_TABLE_ALIGNMENT.CENTER
                    t.autofit = False
                    col_w = int(page_w / ncols)
                    for ri, row_data in enumerate(row_list):
                        for ci, cell_text in enumerate(row_data):
                            cell = t.cell(ri, ci)
                            cell.width = col_w
                            cp = cell.paragraphs[0]
                            if cell_text:
                                cp.add_run(str(cell_text))
                            _set_cell_font(cell, bold=(ri == 0))
                    doc.add_paragraph()
    else:
        # 回退：旧版两列表格
        table = doc.add_table(rows=0, cols=2)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        label_w = int(page_w * 0.35)
        val_w = int(page_w * 0.65)
        for f in flat_fields:
            k = f.get("key", "").strip()
            v = f.get("value", "").strip()
            if k == "title":
                continue  # 跳过 title（已作为文档标题）
            row = table.add_row()
            kc, vc = row.cells
            kc.width = label_w
            vc.width = val_w
            kp = kc.paragraphs[0]
            if k:
                kr = kp.add_run(k)
                kr.bold = True
                kp.add_run("：")
            vp = vc.paragraphs[0]
            if v:
                vp.add_run(v)
            _set_cell_font(kc, bold=bool(k))
            _set_cell_font(vc)

    doc.save(str(out_path))
    return out_path


# ── 便捷入口 ─────────────────────────────────────────────
def scan_form(img_path: str | Path, llm_client, title: str | None = None,
              config: dict | None = None) -> dict:
    """完整流程：OCR → 空间聚类 → LLM 结构化 → 返回字段。

    config: §20 P2 capability 配置（ocr_provider 选择）；None → env/默认链。
    """
    t0 = time.time()
    lines = predict_ocr(img_path, config=config)  # provider seam：模型未就位抛 RuntimeError（原 OcrV6 语义）
    ocr_time = time.time() - t0
    flat_fields, sections_data = structure_sections(lines, llm_client)
    extracted_title = sections_data.get("title", "").strip() if sections_data else None
    if title is None:
        title = extracted_title or "扫描表单提取"
    return {
        "success": True,
        "title": title,
        "fields": flat_fields,
        "sections": sections_data,
        "raw_lines": [{"text": r["text"], "box": r["box"]} for r in lines],
        "ocr_time_s": round(ocr_time, 1),
    }


if __name__ == "__main__":
    # 自测：仅 OCR（不调 LLM）
    import sys
    ocr = OcrV6()
    res = ocr.predict(sys.argv[1] if len(sys.argv) > 1
                      else r"<workdir>\scripts\apply_form_p0.png")
    print(f"识别 {len(res)} 行")
    for r in res:
        print(f"  ({int(r['box'][0][0])},{int(r['box'][0][1])}) {r['text']}")
