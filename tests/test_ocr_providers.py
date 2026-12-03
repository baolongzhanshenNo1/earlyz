"""P2 capability seam：OCR provider 化测试（注册表/resolve 链/降级/便捷入口）。"""

import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import ocr_providers
from ocr_providers import (list_ocr_providers, predict_ocr,
                           predict_with_provider, resolve_ocr_provider)


@pytest.fixture
def ppocr_ready(monkeypatch):
    """ppocr_v6 视为可用（resolve 逻辑测试不依赖本机模型文件）。"""
    monkeypatch.setitem(ocr_providers._OCR_PROVIDERS["ppocr_v6"], "available",
                        lambda: (True, ""))


def test_provider_registry_has_ppocr_v6():
    assert "ppocr_v6" in list_ocr_providers()


def test_resolve_default(ppocr_ready, monkeypatch):
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    assert resolve_ocr_provider() == "ppocr_v6"


def test_resolve_none_and_off(monkeypatch):
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    assert resolve_ocr_provider("none") == "none"
    assert resolve_ocr_provider("off") == "none"
    # config 显式 none 也生效（不因 preference 兜底）
    assert resolve_ocr_provider("ppocr_v6", config={"ocr_provider": "none"}) == "none"


def test_resolve_config_overrides_env(ppocr_ready, monkeypatch):
    # env 提供 EARLYZ_OCR_PROVIDER 时默认偏好被覆盖
    monkeypatch.setenv("EARLYZ_OCR_PROVIDER", "ppocr_v6")
    assert resolve_ocr_provider("ppocr_v6") == "ppocr_v6"
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    # config（显式）优先于 env
    monkeypatch.setenv("EARLYZ_OCR_PROVIDER", "ppocr_v6")
    assert resolve_ocr_provider(config={"ocr_provider": "none"}) == "none"
    assert resolve_ocr_provider(config={"ocr_provider": "ppocr_v6"}) == "ppocr_v6"


def test_resolve_unavailable_falls_to_none(monkeypatch):
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    monkeypatch.setitem(ocr_providers._OCR_PROVIDERS["ppocr_v6"], "available",
                        lambda: (False, "no models"))
    # 唯一本地引擎不可用 → none（fail-closed，不静默换引擎）
    assert resolve_ocr_provider() == "none"
    assert resolve_ocr_provider("ppocr_v6") == "none"


def test_predict_with_provider_unregistered_raises():
    with pytest.raises(RuntimeError):
        predict_with_provider("nope", "x.png")


def test_predict_with_provider_none_raises_with_reason(monkeypatch):
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    monkeypatch.setitem(ocr_providers._OCR_PROVIDERS["ppocr_v6"], "available",
                        lambda: (False, "OCR 模型未就位，缺少: ppocrv6_dict.json"))
    with pytest.raises(RuntimeError, match="模型未就位"):
        predict_with_provider("none", "x.png")


def test_predict_ocr_custom_provider():
    calls = []

    def fake_available():
        return True, ""

    def fake_predict(img_path):
        calls.append(str(img_path))
        return [{"text": "张三", "box": [[0, 0], [1, 0], [1, 1], [0, 1]]}]

    ocr_providers.register_ocr_provider("fake_ocr", fake_available, fake_predict)
    try:
        lines = predict_ocr("申请表.png", provider="fake_ocr")
        assert calls == ["申请表.png"]
        assert lines[0]["text"] == "张三"
    finally:
        ocr_providers._OCR_PROVIDERS.pop("fake_ocr", None)


def test_predict_ocr_none_raises(monkeypatch):
    monkeypatch.delenv("EARLYZ_OCR_PROVIDER", raising=False)
    monkeypatch.setitem(ocr_providers._OCR_PROVIDERS["ppocr_v6"], "available",
                        lambda: (False, "no models"))
    with pytest.raises(RuntimeError):
        predict_ocr("x.png")
