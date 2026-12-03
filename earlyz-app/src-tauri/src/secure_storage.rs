// Windows DPAPI 加密存储模块
// 用于安全存储 auth_token、LLM API key、BYOK key 等敏感凭据
//
// 2026-10 硬化（对照 windows crate 0.58 缓存源码逐项核验，不再手写/猜测 API）：
// - 使用预定义 CRYPT_INTEGER_BLOB（旧实现自造 DATA_BLOB + 裸指针强转）
// - 输出缓冲释放：CryptProtectData/CryptUnprotectData 后 LocalFree（旧实现泄漏）
// - CRYPTPROTECT_UI_FORBIDDEN：无交互场景不弹 UI
// - 解密严格 UTF-8（from_utf8，不用 from_utf8_lossy 掩盖损坏）
// - set_secure/get_secure 事务化：加密失败保留明文；成功后删除遗留明文；清空删除密文+明文
// - 密文损坏 fail closed（显式错误，不删除密文、不回退明文）
// - SecureStore::new 启用 PRAGMA secure_delete（删除即零写）

use std::sync::{Arc, Mutex};

use base64::{engine::general_purpose::STANDARD, Engine as _};
use rusqlite::OptionalExtension;

#[cfg(target_os = "windows")]
use windows::core::PCWSTR;
#[cfg(target_os = "windows")]
use windows::Win32::Foundation::{LocalFree, HLOCAL};
#[cfg(target_os = "windows")]
use windows::Win32::Security::Cryptography::{
    CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
};

/// 所有本地凭据入口共用同一敏感键集合，避免 refresh token 等走明文分支。
pub fn is_sensitive_key(key: &str) -> bool {
    matches!(key, "auth_token" | "refresh_token" | "api_key" | "llm_api_key" | "byok_api_key" | "byok_key")
}

/// 使用 Windows DPAPI 加密数据（用户级，无需密码）。
///
/// 空串 → 空 Vec（语义：无值）。失败返回显式错误。
#[cfg(target_os = "windows")]
pub fn protect(plaintext: &str) -> Result<Vec<u8>, String> {
    if plaintext.is_empty() {
        return Ok(Vec::new());
    }

    let data = plaintext.as_bytes();
    let blob_in = CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_ptr() as *mut u8,
    };
    let mut blob_out = CRYPT_INTEGER_BLOB::default();

    unsafe {
        CryptProtectData(
            &blob_in,
            // szDataDescr: 无描述（windows-strings 0.1 的 PCWSTR 是结构体，不是裸指针别名）
            PCWSTR::null(),
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut blob_out,
        )
        .map_err(|e| format!("DPAPI CryptProtectData 失败: {}", e))?;

        let encrypted =
            std::slice::from_raw_parts(blob_out.pbData, blob_out.cbData as usize).to_vec();
        // DPAPI 用 LocalAlloc 分配输出缓冲，必须 LocalFree，否则每次调用泄漏
        let _ = LocalFree(HLOCAL(blob_out.pbData as *mut core::ffi::c_void));
        Ok(encrypted)
    }
}

/// 使用 Windows DPAPI 解密数据（严格 UTF-8；失败返回显式错误）。
#[cfg(target_os = "windows")]
pub fn unprotect(ciphertext: &[u8]) -> Result<String, String> {
    if ciphertext.is_empty() {
        return Ok(String::new());
    }

    let blob_in = CRYPT_INTEGER_BLOB {
        cbData: ciphertext.len() as u32,
        pbData: ciphertext.as_ptr() as *mut u8,
    };
    let mut blob_out = CRYPT_INTEGER_BLOB::default();

    unsafe {
        CryptUnprotectData(
            &blob_in,
            None,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut blob_out,
        )
        .map_err(|e| format!("DPAPI CryptUnprotectData 失败: {}", e))?;

        let bytes = std::slice::from_raw_parts(blob_out.pbData, blob_out.cbData as usize).to_vec();
        let _ = LocalFree(HLOCAL(blob_out.pbData as *mut core::ffi::c_void));
        String::from_utf8(bytes).map_err(|e| format!("DPAPI 明文非严格 UTF-8: {}", e))
    }
}

#[cfg(not(target_os = "windows"))]
pub fn protect(_plaintext: &str) -> Result<Vec<u8>, String> {
    Err("DPAPI is only available on Windows".to_string())
}

