"""Windows DPAPI 加密存储模块（Python 端）
用于安全存储 LLM API key、BYOK key 等敏感凭据。

- protect / unprotect：DPAPI（用户级，无需密码），失败显式抛 SecureStorageError。
- SecureConfigStore：<配置目录>/.secure/<namespace>_<field>.dat 密文文件存储。
  · set_secure：先加密后「临时文件 + os.replace」原子写；加密/写失败不破坏旧密文。
  · get_secure：密文损坏/解密失败 → 显式抛错并**保留密文**（fail closed，绝不静默删除、
    绝不返回空串冒充「未配置」）。
  · migrate_from_plaintext：明文 → 密文迁移（目标已存在不覆盖），成功返回 True。
- get_store(data_dir=None)：实例按目录绑定缓存；默认目录取 config_store 权威配置目录
  （host.artifacts.DATA_DIR / "config"）。旧实现错误地默认到 <repo>/data 且全局单实例
  不随目录变化——已修复：绝不返回绑定到陈旧数据目录的实例。
"""
from __future__ import annotations

import logging
import os
import sys
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)


class SecureStorageError(RuntimeError):
    """加密存储读写失败（显式错误：调用方不得静默吞掉或回退明文）。"""


# Windows DPAPI 通过 ctypes 调用
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

    # Windows API 声明
    LocalFree = ctypes.windll.kernel32.LocalFree
    LocalFree.argtypes = [wintypes.HLOCAL]
    LocalFree.restype = wintypes.HLOCAL

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    CryptProtectData = _crypt32.CryptProtectData
    CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),   # pDataIn
        wintypes.LPCWSTR,            # szDataDescr
        ctypes.POINTER(DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,             # pvReserved
        ctypes.c_void_p,             # pPromptStruct
        wintypes.DWORD,              # dwFlags
        ctypes.POINTER(DATA_BLOB),   # pDataOut
    ]
    CryptProtectData.restype = wintypes.BOOL

    CryptUnprotectData = _crypt32.CryptUnprotectData
    CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),        # pDataIn
        ctypes.POINTER(wintypes.LPWSTR),  # ppszDataDescr
        ctypes.POINTER(DATA_BLOB),        # pOptionalEntropy
        ctypes.c_void_p,                  # pvReserved
        ctypes.c_void_p,                  # pPromptStruct
        wintypes.DWORD,                   # dwFlags
        ctypes.POINTER(DATA_BLOB),        # pDataOut
    ]
    CryptUnprotectData.restype = wintypes.BOOL

    CRYPTPROTECT_UI_FORBIDDEN = 0x01  # 无交互场景禁止弹 UI


def protect(plaintext: str) -> bytes:
    """使用 Windows DPAPI 加密数据（用户级，无需密码）。

    空串 → 空 bytes（语义：无值）。失败抛 SecureStorageError。
    """
    if not plaintext:
        return b""

    if sys.platform != "win32":
        raise SecureStorageError("DPAPI is only available on Windows")

    data = plaintext.encode("utf-8")
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()

    if not CryptProtectData(
        ctypes.byref(blob_in),
        None,  # szDataDescr
        None,  # pOptionalEntropy
        None,  # pvReserved
        None,  # pPromptStruct
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    ):
        raise SecureStorageError(
            f"CryptProtectData failed (Win32 error {ctypes.get_last_error()})"
        )

    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            LocalFree(blob_out.pbData)


