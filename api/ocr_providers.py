"""OCR provider 化（架构文档 §20 P2——Capability seam 铺开）。

配置化而非 if-else：OCR 能力注册表（ppocr_v6 本地 ONNX；未来 rapidocr/云 OCR 只需注册），
SaaS 化前置（CI/服务器用轻量或云端，桌面用本地 PP-OCRv6；环境不适合时自动降级）。

- register_ocr_provider：provider 注册（名称 → available/predict 工厂）
- resolve_ocr_provider：按 preference + 配置选择（config.ocr_provider > EARLYZ_OCR_PROVIDER）
- predict_with_provider：执行 OCR（provider 名非法/不可用时抛 RuntimeError）
- predict_ocr：便捷入口（自动 resolve，none 时抛带原因的 RuntimeError）

行为兼容：现有 ppocr_v6 语义不变——resolve 默认 ppocr_v6，不可用返回 "none"。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable

# name → {"available": () -> (bool, reason), "predict": (img_path) -> list[dict]}
_OCR_PROVIDERS: dict[str, dict] = {}


def register_ocr_provider(name: str,
                          available_fn: Callable[[], tuple[bool, str]],
                          predict_fn: Callable) -> None:
    """注册 OCR provider（能力 seam——新增 OCR 引擎只需注册）。"""
    _OCR_PROVIDERS[name] = {"available": available_fn, "predict": predict_fn}


def list_ocr_providers() -> list[str]:
    return list(_OCR_PROVIDERS)


def _config_value(config: dict | None) -> str | None:
    """配置真相：显式 config > 环境变量 > None（默认 ppocr_v6 语义）。"""
    if config:
        v = config.get("ocr_provider")
        if v:
            return str(v)
    return os.environ.get("EARLYZ_OCR_PROVIDER") or None


def resolve_ocr_provider(preference: str = "ppocr_v6",
                         config: dict | None = None) -> str:
    """按 preference + 配置解析 provider（返回实际可用 provider 名或 "none"）。

    - 显式配置（config.ocr_provider / EARLYZ_OCR_PROVIDER）优先：
      指定的 provider 不可用 → "none"（fail-closed，不静默换引擎）；
    - 默认链：ppocr_v6（未来本地引擎增多时按可用性降级）。
    """
    pref = _config_value(config) or (preference or "ppocr_v6")
    if pref in ("none", "off"):
        return "none"
    chain = ["ppocr_v6"]
    if pref not in ("preferred", "auto", ""):
        chain = [pref]
    for name in chain:
        if name in _OCR_PROVIDERS:
            ok, _reason = _OCR_PROVIDERS[name]["available"]()
            if ok:
                return name
    return "none"


def _none_reason() -> str:
    """resolve 为 none 时的原因（供上层错误消息——模型未就位等）。"""
    for name in ("ppocr_v6",):
        entry = _OCR_PROVIDERS.get(name)
        if entry:
            ok, reason = entry["available"]()
            if not ok and reason:
                return reason
    return "OCR 引擎不可用（未注册 provider）"


def predict_with_provider(provider: str, img_path: str | Path) -> list[dict]:
    """执行 OCR；provider 名非法/不可用时抛 RuntimeError（上层按 fatal 处理）。"""
    if provider == "none":
        raise RuntimeError(_none_reason())
    entry = _OCR_PROVIDERS.get(provider)
    if entry is None:
        raise RuntimeError(f"ocr provider not registered: {provider}")
    return entry["predict"](img_path)


def predict_ocr(img_path: str | Path, provider: str | None = None,
                config: dict | None = None) -> list[dict]:
    """便捷入口：自动 resolve + 执行（provider=None → 默认链）。"""
    name = provider or resolve_ocr_provider(config=config)
    if name == "none":
        raise RuntimeError(_none_reason())
    return predict_with_provider(name, img_path)


# ── 默认 provider 注册（延迟导入避免 import 环）──────────────────

_PPOCR_SESSION = None          # OcrV6 会话缓存（140MB 模型只加载一次）
_SESSION_LOCK = threading.Lock()


def _ppocr_available() -> tuple[bool, str]:
    from scan_form import model_dir, missing_models, models_ready
    if models_ready():
        return True, ""
    return False, f"OCR 模型未就位，缺少: {missing_models()}（目录 {model_dir()}）"


def _ppocr_predict(img_path: str | Path) -> list[dict]:
    """PP-OCRv6 ONNX 推理（会话缓存；构造失败不缓存，允许重试）。"""
    global _PPOCR_SESSION
    if _PPOCR_SESSION is None:
        with _SESSION_LOCK:
            if _PPOCR_SESSION is None:
                from scan_form import OcrV6
                _PPOCR_SESSION = OcrV6()
    return _PPOCR_SESSION.predict(img_path)


register_ocr_provider("ppocr_v6", _ppocr_available, _ppocr_predict)
