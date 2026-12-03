"""P2 配置系统升级：namespace 注册表（三层解析/leaf diff/revision 冲突/last-good/兼容层）。"""

import json
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store
from config_store import (SettingsConflictError, describe_settings, get_revision,
                          get_settings, list_namespaces, register_namespace,
                          save_settings)


pytestmark = pytest.mark.com


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    """隔离磁盘路径 + 重置 last-good 缓存。"""
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    yield tmp_path


def test_default_namespaces_registered():
    assert {"llm", "capability"} <= set(list_namespaces())


def test_get_settings_returns_schema_defaults():
    s = get_settings("capability")
    assert s["render_provider"] is None
    assert s["ocr_provider"] is None
    # llm 默认（provider 继承 DEFAULT_PROVIDER_ID）
    assert "provider" in get_settings("llm")


def test_save_settings_leaf_diff_keeps_other_namespace():
    save_settings("capability", {"render_provider": "ooxml_static"})
    save_settings("llm", {"provider": "deepseek"})
    s = get_settings("capability")
    assert s["render_provider"] == "ooxml_static"
    assert s["ocr_provider"] is None  # 异组写入不影响 capability 未 patch 字段


def test_save_settings_whitelist_unknown_field_dropped():
    r = save_settings("capability", {"render_provider": "none", "bogus": "x"})
    assert isinstance(r, int)
    assert "bogus" not in get_settings("capability")


def test_revision_tracks_and_conflict_detected():
    r0 = get_revision()
    r1 = save_settings("capability", {"render_provider": "word_com"})
    assert r1 == r0 + 1
    r2 = save_settings("capability", {"ocr_provider": "ppocr_v6"})
    assert r2 == r1 + 1
    # 显式传入过期 revision → 冲突
    with pytest.raises(SettingsConflictError, match="revision mismatch"):
        save_settings("capability", {"render_provider": "libreoffice"}, revision=r1)


def test_revision_explicit_when_matching():
    cur = get_revision()
    nxt = save_settings("capability", {"render_provider": "word_com"}, revision=cur)
    assert nxt == cur + 1


def test_legacy_llm_file_read_compat(tmp_path):
    """旧 llm_config.json 无人管时仍可读（兼容用户已有配置）。"""
    (tmp_path / "llm_config.json").write_text(
        json.dumps({"provider": "deepseek", "api_key": "fixture-legacy"}), encoding="utf-8"
    )
    raw = config_store.load_raw()
    assert raw.get("api_key") == "fixture-legacy"
    active = config_store.get_active_config()
    assert active["api_key"] == "fixture-legacy"
    assert active["source_key"] == "config"


def test_legacy_llm_file_takes_backseat_after_settings_write(tmp_path):
    """写 settings.json 后以 settings.json 为准（旧文件不再生效）。"""
    (tmp_path / "llm_config.json").write_text(
        json.dumps({"api_key": "fixture-old"}), encoding="utf-8"
    )
    config_store.save_config({"api_key": "fixture-new"})
    assert config_store.load_raw().get("api_key") == "fixture-new"
    assert config_store.get_active_config()["source_key"] == "config"
    # 旧文件仅移除凭据，防止 clear 后旧 key 复活。
    assert "api_key" not in json.loads((tmp_path / "llm_config.json").read_text(encoding="utf-8"))


def test_save_config_whitelist():
    clean = config_store.save_config({"provider": "deepseek", "api_key": "fixture-x",
                                      "server_path": "C:\\evil"})
    assert "server_path" not in clean
    assert clean["api_key"] == "fixture-x"


def test_public_config_and_expert_mode():
    config_store.save_config({"api_key": "fixture-1234567890", "expert_mode": True})
    pub = config_store.public_config()
    assert pub["has_key"] is True
    assert pub["key_hint"] == "****7890"
    assert pub["expert_mode"] is True


def test_describe_settings_layers():
    save_settings("capability", {"render_provider": "ooxml_static"})
    d = describe_settings("capability")
    assert d["render_provider"]["layer"] == "user"
    assert d["render_provider"]["value"] == "ooxml_static"
    assert d["ocr_provider"]["layer"] == "default"
    assert d["ocr_provider"]["value"] is None


def test_last_good_on_corrupt_file(tmp_path):
    """热重载 last-good：读盘损坏返回上次成功视图，不丢配置。"""
    save_settings("capability", {"render_provider": "word_com"})
    (tmp_path / "settings.json").write_text("{corrupt", encoding="utf-8")
    s = get_settings("capability")
    assert s["render_provider"] == "word_com"  # 缓存兜底


def test_custom_namespace_registration():
    register_namespace("test_ns", {"flag": {"default": False}})
    try:
        assert get_settings("test_ns")["flag"] is False
        save_settings("test_ns", {"flag": True, "extra": 1})  # 已注册 schema → 白名单
        assert "extra" not in get_settings("test_ns")
    finally:
        config_store._NAMESPACES.pop("test_ns", None)
