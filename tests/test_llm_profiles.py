"""llm v2 多供应商配置（M1）：迁移 / Key 分槽 / upsert-activate-delete / 校验 / 无明文不变量。"""

import json
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store
from config_store import LLMConfigError


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    yield tmp_path


def _settings(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))


def _secure_files(tmp_path: Path) -> list[str]:
    sec = tmp_path / ".secure"
    return sorted(p.name for p in sec.glob("*.dat")) if sec.exists() else []


def test_fresh_empty_state():
    providers, active = config_store.effective_providers()
    assert providers == [] and active == ""
    active_cfg = config_store.get_active_config()
    assert active_cfg["provider"] == "deepseek"  # 旧默认语义保持
    assert active_cfg["source_key"] == "none"
    pub = config_store.public_config()
    assert pub["configured"] is False
    assert pub["active_id"] == "" and pub["providers"] == []


def test_legacy_single_slot_synthesizes_profile():
    config_store.save_config({"provider": "deepseek",
                              "base_url": "https://api.deepseek.com/v1",
                              "model": "deepseek-flash", "api_key": "fixture-legacy-key"})
    providers, active = config_store.effective_providers()
    assert [p["id"] for p in providers] == ["default"]
    assert active == "default"
    assert providers[0]["base_url"] == "https://api.deepseek.com/v1"
    a = config_store.get_active_config()
    assert a["api_key"] == "fixture-legacy-key"
    assert a["source_key"] == "config"


def test_upsert_persists_and_no_key_means_no_cipher(tmp_path):
    config_store.upsert_llm_provider(
        {"name": "Ollama", "source": "local",
         "base_url": "http://127.0.0.1:11434/v1", "models": ["qwen2.5:7b"]})
    providers, active = config_store.effective_providers()
    assert [p["id"] for p in providers] == ["ollama"]
    assert active == "ollama"
    blob = json.dumps(_settings(tmp_path), ensure_ascii=False)
    assert "ollama" in blob and "http://127.0.0.1:11434/v1" in blob
    assert _secure_files(tmp_path) == []  # 无 Key 场景不落任何密文


def test_upsert_with_key_writes_new_slot_and_isolates(tmp_path):
    config_store.upsert_llm_provider(
        {"name": "A", "source": "custom", "base_url": "https://a.example.com/v1"},
        api_key="test-key-A-123456")
    config_store.upsert_llm_provider(
        {"name": "B", "source": "custom", "base_url": "https://b.example.com/v1"},
        api_key="test-key-B-abcdef")
    files = _secure_files(tmp_path)
    assert "llm_key_a.dat" in files and "llm_key_b.dat" in files
    # 归属校验：A 的 Key 只能发往 A 的地址（C1）
    assert config_store.stored_key_for_profile("https://a.example.com/v1", "a") == "test-key-A-123456"
    assert config_store.stored_key_for_profile("https://b.example.com/v1", "a") == ""
    assert config_store.stored_key_for_profile("https://a.example.com/v1", "b") == ""
    raw_text = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert "test-key-A-123456" not in raw_text and "test-key-B-abcdef" not in raw_text


def test_first_v2_write_migrates_legacy_key(tmp_path):
    config_store.save_config({"provider": "deepseek", "api_key": "fixture-migrate-me"})
    assert "llm_api_key.dat" in _secure_files(tmp_path)
    config_store.upsert_llm_provider(
        {"name": "Ollama", "source": "local", "base_url": "http://127.0.0.1:11434/v1"})
    files = _secure_files(tmp_path)
    assert "llm_key_default.dat" in files
    assert "llm_api_key.dat" not in files  # 旧槽已清
    a = config_store.get_active_config()
    assert a["api_key"] == "fixture-migrate-me"  # Key 复用，无需重输
    assert a["provider"] == "deepseek"


def test_activate_and_mirror(tmp_path):
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"})
    config_store.upsert_llm_provider(
        {"id": "b", "name": "B", "source": "custom", "base_url": "https://b.example.com/v1",
         "model": "b-model"})
    config_store.activate_llm_provider("b")
    a = config_store.get_active_config()
    assert a["base_url"] == "https://b.example.com/v1" and a["model"] == "b-model"
    ns = _settings(tmp_path)["namespaces"]["llm"]
    assert ns["active_id"] == "b"
    assert ns["provider"] == "b" and ns["model"] == "b-model"  # 顶层镜像
    with pytest.raises(LLMConfigError):
        config_store.activate_llm_provider("nope")