#[cfg(not(target_os = "windows"))]
pub fn unprotect(_ciphertext: &[u8]) -> Result<String, String> {
    Err("DPAPI is only available on Windows".to_string())
}

/// SQLite 加密存储辅助（Base64 编码二进制密文）
pub struct SecureStore {
    db: Arc<Mutex<rusqlite::Connection>>,
}

#[cfg(target_os = "windows")]
impl SecureStore {
    pub fn new(db: Arc<Mutex<rusqlite::Connection>>) -> Self {
        // 加固：删除/覆盖行时零写旧数据（明文 token 擦除后不可从空闲页恢复）。
        // 仅告警不阻断——secure_delete 设置失败不应让凭据读写不可用。
        if let Ok(conn) = db.lock() {
            if let Err(e) = conn.execute_batch("PRAGMA secure_delete = ON;") {
                log::warn!("PRAGMA secure_delete=ON 失败（功能不受影响）: {}", e);
            }
        }
        Self { db }
    }

    fn secure_key(key: &str) -> String {
        format!("secure_{}", key)
    }

    /// 存储加密值；空值 = 清除（密文 + 遗留明文一并删除）。
    ///
    /// 先加密后写库：加密失败直接返回错误，不触碰任何行（明文保留）。
    pub fn set_secure(&self, key: &str, value: &str) -> Result<(), String> {
        let secure_key = Self::secure_key(key);
        let encoded: Option<String> = if value.is_empty() {
            None
        } else {
            Some(STANDARD.encode(protect(value)?))
        };

        let mut db = self.db.lock().map_err(|e| format!("本地存储锁异常: {}", e))?;
        let tx = db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| format!("SQLite 事务开启失败: {}", e))?;

        match encoded {
            Some(encoded) => {
                tx.execute(
                    "INSERT OR REPLACE INTO local_state (key, value) VALUES (?1, ?2)",
                    rusqlite::params![&secure_key, encoded],
                )
                .map_err(|e| format!("SQLite 写入失败: {}", e))?;
                // 清除历史遗留的明文行（旧版本曾把 token 明文写在同一 key 下）
                tx.execute(
                    "DELETE FROM local_state WHERE key = ?1",
                    rusqlite::params![key],
                )
                .map_err(|e| format!("SQLite 删除明文失败: {}", e))?;
            }
            None => {
                tx.execute(
                    "DELETE FROM local_state WHERE key = ?1",
                    rusqlite::params![&secure_key],
                )
                .map_err(|e| format!("SQLite 清除密文失败: {}", e))?;
                tx.execute(
                    "DELETE FROM local_state WHERE key = ?1",
                    rusqlite::params![key],
                )
                .map_err(|e| format!("SQLite 清除明文失败: {}", e))?;
            }
        }

        tx.commit().map_err(|e| format!("SQLite 提交失败: {}", e))?;
        Ok(())
    }

    /// 读取加密值（自动从明文迁移，同一把锁内完成，杜绝并发写入窗口）。
    ///
    /// 密文损坏 → 显式错误（fail closed）：不删除密文、不回退明文、不返回空值。
    pub fn get_secure(&self, key: &str) -> Result<String, String> {
        let secure_key = Self::secure_key(key);
        let mut db = self.db.lock().map_err(|e| format!("本地存储锁异常: {}", e))?;

        // ① 密文优先（区分「不存在」与「查询失败」——查询失败必须上抛）
        let encoded: Option<String> = db
            .query_row(
                "SELECT value FROM local_state WHERE key = ?1",
                rusqlite::params![&secure_key],
                |r| r.get::<_, String>(0),
            )
            .optional()
            .map_err(|e| format!("SQLite 查询失败（secure_{}）: {}", key, e))?;

        if let Some(encoded) = encoded {
            let encrypted = STANDARD.decode(encoded.as_bytes()).map_err(|e| {
                format!("密文 Base64 解码失败（'{}' 密文已保留未删除）: {}", key, e)
            })?;
            if encrypted.is_empty() {
                return Err(format!("密文为空（'{}' 密文已保留未删除）", key));
            }
            let value = unprotect(&encrypted).map_err(|e| {
                format!("密文解密失败（'{}' 密文已保留未删除）: {}", key, e)
            })?;
            db.execute("DELETE FROM local_state WHERE key = ?1", rusqlite::params![key])
                .map_err(|e| format!("SQLite 删除遗留明文失败: {}", e))?;
            return Ok(value);
        }

        // ② 明文迁移路径
        let plaintext: Option<String> = db
            .query_row(
                "SELECT value FROM local_state WHERE key = ?1",
                rusqlite::params![key],
                |r| r.get::<_, String>(0),
            )
            .optional()
            .map_err(|e| format!("SQLite 查询失败（{}）: {}", key, e))?;

        let plaintext = match plaintext {
            Some(p) if !p.is_empty() => p,
            _ => return Ok(String::new()),
        };

        // 先加密；失败则保留明文继续可用（下次读取重试迁移）
        let encrypted = match protect(&plaintext) {
            Ok(v) => v,
            Err(e) => {
                log::warn!("DPAPI 加密失败，保留明文待下次迁移: {}", e);
                return Ok(plaintext);
            }
        };
        let encoded = STANDARD.encode(&encrypted);

        let tx = db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| format!("SQLite 事务开启失败: {}", e))?;
        tx.execute(
            "INSERT OR REPLACE INTO local_state (key, value) VALUES (?1, ?2)",
            rusqlite::params![&secure_key, encoded],
        )
        .map_err(|e| format!("SQLite 写入失败: {}", e))?;
        // 迁移成功 → 删除遗留明文行
        tx.execute(
            "DELETE FROM local_state WHERE key = ?1",
            rusqlite::params![key],
        )
        .map_err(|e| format!("SQLite 删除明文失败: {}", e))?;
        tx.commit().map_err(|e| format!("SQLite 提交失败: {}", e))?;
        log::info!("Migrated '{}' from plaintext to DPAPI", key);
        Ok(plaintext)
    }
}

