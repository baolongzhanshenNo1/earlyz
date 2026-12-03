"""P2 capability seam：验证器 provider 化测试（resolve 链/注册表/降级）。"""

import pytest


pytestmark = pytest.mark.com


def test_provider_registry_has_three_defaults():
    from earlyz.validation.providers import list_providers
    assert {"word_com", "libreoffice", "ooxml_static"} <= set(list_providers())


def test_resolve_explicit_config(monkeypatch):
    from earlyz.validation.providers import resolve_provider
    monkeypatch.delenv("EARLYZ_RENDER_PROVIDER", raising=False)
    # 显式指定 ooxml_static（CI 场景）
    assert resolve_provider("ooxml_static") == "ooxml_static"
    # none/off → 关闭渲染
    assert resolve_provider("none") == "none"
    assert resolve_provider("off") == "none"


def test_resolve_provider_chain_from_config(monkeypatch):
    from earlyz.validation.providers import resolve_provider
    # 配置（config 优先于 env；env 提供 EARLYZ_RENDER_PROVIDER）
    monkeypatch.setenv("EARLYZ_RENDER_PROVIDER", "ooxml_static")
    assert resolve_provider("word_preferred") == "ooxml_static"


def test_resolve_unavailable_provider_falls_to_none(monkeypatch):
    from earlyz.validation import providers
    from earlyz.validation.providers import resolve_provider
    providers._RENDER_PROVIDERS["word_com"]["available"] = lambda: (False, "no word")
    providers._RENDER_PROVIDERS["officecli"]["available"] = lambda: (False, "no officecli")
    providers._RENDER_PROVIDERS["libreoffice"]["available"] = lambda: (False, "no lo")
    # word_com/officecli 均不可用 → 降级 ooxml_static（总可用）
    assert resolve_provider("word_preferred") == "ooxml_static"


def test_default_chain_prefers_officecli_over_libreoffice(monkeypatch):
    """2026-09-23 渲染链切换：LO 双栏失真移出默认链；officecli 为默认兜底渲染。"""
    from earlyz.validation import providers
    from earlyz.validation.providers import resolve_provider
    providers._RENDER_PROVIDERS["word_com"]["available"] = lambda: (False, "no word")
    providers._RENDER_PROVIDERS["officecli"]["available"] = lambda: (True, "")
    providers._RENDER_PROVIDERS["libreoffice"]["available"] = lambda: (True, "lo ok")
    assert resolve_provider("word_preferred") == "officecli"


def test_render_with_provider_static():
    from earlyz.validation.providers import render_with_provider
    import tempfile
    from pathlib import Path
    # 静态 provider 不依赖环境（count_doc_pages 对不存在文件返回 0 也不抛）
    with tempfile.TemporaryDirectory() as td:
        fake = Path(td) / "fake.docx"
        fake.write_bytes(b"not a real docx")
        r = render_with_provider("ooxml_static", str(fake))
        assert r.renderer == "ooxml_static"
        assert r.pages >= 0


def test_render_with_provider_unregistered_raises():
    from earlyz.validation.providers import render_with_provider
    with pytest.raises(RuntimeError):
        render_with_provider("nope", "x.docx")
