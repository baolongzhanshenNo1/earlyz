"""DPAPI 加密存储回归（2026-10 安全加固）。

覆盖：protect/unprotect 往返与篡改失败、原子写、密文损坏 fail closed（保留不删）、
目录绑定（不返回陈旧数据目录实例）、明文迁移与擦除、config_store 集成（明文不落盘）。
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store  # noqa: E402
import secure_storage  # noqa: E402
from secure_storage import SecureConfigStore, SecureStorageError  # noqa: E402

WIN = sys.platform == "win32"
needs_dpapi = pytest.mark.skipif(not WIN, reason="DPAPI 仅 Windows 可用")

FIXTURE = "fixture-test-fixture-0000"  # 合成测试凭据（非真实密钥）


@pytest.fixture(autouse=True)
def isolated_config_env(tmp_path, monkeypatch):
    """隔离 config_store 权威路径 + 清空 DPAPI 实例缓存。"""
    cfg_dir = tmp_path / "config"
    monkeypatch.setattr(config_store, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_store, "CONFIG_PATH", cfg_dir / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", cfg_dir / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    monkeypatch.setattr(secure_storage, "_stores", {})
    return cfg_dir


# ── protect / unprotect ─────────────────────────────────────────────

@needs_dpapi
def test_protect_unprotect_roundtrip():
    enc = secure_storage.protect(FIXTURE)
    assert enc and enc != FIXTURE.encode("utf-8")
    assert secure_storage.unprotect(enc) == FIXTURE


@needs_dpapi
def test_protect_empty_semantics():
    assert secure_storage.protect("") == b""
    assert secure_storage.unprotect(b"") == ""


@needs_dpapi
def test_unprotect_tampered_raises():
    enc = bytearray(secure_storage.protect(FIXTURE))
    enc[len(enc) // 2] ^= 0xFF  # DPAPI 带完整性校验 → 篡改必失败
    with pytest.raises(SecureStorageError):
        secure_storage.unprotect(bytes(enc))


@needs_dpapi
def test_unprotect_garbage_raises():
    with pytest.raises(SecureStorageError):
        secure_storage.unprotect(b"not-a-dpapi-blob")


# ── SecureConfigStore ───────────────────────────────────────────────

@needs_dpapi
def test_store_roundtrip_and_atomic_write(tmp_path):
    store = SecureConfigStore(tmp_path / "config")
    store.set_secure("llm", "api_key", FIXTURE)
    key_path = store._key_path("llm", "api_key")
    assert key_path.read_bytes() != FIXTURE.encode("utf-8")
    assert store.get_secure("llm", "api_key") == FIXTURE
    # 原子写：不得残留临时文件
    leftovers = [p.name for p in key_path.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


@needs_dpapi
def test_store_clear(tmp_path):
    store = SecureConfigStore(tmp_path / "config")
    store.set_secure("llm", "api_key", FIXTURE)
    store.set_secure("llm", "api_key", "")
    assert not store._key_path("llm", "api_key").exists()
    assert store.get_secure("llm", "api_key") == ""


def test_store_missing_returns_empty(tmp_path):
    store = SecureConfigStore(tmp_path / "config")
    assert store.get_secure("llm", "api_key") == ""


@needs_dpapi
def test_store_corrupt_ciphertext_preserved_and_raises(tmp_path):
    store = SecureConfigStore(tmp_path / "config")
    key_path = store._key_path("llm", "api_key")
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_bytes(b"\x00broken-ciphertext")
    with pytest.raises(SecureStorageError):
        store.get_secure("llm", "api_key")
    # 损坏密文必须原样保留（绝不静默删除、绝不返回空串冒充未配置）
    assert key_path.read_bytes() == b"\x00broken-ciphertext"


@needs_dpapi
def test_migrate_from_plaintext_once(tmp_path):
    store = SecureConfigStore(tmp_path / "config")
    assert store.migrate_from_plaintext("llm", "api_key", "") is False
    assert store.migrate_from_plaintext("llm", "api_key", FIXTURE) is True
    # 已有密文 → 不覆盖
    assert store.migrate_from_plaintext("llm", "api_key", "fixture-should-not-win") is False
    assert store.get_secure("llm", "api_key") == FIXTURE


# ── get_store 路径绑定（不返回陈旧目录实例）─────────────────────────

def test_get_store_default_binds_authoritative_config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path / "cfgA")
    a = secure_storage.get_store()
    assert a.data_dir == tmp_path / "cfgA"
    # 切换权威目录后必须返回新实例，绝不返回绑定旧目录的陈旧实例
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path / "cfgB")
    b = secure_storage.get_store()
    assert b.data_dir == tmp_path / "cfgB"
    assert a is not b
    # 显式目录同样按路径绑定
    c = secure_storage.get_store(tmp_path / "cfgC")
    assert c.data_dir == tmp_path / "cfgC"
    # 非权威路径：旧实现的 <repo>/data 默认目录绝不能出现
    assert "data" not in a.data_dir.parts


# ── config_store 集成 ───────────────────────────────────────────────

@needs_dpapi
def test_save_config_dpapi_not_plaintext(isolated_config_env):
    cfg_dir = isolated_config_env
    config_store.save_config({"api_key": FIXTURE, "model": "m1"})

    settings_text = config_store.CONFIG_PATH.read_text(encoding="utf-8")
    assert FIXTURE not in settings_text
    assert json.loads(settings_text)["namespaces"]["llm"].get("api_key") is None
    assert (cfg_dir / ".secure" / "llm_api_key.dat").is_file()

    active = config_store.get_active_config()
    assert active["api_key"] == FIXTURE
    assert active["source_key"] == "config"
    pub = config_store.public_config()
    assert pub["has_key"] is True
    assert FIXTURE not in json.dumps(pub)


@needs_dpapi
def test_plaintext_migration_erases_settings_copy(isolated_config_env):
    cfg_dir = isolated_config_env
    config_store.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_store.CONFIG_PATH.write_text(json.dumps({
        "revision": 1, "namespaces": {"llm": {"api_key": FIXTURE, "model": "m1"}},
    }), encoding="utf-8")

    assert config_store.get_active_config()["api_key"] == FIXTURE

    disk = json.loads(config_store.CONFIG_PATH.read_text(encoding="utf-8"))
    assert "api_key" not in disk["namespaces"]["llm"]  # 迁移成功 → 明文副本擦除
    assert disk["namespaces"]["llm"]["model"] == "m1"  # 其它字段保留
    assert (cfg_dir / ".secure" / "llm_api_key.dat").is_file()


@needs_dpapi
def test_save_config_erases_stale_plaintext_and_clear_removes_all(isolated_config_env):
    cfg_dir = isolated_config_env
    config_store.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_store.CONFIG_PATH.write_text(json.dumps({
        "revision": 1, "namespaces": {"llm": {"api_key": "fixture-old-plain"}},
    }), encoding="utf-8")

    config_store.save_config({"api_key": FIXTURE})
    assert config_store.get_active_config()["api_key"] == FIXTURE
    disk = json.loads(config_store.CONFIG_PATH.read_text(encoding="utf-8"))
    assert "api_key" not in disk["namespaces"]["llm"]  # 历史明文副本被擦除
    assert "fixture-old-plain" not in config_store.CONFIG_PATH.read_text(encoding="utf-8")

    # 清空：密文与明文都不复存在
    config_store.save_config({"api_key": ""})
    assert config_store.get_active_config()["api_key"] == ""
    assert not (cfg_dir / ".secure" / "llm_api_key.dat").exists()


@needs_dpapi
def test_corrupt_ciphertext_fails_closed_at_config_level(isolated_config_env):
    cfg_dir = isolated_config_env
    key_path = cfg_dir / ".secure" / "llm_api_key.dat"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_bytes(b"\x00broken")

    with pytest.raises(SecureStorageError):
        config_store.get_active_config()
    with pytest.raises(SecureStorageError):
        config_store.public_config()
    assert key_path.read_bytes() == b"\x00broken"  # 密文保留


def test_save_config_encrypt_failure_preserves_existing_plaintext(isolated_config_env, monkeypatch):
    """加密失败（DPAPI 不可用）→ save_config 显式抛错，且不改动已有明文/文件。"""
    config_store.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_store.CONFIG_PATH.write_text(json.dumps({
        "revision": 1, "namespaces": {"llm": {"api_key": "fixture-old-plain"}},
    }), encoding="utf-8")

    class _Boom:
        def set_secure(self, *a, **k):
            raise SecureStorageError("DPAPI broken")

        def get_secure(self, *a, **k):
            raise SecureStorageError("DPAPI broken")

    monkeypatch.setattr(config_store, "_secure_store", lambda: _Boom())

    with pytest.raises(SecureStorageError):
        config_store.save_config({"api_key": "fixture-new", "model": "m2"})

    disk = json.loads(config_store.CONFIG_PATH.read_text(encoding="utf-8"))
    assert disk["namespaces"]["llm"]["api_key"] == "fixture-old-plain"  # 明文未被触碰
    assert "model" not in disk["namespaces"]["llm"]                # settings.json 未被改写