#[cfg(not(target_os = "windows"))]
impl SecureStore {
    pub fn new(db: Arc<Mutex<rusqlite::Connection>>) -> Self {
        Self { db }
    }

    pub fn set_secure(&self, _key: &str, _value: &str) -> Result<(), String> {
        Err("DPAPI is only available on Windows".to_string())
    }

    pub fn get_secure(&self, _key: &str) -> Result<String, String> {
        Err("DPAPI is only available on Windows".to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 合成测试凭据（非真实密钥）
    const FIXTURE: &str = "fixture-test-fixture-0000";

    #[test]
    fn test_sensitive_key_classification() {
        for key in ["auth_token", "refresh_token", "api_key", "llm_api_key", "byok_api_key", "byok_key"] {
            assert!(is_sensitive_key(key));
        }
        assert!(!is_sensitive_key("theme"));
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_all_sensitive_credentials_roundtrip_and_migrate() {
        for key in ["auth_token", "refresh_token", "api_key", "llm_api_key", "byok_api_key", "byok_key"] {
            let db = mem_db();
            db.lock().unwrap().execute(
                "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
                rusqlite::params![key, "fixture-migration"],
            ).unwrap();
            let store = SecureStore::new(db.clone());
            assert_eq!(store.get_secure(key).unwrap(), "fixture-migration");
            store.set_secure(key, "fixture-current").unwrap();
            assert_eq!(store.get_secure(key).unwrap(), "fixture-current");
            let rows: i64 = db.lock().unwrap().query_row(
                "SELECT COUNT(*) FROM local_state WHERE key=?1", [key], |r| r.get(0),
            ).unwrap();
            assert_eq!(rows, 0);
            store.set_secure(key, "").unwrap();
            assert_eq!(store.get_secure(key).unwrap(), "");
        }
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_valid_ciphertext_removes_stale_plaintext() {
        let db = mem_db();
        let store = SecureStore::new(db.clone());
        store.set_secure("refresh_token", "fixture-current").unwrap();
        db.lock().unwrap().execute(
            "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
            rusqlite::params!["refresh_token", "fixture-stale"],
        ).unwrap();
        assert_eq!(store.get_secure("refresh_token").unwrap(), "fixture-current");
        let rows: i64 = db.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM local_state WHERE key='refresh_token'", (), |r| r.get(0),
        ).unwrap();
        assert_eq!(rows, 0);
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_empty_ciphertext_row_fails_closed() {
        let db = mem_db();
        db.lock().unwrap().execute(
            "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
            rusqlite::params!["secure_refresh_token", ""],
        ).unwrap();
        let store = SecureStore::new(db.clone());
        assert!(store.get_secure("refresh_token").is_err());
        let rows: i64 = db.lock().unwrap().query_row(
            "SELECT COUNT(*) FROM local_state WHERE key='secure_refresh_token'", (), |r| r.get(0),
        ).unwrap();
        assert_eq!(rows, 1);
    }

    fn mem_db() -> Arc<Mutex<rusqlite::Connection>> {
        let conn = rusqlite::Connection::open_in_memory().unwrap();
        conn.execute_batch("CREATE TABLE local_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);")
            .unwrap();
        Arc::new(Mutex::new(conn))
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_roundtrip() {
        let encrypted = protect(FIXTURE).unwrap();
        assert!(!encrypted.is_empty());
        assert_ne!(encrypted, FIXTURE.as_bytes());
        assert_eq!(unprotect(&encrypted).unwrap(), FIXTURE);
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_unicode_roundtrip() {
        let value = "fixture-测试-🔐-值";
        let encrypted = protect(value).unwrap();
        assert_eq!(unprotect(&encrypted).unwrap(), value);
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_empty_values() {
        assert!(protect("").unwrap().is_empty());
        assert_eq!(unprotect(&[]).unwrap(), "");
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_tampered_ciphertext_is_error() {
        let mut encrypted = protect(FIXTURE).unwrap();
        let mid = encrypted.len() / 2;
        encrypted[mid] ^= 0xFF; // DPAPI 带完整性校验 → 篡改必失败
        assert!(unprotect(&encrypted).is_err());
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_store_set_get_clear() {
        let store = SecureStore::new(mem_db());
        store.set_secure("auth_token", FIXTURE).unwrap();

        {
            let db = store.db.lock().unwrap();
            let (cipher_rows, plain_rows): (i64, i64) = db
                .query_row(
                    "SELECT (SELECT COUNT(*) FROM local_state WHERE key='secure_auth_token'), \
                            (SELECT COUNT(*) FROM local_state WHERE key='auth_token')",
                    (),
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .unwrap();
            assert_eq!(cipher_rows, 1);
            assert_eq!(plain_rows, 0, "成功后必须删除遗留明文行");
        }

        assert_eq!(store.get_secure("auth_token").unwrap(), FIXTURE);

        // 清空：密文与明文都不再有行
        store.set_secure("auth_token", "").unwrap();
        {
            let db = store.db.lock().unwrap();
            let rows: i64 = db
                .query_row("SELECT COUNT(*) FROM local_state", (), |r| r.get(0))
                .unwrap();
            assert_eq!(rows, 0);
        }
        assert_eq!(store.get_secure("auth_token").unwrap(), "");
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_store_migrates_plaintext() {
        let db = mem_db();
        db.lock()
            .unwrap()
            .execute(
                "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
                rusqlite::params!["auth_token", FIXTURE],
            )
            .unwrap();
        let store = SecureStore::new(db.clone());

        assert_eq!(store.get_secure("auth_token").unwrap(), FIXTURE);

        let conn = db.lock().unwrap();
        let plain: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM local_state WHERE key='auth_token'",
                (),
                |r| r.get(0),
            )
            .unwrap();
        let cipher: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM local_state WHERE key='secure_auth_token'",
                (),
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(plain, 0, "迁移成功后明文行必须删除");
        assert_eq!(cipher, 1);
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_store_corrupt_ciphertext_fails_closed() {
        let raw = STANDARD.encode(b"not-a-dpapi-blob");
        let db = mem_db();
        db.lock()
            .unwrap()
            .execute(
                "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
                rusqlite::params!["secure_auth_token", raw],
            )
            .unwrap();
        let store = SecureStore::new(db.clone());

        assert!(store.get_secure("auth_token").is_err());

        // 密文行必须原样保留（绝不静默删除、绝不返回空值冒充未配置）
        let conn = db.lock().unwrap();
        let v: String = conn
            .query_row(
                "SELECT value FROM local_state WHERE key='secure_auth_token'",
                (),
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(v, raw);
    }

    #[test]
    #[cfg(target_os = "windows")]
    fn test_store_invalid_base64_fails_closed() {
        let db = mem_db();
        db.lock()
            .unwrap()
            .execute(
                "INSERT INTO local_state (key, value) VALUES (?1, ?2)",
                rusqlite::params!["secure_auth_token", "!!!not-base64!!!"],
            )
            .unwrap();
        let store = SecureStore::new(db.clone());

        assert!(store.get_secure("auth_token").is_err());

        let conn = db.lock().unwrap();
        let v: String = conn
            .query_row(
                "SELECT value FROM local_state WHERE key='secure_auth_token'",
                (),
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(v, "!!!not-base64!!!");
    }
}