def unprotect(ciphertext: bytes) -> str:
    """使用 Windows DPAPI 解密数据（严格 UTF-8）。

    空 bytes → 空串。解密失败抛 SecureStorageError（不吞错、不返回空值）。
    """
    if not ciphertext:
        return ""

    if sys.platform != "win32":
        raise SecureStorageError("DPAPI is only available on Windows")

    buf = ctypes.create_string_buffer(bytes(ciphertext), len(ciphertext))
    blob_in = DATA_BLOB(len(ciphertext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()

    if not CryptUnprotectData(
        ctypes.byref(blob_in),
        None,  # ppszDataDescr
        None,  # pOptionalEntropy
        None,  # pvReserved
        None,  # pPromptStruct
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    ):
        raise SecureStorageError(
            f"CryptUnprotectData failed (Win32 error {ctypes.get_last_error()})"
        )

    try:
        decrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            LocalFree(blob_out.pbData)

    try:
        return decrypted.decode("utf-8")
    except UnicodeDecodeError as e:
        raise SecureStorageError(f"DPAPI plaintext is not valid UTF-8: {e}") from e


class SecureConfigStore:
    """配置文件敏感字段的加密存储（每个 namespace.field 一个密文文件）。

    密文文件不落明文；读取失败 fail closed（抛错 + 保留密文）。
    """

    def __init__(self, data_dir: Path):
        # data_dir = 权威配置目录（如 <DATA_DIR>/config）；密文在其 .secure/ 子目录
        self.data_dir = Path(data_dir)
        self.secure_dir = self.data_dir / ".secure"

    def _key_path(self, namespace: str, field: str) -> Path:
        """加密文件路径"""
        return self.secure_dir / f"{namespace}_{field}.dat"

    # ── 写 ──────────────────────────────────────────────────────

    def set_secure(self, namespace: str, field: str, value: str) -> None:
        """存储加密值；空值 = 清除。

        先加密再原子替换：加密失败 / 写盘失败时，旧密文与调用方的明文均保持原样。
        """
        key_path = self._key_path(namespace, field)
        if not value:
            try:
                key_path.unlink(missing_ok=True)
            except OSError as e:
                raise SecureStorageError(f"清除加密文件失败: {key_path}: {e}") from e
            return

        encrypted = protect(value)
        self._atomic_write(key_path, encrypted)

    def _atomic_write(self, path: Path, data: bytes) -> None:
        """临时文件 + os.replace 原子写（临时文件同目录，避免跨卷非原子）。"""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SecureStorageError(f"创建加密目录失败: {path.parent}: {e}") from e

        tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except OSError as e:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise SecureStorageError(f"写入加密文件失败: {path}: {e}") from e

    # ── 读 ──────────────────────────────────────────────────────

    def get_secure(self, namespace: str, field: str) -> str:
        """读取加密值。不存在返回空字符串；损坏/解密失败显式抛错且保留密文。"""
        key_path = self._key_path(namespace, field)
        if not key_path.exists():
            return ""

        try:
            encrypted = key_path.read_bytes()
        except FileNotFoundError:
            return ""  # 并发清除
        except OSError as e:
            raise SecureStorageError(f"读取加密文件失败: {key_path}: {e}") from e

        try:
            if not encrypted:
                raise SecureStorageError("加密凭据文件为空")
            return unprotect(encrypted)
        except SecureStorageError as e:
            # fail closed：保留损坏密文（供诊断/恢复），绝不删除、绝不返回空值
            raise SecureStorageError(
                f"解密失败（密文已保留未删除）: {key_path}: {e}"
            ) from e

    # ── 迁移 ────────────────────────────────────────────────────

    def migrate_from_plaintext(self, namespace: str, field: str,
                               plaintext_value: str) -> bool:
        """从明文迁移到加密存储。目标密文已存在则不覆盖。

        Returns: 是否实际完成迁移（False = 无值可迁 / 已有密文）。
        """
        if not plaintext_value:
            return False
        if self._key_path(namespace, field).exists():
            return False
        self.set_secure(namespace, field, plaintext_value)
        logger.info("Migrated %s.%s from plaintext to DPAPI", namespace, field)
        return True


# 实例缓存：按解析后的目录键控——绝不返回绑定到其它数据目录的旧实例
_stores: dict[str, SecureConfigStore] = {}


def _authoritative_config_dir() -> Path:
    """权威配置目录：config_store.CONFIG_DIR（即 host.artifacts.DATA_DIR / "config"）。

    运行期解析（而非导入期常量），使测试 monkeypatch 与 EARLYZ_DATA_DIR 变更即时生效。
    """
    try:
        if __package__:
            from . import config_store as cs  # 包内加载
        else:
            import config_store as cs  # 脚本 / 单测顶层加载
        return Path(cs.CONFIG_DIR)
    except Exception:  # config_store 不可用时的保守回退
        try:
            from host.artifacts import DATA_DIR

            return Path(DATA_DIR) / "config"
        except Exception:
            return Path(__file__).resolve().parent.parent / "config"


def get_store(data_dir: Path | None = None) -> SecureConfigStore:
    """获取全局加密存储实例（按目录绑定）。默认目录 = config_store 权威配置目录。"""
    root = Path(data_dir) if data_dir is not None else _authoritative_config_dir()
    key = str(root.resolve())
    store = _stores.get(key)
    if store is None:
        store = SecureConfigStore(root)
        _stores[key] = store
    return store
