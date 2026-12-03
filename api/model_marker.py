"""模型名里的「上下文标记」（cc-switch / Claude Code 约定）。

``deepseek-flash[1M]`` 的含义是：模型**还是** ``deepseek-flash``，只是把这把调用的
上下文窗口改成 1M——不是另一个模型，也不能把 ``[1M]`` 当模型名发给供应商
（DeepSeek 等端点会直接拒绝这种名字）。

因此全流程统一规则：
- **存储与显示**只留基础模型名；上下文窗口另行存 ``model_windows``；
- 导入 / 跟随时把标记解析成窗口值，列表按基础名去重（``a[1M]`` 与 ``a`` 是同一个模型）；
- 发请求前再兜底剥一次（防旧数据）。
"""

import re

#: 只认「尺寸型」标记：``[1M]`` / ``[200k]`` / ``[128000]``；其它方括号（如 ``[beta]``）不动
_MARKER_RE = re.compile(r"\[\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*\]\s*$")
#: 任意尾部方括号（仅用于「发给供应商前」的兜底剥离，与窗口解析无关）
_ANY_BRACKET_RE = re.compile(r"\s*\[[^\]]*\]\s*$")


def split_model_marker(name: str) -> tuple[str, int | None]:
    """``deepseek-flash[1M]`` → ``("deepseek-flash", 1000000)``；无标记 → ``(原名, None)``。"""
    raw = (name or "").strip()
    m = _MARKER_RE.search(raw)
    if not m:
        return raw, None
    base = raw[: m.start()].strip()
    if not base:  # 整个名字就是个标记 → 不当模型名处理
        return raw, None
    num = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "k":
        num *= 1000
    elif unit == "m":
        num *= 1000000
    return base, int(num)


def strip_any_marker(name: str) -> str:
    """兜底剥离：任何尾部方括号（发请求前用，避免把显示标记丢给供应商）。"""
    return _ANY_BRACKET_RE.sub("", (name or "").strip()).strip()


def normalize_models(models) -> tuple[list[str], dict]:
    """模型列表归一：剥标记 + 按基础名去重（保序），窗口取「出现过的最宽值」。

    Returns:
        (基础模型名列表, {基础名: 窗口值})——没有窗口信息的模型不进第二个字典。
    """
    out: list[str] = []
    windows: dict[str, int] = {}
    for item in models or []:
        base, win = split_model_marker(str(item or ""))
        if not base:
            continue
        if base not in out:
            out.append(base)
        if win:
            cur = windows.get(base)
            if cur is None or win > cur:
                windows[base] = win
    return out, windows
