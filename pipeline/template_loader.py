"""
TemplateLoader — YAML 模板 → _spec_rules 转换器

读取 earlyz/templates/ 下的 YAML 模板，转换为 EarlyZAgent
reconciler 消费的 _spec_rules dict。

映射规则：
  YAML fonts.* → _spec_rules h1/h2/body/header_format/footer_format
  YAML page.*  → _spec_rules page (cm → twips, A4 → EMU)
  YAML sections.* → 暂不映射（Step 2）
"""

import os
from pathlib import Path
from typing import Dict, Any, List, Optional

# A4 纸张尺寸 (EMU)
_PAGE_SIZES = {
    "A4": {"width": 11906, "height": 16838},
    "A3": {"width": 16838, "height": 23814},
    "letter": {"width": 12240, "height": 15840},
}

# cm → twips 转换系数 (1 cm = 567 twips)
_CM_TO_TWIPS = 567


def list_templates() -> List[Dict[str, str]]:
    """列出 templates/ 目录下所有可用模板。

    Returns:
        [{"name": "毕业论文标准模板", "file": "thesis.yaml",
          "description": "适用于本科/硕士/博士毕业论文..."}, ...]
    """
    templates_dir = _get_templates_dir()
    if not templates_dir or not templates_dir.exists():
        return []

    result = []
    for f in sorted(templates_dir.glob("*.yaml")):
        try:
            data = _read_yaml(f)
            result.append({
                "name": data.get("name", f.stem),
                "file": f.name,
                "description": data.get("description", ""),
            })
        except Exception:
            result.append({
                "name": f.stem,
                "file": f.name,
                "description": "",
            })
    return result


def load_template(template_name: str) -> Dict[str, Any]:
    """加载 YAML 模板并转换为 _spec_rules。

    Args:
        template_name: 模板文件名（不含扩展名），如 "thesis"、"paper"。
                       如果传入完整路径，则直接加载该文件。

    Returns:
        _spec_rules dict，可直接传入 EarlyZAgent._spec_rules
    """
    template_path = _resolve_template(template_name)
    if template_path is None:
        raise FileNotFoundError(
            f"模板 '{template_name}' 未找到。"
            f"可用模板: {[t['file'] for t in list_templates()]}"
        )

    yaml_data = _read_yaml(template_path)
    return _convert_to_spec_rules(yaml_data)


def _get_templates_dir() -> Optional[Path]:
    """查找 templates 目录。"""
    # 1. 环境变量
    env_dir = os.environ.get("EARLYZ_TEMPLATES_DIR")
    if env_dir:
        return Path(env_dir)

    # 2. 相对于当前文件的 project root
    current = Path(__file__).resolve().parent.parent  # pipeline/ → earlyz/
    candidate = current / "templates"
    if candidate.exists():
        return candidate

    # 3. 相对于 cwd
    cwd = Path.cwd()
    for anchor in [cwd, cwd / "earlyz", cwd.parent]:
        candidate = anchor / "templates"
        if candidate.exists():
            return candidate

    return None


def _resolve_template(name: str) -> Optional[Path]:
    """解析模板名称为完整路径。"""
    # 如果是绝对路径且存在
    p = Path(name)
    if p.is_absolute() and p.exists():
        return p

    # 尝试加 .yaml 后缀
    templates_dir = _get_templates_dir()
    if templates_dir is None:
        return None

    # 精确匹配文件名
    for ext in (".yaml", ".yml", ""):
        candidate = templates_dir / f"{name}{ext}"
        if candidate.exists():
            return candidate

    return None


# ── YAML 读取（避免 yaml 依赖，手写 parser） ──

def _read_yaml(path: Path) -> Dict[str, Any]:
    """读取简化的 YAML 文件（不支持多行字符串、引用等高级特性）。

    仅支持嵌套 dict 和基本类型 (str, int, float, bool, None)。
    """
    text = path.read_text(encoding="utf-8")
    return _parse_simple_yaml(text)


def _parse_simple_yaml(text: str) -> Dict[str, Any]:
    """简易 YAML parser — 逐行解析缩进层级。"""
    lines = text.split("\n")
    result: Dict[str, Any] = {}
    stack: List[Dict[str, Any]] = [result]
    indent_stack: List[int] = [0]

    for raw_line in lines:
        line = raw_line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue

        stripped = line.lstrip()
        indent = len(line) - len(stripped)

        # 退栈到合适的层级
        while len(indent_stack) > 1 and indent <= indent_stack[-1]:
            stack.pop()
            indent_stack.pop()

        # 检测 key: value
        if ":" in stripped:
            key, _, value = stripped.partition(":")
            key = key.strip()
            value = value.strip()

            if value == "":
                # 嵌套对象开始
                new_dict: Dict[str, Any] = {}
                stack[-1][key] = new_dict
                stack.append(new_dict)
                indent_stack.append(indent)
            elif value.startswith("{") and value.endswith("}"):
                inner_dict = {}
                for pair in _split_csv(value[1:-1].strip()):
                    if ":" in pair:
                        inner_key, inner_value = pair.split(":", 1)
                        inner_dict[inner_key.strip()] = _parse_value(inner_value.strip())
                stack[-1][key] = inner_dict
            else:
                # 叶子节点
                stack[-1][key] = _parse_value(value)

    return result


