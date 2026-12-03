"""所有配置入口、旧格式擦除、refresh token 分流和异常反馈的追加回归。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
import config_store
import secure_storage

FIXTURE = "fixture-byok-roundtrip-7890"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    monkeypatch.setattr(secure_storage, "_stores", {})
    return tmp_path


def test_generic_settings_cannot_bypass_dpapi(isolated_store):
    revision = config_store.save_settings("llm", {"api_key": FIXTURE, "model": "fixture-model"})
    assert config_store.get_revision() == revision
    assert FIXTURE not in config_store.CONFIG_PATH.read_text(encoding="utf-8")
    assert config_store.get_settings("llm")["api_key"] == FIXTURE
    assert config_store.load_raw()["api_key"] == FIXTURE
    assert FIXTURE not in json.dumps(config_store.describe_settings("llm"))
    assert config_store.describe_settings("llm")["api_key"]["value"] == "****7890"


def test_revision_conflict_does_not_change_ciphertext(isolated_store):
    revision = config_store.save_settings("llm", {"api_key": FIXTURE})
    key_path = isolated_store / ".secure" / "llm_api_key.dat"
    before = key_path.read_bytes()
    with pytest.raises(config_store.SettingsConflictError):
        config_store.save_settings("llm", {"api_key": "fixture-rejected"}, revision=revision - 1)
    assert key_path.read_bytes() == before
    assert config_store.load_raw()["api_key"] == FIXTURE
    assert config_store.get_revision() == revision


def test_legacy_migration_preserves_metadata_and_erases_key(isolated_store):
    config_store.LEGACY_LLM_PATH.write_text(json.dumps({
        "api_key": FIXTURE, "model": "fixture-model", "expert_mode": True,
    }), encoding="utf-8")
    assert config_store.get_settings("llm")["api_key"] == FIXTURE
    assert config_store.get_settings("llm")["model"] == "fixture-model"
    assert "api_key" not in json.loads(config_store.LEGACY_LLM_PATH.read_text(encoding="utf-8"))
    assert FIXTURE not in config_store.CONFIG_PATH.read_text(encoding="utf-8")
    config_store.save_config({"api_key": ""})
    assert not (isolated_store / ".secure" / "llm_api_key.dat").exists()
    assert config_store.load_raw().get("api_key", "") == ""
    assert config_store.get_active_config()["source_key"] == "none"
    assert config_store.get_settings("llm")["model"] == "fixture-model"


def test_clear_before_first_read_does_not_resurrect_legacy_key(isolated_store):
    config_store.LEGACY_LLM_PATH.write_text(json.dumps({
        "api_key": FIXTURE, "model": "fixture-old-model",
    }), encoding="utf-8")
    config_store.save_config({"api_key": ""})
    assert config_store.get_active_config()["api_key"] == ""
    assert "api_key" not in json.loads(config_store.LEGACY_LLM_PATH.read_text(encoding="utf-8"))
    assert config_store.get_settings("llm")["model"] == "fixture-old-model"


def test_existing_ciphertext_erases_both_stale_plaintext_copies(isolated_store):
    config_store.save_config({"api_key": FIXTURE})
    config_store.CONFIG_PATH.write_text(json.dumps({
        "revision": 2, "namespaces": {"llm": {"api_key": "fixture-stale", "model": "fixture-model"}},
    }), encoding="utf-8")
    config_store.LEGACY_LLM_PATH.write_text(json.dumps({"api_key": "fixture-stale"}), encoding="utf-8")
    assert config_store.load_raw()["api_key"] == FIXTURE
    assert "api_key" not in json.loads(config_store.CONFIG_PATH.read_text(encoding="utf-8"))["namespaces"]["llm"]
    assert "api_key" not in json.loads(config_store.LEGACY_LLM_PATH.read_text(encoding="utf-8"))


def test_empty_ciphertext_does_not_fall_back_to_plaintext(isolated_store):
    config_store.CONFIG_PATH.write_text(json.dumps({
        "revision": 1, "namespaces": {"llm": {"api_key": FIXTURE}},
    }), encoding="utf-8")
    key_path = isolated_store / ".secure" / "llm_api_key.dat"
    key_path.parent.mkdir()
    key_path.write_bytes(b"")
    with pytest.raises(secure_storage.SecureStorageError):
        config_store.get_active_config()
    assert key_path.exists() and key_path.read_bytes() == b""
    assert json.loads(config_store.CONFIG_PATH.read_text(encoding="utf-8"))["namespaces"]["llm"]["api_key"] == FIXTURE


def test_rust_settings_and_template_fallback_share_secure_store():
    source = (ROOT / "earlyz-app/src-tauri/src/lib.rs").read_text(encoding="utf-8")
    for name in ("set_local_setting", "get_local_setting"):
        body = source.split("fn " + name + "(", 1)[1].split("#[tauri::command]", 1)[0]
        assert "secure_storage::is_sensitive_key(&key)" in body
    body = source.split("fn sync_templates(", 1)[1].split("fn spawn_python(", 1)[0]
    assert '.get_secure("auth_token")' in body
    assert '"SELECT value FROM local_state' not in body
