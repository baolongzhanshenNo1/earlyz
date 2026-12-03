"""错误三分系统（架构文档 §20 P1——C4 系统化；源自 dsh caller/operational/invariant）。

单一真相源：Splash 检查器与执行器（agent_loop）共用同一分类器（§20 约束）——

- **caller**：调用方传参问题（ValueError/TypeError/KeyError/IndexError/JSON 解析失败）
  → 工具返回 error dict 喂回 LLM，让模型修正参数后重试；任务不终止；
- **operational**：环境瞬态（IO/网络/文件锁/磁盘/超时/连接错误）
  → 喂回 LLM 作为 tool 错误（带「可稍后重试」提示）；任务继续；
- **invariant**：内核不变量破坏/代码缺陷（RuntimeError/AssertionError/未知异常）
  → 重试无用，立即终止并如实告知，绝不静默吞任务。

引擎侧分类证据（§22.3 classification 三分 engine_bug/template_mismatch/user_doc）
是**诊断包语义**；本模块是**运行时行为**——两者互补（运行时 invariant 往往对应
文档侧 engine_bug，由诊断包 explain 再归类）。
"""
from __future__ import annotations

import json


def classify_tool_error(e: BaseException) -> str:
    """异常 → 错误三分（caller/operational/invariant）。"""
    if isinstance(e, (OSError, TimeoutError, ConnectionError)):
        return "operational"
    if isinstance(e, (TypeError, KeyError, IndexError)):
        # 调用方传参（类型/键/索引错误）——喂回 LLM 修正参数；ValueError 语义含
        # 内核解析失败（bad xml 等）→ 保守归 invariant（与既有测试/行为一致）
        return "caller"
    return "invariant"


def feed_back_message(cls: str, e: BaseException) -> dict:
    """按分类构造喂回 LLM 的 tool 错误消息（llm 可见的应对规则）。"""
    if cls == "operational":
        return {
            "error": f"系统提示：{e}（临时性环境错误，可稍后重试；若重复出现请停止并告知用户）",
            "error_class": "operational",
        }
    if cls == "caller":
        return {
            "error": f"系统提示：{e}（参数问题——请检查调用参数后修正重试）",
            "error_class": "caller",
        }
    return {"error": f"系统异常：{e}", "error_class": "invariant"}


def prompt_rules() -> str:
    """系统提示中的应对规则段（模型可见⟺行为一致）。"""
    return (
        "【工具错误应对】工具执行可能返回 error 字段："
        "error_class=caller 表示参数问题（检查参数重新调用）；"
        "error_class=operational 表示临时环境错误（可稍后重试）；"
        "error_class=invariant 表示内核异常（不要再重试，如实告知用户）。"
    )