def _parse_value(s: str) -> Any:
    """解析 YAML 标量值。"""
    s = s.strip().strip('"').strip("'")
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    if s.lower() in ("null", "none", "~"):
        return None
    try:
        if "." in s:
            return float(s)
        return int(s)
    except ValueError:
        return s


def _split_csv(text: str) -> List[str]:
    """简单逗号分隔（不处理引号内逗号）。"""
    return [p.strip() for p in text.split(",") if p.strip()]


# ── 核心转换逻辑 ──

def _convert_to_spec_rules(yaml_data: Dict[str, Any]) -> Dict[str, Any]:
    """将 YAML 数据转换为 _spec_rules dict。"""
    rules: Dict[str, Any] = {}

    # ── 1. 字体映射 ──
    fonts = yaml_data.get("fonts", {})

    # H1: heading
    heading = fonts.get("heading", {})
    if heading:
        h1 = {}
        if "name" in heading:
            h1["font_east"] = heading["name"]
        if "size" in heading:
            h1["font_size_pt"] = float(heading["size"])
        if "bold" in heading:
            h1["bold"] = heading["bold"]
        if "alignment" in heading:
            h1["alignment"] = heading["alignment"]
        if "before_lines" in heading:
            h1["before_lines"] = heading["before_lines"]
        if "after_lines" in heading:
            h1["after_lines"] = heading["after_lines"]
        if h1:
            rules["h1"] = h1

    # H2: abstract_title
    abs_title = fonts.get("abstract_title", {})
    if abs_title:
        h2 = {}
        if "name" in abs_title:
            h2["font_east"] = abs_title["name"]
        if "size" in abs_title:
            h2["font_size_pt"] = float(abs_title["size"])
        if "bold" in abs_title:
            h2["bold"] = abs_title["bold"]
        if "alignment" in abs_title:
            h2["alignment"] = abs_title["alignment"]
        if "before_lines" in abs_title:
            h2["before_lines"] = abs_title["before_lines"]
        if "after_lines" in abs_title:
            h2["after_lines"] = abs_title["after_lines"]
        if h2:
            rules["h2"] = h2

    # 节标题（1.1/1.4.1）：黑体4号加粗
    sub = fonts.get("subheading", {})
    if sub:
        sub_rules = {}
        if "name" in sub:
            sub_rules["font_east"] = sub["name"]
        if "size" in sub:
            sub_rules["font_size_pt"] = float(sub["size"])
        if "bold" in sub:
            sub_rules["bold"] = sub["bold"]
        if sub_rules:
            rules["subheading"] = sub_rules

    # 节二级/三级标题（1.1.1/1.1.1.1）：黑体小4号加粗
    sub2 = fonts.get("subheading2", {})
    if sub2:
        sub2_rules = {}
        if "name" in sub2:
            sub2_rules["font_east"] = sub2["name"]
        if "size" in sub2:
            sub2_rules["font_size_pt"] = float(sub2["size"])
        if "bold" in sub2:
            sub2_rules["bold"] = sub2["bold"]
        if sub2_rules:
            rules["subheading2"] = sub2_rules

    # 款项（（1）/①）：黑体小4号加粗
    item_font = fonts.get("item", {})
    if item_font:
        item_rules = {}
        if "name" in item_font:
            item_rules["font_east"] = item_font["name"]
        if "size" in item_font:
            item_rules["font_size_pt"] = float(item_font["size"])
        if "bold" in item_font:
            item_rules["bold"] = item_font["bold"]
        if item_rules:
            rules["item"] = item_rules

    # 英文摘要标题（ABSTRACT）：Times New Roman 粗体小2
    h1_en = fonts.get("heading_en", {})
    if h1_en:
        en_rules = {}
        if "name" in h1_en:
            en_rules["font_east"] = h1_en["name"]
            en_rules["font_ascii"] = h1_en["name"]
        if "size" in h1_en:
            en_rules["font_size_pt"] = float(h1_en["size"])
        if "bold" in h1_en:
            en_rules["bold"] = h1_en["bold"]
        if "alignment" in h1_en:
            en_rules["alignment"] = h1_en["alignment"]
        if "before_lines" in h1_en:
            en_rules["before_lines"] = h1_en["before_lines"]
        if "after_lines" in h1_en:
            en_rules["after_lines"] = h1_en["after_lines"]
        if en_rules:
            rules["heading_en"] = en_rules

    # 参考文献条目（[N] 顶格）
    ref_font = fonts.get("reference", {})
    if ref_font:
        ref_rules = {}
        if "name" in ref_font:
            ref_rules["font_east"] = ref_font["name"]
        if "size" in ref_font:
            ref_rules["font_size_pt"] = float(ref_font["size"])
        if "alignment" in ref_font:
            ref_rules["alignment"] = ref_font["alignment"]
        if "line" in ref_font:
            ref_rules["line"] = ref_font["line"]
        if "lineRule" in ref_font:
            ref_rules["lineRule"] = ref_font["lineRule"]
        if "before" in ref_font:
            ref_rules["before_twips"] = ref_font["before"]
        if "after" in ref_font:
            ref_rules["after_twips"] = ref_font["after"]
        if "first_line_indent" in ref_font:
            ref_rules["first_line_indent"] = ref_font["first_line_indent"]
        if ref_rules:
            rules["reference"] = ref_rules

    # 表标题（黑体小4粗居中）/ 图标题（宋体小4居中）
    for tt_key, out_key in (("table_title", "table_title"), ("figure_title", "figure_title")):
        tt = fonts.get(tt_key, {})
        if tt:
            tt_rules = {}
            if "name" in tt:
                tt_rules["font_east"] = tt["name"]
            if "size" in tt:
                tt_rules["font_size_pt"] = float(tt["size"])
            if "bold" in tt:
                tt_rules["bold"] = tt["bold"]
            if "alignment" in tt:
                tt_rules["alignment"] = tt["alignment"]
            if "first_line_indent_chars" in tt:
                tt_rules["first_line_indent_chars"] = tt["first_line_indent_chars"]
            if tt_rules:
                rules[out_key] = tt_rules

    # 关键词（中/英文）：run 级前缀+内容格式
    for kw_key in ("keywords_cn", "keywords_en"):
        kw = fonts.get(kw_key, {})
        if kw:
            rules[kw_key] = dict(kw)

    # Body
    body_font = fonts.get("body", {})
    if body_font:
        body = {}
        if "name" in body_font:
            body["font_east"] = body_font["name"]
        if "size" in body_font:
            body["font_size_pt"] = float(body_font["size"])
        if "alignment" in body_font:
            body["alignment"] = body_font["alignment"]
        if "line" in body_font:
            body["line"] = body_font["line"]
        if "lineRule" in body_font:
            body["lineRule"] = body_font["lineRule"]
        if "before" in body_font:
            body["before_twips"] = body_font["before"]
        if "after" in body_font:
            body["after_twips"] = body_font["after"]
        if "first_line_indent_chars" in body_font:
            body["first_line_indent_chars"] = body_font["first_line_indent_chars"]
        if body:
            rules["body"] = body

    # Header / Footer 格式（共享 YAML 里的 header_footer 定义）
    hf = fonts.get("header_footer", {})
    if hf:
        header_fmt = {}
        footer_fmt = {}
        if "name" in hf:
            header_fmt["font_east"] = hf["name"]
            footer_fmt["font_east"] = hf["name"]
        if "size" in hf:
            header_fmt["font_size_pt"] = float(hf["size"])
            footer_fmt["font_size_pt"] = float(hf["size"])
        if header_fmt:
            rules["header_format"] = header_fmt
        if footer_fmt:
            rules["footer_format"] = footer_fmt

    # ── 2. 页面设置映射 ──
    page_info = yaml_data.get("page", {})
    if page_info:
        page_rules = {}

        # 纸张大小
        size_name = page_info.get("size", "A4")
        if size_name in _PAGE_SIZES:
            page_rules.update(_PAGE_SIZES[size_name])

        # 页边距 (cm → twips)
        margins = page_info.get("margins", {})
        for edge in ("top", "bottom", "left", "right"):
            if edge in margins:
                page_rules[edge] = int(float(margins[edge]) * _CM_TO_TWIPS)

        if page_rules:
            rules["page"] = page_rules

    # ── 3. 默认值（确保 reconciler 有兜底） ──
    # 分节符默认
    rules.setdefault("section_break", "nextPage")
    rules.setdefault("even_and_odd_headers", False)

    # 样式 ID 默认值
    rules.setdefault("body_style_id", "a8")
    rules.setdefault("h1_style_id", "1")
    rules.setdefault("h2_style_id", "20")

    # 如果 body 没定义，给兜底
    if "body" not in rules:
        rules["body"] = {"font_east": "宋体", "font_size_pt": 12.0}

    return rules