def test_delete_active_falls_back_and_clears_slot(tmp_path):
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"},
        api_key="test-key-A-98765")
    config_store.upsert_llm_provider(
        {"id": "b", "name": "B", "source": "custom", "base_url": "https://b.example.com/v1"})
    new_active = config_store.delete_llm_provider("a")
    assert new_active == "b"
    assert "llm_key_a.dat" not in _secure_files(tmp_path)
    providers, active = config_store.effective_providers()
    assert [p["id"] for p in providers] == ["b"] and active == "b"


def test_delete_last_does_not_resurrect_synth():
    config_store.upsert_llm_provider(
        {"id": "x", "name": "X", "source": "custom", "base_url": "https://x.example.com/v1"})
    config_store.delete_llm_provider("x")
    providers, active = config_store.effective_providers()
    assert providers == [] and active == ""
    pub = config_store.public_config()
    assert pub["providers"] == [] and pub["configured"] is False


def test_base_url_rules():
    for item in (
        {"name": "pub-http", "source": "custom", "base_url": "http://example.com/v1"},
        {"name": "ftp", "source": "custom", "base_url": "ftp://example.com/v1"},
    ):
        with pytest.raises(LLMConfigError):
            config_store.upsert_llm_provider(item)
    for item in (
        {"name": "lan", "source": "local", "base_url": "http://192.168.1.50:1234/v1"},
        {"name": "loop", "source": "local", "base_url": "http://localhost:8080/v1"},
        {"name": "sec", "source": "custom", "base_url": "https://api.example.com/v1"},
        {"name": "draft", "source": "custom", "base_url": ""},
    ):
        config_store.upsert_llm_provider(item)


def test_id_slug_and_dedup():
    p1 = config_store.upsert_llm_provider(
        {"name": "My Server", "source": "custom", "base_url": "https://s1.example.com/v1"})
    p2 = config_store.upsert_llm_provider(
        {"name": "My Server", "source": "custom", "base_url": "https://s2.example.com/v1"})
    assert p1["id"] == "my-server"
    assert p2["id"] == "my-server-2"


def test_update_keeps_key_and_clear_semantics():
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"},
        api_key="test-key-A-77777")
    updated = config_store.upsert_llm_provider(
        {"id": "a", "name": "A2", "source": "custom",
         "base_url": "https://a2.example.com/v1", "model": "m1"})
    assert updated["has_key"] is True  # 更新不丢 Key
    assert config_store.stored_key_for_profile("https://a2.example.com/v1", "a") == "test-key-A-77777"
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A2", "source": "custom", "base_url": "https://a2.example.com/v1"},
        api_key="")
    assert config_store.stored_key_for_profile("https://a2.example.com/v1", "a") == ""


def test_legacy_save_config_bridges_to_active_profile():
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"})
    config_store.save_config({"model": "switched-model"})  # 旧 UI / 聊天页切模型
    providers, active = config_store.effective_providers()
    assert active == "a"
    assert providers[0]["model"] == "switched-model"
    assert config_store.get_active_config()["model"] == "switched-model"


def test_public_providers_shape():
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom",
         "base_url": "https://a.example.com/v1", "model": "m1"},
        api_key="test-key-A-123456")
    pub = config_store.public_config()
    assert pub["active_id"] == "a"
    item = pub["providers"][0]
    assert item["is_active"] is True and item["has_key"] is True
    assert item["key_hint"] == "****3456"
    assert "key_ref" not in item and "api_key" not in item


def test_no_plaintext_key_in_any_config_file(tmp_path):
    config_store.save_config({"provider": "deepseek", "api_key": "test-PLAIN-ME-1"})
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"},
        api_key="test-PLAIN-ME-2")
    for f in tmp_path.rglob("*"):
        if f.is_file() and f.suffix in (".json", ".dat"):
            data = f.read_bytes()
            assert b"test-PLAIN-ME-1" not in data and b"test-PLAIN-ME-2" not in data


def test_revision_increments_on_v2_writes():
    r0 = config_store.get_revision()
    config_store.upsert_llm_provider(
        {"id": "a", "name": "A", "source": "custom", "base_url": "https://a.example.com/v1"})
    r1 = config_store.get_revision()
    assert r1 == r0 + 1
    config_store.activate_llm_provider("a")
    assert config_store.get_revision() == r1 + 1
