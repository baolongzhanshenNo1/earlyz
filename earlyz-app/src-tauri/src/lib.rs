use hmac::{Hmac, Mac};
use rand::RngCore;
use serde::Serialize;
use sha2::Digest;
use std::io::Read;
use std::process::{Child, Command};
use std::sync::{
    atomic::{AtomicU32, AtomicU64, Ordering},
    Arc, Mutex,
};
use tauri::menu::{CheckMenuItemBuilder, MenuBuilder, MenuItemBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::Emitter;
use tauri::Manager;

mod delta;
mod secure_storage;
mod sha256;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
#[repr(C)]
struct WindowsFileTime {
    low: u32,
    high: u32,
}

#[cfg(target_os = "windows")]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetCurrentProcess() -> isize;
    fn GetProcessTimes(
        process: isize,
        creation: *mut WindowsFileTime,
        exit: *mut WindowsFileTime,
        kernel: *mut WindowsFileTime,
        user: *mut WindowsFileTime,
    ) -> i32;
}

// ═══════════════════════════════════════════════════════
// Types
// ═══════════════════════════════════════════════════════

#[derive(Serialize)]
struct ServiceStatus {
    name: String,
    running: bool,
    port: u16,
    pid: Option<u32>,
}

#[derive(Debug, Serialize)]
struct FormatRecord {
    id: i64,
    filename: String,
    file_path: Option<String>,
    tool: String,
    fixed_count: i32,
    remaining: i32,
    template_name: Option<String>,
    status: String,
    created_at: String,
    spec_version: Option<i64>,
    spec_hash: Option<String>,
}

#[derive(Debug, Serialize)]
struct Conversation {
    id: i64,
    title: String,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize)]
struct ChatMessage {
    id: i64,
    conv_id: i64,
    role: String,
    content: String,
    file_name: Option<String>,
    file_size: Option<i64>,
    file_path: Option<String>,
    result_success: Option<bool>,
    result_filename: Option<String>,
    result_stats_json: Option<String>,
    plan_details_json: Option<String>,
    changes_json: Option<String>,
    result_file_path: Option<String>,
    result_error: Option<String>,
    errors_json: Option<String>,
    timestamp: i64,
}

#[derive(Serialize)]
struct LocalState {
    device_id: String,
    activated: bool,
    credits: i64,
    plan: String,
}

struct AppState {
    python_process: Mutex<Option<Child>>,
    python_lifecycle: Mutex<()>,
    db: Arc<Mutex<rusqlite::Connection>>,
    device_id: String,
    device_secret: String,
    project_root: String,
    data_dir: std::path::PathBuf,
    show_console: Mutex<bool>,
    setup_job_id: AtomicU64,
    setup_child_pid: AtomicU32,
}

// ═══════════════════════════════════════════════════════
// Database
// ═══════════════════════════════════════════════════════

fn init_db(conn: &rusqlite::Connection) {
    let _ = conn.execute_batch(
        "
        CREATE TABLE IF NOT EXISTS local_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS format_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            file_path TEXT,
            tool TEXT NOT NULL,
            template_id TEXT,
            fixed_count INTEGER DEFAULT 0,
            remaining INTEGER DEFAULT 0,
            credits_used INTEGER DEFAULT 0,
            status TEXT DEFAULT 'done',
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '新对话',
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conv_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','agent')),
            content TEXT NOT NULL DEFAULT '',
            file_name TEXT,
            file_size INTEGER,
            file_path TEXT,
            result_success INTEGER,
            result_filename TEXT,
            errors_json TEXT,
            timestamp INTEGER NOT NULL DEFAULT (strftime('%s','now') * 1000),
            FOREIGN KEY (conv_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv_id, timestamp);
        CREATE TABLE IF NOT EXISTS tool_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conv_id INTEGER,
            task_id TEXT,
            tool_name TEXT NOT NULL,
            args_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running' CHECK(status IN ('running','ok','error')),
            result_summary TEXT,
            error TEXT,
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT,
            FOREIGN KEY (conv_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_tool_calls_conv ON tool_calls(conv_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_tool_calls_task ON tool_calls(task_id);
        CREATE TABLE IF NOT EXISTS decision_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conv_id INTEGER,
            task_id TEXT,
            action TEXT NOT NULL,
            source TEXT DEFAULT '',
            risk TEXT DEFAULT '',
            plan_json TEXT DEFAULT '[]',
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            FOREIGN KEY (conv_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conv_id INTEGER,
            task_id TEXT NOT NULL,
            event_type TEXT NOT NULL CHECK(event_type IN
                ('start','stage','action','heartbeat','done','error')),
            phase TEXT DEFAULT '',
            detail_json TEXT DEFAULT '{}',
            seq INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            FOREIGN KEY (conv_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            conv_id INTEGER,
            state TEXT NOT NULL,
            substate TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            started_at TEXT DEFAULT (datetime('now', 'localtime')),
            updated_at TEXT DEFAULT (datetime('now', 'localtime')),
            ended_at TEXT,
            heartbeat_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state, started_at);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    ",
    )
    .unwrap();
    // 幂等迁移：旧库补 spec 版本戳列（ADR-018，Template Pack 资产化）。
    // 列已存在时报错可忽略；其余错误直接 panics（启动期暴露，不静默）。
    for ddl in [
        "ALTER TABLE format_history ADD COLUMN spec_version INTEGER",
        "ALTER TABLE format_history ADD COLUMN spec_hash TEXT",
        "ALTER TABLE messages ADD COLUMN result_stats_json TEXT",
        "ALTER TABLE messages ADD COLUMN file_path TEXT",
        // 2026-09-23 消息持久化补全：result 有损投影（planDetails/changes/产物路径/错误
        // 文案）导致重启/切会话后预览与「排版依据」丢失——四列一并落库，恢复端对齐
        "ALTER TABLE messages ADD COLUMN plan_details_json TEXT",
        "ALTER TABLE messages ADD COLUMN changes_json TEXT",
        "ALTER TABLE messages ADD COLUMN result_file_path TEXT",
        "ALTER TABLE messages ADD COLUMN result_error TEXT",
    ] {
        if let Err(e) = conn.execute(ddl, []) {
            let msg = e.to_string();
            if !msg.contains("duplicate column name") {
                panic!("format_history migration failed: {msg}");
            }
        }
    }
}

// ═══════════════════════════════════════════════════════
// Process management
// ═══════════════════════════════════════════════════════

#[cfg(target_os = "windows")]
/// 回填旧消息的 file_path（2026-08-26 文档指针持久化——老数据无路径，
/// 按 file_name 在 uploads/ 与 output/ 下匹配：后缀匹配 + 取最新 mtime 的候选）。
fn backfill_message_file_paths(conn: &rusqlite::Connection, db_path: &std::path::Path) {
    let base = db_path.parent().unwrap_or_else(|| std::path::Path::new("."));
    let dirs = [base.join("uploads"), base.join("output")];
    let mut stmt = match conn.prepare(
        "SELECT id, file_name FROM messages WHERE file_path IS NULL AND file_name IS NOT NULL",
    ) {
        Ok(s) => s,
        Err(_) => return,
    };
    let rows: Vec<(i64, String)> = stmt
        .query_map([], |r| Ok((r.get(0)?, r.get::<_, String>(1)?)))
        .map(|m| m.flatten().collect())
        .unwrap_or_default();
    drop(stmt);
    if rows.is_empty() {
        return;
    }
    for (id, name) in rows {
        let mut best: Option<(std::time::SystemTime, std::path::PathBuf)> = None;
        for dir in &dirs {
            let Ok(entries) = std::fs::read_dir(dir) else {
                continue;
            };
            for e in entries.flatten() {
                let fname = e.file_name().to_string_lossy().to_string();
                if fname.ends_with(&name) || fname == name {
                    let mtime = e
                        .metadata()
                        .and_then(|m| m.modified())
                        .unwrap_or(std::time::UNIX_EPOCH);
                    if best.as_ref().map(|(t, _)| mtime > *t).unwrap_or(true) {
                        best = Some((mtime, e.path()));
                    }
                }
            }
        }
        if let Some((_, path)) = best {
            let _ = conn.execute(
                "UPDATE messages SET file_path = ?1 WHERE id = ?2",
                rusqlite::params![path.display().to_string(), id],
            );
        }
    }
}


fn current_process_creation_time() -> Result<u64, String> {
    let mut creation = WindowsFileTime { low: 0, high: 0 };
    let mut exit = WindowsFileTime { low: 0, high: 0 };
    let mut kernel = WindowsFileTime { low: 0, high: 0 };
    let mut user = WindowsFileTime { low: 0, high: 0 };
    let ok = unsafe {
        GetProcessTimes(
            GetCurrentProcess(),
            &mut creation,
            &mut exit,
            &mut kernel,
            &mut user,
        )
    };
    if ok == 0 {
        return Err("无法读取父App进程创建时间".into());
    }
    Ok((u64::from(creation.high) << 32) | u64::from(creation.low))
}

#[cfg(not(target_os = "windows"))]
fn current_process_creation_time() -> Result<u64, String> {
    Ok(0)
}

/// 解析 EarlyZ 数据目录（2026-08-22 迁移能力：运行环境/产物从 C 盘
/// AppData 迁到安装目录，C 盘腾空间）。
///
/// 路径铁律：文件系统路径一律纯英文（品牌「早睡」仅作 UI 文案/窗口标题，
/// 路径含中文/空格/括号会使 msiexec TARGETDIR 解析失败（1639））。
///
/// 优先级：
/// 1. `<exe_dir>\config.json` 的 `"data_dir"` 字段（显式指定，最高优先）
/// 2. `<exe_dir>\data`（exe 所在目录可写——本地/便携安装模式，如 D:\EarlyZ）
/// 3. 回退 `%APPDATA%\EarlyZ`（exe 装在只读目录如 Program Files 的分发场景）
///
/// 设计：升级安装（NSIS 替换 app.exe/earlyz 资源）不动 data/ 子目录，
/// 数据与程序资源物理隔离；只读安装目录自动回退 AppData，分发不破坏。
fn resolve_data_dir(exe_dir: &std::path::Path) -> std::path::PathBuf {
    // 1) config.json 显式 data_dir
    if let Ok(cfg) = std::fs::read_to_string(exe_dir.join("config.json")) {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&cfg) {
            if let Some(d) = v.get("data_dir").and_then(|x| x.as_str()) {
                let p = std::path::PathBuf::from(d);
                if !p.as_os_str().is_empty() {
                    return p;
                }
            }
        }
    }
    // 2) dev 构建（exe 在 Cargo target\ 下）→ 一律 exe 旁 dev-data。
    //    （2026-08-23 拍板：debug 组件安装放 target\dev-data 而非 C 盘——
    //    不改回退 APPDATA，否则 355MB 资源绕道 C 盘中文路径且 msiexec 会
    //    因中文 TARGETDIR 报 1639）
    let exe_path = std::env::current_exe().unwrap_or_default();
    let in_target = exe_path.to_string_lossy().replace('\\', "/").contains("/target/");
    if in_target {
        let dev_data = exe_path
            .parent()
            .map(|p| p.join("dev-data"))
            .unwrap_or_else(|| exe_dir.join("dev-data"));
        let _ = std::fs::create_dir_all(&dev_data);
        return dev_data;
    }
    // 3) 安装目录可写 → 安装目录\data
    let local = exe_dir.join("data");
    let writable = std::fs::metadata(exe_dir)
        .map(|m| !m.permissions().readonly())
        .unwrap_or(false);
    if writable {
        return local;
    }
    // 4) 回退 APPDATA\EarlyZ（Program Files 等只读安装场景）
    let appdata = std::env::var("APPDATA").unwrap_or_default();
    std::path::Path::new(&appdata).join("EarlyZ")
}

fn legacy_data_dir() -> std::path::PathBuf {
    // 历史数据目录（按品牌年代排列，取存在的第一个）：
    // 1) 0.1.63 及以前：%APPDATA%\DocMind（最早）
    // 2) 改名后、路径英文化前：%APPDATA%\早睡 (EarlyZ)
    //    （2026-09-20 客户实锤：不卸载旧版直接装 v0.1.72 → C 盘残留
    //      AppData\Roaming\早睡 (EarlyZ，旧进程 8765 未被杀 + 组件探测仍读旧路径）
    // 3) 英文化后：%APPDATA%\EarlyZ（resolve_data_dir 兜底，非 legacy）
    let appdata = std::env::var("APPDATA").unwrap_or_default();
    let candidates = [
        std::path::Path::new(&appdata).join("DocMind"),
        std::path::Path::new(&appdata).join("早睡 (EarlyZ)"),
    ];
    candidates.iter().find(|p| p.is_dir()).cloned().unwrap_or_else(|| candidates[0].clone())
}

/// 旧版 APPDATA 数据自动迁移（2026-08-23 用户要求：老用户更新后自动搬移到
/// 安装位置并删除 C 盘旧占用）。
///
/// 触发条件：data_dir 尚无 python 组件标记（新位置无数据）且 APPDATA\DocMind
/// 存在 python 组件标记（旧数据在 C 盘）——不会误判新用户/已迁移用户。
///
/// 动作：APPDATA\DocMind 全量复制 → data_dir → 验证 python.exe 与组件标记
/// → 旧目录物理删除（用户明确要求同时腾出 C 盘空间）。失败则保留旧目录返回
/// false，调用方回退旧路径（老用户仍可用，不触发重新下载）。
fn auto_migrate_legacy_data(data_dir: &std::path::Path) -> bool {
    let legacy = legacy_data_dir();
    if legacy == data_dir {
        return false; // 同一位置（APPDATA 回退场景），无需迁移
    }
    let legacy_marker = legacy.join("python").join(".earlyz-complete.sha256");
    let new_marker = data_dir.join("python").join(".earlyz-complete.sha256");
    if !legacy_marker.is_file() || new_marker.is_file() {
        return false; // 非迁移场景：无旧数据 或 已迁移
    }
    // 复制全部内容（含隐藏标记文件）
    let result = (|| -> Result<(), String> {
        let _ = std::fs::create_dir_all(data_dir);
        std::fs::read_dir(&legacy)
            .map_err(|e| format!("读取旧数据目录失败: {}", e))?
            .filter_map(Result::ok)
            .map(|entry| entry.path())
            .for_each(|src| {
                let dst = data_dir.join(src.file_name().unwrap_or_default());
                if src.is_dir() {
                    let _ = copy_dir_all(&src, &dst);
                } else {
                    let _ = std::fs::copy(&src, &dst);
                }
            });
        // 验证迁移完整性：核心组件标记 + venv python
        if !data_dir.join("python").join(".earlyz-complete.sha256").is_file()
            || !data_dir.join("python").join("python.exe").is_file()
            || !data_dir.join("earlyz-venv").join("Scripts").join("python.exe").is_file()
        {
            return Err("迁移完整性验证失败（组件标记缺失）".to_string());
        }
        Ok(())
    })();
    match result {
        Ok(()) => {
            // 删除旧目录（用户要求腾空间）；失败仅告警不阻断
            match std::fs::remove_dir_all(&legacy) {
                Ok(()) => log::info!("旧 C 盘数据目录已删除: {}", legacy.display()),
                Err(e) => log::warn!("旧数据目录删除失败（保留可用）: {}: {}", legacy.display(), e),
            }
            true
        }
        Err(e) => {
            log::error!("旧数据自动迁移失败，回退旧路径: {}", e);
            false
        }
    }
}

/// 递归复制目录（std 无内置；用于数据迁移）。
fn copy_dir_all(src: &std::path::Path, dst: &std::path::Path) -> Result<(), String> {
    std::fs::create_dir_all(dst).map_err(|e| format!("创建目录失败 {}: {}", dst.display(), e))?;
    for entry in std::fs::read_dir(src).map_err(|e| format!("读取目录失败 {}: {}", src.display(), e))? {
        let entry = entry.map_err(|e| e.to_string())?;
        let ty = entry.file_type().map_err(|e| e.to_string())?;
        let src_path = entry.path();
        let dst_path = dst.join(entry.file_name());
        if ty.is_dir() {
            copy_dir_all(&src_path, &dst_path)?;
        } else {
            std::fs::copy(&src_path, &dst_path)
                .map_err(|e| format!("复制失败 {} → {}: {}", src_path.display(), dst_path.display(), e))?;
        }
    }
    Ok(())
}

/// 内置模板包缓存目录（2026-09-26）：模板资产搬服务端后，引擎从这里读模板。
/// 安装包不再带 `templates/`；`sync_templates` 把服务端下发的包写到这里。
fn templates_cache_dir(data_dir: &std::path::Path) -> std::path::PathBuf {
    data_dir.join("earlyz-templates").join("current")
}

/// 拉取/更新内置模板包（需登录态）。返回 {version, changed, files}。
///
/// 无离线宽限：调用方在失败时清空缓存目录 → 内置模板不可见（用户自己上传的模板不受影响）。
/// 客户端自校验：解压后按服务端 manifest 的 sha256 逐文件校验，不符即整体失败。
fn fetch_template_pack(
    dir: &std::path::Path,
    token: &str,
) -> Result<serde_json::Value, String> {
    const AUTH_BASE: &str = "https://baolongzhanshen.cn";
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(3))
        .timeout_read(std::time::Duration::from_secs(20))
        .build();
    let auth = format!("Bearer {}", token);

    let manifest_txt = agent
        .get(&format!("{}/api/templates/manifest", AUTH_BASE))
        .set("Authorization", &auth)
        .call()
        .map_err(|e| format!("获取模板清单失败：{}", e))?
        .into_string()
        .map_err(|e| format!("读取模板清单失败：{}", e))?;
    let manifest: serde_json::Value =
        serde_json::from_str(&manifest_txt).map_err(|e| format!("模板清单解析失败：{}", e))?;
    let version = manifest
        .get("version")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if version.is_empty() {
        return Err("服务端未返回模板版本".to_string());
    }
    let want: Vec<(String, u64, String)> = manifest
        .get("files")
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|f| {
                    Some((
                        f.get("name")?.as_str()?.to_string(),
                        f.get("size").and_then(|s| s.as_u64()).unwrap_or(0),
                        f.get("sha256").and_then(|s| s.as_str()).unwrap_or("").to_string(),
                    ))
                })
                .collect()
        })
        .unwrap_or_default();

    // 版本一致 → 已是最新（刚问过服务端，算同步成功）
    let stamp = dir.join("manifest.json");
    if stamp.is_file() {
        if let Ok(txt) = std::fs::read_to_string(&stamp) {
            if let Ok(cur) = serde_json::from_str::<serde_json::Value>(&txt) {
                if cur.get("version").and_then(|v| v.as_str()) == Some(version.as_str()) {
                    return Ok(serde_json::json!({
                        "version": version, "changed": false,
                        "files": want.iter().map(|(n, _, _)| n.clone()).collect::<Vec<_>>(),
                    }));
                }
            }
        }
    }

    let mut bytes: Vec<u8> = Vec::new();
    agent
        .get(&format!("{}/api/templates/pack?version={}", AUTH_BASE, version))
        .set("Authorization", &auth)
        .call()
        .map_err(|e| format!("下载模板包失败：{}", e))?
        .into_reader()
        .take(16 * 1024 * 1024)
        .read_to_end(&mut bytes)
        .map_err(|e| format!("读取模板包失败：{}", e))?;

    std::fs::create_dir_all(dir).map_err(|e| format!("创建模板缓存目录失败：{}", e))?;
    let mut archive = zip::ZipArchive::new(std::io::Cursor::new(bytes))
        .map_err(|e| format!("模板包解压失败：{}", e))?;
    let mut written: Vec<String> = Vec::new();
    for i in 0..archive.len() {
        let mut entry = archive.by_index(i).map_err(|e| format!("模板包条目损坏：{}", e))?;
        let name = entry.name().to_string();
        // 白名单 + 防路径穿越：只接受平面文件名
        let ok_name = (name.ends_with(".yaml") || name.ends_with(".yml"))
            && !name.contains('/')
            && !name.contains('\\')
            && !name.starts_with('.');
        if !ok_name {
            continue;
        }
        let mut buf = Vec::new();
        entry.read_to_end(&mut buf).map_err(|e| format!("读取 {} 失败：{}", name, e))?;
        // 完整性校验：大小 + sha256 都要对上服务端清单
        if let Some((_, size, sha)) = want.iter().find(|(n, _, _)| n == &name) {
            if *size != 0 && *size != buf.len() as u64 {
                return Err(format!("{} 大小不符（服务端 {} 实际 {}）", name, size, buf.len()));
            }
            if !sha.is_empty() {
                let got = format!("{:x}", sha2::Sha256::digest(&buf));
                if &got != sha {
                    return Err(format!("{} 校验失败（sha256 不符）", name));
                }
            }
        }
        std::fs::write(dir.join(&name), &buf)
            .map_err(|e| format!("写入 {} 失败：{}", name, e))?;
        written.push(name);
    }
    if written.is_empty() {
        return Err("模板包为空".to_string());
    }
    let stamp_json = serde_json::json!({
        "version": version,
        "fetched_at": std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0),
        "files": written,
    });
    std::fs::write(
        &stamp,
        serde_json::to_string_pretty(&stamp_json).unwrap_or_default(),
    )
    .map_err(|e| format!("写入模板版本戳失败：{}", e))?;
    log::info!("templates pack synced: version={} files={:?}", version, written);
    Ok(serde_json::json!({ "version": version, "changed": true, "files": written }))
}

/// 同步内置模板包（前端在登录后 / 起任务前调用）。
///
/// token 优先取前端传的新鲜 access token，缺省读本地 SQLite 的 auth_token。
/// 无离线宽限：失败即清空缓存目录并报错——内置模板需联网获取。
#[tauri::command]
fn sync_templates(
    token: Option<String>,
    state: tauri::State<AppState>,
) -> Result<serde_json::Value, String> {
    let dir = templates_cache_dir(&state.data_dir);
    let tok = match token.filter(|t| !t.trim().is_empty()) {
        Some(t) => t,
        None => match secure_storage::SecureStore::new(state.db.clone()).get_secure("auth_token") {
            Ok(t) => t,
            Err(e) => {
                let _ = std::fs::remove_dir_all(&dir);
                let _ = std::fs::create_dir_all(&dir);
                return Err(e);
            }
        },
    };
    if tok.trim().is_empty() {
        // 未登录 → 视为没有内置模板（无离线宽限 + 不泄露）：连旧缓存一起清掉
        let _ = std::fs::remove_dir_all(&dir);
        let _ = std::fs::create_dir_all(&dir);
        return Err("未登录：内置模板需要登录后从服务端获取".to_string());
    }
    match fetch_template_pack(&dir, &tok) {
        Ok(v) => Ok(v),
        Err(e) => {
            let _ = std::fs::remove_dir_all(&dir);
            let _ = std::fs::create_dir_all(&dir);
            Err(e)
        }
    }
}

/// P1（2026-10-09）：引擎完整性校验（fail-closed）。
/// - 期望哈希为空（dev / 打包时 dist 缺失）→ 跳过校验（Ok）。
/// - 哈希匹配 → Ok；不匹配或无法读取 → Err（调用方拒绝拉起引擎，不做 Python 回退）。
fn verify_engine_integrity(server_exe: &std::path::Path, expect: &str) -> Result<(), String> {
    if expect.is_empty() {
        return Ok(());
    }
    match sha256::sha256_file(server_exe) {
        Ok(d) => {
            let got = sha256::hex(&d);
            if got != expect {
                Err(format!(
                    "引擎完整性校验失败：引擎文件已被修改或损坏，请从官网重新安装。expected={}.. got={}..",
                    &expect[..12],
                    &got[..12]
                ))
            } else {
                Ok(())
            }
        }
        Err(e) => Err(format!("引擎完整性校验无法执行：{}", e)),
    }
}

fn spawn_python(
    project_root: &str,
    data_dir: &std::path::Path,
    hide_console: bool,
    lifecycle_token: &str,
) -> Result<Child, String> {
    // dev 构建（exe 在 Cargo target\ 下）：Python 代码走仓库实时源码
    // （2026-08-23 debug app「倒退」实锤：构建快照 target\debug\earlyz\api
    //  是构建时的旧代码，改完仓库代码 debug 不生效——向上找仓库根即改即生效）。
    // Nuitka 迁移（2026-08-27）：生产优先编译产物 earlyz\server\server.exe
    // （standalone 目录、无明文 .py），仅 dev（target\ 构建或产物缺失）回退解释器链。
    let mut project_root_dev: Option<String> = None;
    let exe_path = std::env::current_exe().unwrap_or_default();
    let in_target = exe_path.to_string_lossy().replace('\\', "/").contains("/target/");
    if in_target {
        let mut repo = exe_path.as_path();
        for _ in 0..5 {
            repo = repo.parent().unwrap_or(repo);
        }
        if repo.join("api").join("server.py").exists() {
            project_root_dev = Some(repo.to_string_lossy().to_string());
        }
    }
    let project_root = project_root_dev.as_deref().unwrap_or(project_root);
    let root_path = std::path::Path::new(project_root);
    // 数据根由启动入口解析一次（含迁移回退）；不得把它当资源根或再次 resolve。

    // 内置模板包改服务端下发（2026-09-26）：安装包不再带 templates/，引擎读缓存目录。
    // 引擎按请求实时读目录 → sync_templates 写完文件即生效，无需重启引擎。
    let templates_dir = templates_cache_dir(data_dir);
    let _ = std::fs::create_dir_all(&templates_dir);
    let parent_created = current_process_creation_time()?.to_string();

    // ① 编译产物优先：安装版 resources 布局 <root>\earlyz\server\server.exe
    //    （tauri build 前由 scripts/build_nuitka.py 生成 build-nuitka/server.dist/）。
    //    exe 自带运行时与依赖；DATA_DIR/TEMPLATES_DIR 与生命周期凭据仍走 env 继承，
    //    父进程校验/watchdog/shutdown 协议不变。cwd=dist 目录。
    let server_exe = root_path.join("earlyz").join("server").join("server.exe");
    if !in_target && server_exe.is_file() {
        // P1（2026-10-09）：引擎完整性校验——期望哈希在打包时由 build.rs 嵌入。
        // 不匹配 = 引擎文件被篡改/损坏 → 拒绝拉起（fail-closed，不做 Python 回退）。
        let expect_engine = env!("EARLYZ_ENGINE_SHA256");
        if expect_engine.is_empty() {
            log::warn!("engine integrity: expected hash EMPTY (dist missing at build time)");
        } else if let Err(err) = verify_engine_integrity(&server_exe, expect_engine) {
            log::error!("engine integrity check: {}", err);
            return Err(err);
        } else {
            log::info!("engine integrity check OK");
        }
        let mut cmd = Command::new(&server_exe);
                cmd.current_dir(server_exe.parent().unwrap_or(root_path))
                    .env("EARLYZ_DATA_DIR", data_dir)
                    .env("EARLYZ_TEMPLATES_DIR", &templates_dir)
                    .env("EARLYZ_OCR_MODELS", data_dir.join("ocr-models").to_string_lossy().to_string())
                    .env("EARLYZ_PARENT_PID", std::process::id().to_string())
            .env("EARLYZ_PARENT_CREATED", &parent_created)
            .env("EARLYZ_LIFECYCLE_TOKEN", lifecycle_token)
            .env_remove("PYTHONPATH")
            .env_remove("VIRTUAL_ENV")
            .env_remove("PYTHONHOME")
            // P2（2026-10-09）：剥离引擎级控制/绕过变量（白名单原则——app 有意设置的
            // 6 个变量之外，用户级环境变量一律不得直通引擎，杜绝 Track A 式重定向）。
            .env_remove("EARLYZ_ALLOW_UNMANAGED")
            .env_remove("EARLYZ_AUTH_BASE")
            .env_remove("EARLYZ_AUTH_TIMEOUT")
            .env_remove("EARLYZ_PORT")
            .env_remove("EARLYZ_APP_VERSION")
            .env_remove("EARLYZ_OCR_PROVIDER")
            .env_remove("EARLYZ_RENDER_PROVIDER")
            .env_remove("EARLYZ_OFFICECLI")
            .env_remove("EARLYZ_SKIP_WORD_RENDER")
            .env_remove("EARLYZ_PREVIEW_CACHE_DIR");

        #[cfg(target_os = "windows")]
        if hide_console {
            cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }

        match cmd.spawn() {
            Ok(child) => {
                log::info!(
                    "Compiled server started: pid={}, exe={}",
                    child.id(),
                    server_exe.display()
                );
                return Ok(child);
            }
            Err(e) => {
                log::warn!("server.exe spawn failed ({}); falling back to python interpreter", e);
            }
        }
    }

    // ② 回退：python 解释器跑源码（dev 链路 / 编译产物缺失兜底）
    let server_py_old = root_path.join("earlyz").join("api").join("server.py");
    // dev 仓库实时路径：project_root=仓库根时 server.py 在根\api\（非 earlyz\api）
    let server_py = if server_py_old.exists() {
        server_py_old
    } else {
        root_path.join("api").join("server.py")
    };

    // 早睡 (EarlyZ) 专属 venv 优先（跟随项目）；其次 D:\Python 独立解释器；最后系统 python。
    // 不再使用 Hermes venv —— 避免与 Hermes 环境耦合（Hermes 一动 早睡 (EarlyZ) 就崩）。
    let managed_venv = data_dir
        .join("earlyz-venv")
        .join("Scripts")
        .join("python.exe")
        .to_string_lossy()
        .to_string();
    let earlyz_venv = root_path
        .join("earlyz")
        .join(".venv")
        .join("Scripts")
        .join("python.exe")
        .to_string_lossy()
        .to_string();
    let candidates: Vec<String> = vec![
        managed_venv, // 托管 venv（用户机器优先）
        earlyz_venv,  // 开发用项目 .venv
        r"D:\Python\python.exe".to_string(),
        "python".to_string(),
        "python3.11".to_string(),
        "python3".to_string(),
    ];

    let mut last_err = String::new();
    for exe in &candidates {
        // 清除全局 PYTHONPATH/VIRTUAL_ENV 污染（系统里为 Hermes 设了全局 PYTHONPATH，
        // 否则会把 Hermes 的 site-packages 注入进来），保证 早睡 (EarlyZ) 只用自己 venv 的包。
        let mut check = Command::new(exe);
        check
            .args([
                "-c",
                "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)",
            ])
            .env_remove("PYTHONPATH")
            .env_remove("VIRTUAL_ENV")
            .env_remove("PYTHONHOME");
        // 2026-10-18：版本探测同样要 CREATE_NO_WINDOW——否则每试一个候选
        // python 就闪一次命令提示符（用户实测启动时闪几下）。
        #[cfg(target_os = "windows")]
        check.creation_flags(0x08000000);
        match check.status() {
            Ok(status) if status.success() => {
                let mut cmd = Command::new(exe);
                                cmd.arg(&server_py)
                                    .current_dir(server_py.parent().unwrap())
                                    .env("EARLYZ_DATA_DIR", data_dir)
                                    .env("EARLYZ_TEMPLATES_DIR", &templates_dir)
                                    .env("EARLYZ_OCR_MODELS", data_dir.join("ocr-models").to_string_lossy().to_string())
                                    .env("EARLYZ_PARENT_PID", std::process::id().to_string())
                    .env("EARLYZ_PARENT_CREATED", &parent_created)
                    .env("EARLYZ_LIFECYCLE_TOKEN", lifecycle_token)
                    .env_remove("PYTHONPATH")
                    .env_remove("VIRTUAL_ENV")
                    .env_remove("PYTHONHOME")
                    // P2（2026-10-09）：同站点①，剥离引擎级控制/绕过变量
                    .env_remove("EARLYZ_ALLOW_UNMANAGED")
                    .env_remove("EARLYZ_AUTH_BASE")
                    .env_remove("EARLYZ_AUTH_TIMEOUT")
                    .env_remove("EARLYZ_PORT")
                    .env_remove("EARLYZ_APP_VERSION")
                    .env_remove("EARLYZ_OCR_PROVIDER")
                    .env_remove("EARLYZ_RENDER_PROVIDER")
                    .env_remove("EARLYZ_OFFICECLI")
                    .env_remove("EARLYZ_SKIP_WORD_RENDER")
                    .env_remove("EARLYZ_PREVIEW_CACHE_DIR");

                #[cfg(target_os = "windows")]
                if hide_console {
                    cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
                }

                match cmd.spawn() {
                    Ok(child) => {
                        log::info!("Python server started: pid={}, exe={}", child.id(), exe);
                        return Ok(child);
                    }
                    Err(e) => {
                        last_err = format!("{}: {}", exe, e);
                    }
                }
            }
            Ok(_) => {
                last_err = format!("{}: Python version too old (need >=3.10)", exe);
            }
            Err(e) => {
                last_err = format!("{}: {}", exe, e);
            }
        }
    }
    Err(format!("Failed to start Python: {}", last_err))
}

fn is_port_open(port: u16) -> bool {
    std::net::TcpStream::connect_timeout(
        &format!("127.0.0.1:{}", port).parse().unwrap(),
        std::time::Duration::from_millis(300),
    )
    .is_ok()
}

fn wait_for_port_release(port: u16, timeout: std::time::Duration) -> bool {
    let started = std::time::Instant::now();
    while is_port_open(port) && started.elapsed() < timeout {
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    !is_port_open(port)
}

fn lifecycle_proof(lifecycle_token: &str, action: &str, challenge: &str) -> String {
    let mut mac = <Hmac<sha2::Sha256> as Mac>::new_from_slice(lifecycle_token.as_bytes())
        .expect("HMAC accepts keys of any size");
    mac.update(format!("{}:{}", action, challenge).as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

fn random_lifecycle_challenge() -> String {
    let mut bytes = [0_u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    hex::encode(bytes)
}

const MAX_LIFECYCLE_RESPONSE_BYTES: u64 = 4096;

fn verify_python_lifecycle(
    agent: &ureq::Agent,
    lifecycle_token: &str,
    purpose: &str,
) -> Result<String, String> {
    let mut request = agent.get(&format!(
        "http://127.0.0.1:8765/api/lifecycle?purpose={}",
        purpose
    ));
    if purpose == "shutdown" {
        let request_challenge = random_lifecycle_challenge();
        let request_proof =
            lifecycle_proof(lifecycle_token, "request-shutdown", &request_challenge);
        request = request
            .set("X-EarlyZ-Lifecycle-Request-Challenge", &request_challenge)
            .set("X-EarlyZ-Lifecycle-Request-Proof", &request_proof);
    }
    let response = request
        .call()
        .map_err(|error| format!("Python生命周期探测失败: {}", error))?;
    let mut body = Vec::new();
    response
        .into_reader()
        .take(MAX_LIFECYCLE_RESPONSE_BYTES + 1)
        .read_to_end(&mut body)
        .map_err(|error| format!("读取Python生命周期响应失败: {}", error))?;
    if body.len() as u64 > MAX_LIFECYCLE_RESPONSE_BYTES {
        return Err("Python生命周期响应超过4KB上限".into());
    }
    let body = String::from_utf8(body)
        .map_err(|error| format!("Python生命周期响应不是UTF-8: {}", error))?;
    let value: serde_json::Value = serde_json::from_str(&body)
        .map_err(|error| format!("解析Python生命周期响应失败: {}", error))?;
    if value.get("status").and_then(|v| v.as_str()) != Some("ok") {
        return Err("Python生命周期响应状态无效".into());
    }
    let challenge = value
        .get("challenge")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "Python生命周期响应缺少challenge".to_string())?;
    if challenge.len() != 64 || hex::decode(challenge).map_or(true, |bytes| bytes.len() != 32) {
        return Err("Python生命周期challenge格式无效".into());
    }
    let provided = value
        .get("proof")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "Python生命周期响应缺少proof".to_string())?;
    let expected = lifecycle_proof(lifecycle_token, "lifecycle", &challenge);
    if provided != expected {
        return Err("Python生命周期proof校验失败".into());
    }
    Ok(challenge.to_string())
}

fn request_python_shutdown(agent: &ureq::Agent, lifecycle_token: &str) -> Result<(), String> {
    let challenge = verify_python_lifecycle(agent, lifecycle_token, "shutdown")?;
    let proof = lifecycle_proof(lifecycle_token, "shutdown", &challenge);
    agent
        .post("http://127.0.0.1:8765/api/shutdown")
        .set("X-EarlyZ-Lifecycle-Challenge", &challenge)
        .set("X-EarlyZ-Lifecycle-Proof", &proof)
        .call()
        .map_err(|error| format!("请求Python服务退出失败: {}", error))?;
    Ok(())
}

fn wait_for_python_health(
    child: &mut Child,
    lifecycle_token: &str,
    timeout: std::time::Duration,
) -> Result<(), String> {
    let started = std::time::Instant::now();
    let agent = ureq::AgentBuilder::new()
        .timeout(std::time::Duration::from_secs(2))
        .timeout_connect(std::time::Duration::from_millis(500))
        .timeout_read(std::time::Duration::from_secs(1))
        .build();
    let mut last_lifecycle_error = "尚未收到生命周期响应".to_string();
    while started.elapsed() < timeout {
        if let Some(status) = child
            .try_wait()
            .map_err(|e| format!("检查Python进程失败: {}", e))?
        {
            return Err(format!("Python服务提前退出: {:?}", status.code()));
        }
        match verify_python_lifecycle(&agent, lifecycle_token, "health") {
            Ok(_) => return Ok(()),
            Err(error) => last_lifecycle_error = error,
        }
        std::thread::sleep(std::time::Duration::from_millis(250));
    }
    Err(format!(
        "Python服务启动后{}秒内未通过生命周期proof健康检查，最后错误: {}",
        timeout.as_secs(),
        last_lifecycle_error
    ))
}

fn restore_child_if_running(slot: &Mutex<Option<Child>>, mut child: Child) {
    let should_restore = match child.try_wait() {
        Ok(Some(_)) => false,
        Ok(None) | Err(_) => true,
    };
    if should_restore {
        *slot.lock().unwrap() = Some(child);
    }
}

// ═══════════════════════════════════════════════════════
// Tauri commands
// ═══════════════════════════════════════════════════════

#[tauri::command]
fn get_service_status(state: tauri::State<AppState>) -> Vec<ServiceStatus> {
    vec![ServiceStatus {
        name: "Python".into(),
        running: is_port_open(8765),
        port: 8765,
        pid: state
            .python_process
            .lock()
            .unwrap()
            .as_ref()
            .map(|c| c.id()),
    }]
}

#[tauri::command]
fn restart_service(name: String, state: tauri::State<AppState>) -> Result<String, String> {
    let _lifecycle = state.python_lifecycle.lock().unwrap();
    let hide_console = !*state.show_console.lock().unwrap();
    match name.as_str() {
        "python" => {
                    if let Some(mut child) = state.python_process.lock().unwrap().take() {
                        if let Err(error) = terminate_tracked_python(&mut child, &state.device_secret) {
                            restore_child_if_running(&state.python_process, child);
                            return Err(error);
                        }
                    }
                    let _ = wait_for_port_release(8765, std::time::Duration::from_secs(3));
                    if is_port_open(8765) {
                        // 2026-09-20 客户实锤：不卸载旧版直接装新版本 → 旧版残留 python 服务
                        // （含改名期中文路径 %APPDATA%\早睡 (EarlyZ)）占着 8765，旧进程未被杀、
                        // 状态页永远显示旧组件路径。此处先按路径清理早睡托管的残留进程
                        // （限定 data_dir/AppData 下 python/venv/libreoffice，不会误杀其他程序），
                        // 再等待端口释放；仍占用才拒绝（真正的第三方程序占端口场景）。
                        kill_managed_component_processes();
                        let _ = wait_for_port_release(8765, std::time::Duration::from_secs(5));
                    }
                    if is_port_open(8765) {
                        return Err("端口 8765 被其他程序占用，早睡无法启动排版服务（不会强杀该程序）。请重启电脑后再打开早睡；若重启后仍失败，请截图联系客服。".into());
                    }
            let mut child = spawn_python(&state.project_root, &state.data_dir, hide_console, &state.device_secret)?;
            if let Err(health_error) = wait_for_python_health(
                &mut child,
                &state.device_secret,
                std::time::Duration::from_secs(15),
            ) {
                if let Err(cleanup_error) =
                    terminate_tracked_python(&mut child, &state.device_secret)
                {
                    restore_child_if_running(&state.python_process, child);
                    return Err(format!("{}；清理失败: {}", health_error, cleanup_error));
                }
                return Err(health_error);
            }
            let pid = child.id();
            *state.python_process.lock().unwrap() = Some(child);
            Ok(format!("Python服务健康检查通过 (pid={})", pid))
        }
        _ => Err(format!("Unknown service: {}", name)),
    }
}

#[tauri::command]
fn get_local_state(state: tauri::State<AppState>) -> Result<LocalState, String> {
    let db = state.db.lock().unwrap();
    let get_val = |key: &str| -> String {
        db.query_row(
            "SELECT value FROM local_state WHERE key = ?1",
            [key],
            |row| row.get(0),
        )
        .unwrap_or_default()
    };

    Ok(LocalState {
        device_id: state.device_id.clone(),
        activated: get_val("activated") == "true",
        credits: get_val("credits").parse().unwrap_or(0),
        plan: get_val("plan"),
    })
}

#[tauri::command]
fn set_local_setting(
    key: String,
    value: String,
    state: tauri::State<AppState>,
) -> Result<(), String> {
    // 敏感字段使用 DPAPI 加密存储
    if secure_storage::is_sensitive_key(&key) {
        let store = secure_storage::SecureStore::new(state.db.clone());
        return store.set_secure(&key, &value);
    }

    let db = state.db.lock().map_err(|e| e.to_string())?;
    db.execute(
        "INSERT OR REPLACE INTO local_state (key, value) VALUES (?1, ?2)",
        rusqlite::params![key, value],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn get_local_setting(key: String, state: tauri::State<AppState>) -> Result<Option<String>, String> {
    // 敏感字段从 DPAPI 加密存储读取（自动迁移明文）
    if secure_storage::is_sensitive_key(&key) {
        let store = secure_storage::SecureStore::new(state.db.clone());
        let value = store.get_secure(&key)?;
        return Ok(if value.is_empty() { None } else { Some(value) });
    }

    let db = state.db.lock().unwrap();
    let mut stmt = db
        .prepare("SELECT value FROM local_state WHERE key = ?1")
        .map_err(|e| e.to_string())?;
    let mut rows = stmt.query([key]).map_err(|e| e.to_string())?;
    if let Some(row) = rows.next().map_err(|e| e.to_string())? {
        let v: String = row.get(0).map_err(|e| e.to_string())?;
        Ok(Some(v))
    } else {
        Ok(None)
    }
}

#[tauri::command]
fn get_format_history(
    limit: usize,
    state: tauri::State<AppState>,
) -> Result<Vec<FormatRecord>, String> {
    let db = state.db.lock().unwrap();
    let mut stmt = db
        .prepare(
            "SELECT id, filename, COALESCE(file_path, filename) as download_path, tool, fixed_count, remaining, template_id, status, created_at, spec_version, spec_hash
         FROM format_history ORDER BY created_at DESC LIMIT ?1",
        )
        .map_err(|e| e.to_string())?;

    let records = stmt
        .query_map([limit as i64], |row| {
            Ok(FormatRecord {
                id: row.get(0)?,
                filename: row.get(1)?,
                file_path: row.get(2)?,
                tool: row.get(3)?,
                fixed_count: row.get(4)?,
                remaining: row.get(5)?,
                template_name: row.get(6)?,
                status: row.get(7)?,
                created_at: row.get(8)?,
                spec_version: row.get(9)?,
                spec_hash: row.get(10)?,
            })
        })
        .map_err(|e| e.to_string())?
        .filter_map(|r| r.ok())
        .collect();

    Ok(records)
}

#[tauri::command]
fn add_format_record(
    filename: String,
    tool: String,
    template_id: Option<String>,
    fixed_count: Option<i64>,
    status: Option<String>,
    file_path: Option<String>,
    spec_version: Option<i64>,
    spec_hash: Option<String>,
    state: tauri::State<AppState>,
) -> Result<i64, String> {
    let db = state.db.lock().unwrap();
    db.execute(
        "INSERT INTO format_history (filename, file_path, tool, template_id, fixed_count, status, spec_version, spec_hash, created_at)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, datetime('now', 'localtime'))",
        rusqlite::params![
            filename,
            file_path,
            tool,
            template_id,
            fixed_count.unwrap_or(0),
            status.unwrap_or_else(|| "done".to_string()),
            spec_version,
            spec_hash,
        ],
    ).map_err(|e| e.to_string())?;
    Ok(db.last_insert_rowid())
}

#[tauri::command]
fn delete_format_record(id: i64, state: tauri::State<AppState>) -> Result<(), String> {
    let db = state.db.lock().unwrap();
    let affected = db
        .execute(
            "DELETE FROM format_history WHERE id = ?1",
            rusqlite::params![id],
        )
        .map_err(|e| e.to_string())?;
    if affected == 0 {
        return Err(format!("未找到 id={} 的记录", id));
    }
    Ok(())
}

// ═══════════════════════════════════════════════════════
// 会话（Conversation）与消息（Message）CRUD
// ═══════════════════════════════════════════════════════

#[tauri::command]
fn create_conversation(
    title: Option<String>,
    state: tauri::State<AppState>,
) -> Result<Conversation, String> {
    let db = state.db.lock().unwrap();
    let title = title.unwrap_or_else(|| "新对话".to_string());
    db.execute(
        "INSERT INTO conversations (title) VALUES (?1)",
        rusqlite::params![title],
    )
    .map_err(|e| e.to_string())?;
    let id = db.last_insert_rowid();
    let conv = db
        .query_row(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?1",
            [id],
            |row| {
                Ok(Conversation {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    created_at: row.get(2)?,
                    updated_at: row.get(3)?,
                })
            },
        )
        .map_err(|e| e.to_string())?;
    Ok(conv)
}

#[tauri::command]
fn list_conversations(
    limit: usize,
    state: tauri::State<AppState>,
) -> Result<Vec<Conversation>, String> {
    let db = state.db.lock().unwrap();
    let mut stmt = db
        .prepare(
            "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC, id DESC LIMIT ?1",
        )
        .map_err(|e| e.to_string())?;
    let convs = stmt
        .query_map([limit as i64], |row| {
            Ok(Conversation {
                id: row.get(0)?,
                title: row.get(1)?,
                created_at: row.get(2)?,
                updated_at: row.get(3)?,
            })
        })
        .map_err(|e| e.to_string())?
        .filter_map(|r| r.ok())
        .collect();
    Ok(convs)
}

#[tauri::command]
fn get_messages(
    conv_id: i64,
    state: tauri::State<AppState>,
) -> Result<Vec<ChatMessage>, String> {
    let db = state.db.lock().unwrap();
    let mut stmt = db
        .prepare(
            "SELECT id, conv_id, role, content, file_name, file_size, file_path,
                    result_success, result_filename, result_stats_json,
                    plan_details_json, changes_json, result_file_path, result_error,
                    errors_json, timestamp
             FROM messages WHERE conv_id = ?1 ORDER BY timestamp ASC",
        )
        .map_err(|e| e.to_string())?;
    let msgs = stmt
        .query_map([conv_id], |row| {
            Ok(ChatMessage {
                id: row.get(0)?,
                conv_id: row.get(1)?,
                role: row.get(2)?,
                content: row.get(3)?,
                file_name: row.get(4)?,
                file_size: row.get(5)?,
                file_path: row.get(6)?,
                result_success: row.get(7)?,
                result_filename: row.get(8)?,
                result_stats_json: row.get(9)?,
                plan_details_json: row.get(10)?,
                changes_json: row.get(11)?,
                result_file_path: row.get(12)?,
                result_error: row.get(13)?,
                errors_json: row.get(14)?,
                timestamp: row.get(15)?,
            })
        })
        .map_err(|e| e.to_string())?
        .filter_map(|r| r.ok())
        .collect();
    Ok(msgs)
}

#[tauri::command]
fn add_message(
    conv_id: i64,
    role: String,
    content: String,
    file_name: Option<String>,
    file_size: Option<i64>,
    file_path: Option<String>,
    result_success: Option<bool>,
    result_filename: Option<String>,
    result_stats_json: Option<String>,
    plan_details_json: Option<String>,
    changes_json: Option<String>,
    result_file_path: Option<String>,
    result_error: Option<String>,
    errors_json: Option<String>,
    touch: Option<bool>,
    state: tauri::State<AppState>,
) -> Result<i64, String> {
    let db = state.db.lock().unwrap();
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64;
    db.execute(
        "INSERT INTO messages (conv_id, role, content, file_name, file_size, file_path,
         result_success, result_filename, result_stats_json,
         plan_details_json, changes_json, result_file_path, result_error,
         errors_json, timestamp)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15)",
        rusqlite::params![
            conv_id,
            role,
            content,
            file_name,
            file_size,
            file_path,
            result_success.map(|b| b as i64),
            result_filename,
            result_stats_json,
            plan_details_json,
            changes_json,
            result_file_path,
            result_error,
            errors_json,
            timestamp,
        ],
    )
    .map_err(|e| e.to_string())?;
    // touch conversation updated_at：仅用户真正发送新消息时置顶列表
    // （切换会话时的批量历史保存 touch=false，点击查看不改变列表顺序）
    // 2026-08-26 UX：会话标题=文档名(如有)/首句 + " · HH:mm"——同名会话可区分（用户点名「帮我进行全文排版」同名混淆）
    if touch.unwrap_or(true) {
        let _ = db.execute(
            "UPDATE conversations SET updated_at = datetime('now','localtime'), title = CASE
                WHEN title = '新对话' AND ?1 != '' THEN
                    CASE WHEN ?3 IS NOT NULL AND ?3 != '' THEN
                        '排版 · ' || substr(?3, 1, 30) || ' · ' || substr(datetime('now','localtime'), 12, 5)
                    ELSE substr(?1, 1, 30) || ' · ' || substr(datetime('now','localtime'), 12, 5) END
                ELSE title END
             WHERE id = ?2",
            rusqlite::params![content, conv_id, file_name],
        );
    }
    Ok(db.last_insert_rowid())
}

#[tauri::command]
fn update_conversation_title(
    conv_id: i64,
    title: String,
    state: tauri::State<AppState>,
) -> Result<(), String> {
    let db = state.db.lock().unwrap();
    db.execute(
        "UPDATE conversations SET title = ?1, updated_at = datetime('now','localtime') WHERE id = ?2",
        rusqlite::params![title, conv_id],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn delete_conversation(
    conv_id: i64,
    state: tauri::State<AppState>,
) -> Result<(), String> {
    let db = state.db.lock().unwrap();
    db.execute(
        "DELETE FROM conversations WHERE id = ?1",
        rusqlite::params![conv_id],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn toggle_console(state: tauri::State<AppState>) -> Result<bool, String> {
    let mut show = state.show_console.lock().unwrap();
    *show = !*show;
    log::info!("Console visibility toggled: show_console={}", *show);
    Ok(*show)
}

#[tauri::command]
fn get_show_console(state: tauri::State<AppState>) -> Result<bool, String> {
    Ok(*state.show_console.lock().unwrap())
}

// ═══════════════════════════════════════════════════════
// LibreOffice Portable 自动下载/检测
// ═══════════════════════════════════════════════════════

const PYTHON_RUNTIME_SHA256: &str =
    "a3f4fbff465c18f9f31c58820ad17760ac4f11a5b84f1ef46e2842f947822a1c";
const EARLYZ_VENV_SHA256: &str =
    "8309a0550fdb48d9d66d2c04f56191939df557a650129e7ec3288c2513da34cf";
const LIBREOFFICE_MSI_SHA256: &str =
    "202f26cda071c5aa4996a5a28412fddceb3891dceb0366982c62650456c0730f";
const LIBREOFFICE_MSI_SIZE: u64 = 372_539_392;
const MAX_DOWNLOAD_BYTES: u64 = 600 * 1024 * 1024;

/// 流式算文件 SHA-256（大文件不整读进内存）并与期望值比对。
fn verify_file_sha256(path: &std::path::Path, expected_sha256: &str) -> Result<(), String> {
    use sha2::Digest;
    use std::io::Read;
    let mut f = std::fs::File::open(path).map_err(|e| format!("打开失败: {}", e))?;
    let mut hasher = sha2::Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf).map_err(|e| format!("读取失败: {}", e))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let actual = hex::encode(hasher.finalize());
    if !actual.eq_ignore_ascii_case(expected_sha256) {
        return Err(format!("SHA-256 不符: expected={}, actual={}", expected_sha256, actual));
    }
    Ok(())
}

fn verify_sha256(data: &[u8], expected_sha256: &str) -> Result<(), String> {
    if expected_sha256.len() != 64 || !expected_sha256.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("SHA-256格式无效".into());
    }
    let actual = hex::encode(sha2::Sha256::digest(data));
    if !actual.eq_ignore_ascii_case(expected_sha256) {
        return Err(format!(
            "SHA-256校验失败: expected={}, actual={}",
            expected_sha256, actual
        ));
    }
    Ok(())
}

/// 文件版 SHA-256 匹配检查（用于缓存 MSI 复用判断；文件缺失/读取失败返回 false）。
fn file_sha256_matches(path: &std::path::Path, expected_sha256: &str) -> bool {
    let Ok(bytes) = std::fs::read(path) else {
        return false;
    };
    verify_sha256(&bytes, expected_sha256).is_ok()
}

/// LibreOffice 解包版依赖的 VC++ 2015-2022 x64 运行库 DLL 清单。
/// msiexec /a 只解包不装前置，干净机器上 soffice 启动即 0xC0000142（DLL 初始化失败）。
const VC_RUNTIME_DLLS: [&str; 8] = [
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "concrt140.dll",
];

/// 把 VC++ 2015-2022 x64 运行库 DLL 部署到 soffice 同目录（免 UAC、不污染系统）。
/// Windows 加载器优先搜索 exe 同目录，避免干净机器或旧版系统 Runtime 导致 0xC0000142。
///
/// 不能使用 vc_redist.exe /layout：该参数实测只复制 bootstrapper 自身，不会生成 MSI，
/// 旧实现随后必然报“VC++ 布局中未找到 MSI”。这里改用固定版本 DLL ZIP，SHA-256
/// 校验后只提取白名单文件，既不执行下载内容，也不写系统目录。
fn deploy_vc_runtime_to(soffice_dir: &std::path::Path) -> Result<(), String> {
    const VC_RUNTIME_ZIP_SHA256: &str =
        "a38f93bb97f4b8adf6b86918bd2cecd5dc4acde9e62545256cd66c38448031f9";
    const VC_RUNTIME_URLS: [&str; 2] = [
        "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/vc-runtime-14.44.35211-x64.zip",
        "https://baolongzhanshen.cn/mirrors/vc-runtime-14.44.35211-x64.zip",
    ];

    log::info!(
        "Deploying app-local VC++ runtime alongside LibreOffice ({})...",
        soffice_dir.display()
    );
    let agent = download_agent();
    let mut body = Vec::new();
    let mut last_err = String::new();
    for url in VC_RUNTIME_URLS {
        match download_file_with_progress(url, &agent, None, "vc-runtime", 0) {
            Ok(data) if data.len() > 100_000 => {
                if verify_sha256(&data, VC_RUNTIME_ZIP_SHA256).is_ok() {
                    body = data;
                    break;
                }
                last_err = format!("{} SHA-256 校验失败", url);
            }
            Ok(data) => last_err = format!("{} 返回内容异常（{} bytes）", url, data.len()),
            Err(e) => last_err = format!("{}: {}", url, e),
        }
    }
    if body.is_empty() {
        return Err(format!("VC++ 运行库下载失败: {}", last_err));
    }
    verify_sha256(&body, VC_RUNTIME_ZIP_SHA256)?;
    std::fs::create_dir_all(soffice_dir)
        .map_err(|e| format!("创建 LibreOffice program 目录失败: {}", e))?;

    let cursor = std::io::Cursor::new(body);
    let mut archive = zip::ZipArchive::new(cursor)
        .map_err(|e| format!("打开 VC++ 运行库压缩包失败: {}", e))?;
    for dll in VC_RUNTIME_DLLS {
        let mut source = archive
            .by_name(dll)
            .map_err(|e| format!("VC++ 运行库压缩包缺少 {}: {}", dll, e))?;
        let target = soffice_dir.join(dll);
        let mut output = std::fs::File::create(&target)
            .map_err(|e| format!("创建 {} 失败: {}", target.display(), e))?;
        std::io::copy(&mut source, &mut output)
            .map_err(|e| format!("写入 {} 失败: {}", target.display(), e))?;
        if target.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            return Err(format!("VC++ 运行库文件为空: {}", target.display()));
        }
    }

    log::info!(
        "Deployed {} VC++ runtime DLL(s) to {}",
        VC_RUNTIME_DLLS.len(),
        soffice_dir.display()
    );
    Ok(())
}

/// LibreOffice program 目录解包完整性校验：检查启动链关键文件。
/// 火绒等安全软件可能在解包过程中隔离/删除个别文件，
/// 导致 soffice 启动即 0xC0000142（DLL 初始化失败）——重试无意义，必须重解包。
const LO_PROGRAM_REQUIRED: [&str; 10] = [
    "soffice.exe",
    "soffice.com",
    "soffice.bin",
    "mergedlo.dll",
    "bootstraplo.dll",
    "cppuhelper3MSC.dll",
    "cppu3.dll",
    "sal3.dll",
    "i18nlangtag.dll",
    "icudt78.dll",
];

fn verify_libreoffice_extraction(program_dir: &std::path::Path) -> Result<(), String> {
    let missing: Vec<String> = LO_PROGRAM_REQUIRED
        .iter()
        .filter(|f| !program_dir.join(f).is_file())
        .map(|s| s.to_string())
        .collect();
    if missing.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "解包不完整，缺失关键文件: {}（共{}个文件）",
            missing.join(", "),
            std::fs::read_dir(program_dir).map(|e| e.flatten().count()).unwrap_or(0)
        ))
    }
}

/// msiexec /a 管理解包 LibreOffice MSI 到 staging（解包版，不装系统）。
///
/// 1639 铁律（2026-08-29 实测）：msiexec 的 TARGETDIR 要求 `TARGETDIR="值"`——
/// 引号必须在等号**后**。`Command::args(["TARGETDIR=D:\\..."])` 会生成整个参数
/// 带引号 `"TARGETDIR=D:\\..."`，msiexec 5.0 解析失败报 1639（ERROR_INVALID_COMMAND_LINE）
/// 并弹帮助窗口；路径含空格（如 ...VS Code Projects...）时必炸，无空格路径
/// 碰巧可解析。修复：raw_arg 原样写入 `TARGETDIR="..."`（引号只在值区），
/// 不经 Rust 的引号加工。注意 cmd /C args 包装也不行——Rust 会把整个命令行
/// 当单参数再加引号、内层引号转义成 \\"（cmd 不认）→ 依旧 1639。
fn extract_lo_msi(
    msi_path: &std::path::Path,
    staging: &std::path::Path,
    app_handle: &tauri::AppHandle,
    job_id: u64,
) -> Result<(), String> {
    log::info!("Extracting LibreOffice MSI to {}...", staging.display());
    let mut cmd = std::process::Command::new("msiexec");
    cmd.raw_arg("/a");
    cmd.raw_arg(format!("\"{}\"", msi_path.display()));
    cmd.raw_arg("/qn");
    // 引号只在等号后（值区）——1639 铁律，禁改回 args 形式
    let targetdir_arg = format!("TARGETDIR=\"{}\"", staging.display());
    log::info!(
        "[1639-debug] raw command line: msiexec /a \"{}\" /qn {}",
        msi_path.display(),
        targetdir_arg
    );
    cmd.raw_arg(targetdir_arg);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(0x08000000);
    let status = run_command_with_timeout(
        &mut cmd,
        std::time::Duration::from_secs(600),
        Some(app_handle),
        Some(job_id),
    )?;
    if !status.success() {
        return Err(format!("LibreOffice 解包失败，退出码: {:?}", status.code()));
    }
    Ok(())
}

/// 收集 program 目录诊断信息（文件数/关键 DLL/soffice 大小），
/// 失败弹窗直接展示，便于定位“解包缺文件”vs“系统拦截”。
fn diagnostic_soffice_dir(program_dir: &std::path::Path) -> String {
    let file_count = std::fs::read_dir(program_dir)
        .map(|e| e.flatten().count())
        .unwrap_or(0);
    let dll_state: Vec<String> = [
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "msvcp140.dll",
        "msvcp140_2.dll",
    ]
    .iter()
    .map(|dll| {
        format!(
            "{}{}",
            dll,
            if program_dir.join(dll).is_file() { "✓" } else { "✗" }
        )
    })
    .collect();
    let soffice_size = program_dir
        .join("soffice.exe")
        .metadata()
        .map(|m| m.len())
        .unwrap_or(0);
    format!(
        "诊断: program 文件数={}, soffice.exe={}字节, VC++ DLL: {}",
        file_count,
        soffice_size,
        dll_state.join(" ")
    )
}

/// 验证 soffice 可执行；失败时自动部署 VC++ 运行库并延迟重试一次。
/// 0xC0000142（DLL 初始化失败）在干净机器上是缺 VC++ 运行库；
/// 在已装运行库的机器上通常是安全软件对刚解包目录的瞬时扫描/锁定，延迟重试可绕过。
fn validate_soffice_with_recovery(soffice: &std::path::Path) -> Result<(), String> {
    let program_dir = soffice.parent().unwrap_or(soffice);
    let first = validate_libreoffice_executable(soffice, 120);
    if first.is_ok() {
        return Ok(());
    }
    let first_err = first.unwrap_err();
    // 1) VC++ 运行库兜底（已装则 no-op）
    if let Err(deploy_err) = deploy_vc_runtime_to(program_dir) {
        return Err(format!(
            "{}\n\n自动修复 VC++ 运行库失败: {}",
            first_err, deploy_err
        ));
    }
    // 2) 延迟 5s 重试，绕开安全软件对刚解包目录的瞬时扫描/锁定
    std::thread::sleep(std::time::Duration::from_secs(5));
    match validate_libreoffice_executable(soffice, 120) {
        Ok(()) => Ok(()),
        Err(retry_err) => Err(format!(
            "{}\n\n已自动补齐 VC++ 运行库并重试后仍失败: {}\n{}\n\n若反复失败，请检查火绒等安全软件是否拦截了 LibreOffice 运行，将其加入信任区后重试。",
            first_err,
            retry_err,
            diagnostic_soffice_dir(program_dir)
        )),
    }
}

/// 验证可执行文件可运行。返回 Err 时携带具体原因（启动失败/超时/退出码），
/// 用于在安装失败弹窗中直接向用户暴露根因，而不是只给一个模糊的 bool。
fn validate_executable(
    path: &std::path::Path,
    args: &[&str],
    timeout_secs: u64,
) -> Result<(), String> {
    if !path.is_file() {
        return Err(format!("文件不存在: {}", path.display()));
    }
    let mut command = Command::new(path);
    command.args(args);
    #[cfg(target_os = "windows")]
    command.creation_flags(0x08000000);
    let status = run_command_with_timeout(
        &mut command,
        std::time::Duration::from_secs(timeout_secs),
        None,
        None,
    )?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("进程退出码: {:?}", status.code()))
    }
}

/// Windows上的soffice.exe是GUI入口，在LibreOffice 26.x中执行--version可能长期不退出。
/// 同目录soffice.com是官方控制台入口，适合健康检查；业务侧仍保存/使用soffice.exe。
fn libreoffice_validation_path(soffice_exe: &std::path::Path) -> std::path::PathBuf {
    let console = soffice_exe.with_file_name("soffice.com");
    if console.is_file() {
        console
    } else {
        soffice_exe.to_path_buf()
    }
}

fn validate_libreoffice_executable(
    soffice_exe: &std::path::Path,
    timeout_secs: u64,
) -> Result<(), String> {
    if !soffice_exe.is_file() {
        return Err(format!("soffice.exe 不存在: {}", soffice_exe.display()));
    }
    let validator = libreoffice_validation_path(soffice_exe);
    // 2026-09-19：LibreOffice 26.2 的 soffice.com 打印版本后若 stdin 可交互会
    // 停在 "Press Enter to continue..." 不退出——等进程退出必然 120s 超时，
    // validate 失败被当成"组件缺失"→ 每次启动重下 355MB。
    // 修复：stdin 置 null（.com 检测到非交互即不再等待）+ stdout/stderr 管道
    // 探针（读到 "LibreOffice" 字样立即算成功并 kill），不依赖进程自行退出。
    let lo_profile = std::env::temp_dir().join(format!(
        "earlyz-lo-profile-{}",
        std::process::id()
    ));
    let profile_url = format!(
        "-env:UserInstallation=file:///{}",
        lo_profile.display().to_string().replace('\\', "/")
    );
    let args = [
        profile_url.as_str(),
        "--headless",
        "--version",
    ];
    let mut attempt: Vec<(&std::path::Path, u64)> = vec![(&validator, timeout_secs)];
    if validator.file_name().is_some_and(|n| n == "soffice.com") {
        attempt.push((soffice_exe, timeout_secs.max(60)));
    }
    let mut last_err = String::new();
    for (bin, to) in attempt {
        match validate_libreoffice_probe(bin, &args, to) {
            Ok(()) => return Ok(()),
            Err(e) => {
                last_err = format!("{}: {}", bin.display(), e);
                log::warn!("LibreOffice validation failed ({}), next: {}", last_err, bin.display());
            }
        }
    }
    Err(last_err)
}

/// 探针读取：stdout/stderr 管道里出现 "LibreOffice" 即置 hit（验证不依赖进程退出）。
fn probe_read<R: std::io::Read + Send + 'static>(
    mut stream: R,
    hit: std::sync::Arc<std::sync::atomic::AtomicBool>,
) {
    let mut buf = [0u8; 512];
    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                let s = String::from_utf8_lossy(&buf[..n]);
                if s.contains("LibreOffice") {
                    hit.store(true, std::sync::atomic::Ordering::SeqCst);
                    break;
                }
            }
            Err(_) => break,
        }
    }
}

/// 探针式验证：spawn 后读 stdout/stderr，出现 "LibreOffice" 即 kill 返回 Ok；
/// 进程自然退出且 success 也 Ok；超时或退出码非零则 Err。不等待"进程自己结束"。
fn validate_libreoffice_probe(
    bin: &std::path::Path,
    args: &[&str],
    timeout_secs: u64,
) -> Result<(), String> {
    use std::sync::atomic::{AtomicBool, Ordering as AtomOrd};
        use std::sync::Arc;

    let mut cmd = std::process::Command::new(bin);
    cmd.args(args)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW：验证过程不弹黑窗
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("启动进程失败: {}", e))?;
    let hit = Arc::new(AtomicBool::new(false));
        let mut pipelines = Vec::new();
        if let Some(out) = child.stdout.take() {
            let hit = hit.clone();
            pipelines.push(std::thread::spawn(move || probe_read(out, hit)));
        }
        if let Some(err) = child.stderr.take() {
            let hit = hit.clone();
            pipelines.push(std::thread::spawn(move || probe_read(err, hit)));
        }
    let started = std::time::Instant::now();
    let mut status: Option<std::process::ExitStatus> = None;
    loop {
        if hit.load(AtomOrd::SeqCst) {
            let _ = child.kill();
            let _ = child.wait();
            return Ok(());
        }
        if let Some(st) = child.try_wait().map_err(|e| format!("wait 失败: {}", e))? {
            status = Some(st);
            break;
        }
        if started.elapsed() >= std::time::Duration::from_secs(timeout_secs) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("进程执行超时（{}秒）", timeout_secs));
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    let exits = status.ok_or_else(|| "进程状态缺失".to_string())?;
    if exits.success() || hit.load(AtomOrd::SeqCst) {
        Ok(())
    } else {
        Err(format!("进程退出码: {:?}", exits.code()))
    }
}

fn component_manifest_valid(directory: &std::path::Path, expected_sha256: &str) -> bool {
    std::fs::read_to_string(directory.join(".earlyz-complete.sha256"))
        .is_ok_and(|value| value.trim().eq_ignore_ascii_case(expected_sha256))
}

fn write_component_manifest(directory: &std::path::Path, sha256: &str) -> Result<(), String> {
    std::fs::write(directory.join(".earlyz-complete.sha256"), sha256)
        .map_err(|e| format!("写入组件完成标记失败: {}", e))
}

fn rewrite_venv_config(
    venv_root: &std::path::Path,
    managed_python: &std::path::Path,
) -> Result<(), String> {
    let python_home = managed_python
        .parent()
        .ok_or_else(|| "托管Python路径无父目录".to_string())?;
    let content = format!(
        "home = {}\ninclude-system-site-packages = false\nversion = 3.11.15\nexecutable = {}\ncommand = {} -m venv {}\n",
        python_home.display(),
        managed_python.display(),
        managed_python.display(),
        venv_root.display(),
    );
    std::fs::write(venv_root.join("pyvenv.cfg"), content)
        .map_err(|e| format!("重写venv配置失败: {}", e))
}

fn normalize_single_archive_root(
    staging: &std::path::Path,
    executable_rel: &std::path::Path,
) -> Result<(), String> {
    if staging.join(executable_rel).is_file() {
        return Ok(());
    }
    let candidates: Vec<std::path::PathBuf> = std::fs::read_dir(staging)
        .map_err(|e| format!("读取解压目录失败: {}", e))?
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.is_dir() && path.join(executable_rel).is_file())
        .collect();
    if candidates.len() != 1 {
        return Err(format!(
            "归档结构异常，无法定位唯一组件根目录: {}",
            staging.display()
        ));
    }
    let normalized = staging.with_extension(format!("normalized-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&normalized);
    std::fs::rename(&candidates[0], &normalized)
        .map_err(|e| format!("移动归档根目录失败: {}", e))?;
    std::fs::remove_dir_all(staging).map_err(|e| format!("清理嵌套目录失败: {}", e))?;
    std::fs::rename(&normalized, staging).map_err(|e| format!("归一化归档目录失败: {}", e))?;
    Ok(())
}

fn replace_directory(
    staging: &std::path::Path,
    destination: &std::path::Path,
) -> Result<(), String> {
    // 根因修复：os error 5（拒绝访问）的经典来源是旧实例的 早睡 (EarlyZ) 托管进程残留
    // （python 服务/soffice 转换器），进程存活期间其可执行文件与目录被 Windows 锁定，
    // rename/delete 一律失败——重试与 copy 回退都无效。替换前先按路径终止这些进程。
    kill_managed_component_processes();

    let backup = destination.with_extension(format!("backup-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&backup);

    // Windows 上 rename 目录会因文件被占用（杀软扫描/进程句柄）返回 os error 5。
    // 重试 5 次，每次间隔 2 秒（覆盖安全软件对大目录的扫描窗口）；仍失败则回退 copy+delete。
    for attempt in 0..5 {
        // 1. 旧目录 → backup
        if destination.exists() {
            if let Err(e) = std::fs::rename(destination, &backup) {
                if attempt == 4 {
                    return Err(format!(
                        "备份旧组件失败: {}（若反复出现，请关闭 早睡 (EarlyZ) 后重试，或检查安全软件是否拦截了对 {} 的访问）",
                        e,
                        destination.display()
                    ));
                }
                std::thread::sleep(std::time::Duration::from_secs(2));
                continue;
            }
        }
        // 2. staging → destination
        match std::fs::rename(staging, destination) {
            Ok(_) => {
                let _ = std::fs::remove_dir_all(&backup);
                return Ok(());
            }
            Err(e) => {
                // 恢复旧目录，避免半成品状态
                if backup.exists() {
                    let _ = std::fs::rename(&backup, destination);
                }
                if attempt == 4 {
                    // 回退方案：先清空目标目录（避免旧文件残留），再递归复制 + 删除
                    if destination.exists() {
                        if let Err(clear_err) = std::fs::remove_dir_all(destination) {
                            return Err(format!(
                                "启用新组件失败: rename={}, 清空旧目录={}（若反复出现，请关闭 早睡 (EarlyZ) 后重试）",
                                e, clear_err
                            ));
                        }
                    }
                    match copy_dir_contents(staging, destination) {
                        Ok(_) => {
                            let _ = std::fs::remove_dir_all(staging);
                            let _ = std::fs::remove_dir_all(&backup);
                            return Ok(());
                        }
                        Err(copy_err) => {
                            return Err(format!(
                                "启用新组件失败: rename={}, copy_fallback={}（若反复出现，请关闭 早睡 (EarlyZ) 后重试）",
                                e, copy_err
                            ));
                        }
                    }
                }
                std::thread::sleep(std::time::Duration::from_secs(2));
            }
        }
    }
    Err("启用新组件失败: 重试次数用尽".into())
}

/// 递归复制目录内容（Windows 上对占用文件更宽容的回退方案）。
fn copy_dir_contents(src: &std::path::Path, dst: &std::path::Path) -> Result<(), String> {
    for entry in std::fs::read_dir(src).map_err(|e| e.to_string())? {
        let entry = entry.map_err(|e| e.to_string())?;
        let target = dst.join(entry.file_name());
        let file_type = entry.file_type().map_err(|e| e.to_string())?;
        if file_type.is_dir() {
            std::fs::create_dir_all(&target)
                .map_err(|e| format!("{}: {}", e, target.display()))?;
            copy_dir_contents(&entry.path(), &target)?;
        } else {
            std::fs::copy(entry.path(), &target)
                .map_err(|e| format!("{}: {}", e, target.display()))?;
        }
    }
    Ok(())
}

/// 终止 早睡 (EarlyZ) 托管的旧组件进程（python 服务 / soffice 转换器），释放目录占用。
/// os error 5（拒绝访问）的经典根因：早睡 (EarlyZ) 异常退出/更新 relaunch 后，
/// 旧实例的 python 子进程残留，进程存活期间其可执行文件与目录被 Windows 锁定，
/// rename/delete 一律失败——重试与 copy 回退都无效，必须先杀进程。
/// 只按 早睡 (EarlyZ) 托管目录的路径匹配，不影响用户自己的 Python 环境。
fn kill_managed_component_processes() {
    #[cfg(target_os = "windows")]
    {
        // 2026-08-22：数据目录可迁到安装目录（resolve_data_dir），进程匹配
        // 必须覆盖新旧两套路径（迁移过渡期旧 AppData 进程可能仍存活）。
        let mut patterns: Vec<String> = Vec::new();
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                let data = resolve_data_dir(dir);
                patterns.extend([
                    data.join("python").to_string_lossy().into_owned(),
                    data.join("earlyz-venv").to_string_lossy().into_owned(),
                    data.join("libreoffice").to_string_lossy().into_owned(),
                ]);
            }
        }
        if let Ok(appdata) = std::env::var("APPDATA") {
                    patterns.extend([
                        format!(r"{}\EarlyZ\python", appdata),
                        format!(r"{}\EarlyZ\earlyz-venv", appdata),
                        format!(r"{}\EarlyZ\libreoffice", appdata),
                        // 2026-09-20 客户实锤：不卸载旧版直接装 → C 盘残留旧进程（中文路径，
                        // 未纳入 patterns 导致 8765 被旧服务占住、状态页永远显示旧组件路径）
                        format!(r"{}\早睡 (EarlyZ)\python", appdata),
                        format!(r"{}\早睡 (EarlyZ)\earlyz-venv", appdata),
                        format!(r"{}\早睡 (EarlyZ)\libreoffice", appdata),
                    ]);
                }
        if patterns.is_empty() {
            return;
        }
        let filter = patterns
            .iter()
            .map(|p| format!("$_.ExecutablePath -like '{}*'", p.replace('\'', "''")))
            .collect::<Vec<_>>()
            .join(" -or ");
        let script = format!(
            "Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -and ({}) }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}",
            filter
        );
        log::info!("Killing stale 早睡 (EarlyZ) managed processes before component replace...");
        let mut cmd = std::process::Command::new("powershell");
        cmd.args(["-NoProfile", "-Command", &script]);
        #[cfg(target_os = "windows")]
        cmd.creation_flags(0x08000000);
        match cmd.output() {
            Ok(out) => {
                if !out.status.success() {
                    log::warn!(
                        "kill_managed_component_processes exit {:?}: {}",
                        out.status.code(),
                        String::from_utf8_lossy(&out.stderr)
                    );
                }
            }
            Err(e) => log::warn!("kill_managed_component_processes failed: {}", e),
        }
    }
}

/// 创建带超时的 ureq agent：connect 30s / 单次 read 60s。
/// 总体卡死由前端“无活动看门狗”和下载循环的总时限共同兜底。
fn download_agent() -> ureq::Agent {
    ureq::AgentBuilder::new()
        // 依赖包是可执行代码链；禁止跨 Origin 重定向，所有镜像必须给出最终 HTTPS URL。
        .redirects(0)
        .timeout_connect(std::time::Duration::from_secs(45))
        .timeout_read(std::time::Duration::from_secs(120))
        .timeout_write(std::time::Duration::from_secs(30))
        .build()
}

/// 在未知的 MSI 解包目录结构中递归定位文件，跳过符号链接并限制深度。
fn find_file_recursive(
    root: &std::path::Path,
    file_name: &str,
    max_depth: usize,
) -> Option<std::path::PathBuf> {
    if max_depth == 0 || !root.is_dir() {
        return None;
    }
    let entries = std::fs::read_dir(root).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        let file_type = match entry.file_type() {
            Ok(t) => t,
            Err(_) => continue,
        };
        if file_type.is_file()
            && path
                .file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.eq_ignore_ascii_case(file_name))
        {
            return Some(path);
        }
        if file_type.is_dir() && !file_type.is_symlink() {
            if let Some(found) = find_file_recursive(&path, file_name, max_depth - 1) {
                return Some(found);
            }
        }
    }
    None
}

fn saved_local_path(app: &tauri::AppHandle, key: &str) -> Option<std::path::PathBuf> {
    let state = app.try_state::<AppState>()?;
    let db = state.db.lock().ok()?;
    db.query_row(
        "SELECT value FROM local_state WHERE key = ?1",
        [key],
        |row| row.get::<_, String>(0),
    )
    .ok()
    .map(std::path::PathBuf::from)
}

fn save_local_path(app: &tauri::AppHandle, key: &str, path: &std::path::Path) {
    if let Some(state) = app.try_state::<AppState>() {
        let _ = state.db.lock().unwrap().execute(
            "INSERT OR REPLACE INTO local_state (key, value) VALUES (?1, ?2)",
            rusqlite::params![key, path.to_string_lossy().to_string()],
        );
    }
}

fn emit_setup_stage(
    app: &tauri::AppHandle,
    job_id: u64,
    step: &str,
    status: &str,
    message: impl Into<String>,
) {
    let _ = app.emit(
        "setup:progress",
        SetupProgress {
            job_id,
            step: step.into(),
            status: status.into(),
            message: message.into(),
        },
    );
}

fn is_setup_job_current(app: &tauri::AppHandle, job_id: u64) -> bool {
    app.try_state::<AppState>()
        .is_some_and(|state| state.setup_job_id.load(Ordering::SeqCst) == job_id)
}

fn wait_for_child_exit(child: &mut Child, timeout: std::time::Duration) -> Result<bool, String> {
    let started = std::time::Instant::now();
    loop {
        if child
            .try_wait()
            .map_err(|error| format!("检查子进程退出状态失败: {}", error))?
            .is_some()
        {
            return Ok(true);
        }
        if started.elapsed() >= timeout {
            return Ok(false);
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
}

fn terminate_tracked_python(child: &mut Child, lifecycle_token: &str) -> Result<(), String> {
    let mut shutdown_error = None;
    if is_port_open(8765) {
        let agent = ureq::AgentBuilder::new()
            .timeout(std::time::Duration::from_secs(2))
            .timeout_connect(std::time::Duration::from_secs(1))
            .timeout_read(std::time::Duration::from_secs(2))
            .build();
        if let Err(error) = request_python_shutdown(&agent, lifecycle_token) {
            shutdown_error = Some(error);
        } else if !wait_for_port_release(8765, std::time::Duration::from_secs(3)) {
            shutdown_error = Some("Python服务未在3秒内释放端口8765".into());
        }
    }
    if !wait_for_child_exit(child, std::time::Duration::from_millis(200))? {
        child
            .kill()
            .map_err(|error| format!("终止Python进程失败: {}", error))?;
        if !wait_for_child_exit(child, std::time::Duration::from_secs(3))? {
            return Err(format!("Python进程{}未在3秒内退出", child.id()));
        }
    }
    if let Some(error) = shutdown_error {
        if is_port_open(8765) {
            return Err(format!("{}；端口8765仍被占用", error));
        }
    }
    Ok(())
}

fn begin_setup_job(state: &AppState, job_id: u64) -> Result<(), String> {
    if state.setup_child_pid.load(Ordering::SeqCst) != 0 {
        return Err("已有依赖安装进程正在运行".into());
    }
    state.setup_job_id.store(job_id, Ordering::SeqCst);
    Ok(())
}

fn cancel_setup_state(state: &AppState) {
    state.setup_job_id.fetch_add(1, Ordering::SeqCst);
}

fn clear_setup_child(app: &tauri::AppHandle, pid: u32) {
    if let Some(state) = app.try_state::<AppState>() {
        let _ = state
            .setup_child_pid
            .compare_exchange(pid, 0, Ordering::SeqCst, Ordering::SeqCst);
    }
}

fn shutdown_children(state: &AppState) -> Result<(), String> {
    cancel_setup_state(state);
    let _lifecycle = state.python_lifecycle.lock().unwrap();
    if let Some(mut child) = state.python_process.lock().unwrap().take() {
        if let Err(error) = terminate_tracked_python(&mut child, &state.device_secret) {
            restore_child_if_running(&state.python_process, child);
            return Err(error);
        }
    }
    Ok(())
}

/// 更新后重启进程（自建命令，不走 plugin-process 的 ACL）。
///
/// 线上事故（2026-11-07，0.1.89 → 0.1.90 增量更新实测）：前端 `invoke("plugin:process|relaunch")`
/// 被 ACL 拒绝 —— 这个 Tauri 版本里 process 插件注册的命令名是 `restart`（权限
/// `process:allow-restart`），根本没有 `relaunch` 这个 command，于是报
/// 「Command 'process::relaunch' not allowed by ACL!」，更新装完却卡在「需要重启」。
/// 自建命令不经 ACL，行为等价于插件 restart（起新实例 + 退旧进程）。
#[tauri::command]
fn app_relaunch(app: tauri::AppHandle) {
    app.restart();
}

#[tauri::command]
fn prepare_relaunch(state: tauri::State<AppState>) -> Result<(), String> {
    if state.setup_child_pid.load(Ordering::SeqCst) != 0 {
        return Err("依赖安装仍在运行，请稍后重试更新重启".into());
    }
    shutdown_children(&state)?;
    if !wait_for_port_release(8765, std::time::Duration::from_secs(3)) {
        return Err("更新重启前无法释放早睡服务端口8765".into());
    }
    Ok(())
}

/// 检查是否有可用的增量更新（只返回元信息，不下载）。
#[tauri::command]
fn update_check_delta(app: tauri::AppHandle) -> Result<delta::DeltaInfo, String> {
    let current = app.package_info().version.to_string();
    delta::check_applicable(&app, &current)
}

/// 增量更新：下载变化文件 → 解补丁 → 停引擎 → 原地替换 → 由前端重启。
#[tauri::command]
async fn update_apply_delta(
    app: tauri::AppHandle,
    on_event: tauri::ipc::Channel<UpdateEvent>,
    task: tauri::State<'_, UpdateTask>,
) -> Result<String, String> {
    if task
        .stage
        .compare_exchange(0, 1, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err("已有一个更新下载任务在进行中".into());
    }
    let current = app.package_info().version.to_string();
    let app2 = app.clone();
    let ev = on_event.clone();
    let handle = tauri::async_runtime::spawn(async move {
        let total = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
        let total_cb = total.clone();
        let ev_dl = ev.clone();
        let mut started = false;
        let result = delta::prepare(
            &app2,
            &current,
            &mut |n: usize| {
                if !started {
                    started = true;
                    let _ = ev_dl.send(UpdateEvent::Started {
                        content_length: Some(total_cb.load(Ordering::SeqCst)),
                    });
                }
                let _ = ev_dl.send(UpdateEvent::Progress { chunk_length: n });
            },
            &mut |t: u64| total.store(t, Ordering::SeqCst),
        );
        let st = app2.state::<UpdateTask>();
        let prep = match result {
            Ok(p) => p,
            Err(e) => {
                let _ = ev.send(UpdateEvent::Failed { message: e });
                st.stage.store(0, Ordering::SeqCst);
                return;
            }
        };
        let _ = ev.send(UpdateEvent::Finished);
        st.stage.store(2, Ordering::SeqCst); // 进入落盘阶段：拒绝取消
        // 必须先停引擎再替换 server.exe（父进程看护，停父后子进程随之退出）
        let shutdown = crate::shutdown_children(&app2.state::<AppState>());
        if let Err(e) = shutdown {
            let _ = ev.send(UpdateEvent::Failed { message: e });
            st.stage.store(0, Ordering::SeqCst);
            return;
        }
        let _ = crate::wait_for_port_release(8765, std::time::Duration::from_secs(5));
        match delta::commit(&prep) {
            Ok(()) => {
                log::info!("delta update applied -> {}", prep.to);
                let _ = ev.send(UpdateEvent::Installed);
            }
            Err(e) => {
                let _ = ev.send(UpdateEvent::Failed { message: e });
            }
        }
        st.stage.store(0, Ordering::SeqCst);
    });
    *task.handle.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle);
    Ok("started".into())
}

#[tauri::command]
fn cancel_setup(state: tauri::State<AppState>) {
    cancel_setup_state(&state);
}

// ── 应用内更新：可暂停（2026-10-16）───────────────────────────────────────
//
// 背景：官方 tauri-plugin-updater 2.10.1 的 close()/download_and_install 都没有取消钩子
// （commands.rs 把 Update 克隆后一路跑到安装结束），JS 侧「稍后」只是把卡片藏起来、
// 下载照跑、下完照样安装重启 —— 用户报「点击立即更新后无法暂停」。
// 修法：下载托管到 Rust 任务（tauri::async_runtime::spawn）；点暂停 → update_cancel
// → abort 该任务 → 下载 future 被丢弃 → reqwest 响应流随之 drop、TCP 连接立即断开
// （真中断，可观测），且绝不会进入安装阶段。下载完成后才 install（该阶段拒绝取消，
// 免得把安装砍在半路）。

#[derive(Clone, Serialize)]
#[serde(tag = "event", content = "data")]
enum UpdateEvent {
    Started {
        #[serde(rename = "contentLength")]
        content_length: Option<u64>,
    },
    Progress {
        #[serde(rename = "chunkLength")]
        chunk_length: usize,
    },
    Finished,
    Installed,
    Failed {
        message: String,
    },
}

/// 更新任务：stage 0 空闲 / 1 下载中 / 2 安装中（安装阶段拒绝取消）
#[derive(Default)]
struct UpdateTask {
    handle: Mutex<Option<tauri::async_runtime::JoinHandle<()>>>,
    stage: AtomicU32,
}

/// 下载并安装更新（可暂停）。立即返回 `"started"`，后续进度/结果经 Channel 事件回传：
/// Started/Progress/Finished/Installed/Failed。
#[tauri::command]
async fn update_download_install(
    app: tauri::AppHandle,
    on_event: tauri::ipc::Channel<UpdateEvent>,
    task: tauri::State<'_, UpdateTask>,
) -> Result<String, String> {
    use tauri_plugin_updater::UpdaterExt;

    // 同一时刻只允许一个任务（CAS 抢占 stage）
    if task
        .stage
        .compare_exchange(0, 1, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err("已有一个更新下载任务在进行中".into());
    }

    let updater = match app.updater_builder().build() {
        Ok(u) => u,
        Err(e) => {
            task.stage.store(0, Ordering::SeqCst);
            return Err(e.to_string());
        }
    };
    let update = match updater.check().await {
        Ok(Some(u)) => u,
        Ok(None) => {
            task.stage.store(0, Ordering::SeqCst);
            return Err("当前没有可用更新".into());
        }
        Err(e) => {
            task.stage.store(0, Ordering::SeqCst);
            return Err(e.to_string());
        }
    };

    let app2 = app.clone();
    let handle = tauri::async_runtime::spawn(async move {
        let ev = on_event.clone();
        let mut first = true;
        let ev_fin = ev.clone();
        let downloaded = update
            .download(
                move |chunk, total| {
                    if first {
                        first = false;
                        let _ = ev.send(UpdateEvent::Started {
                            content_length: total,
                        });
                    }
                    let _ = ev.send(UpdateEvent::Progress { chunk_length: chunk });
                },
                move || {
                    let _ = ev_fin.send(UpdateEvent::Finished);
                },
            )
            .await;

        let st = app2.state::<UpdateTask>();
        match downloaded {
            Ok(bytes) => {
                st.stage.store(2, Ordering::SeqCst);
                match update.install(bytes) {
                    Ok(()) => {
                        let _ = on_event.send(UpdateEvent::Installed);
                    }
                    Err(e) => {
                        let _ = on_event.send(UpdateEvent::Failed {
                            message: e.to_string(),
                        });
                    }
                }
            }
            Err(e) => {
                let _ = on_event.send(UpdateEvent::Failed {
                    message: e.to_string(),
                });
            }
        }
        st.stage.store(0, Ordering::SeqCst);
    });
    *task.handle.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle);
    Ok("started".into())
}

/// 暂停更新下载：abort 下载任务（future 被丢弃 → 连接断开、不安装）。返回是否真的中断。
#[tauri::command]
fn update_cancel(task: tauri::State<'_, UpdateTask>) -> bool {
    // 只在「下载中」可取消；安装阶段（stage=2）拒绝，避免半安装
    if task.stage.load(Ordering::SeqCst) != 1 {
        return false;
    }
    if let Some(h) = task
        .handle
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .take()
    {
        h.abort();
    }
    task.stage.store(0, Ordering::SeqCst);
    true
}

fn run_command_with_timeout(
    command: &mut std::process::Command,
    timeout: std::time::Duration,
    app: Option<&tauri::AppHandle>,
    job_id: Option<u64>,
) -> Result<std::process::ExitStatus, String> {
    let mut child = command
        .spawn()
        .map_err(|e| format!("启动进程失败: {}", e))?;
    let child_pid = child.id();
    if let Some(app) = app {
        if let Some(state) = app.try_state::<AppState>() {
            state.setup_child_pid.store(child_pid, Ordering::SeqCst);
        }
    }
    let started = std::time::Instant::now();
    loop {
        if let (Some(app), Some(job_id)) = (app, job_id) {
            if !is_setup_job_current(app, job_id) {
                let _ = child.kill();
                let stopped = wait_for_child_exit(&mut child, std::time::Duration::from_secs(3));
                clear_setup_child(app, child_pid);
                let stopped = stopped?;
                if !stopped {
                    return Err("取消后的依赖安装进程未在3秒内退出".into());
                }
                return Err("任务已取消".into());
            }
        }
        match child.try_wait() {
            Ok(Some(status)) => {
                if let Some(app) = app {
                    clear_setup_child(app, child_pid);
                }
                return Ok(status);
            }
            Ok(None) if started.elapsed() < timeout => {
                std::thread::sleep(std::time::Duration::from_millis(250));
            }
            Ok(None) => {
                let _ = child.kill();
                let stopped = wait_for_child_exit(&mut child, std::time::Duration::from_secs(3));
                if let Some(app) = app {
                    clear_setup_child(app, child_pid);
                }
                let stopped = stopped?;
                if !stopped {
                    return Err("超时后的依赖安装进程未在3秒内退出".into());
                }
                return Err(format!("进程执行超时（{}秒）", timeout.as_secs()));
            }
            Err(e) => {
                if let Some(app) = app {
                    clear_setup_child(app, child_pid);
                }
                return Err(format!("等待进程失败: {}", e));
            }
        }
    }
}

#[tauri::command]
fn ensure_libreoffice(app: tauri::AppHandle, job_id: u64) -> Result<(), String> {
    if let Some(state) = app.try_state::<AppState>() {
        begin_setup_job(&state, job_id)?;
    }
    let app_handle = app.clone();
    std::thread::spawn(move || {
        let result = (|| -> Result<std::path::PathBuf, String> {
            // 与数据库、引擎共享迁移后已解析的数据根。
            let lo_dir = app_handle.state::<AppState>().data_dir.join("libreoffice");

            // 1. 优先复用数据库中已验证的路径。托管目录必须同时有完成manifest。
            if let Some(saved) = saved_local_path(&app_handle, "libreoffice_path") {
                let managed_ok = !saved.starts_with(&lo_dir)
                    || component_manifest_valid(&lo_dir, LIBREOFFICE_MSI_SHA256);
                if managed_ok && validate_libreoffice_executable(&saved, 120).is_ok() {
                    log::info!(
                        "LibreOffice found from validated saved path: {}",
                        saved.display()
                    );
                    return Ok(saved);
                }
                log::warn!(
                    "Saved LibreOffice path failed validation: {}",
                    saved.display()
                );
            }

            // 2. 检查系统安装，再递归检查 早睡 (EarlyZ) 托管目录；不猜 MSI 内部层级。
            for path in [
                std::path::PathBuf::from(r"C:\Program Files\LibreOffice\program\soffice.exe"),
                std::path::PathBuf::from(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
            ] {
                if validate_libreoffice_executable(&path, 120).is_ok() {
                    return Ok(path);
                }
            }
            if component_manifest_valid(&lo_dir, LIBREOFFICE_MSI_SHA256) {
                if let Some(found) = find_file_recursive(&lo_dir, "soffice.exe", 12) {
                    if validate_libreoffice_executable(&found, 120).is_ok() {
                        log::info!(
                            "LibreOffice found by validated recursive scan: {}",
                            found.display()
                        );
                        return Ok(found);
                    }
                }
            }

            // 2.5 复用上次未完成的 staging（避免验证失败后反复下载 355MB）。
            // 固定 staging 名（libreoffice.staging），验证通过即切换为正式目录。
            let staging = lo_dir.with_extension("staging");
            if let Some(staged_soffice) = find_file_recursive(&staging, "soffice.exe", 12) {
                emit_setup_stage(
                    &app_handle,
                    job_id,
                    "libreoffice",
                    "verifying",
                    "复用已下载的 LibreOffice，正在验证...",
                );
                if validate_soffice_with_recovery(&staged_soffice).is_ok() {
                    write_component_manifest(&staging, LIBREOFFICE_MSI_SHA256)?;
                    replace_directory(&staging, &lo_dir)?;
                    let relative = staged_soffice
                        .strip_prefix(&staging)
                        .map_err(|e| format!("计算LibreOffice相对路径失败: {}", e))?
                        .to_path_buf();
                    log::info!("LibreOffice reused from staging: {}", staged_soffice.display());
                    return Ok(lo_dir.join(relative));
                }
                log::warn!("Staging LibreOffice failed validation; falling through to re-download");
            }

            // 3. 下载 MSI 到 %TEMP%\earlyz-lo（与解包目标 staging 分离）。
            // 注意：MSI 绝不能放进 staging——msiexec /a 的源与 TARGETDIR 重叠会报 1603。
            emit_setup_stage(
                &app_handle,
                job_id,
                "libreoffice",
                "downloading",
                "正在下载 LibreOffice (~355MB)...",
            );
            let lo_cache = std::env::temp_dir().join("earlyz-lo");
            let tmp = lo_cache.join("LibreOffice_installer.msi");
            if staging.exists() {
                std::fs::remove_dir_all(&staging).map_err(|e| {
                    format!(
                        "清理旧解包目录失败: {}（若反复出现，请关闭 早睡 (EarlyZ) 后重试）",
                        e
                    )
                })?;
            }
            let agent = download_agent();
            // 复用：缓存 MSI 的 SHA 匹配则跳过下载（避免反复下载 355MB）
            let cached_ok = tmp.is_file() && file_sha256_matches(&tmp, LIBREOFFICE_MSI_SHA256);
            let body = if cached_ok {
                log::info!("Reusing cached LibreOffice MSI: {}", tmp.display());
                std::fs::read(&tmp).map_err(|e| format!("读取缓存安装包失败: {}", e))?
            } else {
                // 镜像链：COS 主源优先，失败自动换源；断点续传保留已下载进度。
                // 注：NJU/USTC/官方 TDF 的 26.2.4 路径均已 404（老版本被镜像站清理，官方已归档），
                // 且本文件的 SHA-256 强校验只接受 26.2.4 这一份，故只保留两个可控源。
                const LO_MIRRORS: [&str; 2] = [
                    "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/LibreOffice.msi",
                    "https://baolongzhanshen.cn/mirrors/LibreOffice.msi",
                ];
                let mut last_err = String::new();
                let mut done = false;
                for (i, url) in LO_MIRRORS.iter().enumerate() {
                    log::info!("Trying LibreOffice mirror {}/{}: {}", i + 1, LO_MIRRORS.len(), url);
                    match download_file_resumable(
                        url,
                        &agent,
                        Some(&app_handle),
                        "libreoffice",
                        job_id,
                        &tmp,
                        LIBREOFFICE_MSI_SIZE,
                        true,
                        "setup:download-progress",
                    ) {
                        Ok(()) => {
                            if file_sha256_matches(&tmp, LIBREOFFICE_MSI_SHA256) {
                                done = true;
                                break;
                            }
                            last_err = format!("{}: SHA-256 校验失败", url);
                            log::warn!("Mirror returned invalid file; clearing cache: {}", url);
                            let _ = std::fs::remove_file(&tmp);
                        }
                        Err(e) => {
                            last_err = format!("{}: {}", url, e);
                            log::warn!("Mirror failed: {}", last_err);
                        }
                    }
                }
                if !done {
                    return Err(format!(
                        "全部镜像下载失败: {}（已保留下载进度，可点重试继续）",
                        last_err
                    ));
                }
                std::fs::read(&tmp).map_err(|e| format!("读取下载文件失败: {}", e))?
            };

            // 4. 写盘、解包、校验，每个阶段都可见。
            emit_setup_stage(
                &app_handle,
                job_id,
                "libreoffice",
                "writing",
                "下载完成，正在校验并写入安装包...",
            );
            verify_sha256(&body, LIBREOFFICE_MSI_SHA256)?;
            std::fs::create_dir_all(&lo_cache)
                .map_err(|e| format!("创建安装包缓存目录失败: {}", e))?;
            std::fs::write(&tmp, &body).map_err(|e| format!("写入安装包失败: {}", e))?;
            verify_authenticode_msi(&tmp, "The Document Foundation")?;
            if body.len() < 10 * 1024 * 1024 {
                let _ = std::fs::remove_file(&tmp);
                return Err(format!("安装包大小异常: {} bytes", body.len()));
            }

            emit_setup_stage(
                &app_handle,
                job_id,
                "libreoffice",
                "installing",
                "正在解包 LibreOffice，请勿关闭应用...",
            );
            extract_lo_msi(&tmp, &staging, &app_handle, job_id)?;

            // 解包完整性校验：安全软件（火绒等）可能在解包时隔离个别文件，
            // 导致 soffice 启动 0xC0000142。缺失时清掉 program 目录重解包一次（复用本地 MSI）。
            let staged_soffice = find_file_recursive(&staging, "soffice.exe", 12).ok_or_else(|| {
                format!("解包完成但未在 {} 中找到 soffice.exe", staging.display())
            })?;
            let program_dir = staged_soffice.parent().unwrap_or(&staging).to_path_buf();
            if let Err(integrity_err) = verify_libreoffice_extraction(&program_dir) {
                log::warn!(
                    "LibreOffice extraction incomplete ({}); re-extracting from local MSI...",
                    integrity_err
                );
                let _ = std::fs::remove_dir_all(&program_dir);
                extract_lo_msi(&tmp, &staging, &app_handle, job_id)?;
                let staged_soffice = find_file_recursive(&staging, "soffice.exe", 12)
                    .ok_or_else(|| {
                        format!("重解包后仍未找到 soffice.exe: {}", staging.display())
                    })?;
                let program_dir = staged_soffice.parent().unwrap_or(&staging).to_path_buf();
                if let Err(integrity_err2) = verify_libreoffice_extraction(&program_dir) {
                    return Err(format!(
                        "LibreOffice 解包不完整（安全软件可能隔离了文件）: {}\n\n请将目录 {} 加入安全软件信任区后重试。",
                        integrity_err2,
                        lo_dir.display()
                    ));
                }
            }

            emit_setup_stage(
                &app_handle,
                job_id,
                "libreoffice",
                "verifying",
                "正在验证 LibreOffice 并切换到正式目录...",
            );
            if let Err(validation_err) = validate_soffice_with_recovery(&staged_soffice) {
                return Err(format!(
                    "LibreOffice可执行验证失败: runtime={}, validator={}\n原因: {}",
                    staged_soffice.display(),
                    libreoffice_validation_path(&staged_soffice).display(),
                    validation_err,
                ));
            }
            let relative = staged_soffice
                .strip_prefix(&staging)
                .map_err(|e| format!("计算LibreOffice相对路径失败: {}", e))?
                .to_path_buf();
            write_component_manifest(&staging, LIBREOFFICE_MSI_SHA256)?;
            replace_directory(&staging, &lo_dir)?;
            Ok(lo_dir.join(relative))
        })();

        match result {
            Ok(soffice) => {
                save_local_path(&app_handle, "libreoffice_path", &soffice);
                emit_setup_stage(
                    &app_handle,
                    job_id,
                    "libreoffice",
                    "done",
                    "LibreOffice 已就绪",
                );
                let _ = app_handle.emit(
                    "setup:libreoffice-done",
                    serde_json::json!({
                        "job_id": job_id,
                        "success": true,
                        "path": soffice.to_string_lossy(),
                    }),
                );
                log::info!("LibreOffice ready at: {}", soffice.display());
            }
            Err(error) => {
                // 保留 staging 目录与 %TEMP%\earlyz-lo 的 MSI：下次启动复用，避免反复下载 355MB。
                log::error!("LibreOffice setup failed: {}", error);
                let _ = app_handle.emit(
                    "setup:libreoffice-done",
                    serde_json::json!({
                        "job_id": job_id,
                        "success": false,
                        "error": error,
                    }),
                );
            }
        }
    });
    Ok(())
}

// ═══════════════════════════════════════════════════════
// Python standalone 自动下载/检测 + venv 预建包
// ═══════════════════════════════════════════════════════

#[derive(Clone, Serialize)]
struct SetupProgress {
    job_id: u64,
    step: String,
    status: String,
    message: String,
}

#[tauri::command]
fn ensure_python(app: tauri::AppHandle, job_id: u64) -> Result<(), String> {
    if let Some(state) = app.try_state::<AppState>() {
        begin_setup_job(&state, job_id)?;
    }
    let app_handle = app.clone();
    std::thread::spawn(move || {
        // 2026-08-22：数据目录可迁到安装目录（resolve_data_dir）
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|e| e.parent().map(|p| p.to_path_buf()))
            .unwrap_or_else(|| std::path::PathBuf::from("."));
        let base = app_handle.state::<AppState>().data_dir.clone();

        // Nuitka 迁移（2026-08-27）：编译产物随安装包分发（earlyz\server\server.exe），
        // 引擎自带运行时与依赖——跳过托管 python/venv 下载（省 ~70MB 下载与首启等待）。
        // Splash 步骤推进只认 setup:python-done/setup:venv-done 事件，此处仍按时发成功。
        // 与 spawn_python 同款守卫：dev 构建（target\ 下）不走本捷径。
        let exe_in_target = std::env::current_exe()
            .map(|e| e.to_string_lossy().replace('\\', "/").contains("/target/"))
            .unwrap_or(false);
        let mut compiled_marker: Option<std::path::PathBuf> = None;
        if !exe_in_target {
            let mut probe = exe_dir.clone();
            for _ in 0..12 {
                let candidate = probe.join("earlyz").join("server").join("server.exe");
                if candidate.is_file() {
                    compiled_marker = Some(candidate);
                    break;
                }
                match probe.parent() {
                    Some(parent) => probe = parent.to_path_buf(),
                    None => break,
                }
            }
        }
        if let Some(marker) = compiled_marker {
            log::info!(
                "Compiled engine found ({}); skipping managed runtime download",
                marker.display()
            );
            emit_setup_stage(&app_handle, job_id, "python", "done", "排版引擎（内置）就绪");
            let _ = app_handle.emit(
                "setup:python-done",
                serde_json::json!({"job_id": job_id, "success": true}),
            );
            let _ = app_handle.emit(
                "setup:venv-done",
                serde_json::json!({"job_id": job_id, "success": true}),
            );
            return;
        }

        let python_exe = base.join("python").join("python.exe");
        let venv_python = base.join("earlyz-venv").join("Scripts").join("python.exe");

        if !(component_manifest_valid(&base.join("python"), PYTHON_RUNTIME_SHA256)
            && validate_executable(
                &python_exe,
                &[
                    "-c",
                    "import sys; sys.exit(0 if sys.version_info[:2] == (3,11) else 1)",
                ],
                20,
            ).is_ok())
        {
            emit_setup_stage(
                &app_handle,
                job_id,
                "python",
                "downloading",
                "正在下载 Python 运行时 (~24MB)...",
            );
            if let Err(error) = download_and_extract_tar_gz(
                "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/python-3.11.tar.gz",
                "https://baolongzhanshen.cn/mirrors/python-3.11.tar.gz",
                &base.join("python"),
                Some(&app_handle),
                "python",
                job_id,
                PYTHON_RUNTIME_SHA256,
            ) {
                let _ = app_handle.emit("setup:python-done", serde_json::json!({
                    "job_id": job_id, "success": false, "error": error
                }));
                return;
            }
        }
        if !is_setup_job_current(&app_handle, job_id) {
            return;
        }
        emit_setup_stage(&app_handle, job_id, "python", "done", "Python 运行时就绪");
        let _ = app_handle.emit(
            "setup:python-done",
            serde_json::json!({
                "job_id": job_id, "success": true
            }),
        );

        let venv_root = base.join("earlyz-venv");
        let venv_cfg_ok = rewrite_venv_config(&venv_root, &python_exe).is_ok();
        if !(venv_cfg_ok
            && component_manifest_valid(&venv_root, EARLYZ_VENV_SHA256)
            && validate_executable(&venv_python, &["-c", "import docx,lxml,yaml,pypdfium2,matplotlib"], 20).is_ok())
        {
            emit_setup_stage(
                &app_handle,
                job_id,
                "venv",
                "downloading",
                "正在下载排版引擎依赖 (~65MB)...",
            );
            if let Err(error) = download_and_extract_tar_gz(
                "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/earlyz-venv.tar.gz",
                "https://baolongzhanshen.cn/mirrors/earlyz-venv.tar.gz",
                &base.join("earlyz-venv"),
                Some(&app_handle),
                "venv",
                job_id,
                EARLYZ_VENV_SHA256,
            ) {
                let _ = app_handle.emit(
                    "setup:venv-done",
                    serde_json::json!({
                        "job_id": job_id, "success": false, "error": error
                    }),
                );
                return;
            }
        }
        if !is_setup_job_current(&app_handle, job_id) {
            return;
        }
        emit_setup_stage(&app_handle, job_id, "venv", "done", "排版引擎依赖就绪");
        let _ = app_handle.emit(
            "setup:venv-done",
            serde_json::json!({
                "job_id": job_id, "success": true
            }),
        );

        save_local_path(&app_handle, "python_path", &venv_python);
        log::info!("Python ready at: {}", venv_python.display());
    });
    Ok(())
}

/// 分块下载文件，带进度事件和总超时（30分钟）
/// progress_step: 进度事件的 step 字段（如 "python", "venv", "libreoffice"）
fn parse_content_range(value: &str) -> Option<(u64, u64)> {
    let value = value.trim().strip_prefix("bytes ")?;
    let (range, total) = value.split_once('/')?;
    let (start, end) = range.split_once('-')?;
    let start = start.parse::<u64>().ok()?;
    let end = end.parse::<u64>().ok()?;
    let total = total.parse::<u64>().ok()?;
    if end < start || total == 0 || end >= total {
        return None;
    }
    Some((start, total))
}

/// 断点续传下载到文件：目标文件已有部分内容时用 Range 续传（服务器忽略 Range 则从头下载）。
/// 网络中断自动重试（保留进度），适合 355MB 大文件在慢速网络下分多次完成。
/// 进度事件按"文件已写总字节"上报；返回时文件内容可能不完整，调用方必须再做 SHA 校验。
fn download_file_resumable(
    url: &str,
    agent: &ureq::Agent,
    app_handle: Option<&tauri::AppHandle>,
    progress_step: &str,
    job_id: u64,
    dest: &std::path::Path,
    total_hint: u64,
    check_job: bool,
    emit_event: &str,
) -> Result<(), String> {
    use std::io::Read;
    use std::io::Write;
    let start = std::time::Instant::now();
    let mut offset = std::fs::metadata(dest).map(|m| m.len()).unwrap_or(0);
    if offset > MAX_DOWNLOAD_BYTES || (total_hint > 0 && offset > total_hint) {
        log::warn!("[{}] 缓存大小异常，清零重下: {} bytes", progress_step, offset);
        let _ = std::fs::remove_file(dest);
        offset = 0;
    }
    if total_hint > 0 && offset == total_hint {
        return Ok(());
    }
    let mut total = total_hint;
    let mut last_emit = start;
    let mut tries: u32 = 0;

    log::info!(
        "[{}] 断点续传下载: {} (已有 {:.1}MB)",
        progress_step,
        url,
        offset as f64 / 1_048_576.0
    );

    loop {
        if check_job {
            if let Some(app) = app_handle {
                if !is_setup_job_current(app, job_id) {
                    return Err("任务已取消".into());
                }
            }
        }
        if tries >= 3 {
            return Err(format!(
                "下载多次重试失败（已下载 {:.1}MB，请重试继续）",
                offset as f64 / 1_048_576.0
            ));
        }
        if start.elapsed() > std::time::Duration::from_secs(1800) {
            return Err(format!("下载超时（已下载 {:.1}MB，请重试继续）", offset as f64 / 1_048_576.0));
        }

        let requested_offset = offset;
        let mut req = agent.get(url);
        if requested_offset > 0 {
            req = req.set("Range", &format!("bytes={}-", requested_offset));
        }
        let resp = match req.call() {
            Ok(r) => r,
            Err(e) => {
                tries += 1;
                log::warn!(
                    "[{}] 连接失败(第{}次): {} (offset={})",
                    progress_step,
                    tries,
                    e,
                    offset
                );
                std::thread::sleep(std::time::Duration::from_secs((tries as u64) * 2));
                continue;
            }
        };
        let status = resp.status();
        if requested_offset > 0 {
            if status == 206 {
                let (range_start, range_total) = resp
                    .header("Content-Range")
                    .and_then(parse_content_range)
                    .ok_or_else(|| "断点续传响应缺少有效 Content-Range".to_string())?;
                if range_start != requested_offset
                    || (total_hint > 0 && range_total != total_hint)
                {
                    let _ = std::fs::remove_file(dest);
                    return Err(format!(
                        "断点续传范围不匹配: 请求起点 {}，响应起点 {}，总长 {}",
                        requested_offset, range_start, range_total
                    ));
                }
                total = range_total;
            } else if status == 200 {
                // 镜像忽略 Range：响应是完整文件，必须截断旧缓存从零写入。
                log::warn!("[{}] 镜像忽略 Range，改为从零下载", progress_step);
                offset = 0;
                total = resp
                    .header("Content-Length")
                    .and_then(|v| v.parse::<u64>().ok())
                    .unwrap_or(total_hint);
            } else {
                return Err(format!("断点续传响应状态异常: HTTP {}", status));
            }
        } else if status == 206 {
            let (range_start, range_total) = resp
                .header("Content-Range")
                .and_then(parse_content_range)
                .ok_or_else(|| "分段响应缺少有效 Content-Range".to_string())?;
            if range_start != 0 {
                return Err(format!("首次下载响应起点不是 0: {}", range_start));
            }
            total = range_total;
        } else if total == 0 {
            total = resp
                .header("Content-Length")
                .and_then(|v| v.parse::<u64>().ok())
                .unwrap_or(0);
        }
        if total > MAX_DOWNLOAD_BYTES {
            return Err(format!("下载文件超过安全上限: {} bytes", total));
        }
        let mut reader = resp.into_reader();
        // 目标目录可能被系统清理（%TEMP% 磁盘清理）——打开文件前必须确保目录存在
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|e| format!("创建下载目录失败: {}", e))?;
        }
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .append(offset > 0)
            .truncate(offset == 0)
            .open(dest)
            .map_err(|e| format!("打开下载目标失败: {}", e))?;
        let mut buf = [0u8; 65536];
        let mut interrupted: Option<String> = None;
        loop {
            match reader.read(&mut buf) {
                Ok(0) => break, // EOF
                Ok(n) => {
                    file.write_all(&buf[..n])
                        .map_err(|e| format!("写入下载文件失败: {}", e))?;
                    offset += n as u64;
                    if offset > MAX_DOWNLOAD_BYTES {
                        return Err("下载数据超过600MB安全上限".into());
                    }
                    let now = std::time::Instant::now();
                    if let Some(app) = app_handle {
                        if total > 0 && now.duration_since(last_emit).as_millis() >= 1000 {
                            let elapsed = start.elapsed().as_secs_f64();
                            let pct = (offset as f64 / total as f64 * 100.0) as u32;
                            let speed = if elapsed > 0.0 {
                                (offset as f64 / elapsed) as u64
                            } else {
                                0
                            };
                            let _ = app.emit(
                                emit_event,
                                serde_json::json!({
                                    "job_id": job_id,
                                    "step": progress_step,
                                    "bytes": offset,
                                    "total": total,
                                    "pct": pct,
                                    "elapsed_secs": elapsed as u64,
                                    "speed_kbps": (speed as f64 / 1024.0) as u64,
                                    "downloaded_mb": (offset as f64 / 1_048_576.0 * 10.0).round() / 10.0,
                                    "total_mb": (total as f64 / 1_048_576.0 * 10.0).round() / 10.0,
                                }),
                            );
                            last_emit = now;
                        }
                    }
                }
                Err(e) => {
                    interrupted = Some(format!("读取失败: {}", e));
                    break;
                }
            }
        }
        let _ = file.flush();
        if interrupted.is_none() && total > 0 && offset != total {
            interrupted = Some(format!(
                "下载不完整: 期望 {} bytes，实际 {} bytes",
                total, offset
            ));
        }
        if interrupted.is_none() {
            return Ok(());
        }
        tries += 1;
        log::warn!(
            "[{}] {}（第{}次，已下载 {:.1}MB，稍后自动续传）",
            progress_step,
            interrupted.as_ref().unwrap(),
            tries,
            offset as f64 / 1_048_576.0
        );
        std::thread::sleep(std::time::Duration::from_secs((tries as u64) * 2));
    }
}

fn download_file_with_progress(
    url: &str,
    agent: &ureq::Agent,
    app_handle: Option<&tauri::AppHandle>,
    progress_step: &str,
    job_id: u64,
) -> Result<Vec<u8>, String> {
    let start = std::time::Instant::now();
    log::info!("[{}] 开始下载: {}", progress_step, url);

    let resp = agent
        .get(url)
        .call()
        .map_err(|e| format!("连接失败: {}", e))?;

    let total = resp
        .header("Content-Length")
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(0);
    if total > MAX_DOWNLOAD_BYTES {
        return Err(format!("下载文件超过安全上限: {} bytes", total));
    }
    let total_mb = total as f64 / 1_048_576.0;
    log::info!("[{}] 文件大小: {:.1}MB", progress_step, total_mb);

    let mut reader = resp.into_reader();
    let mut body: Vec<u8> = if total > 0 {
        Vec::with_capacity(total as usize)
    } else {
        Vec::new()
    };
    let mut buf = [0u8; 65536]; // 64KB chunks
    let mut last_emit = start;

    loop {
        if let Some(app) = app_handle {
            if !is_setup_job_current(app, job_id) {
                return Err("任务已取消".into());
            }
        }
        let n = match reader.read(&mut buf) {
            Ok(0) => break, // EOF
            Ok(n) => n,
            Err(e) => {
                log::error!("[{}] 读取失败: {}", progress_step, e);
                return Err(format!("读取失败: {}", e));
            }
        };
        body.extend_from_slice(&buf[..n]);
        if body.len() as u64 > MAX_DOWNLOAD_BYTES {
            return Err("下载数据超过600MB安全上限".into());
        }

        // 每秒最多发一次进度事件
        let now = std::time::Instant::now();
        if let Some(app) = app_handle {
            if total > 0 && now.duration_since(last_emit).as_millis() >= 1000 {
                let elapsed = start.elapsed().as_secs_f64();
                let pct = (body.len() as f64 / total as f64 * 100.0) as u32;
                let speed = if elapsed > 0.0 {
                    (body.len() as f64 / elapsed) as u64
                } else {
                    0
                };
                let speed_kb = speed as f64 / 1024.0;
                let downloaded_mb = body.len() as f64 / 1_048_576.0;
                let _ = app.emit(
                    "setup:download-progress",
                    serde_json::json!({
                        "job_id": job_id,
                        "step": progress_step,
                        "bytes": body.len(),
                        "total": total,
                        "pct": pct,
                        "elapsed_secs": elapsed as u64,
                        "speed_kbps": (speed_kb as u64),
                        "downloaded_mb": (downloaded_mb * 10.0).round() / 10.0,
                        "total_mb": (total_mb * 10.0).round() / 10.0,
                    }),
                );
                last_emit = now;
            }
        }

        // 30 分钟总超时（355MB 按 200KB/s 最慢情况 = ~30min）
        if start.elapsed() > std::time::Duration::from_secs(1800) {
            return Err(format!(
                "下载超时 (已用 {}s, 已下载 {:.1}MB / {:.1}MB)",
                start.elapsed().as_secs(),
                body.len() as f64 / 1_048_576.0,
                total_mb,
            ));
        }
    }

    if total > 0 && body.len() as u64 != total {
        return Err(format!(
            "下载不完整: 期望 {} bytes，实际 {} bytes",
            total,
            body.len(),
        ));
    }

    let elapsed = start.elapsed();
    let speed = body.len() as f64 / elapsed.as_secs_f64() / 1024.0;
    log::info!(
        "[{}] 下载完成: {:.1}MB in {:.1}s ({}KB/s)",
        progress_step,
        body.len() as f64 / 1_048_576.0,
        elapsed.as_secs_f64(),
        speed as u64,
    );

    // 最终进度: 100%
    if let Some(app) = app_handle {
        let _ = app.emit(
            "setup:download-progress",
            serde_json::json!({
                "job_id": job_id,
                "step": progress_step,
                "bytes": body.len(),
                "total": total,
                "pct": 100,
                "elapsed_secs": elapsed.as_secs(),
                "speed_kbps": speed as u64,
                "downloaded_mb": (body.len() as f64 / 1_048_576.0 * 10.0).round() / 10.0,
                "total_mb": total_mb,
                "done": true,
            }),
        );
    }

    Ok(body)
}

/// 按需下载 OCR 模型（扫描表单功能首次使用时触发）。
/// 下载到 %APPDATA%\EarlyZ\ocr-models\，断点续传 + 大小校验。
/// 进度事件：ocr-download:progress（{file_index, file_count, file_name, bytes, total, pct}）；
/// 完成事件：ocr-download:done（{success}）。
#[tauri::command]
async fn download_ocr_models(app: tauri::AppHandle) -> Result<(), String> {
    // 必须异步 + spawn_blocking：这是同步命令时，Tauri 会把它放在主线程跑，
    // 138 MB 下载期间整个 WebView 冻住——用户报「弹窗几秒后消失，但输入框打不了字、
    // 点其他页面没反应，等一会儿才恢复」（2026-11-08 实测）。
    tauri::async_runtime::spawn_blocking(move || download_ocr_models_blocking(app))
        .await
        .map_err(|e| format!("下载任务异常: {e}"))?
}

fn download_ocr_models_blocking(app: tauri::AppHandle) -> Result<(), String> {
    // 与数据库、引擎共享迁移后已解析的数据根。
    let base = app.state::<AppState>().data_dir.clone();
    let dir = base.join("ocr-models");
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建模型目录失败: {}", e))?;
    let agent = download_agent();
    // name, size, sha256, 主源（COS——国内 BGP 快稳）, 回退源（自身服务器）
    // SHA-256 钉死（安全审查 M-2：opencv wheel 会被 pip 装进引擎，只核大小 = 存储桶被篡改即代码执行）。
    // 取值：发布源文件 <workdir>\scripts\ 的 sha256，且与 COS x-cos-hash-crc64ecma 逐个比对一致。
    const OCR_FILES: [(&str, u64, &str, &str, &str); 4] = [
        (
            "PP-OCRv6_medium_det.onnx",
            62_119_454,
            "fc510abb102a6b6f337a2cc44d757a5d1310918332a762e8b1ab0db22582b431",
            "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/PP-OCRv6_medium_det.onnx",
            "https://baolongzhanshen.cn/updates/PP-OCRv6_medium_det.onnx",
        ),
        (
            "PP-OCRv6_medium_rec_sim.onnx",
            76_510_905,
            "16c40e62acac9f494b527e06cc59646bd9c01083953843cecb783355f5f50bc1",
            "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/PP-OCRv6_medium_rec_sim.onnx",
            "https://baolongzhanshen.cn/updates/PP-OCRv6_medium_rec_sim.onnx",
        ),
        (
            "ppocrv6_dict.json",
            131_073,
            "46f800890c516f8a4e9e9d690f1ef9dc8d36782333463363d80307d572acb8be",
            "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/ppocrv6_dict.json",
            "https://baolongzhanshen.cn/updates/ppocrv6_dict.json",
        ),
        (
            "opencv_python_headless-4.10.0.84-cp37-abi3-win_amd64.whl",
            38_754_031,
            "afcf28bd1209dd58810d33defb622b325d3cbe49dcd7a43a902982c33e5fad05",
            "https://earlyz-releases-1258624770.cos.ap-hongkong.myqcloud.com/opencv_python_headless-4.10.0.84-cp37-abi3-win_amd64.whl",
            "https://baolongzhanshen.cn/updates/opencv_python_headless-4.10.0.84-cp37-abi3-win_amd64.whl",
        ),
    ];
    for (i, (name, size, sha256, cos_url, server_url)) in OCR_FILES.iter().enumerate() {
        let dest = dir.join(name);
        let existing = std::fs::metadata(&dest).map(|m| m.len()).unwrap_or(0);
        if existing == *size && verify_file_sha256(&dest, sha256).is_ok() {
            continue; // 已就绪（大小 + SHA-256 都对）
        }
        if existing == *size {
            // 大小对但内容不对：不能续传，删掉重下
            let _ = std::fs::remove_file(&dest);
        }
        let _ = app.emit(
            "ocr-download:progress",
            serde_json::json!({
                "file_index": i,
                "file_count": OCR_FILES.len(),
                "file_name": name,
                "status": "downloading",
                "bytes": existing,
                "total": size,
                "pct": (existing as f64 / *size as f64 * 100.0) as u32,
            }),
        );
        // 镜像链：主源 COS 失败自动回退自身服务器
        let mut last_err = String::new();
        for url in [*cos_url, *server_url] {
            match download_file_resumable(
                url,
                &agent,
                Some(&app),
                "ocr",
                0,
                &dest,
                *size,
                false,
                "ocr-download:progress",
            ) {
                Ok(_) => {
                    last_err.clear();
                    break;
                }
                Err(e) => {
                    last_err = format!("{}", e);
                    log::warn!("OCR 组件镜像下载失败 {}: {}", url, e);
                }
            }
        }
        if !last_err.is_empty() {
            return Err(last_err);
        }
        let got = std::fs::metadata(&dest).map(|m| m.len()).unwrap_or(0);
        if got != *size {
            return Err(format!(
                "模型文件校验失败: {}（期望 {} 实际 {}）",
                name, size, got
            ));
        }
        if let Err(e) = verify_file_sha256(&dest, sha256) {
            let _ = std::fs::remove_file(&dest);
            return Err(format!("组件文件校验失败: {}（{}），已删除，请重试", name, e));
        }
    }
    let _ = app.emit("ocr-download:done", serde_json::json!({"success": true}));
    Ok(())
}

/// 下载 .tar.gz 并解压到目标目录
fn download_and_extract_tar_gz(
    primary_url: &str,
    fallback_url: &str,
    dest: &std::path::Path,
    app_handle: Option<&tauri::AppHandle>,
    progress_step: &str,
    job_id: u64,
    expected_sha256: &str,
) -> Result<(), String> {
    let executable_rel = if progress_step == "venv" {
        std::path::PathBuf::from("Scripts").join("python.exe")
    } else {
        std::path::PathBuf::from("python.exe")
    };
    let validation_args: &[&str] = if progress_step == "venv" {
        &["-c", "import docx,lxml,yaml,pypdfium2,matplotlib"]
    } else {
        &[
            "-c",
            "import sys; sys.exit(0 if sys.version_info[:2] == (3,11) else 1)",
        ]
    };
    if component_manifest_valid(dest, expected_sha256)
        && validate_executable(&dest.join(&executable_rel), validation_args, 20).is_ok()
    {
        return Ok(());
    }

    let staging = dest.with_extension(format!("staging-{}", job_id));
    let _ = std::fs::remove_dir_all(&staging);
    let result = (|| -> Result<(), String> {
        let agent = download_agent();
        let body = match download_file_with_progress(
            primary_url,
            &agent,
            app_handle,
            progress_step,
            job_id,
        ) {
            Ok(data) => data,
            Err(error) => {
                log::warn!("Primary mirror failed ({}): {}", primary_url, error);
                if fallback_url.is_empty() {
                    return Err(format!("下载失败且无fallback: {}", error));
                }
                download_file_with_progress(
                    fallback_url,
                    &agent,
                    app_handle,
                    progress_step,
                    job_id,
                )?
            }
        };
        verify_sha256(&body, expected_sha256)?;
        if let Some(app) = app_handle {
            if !is_setup_job_current(app, job_id) {
                return Err("任务已取消".into());
            }
        }

        std::fs::create_dir_all(&staging).map_err(|e| format!("创建staging目录失败: {}", e))?;
        let cursor = std::io::Cursor::new(body);
        let decoder = flate2::read::GzDecoder::new(cursor);
        tar::Archive::new(decoder)
            .unpack(&staging)
            .map_err(|e| format!("解压失败: {}", e))?;
        normalize_single_archive_root(&staging, &executable_rel)?;
        if progress_step == "venv" {
            let managed_python = dest
                .parent()
                .ok_or_else(|| "venv目标目录无父目录".to_string())?
                .join("python")
                .join("python.exe");
            rewrite_venv_config(&staging, &managed_python)?;
        }
        if let Err(validation_err) = validate_executable(&staging.join(&executable_rel), validation_args, 30) {
            return Err(format!("{}解压后可执行验证失败: {}", progress_step, validation_err));
        }
        write_component_manifest(&staging, expected_sha256)?;
        replace_directory(&staging, dest)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_dir_all(&staging);
    }
    result
}

// ═══════════════════════════════════════════════════════
// Helpers
// ═══════════════════════════════════════════════════════

fn generate_device_id() -> String {
    use std::hash::{Hash, Hasher};
    // 硬件锚点（2026-09-23 设备指纹强化）：MachineGuid（注册表，比重装外稳定）
    // + 主机名/用户名；清 app 数据不再是「新设备」。WF- 前缀与旧口径兼容。
    let mut reg_cmd = std::process::Command::new("reg");
    reg_cmd
        .args([
            "query",
            r"HKLM\SOFTWARE\Microsoft\Cryptography",
            "/v",
            "MachineGuid",
        ]);
    // 2026-10-18：reg 是控制台程序，不加这个标志启动时会闪一下黑窗
    #[cfg(target_os = "windows")]
    reg_cmd.creation_flags(0x08000000);
    let machine_guid = reg_cmd
        .output()
        .ok()
        .and_then(|o| {
            String::from_utf8_lossy(&o.stdout)
                .split_whitespace()
                .last()
                .map(|s| s.to_string())
        })
        .unwrap_or_default();
    let host = whoami::fallible::hostname().unwrap_or_default();
    let user = whoami::username();
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    format!("earlyz.v1:{}:{}:{}", machine_guid, host, user).hash(&mut hasher);
    format!("WF-{:016x}", hasher.finish())
}

/// 安装根探针（严格版）：仅当向上找到「包含 earlyz/server/server.exe 的目录」才返回。
/// dev（target 资源副本）与安装目录都可能命中此布局，因此调用方只做两个固定文件名的
/// 定向删除，不给其他路径任何副作用（见 cleanup_legacy_internal_docs）。
fn find_installed_root(exe_dir: &std::path::Path) -> Option<std::path::PathBuf> {
    let mut current = exe_dir.to_path_buf();
    for _ in 0..12 {
        if current
            .join("earlyz")
            .join("server")
            .join("server.exe")
            .is_file()
        {
            return Some(current);
        }
        match current.parent() {
            Some(parent) => current = parent.to_path_buf(),
            None => break,
        }
    }
    None
}

/// 升级定向清除（2026-10-09 安全审计）：早前 Nuitka 构建因 --include-package-data=earlyz
/// 全量收编，把两个内部设计文档误带进安装包（0.1.75–0.1.81 均在；构建侧已改精确白名单）。
/// 此处对存量安装做一次幂等清除：只删这两个固定相对路径，不存在则跳过。
fn cleanup_legacy_internal_docs(root: &std::path::Path) -> usize {
    const LEGACY: [&str; 2] = [
        "earlyz/server/earlyz/spec/TSD_DESIGN.md",
        "earlyz/server/earlyz/steps/INTERFACE.md",
    ];
    let mut removed = 0usize;
    for rel in LEGACY {
        let path = root.join(rel);
        if path.is_file() {
            match std::fs::remove_file(&path) {
                Ok(_) => {
                    removed += 1;
                    log::info!("cleanup: removed legacy internal doc {}", path.display());
                }
                Err(err) => log::warn!("cleanup: failed to remove {}: {}", path.display(), err),
            }
        }
    }
    removed
}

fn find_project_root(exe_dir: &std::path::Path) -> std::path::PathBuf {
    // Nuitka 迁移（2026-08-27）：release 安装布局新增编译产物标记
    // <root>\earlyz\server\server.exe——只在安装目录结构下命中。
    let mut current = exe_dir.to_path_buf();
    for _ in 0..12 {
        if current
            .join("earlyz")
            .join("server")
            .join("server.exe")
            .is_file()
        {
            return current;
        }
        if let Some(parent) = current.parent() {
            current = parent.to_path_buf();
        } else {
            break;
        }
    }
    if let Ok(root) = std::env::var("EARLYZ_PROJECT_ROOT") {
        let p = std::path::PathBuf::from(&root);
        if p.join("earlyz").join("api").join("server.py").exists()
            || p.join("api").join("server.py").exists()
        {
            return p;
        }
    }
    let mut current = exe_dir.to_path_buf();
    for _ in 0..12 {
        // release 布局：<root>/earlyz/api/server.py；开发仓库布局：<root>/api/server.py
        if current
            .join("earlyz")
            .join("api")
            .join("server.py")
            .exists()
            || current.join("api").join("server.py").exists()
        {
            return current;
        }
        if let Some(parent) = current.parent() {
            current = parent.to_path_buf();
        } else {
            break;
        }
    }
    std::env::current_dir().unwrap_or_default()
}

// ═══════════════════════════════════════════════════════
// Utility commands
// ═══════════════════════════════════════════════════════

/// 写盘目标闸门（安全审查 C-1/H-2）：只允许写「用户刚在原生保存对话框里选定」的路径。
/// dialog 插件的 save() 选定后会把该文件加入 fs scope（tauri-plugin-dialog commands.rs save）；
/// 这里复用 scope 判定——页面脚本即便被注入，也写不到启动项/安装目录等任意位置。
fn ensure_user_picked_path(app: &tauri::AppHandle, p: &std::path::Path) -> Result<(), String> {
    use tauri_plugin_fs::FsExt;
    if app.fs_scope().is_allowed(p) {
        Ok(())
    } else {
        Err("只能保存到通过保存对话框选择的位置".into())
    }
}

#[tauri::command]
fn save_file(app: tauri::AppHandle, path: String, content: String) -> Result<String, String> {
    // 基本校验：拒绝空/相对路径和 `..` 穿越，要求目标目录已存在。
    let p = std::path::Path::new(&path);
    if path.trim().is_empty() {
        return Err("路径为空".into());
    }
    if !p.is_absolute() {
        return Err("必须为绝对路径".into());
    }
    if p.components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err("路径不允许包含 ..".into());
    }
    match p.parent() {
        Some(dir) if dir.exists() => {}
        _ => return Err("目标目录不存在".into()),
    }
    ensure_user_picked_path(&app, p)?;
    std::fs::write(&path, &content).map_err(|e| format!("写入失败: {}", e))?;
    Ok(format!("已保存: {}", path))
}

#[tauri::command]
fn save_file_base64(app: tauri::AppHandle, path: String, base64: String) -> Result<(), String> {
    let p = std::path::Path::new(&path);
    if path.trim().is_empty() {
        return Err("路径为空".into());
    }
    if !p.is_absolute() {
        return Err("必须为绝对路径".into());
    }
    if p.components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err("路径不允许包含 ..".into());
    }
    match p.parent() {
        Some(dir) if dir.exists() => {}
        _ => return Err("目标目录不存在".into()),
    }
    ensure_user_picked_path(&app, p)?;
    let bytes = base64_decode(&base64)?;
    std::fs::write(&path, &bytes).map_err(|e| format!("写入失败: {}", e))?;
    Ok(())
}

#[tauri::command]
fn close_window(window: tauri::Window) {
    window.close().unwrap_or_default();
}

#[tauri::command]
fn minimize_window(window: tauri::Window) {
    window.minimize().unwrap_or_default();
}

#[tauri::command]
fn toggle_maximize(window: tauri::Window) {
    if window.is_maximized().unwrap_or(false) {
        window.unmaximize().unwrap_or_default();
    } else {
        window.maximize().unwrap_or_default();
    }
}

#[tauri::command]
fn exit_app(app: tauri::AppHandle, state: tauri::State<AppState>) {
    if let Err(error) = shutdown_children(&state) {
        log::warn!("App exit cleanup failed: {}", error);
    }
    app.exit(0);
}

// ═══════════════════════════════════════════════════════
// Diagnostic
// ═══════════════════════════════════════════════════════

#[tauri::command]
fn get_window_size(window: tauri::Window) -> Result<(u32, u32), String> {
    window
        .outer_size()
        .map(|s| (s.width, s.height))
        .map_err(|e| e.to_string())
}

// ═══════════════════════════════════════════════════════
// Legacy commands
// ═══════════════════════════════════════════════════════

// ═══════════════════════════════════════════════════════
// Base64 helpers
// ═══════════════════════════════════════════════════════

fn verify_authenticode_msi(path: &std::path::Path, expected_publisher: &str) -> Result<(), String> {
    let escaped = path.to_string_lossy().replace('\'', "''");
    let publisher = expected_publisher.replace('\'', "''");
    let script = format!(
        "$s=Get-AuthenticodeSignature -LiteralPath '{}'; \
         if ($s.Status -ne 'Valid') {{ exit 2 }}; \
         if ($null -eq $s.SignerCertificate -or $s.SignerCertificate.Subject -notmatch '{}') {{ exit 3 }}",
        escaped,
        publisher,
    );
    let mut command = Command::new("powershell");
    command.args(["-NoProfile", "-NonInteractive", "-Command", &script]);
    #[cfg(target_os = "windows")]
    command.creation_flags(0x08000000);
    let status =
        run_command_with_timeout(&mut command, std::time::Duration::from_secs(30), None, None)?;
    if !status.success() {
        return Err(format!(
            "更新包数字签名或发布者校验失败，退出码: {:?}",
            status.code()
        ));
    }
    Ok(())
}

fn base64_decode(input: &str) -> Result<Vec<u8>, String> {
    const CHARS: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let input = input.trim_end_matches('=');
    let bytes = input.as_bytes();
    let mut out = Vec::new();

    for chunk in bytes.chunks(4) {
        if chunk.len() < 2 {
            return Err("base64 输入过短".into());
        }
        let mut indices: Vec<u8> = Vec::new();
        for &b in chunk {
            if let Some(pos) = CHARS.iter().position(|&c| c == b) {
                indices.push(pos as u8);
            } else {
                return Err(format!("无效 base64 字符: {}", b as char));
            }
        }
        let b0 = indices[0] as u32;
        let b1 = indices[1] as u32;
        let b2 = if indices.len() > 2 {
            indices[2] as u32
        } else {
            0
        };
        let b3 = if indices.len() > 3 {
            indices[3] as u32
        } else {
            0
        };

        let triple = (b0 << 18) | (b1 << 12) | (b2 << 6) | b3;
        out.push(((triple >> 16) & 0xFF) as u8);
        if indices.len() > 2 {
            out.push(((triple >> 8) & 0xFF) as u8);
        }
        if indices.len() > 3 {
            out.push((triple & 0xFF) as u8);
        }
    }
    Ok(out)
}

// ═══════════════════════════════════════════════════════
// App Entry
// ═══════════════════════════════════════════════════════

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let exe_dir = std::env::current_exe()
        .map(|p| p.parent().unwrap().to_path_buf())
        .unwrap_or_default();

    let project_root = find_project_root(&exe_dir);

    // 用户数据目录：安装目录\data（可写时）或 %APPDATA%\EarlyZ（只读安装回退）
    // 2026-08-22：支持 C 盘 AppData → 安装目录迁移
    let mut data_dir = resolve_data_dir(&exe_dir);
    // 旧版 APPDATA 数据自动迁移（2026-08-23 用户要求：老用户更新后自动搬移
    // 到安装位置并删除 C 盘旧占用；迁移失败回退旧路径，不触发重新下载）。
    let needs_migration = !data_dir.join("python").join(".earlyz-complete.sha256").is_file()
        && legacy_data_dir().join("python").join(".earlyz-complete.sha256").is_file();
    if needs_migration {
        if auto_migrate_legacy_data(&data_dir) {
            log::info!("旧版 C 盘数据已自动迁移至安装位置: {}", data_dir.display());
        } else {
            log::warn!("旧版 C 盘数据自动迁移失败，回退使用旧路径");
            data_dir = legacy_data_dir();
        }
    }
    let _ = std::fs::create_dir_all(&data_dir);

    // 单实例由 tauri-plugin-single-instance 管理；二次启动会唤醒已有窗口。

    let db_path = data_dir.join("zaoshu.db");
    if !db_path.exists() {
        let legacy_candidates = [
            exe_dir.join("zaoshu.db"),
            std::env::current_dir()
                .unwrap_or_default()
                .join("zaoshu.db"),
        ];
        if let Some(legacy) = legacy_candidates.iter().find(|path| path.is_file()) {
            std::fs::copy(legacy, &db_path).unwrap_or_else(|error| {
                eprintln!("早睡旧数据库迁移失败: {}", error);
                0
            });
        }
    }
    let conn = rusqlite::Connection::open(&db_path).expect("Failed to open database");
    init_db(&conn);
    // 2026-08-26 存量回填：老消息 file_path 为空（持久化上线前的上传记录）——
    // 按 file_name 在 uploads/ 与 output/ 下匹配（后缀匹配 + 取最新 mtime）
    backfill_message_file_paths(&conn, &db_path);
    log::info!("DB opened at: {}", db_path.display());

    let device_id = generate_device_id();
    let mut lifecycle_secret = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut lifecycle_secret);
    let device_secret = hex::encode(lifecycle_secret);

    // Default: hide console windows for child processes
    let show_console = false;

    // 服务只由 Splash 在依赖检查完成后启动，避免 setup() 与 restart_service 并发。
    let project_root_str = project_root.to_string_lossy().to_string();
    let sp_device_id = device_id.clone();

    // Build state — 子进程句柄在 setup() 启动服务后再填回。
    let app_state = AppState {
        python_process: Mutex::new(None),
        python_lifecycle: Mutex::new(()),
        db: Arc::new(Mutex::new(conn)),
        device_id,
        device_secret,
        project_root: project_root_str,
        data_dir,
        show_console: Mutex::new(false),
        setup_job_id: AtomicU64::new(0),
        setup_child_pid: AtomicU32::new(0),
    };

    use std::sync::Arc;

    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(
            // 初始化日志：Builder::new() 默认已含 LogDir target（写入 OS 日志目录的
            // <productName>.log，即 早睡 (EarlyZ).log），无需再显式添加，否则会重复写两遍。
            // 此前整个插件未注册，导致所有 log:: 调用被丢弃、故障全静默。
            // 服务启动已挪进 setup()（在此插件初始化之后），其启动日志会被记录；
            // 仅 Builder 之前的极早期日志（db 打开等）不捕获。
            tauri_plugin_log::Builder::new()
                .level(log::LevelFilter::Info)
                // 日志时间戳用本地时区（默认 UTC——截图里 16:51 实为北京 00:51）
                .timezone_strategy(tauri_plugin_log::TimezoneStrategy::UseLocal)
                .build(),
        )
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .on_window_event(|window, event| {
            match event {
                tauri::WindowEvent::CloseRequested { .. } => {
                    // 2026-08-26 用户质疑「每次重开都旧代码」：原实现仅 hide 到托盘
                    // （prevent_close）——窗口关闭≠app 退出→Python server 永不重启
                    // → 旧进程 8765 被复用，所有修复不生效。改为真退出（含 Python 清理）。
                    if let Some(state) = window.app_handle().try_state::<AppState>() {
                        if let Err(error) = shutdown_children(&state) {
                            log::warn!("Window close cleanup failed: {}", error);
                        }
                    }
                    window.app_handle().exit(0);
                }
                _ => {}
            }
        })
        .setup(move |app| {
            delta::cleanup_backups();
            log::info!("早睡 (EarlyZ) app started — Python 服务将由 Splash 检查依赖后启动");
            log::info!("Device ID: {}", sp_device_id);

            // 升级定向清除（2026-10-09 安全审计）：早前构建误把两个内部设计文档带进
            // 安装包（构建侧已改精确白名单）；对存量安装做一次幂等清除——升级到本版后
            // 自动生效。仅命中「安装根/earlyz/server/server.exe」布局，仓库源码不受影响。
            if let Ok(exe) = std::env::current_exe() {
                if let Some(dir) = exe.parent() {
                    if let Some(root) = find_installed_root(dir) {
                        let removed = cleanup_legacy_internal_docs(&root);
                        if removed > 0 {
                            log::info!(
                                "cleanup: removed {} legacy internal doc(s) under {}",
                                removed,
                                root.display()
                            );
                        }
                    }
                }
            }

            // 按屏幕动态计算窗口大小，保存后下次启动直接恢复，避免闪烁。
            if let Some(window) = app.get_webview_window("main") {
                let app_dir = app.path().app_data_dir().unwrap_or_else(|_| std::path::PathBuf::from("."));
                let size_file = app_dir.join("window_size.json");
                let size: tauri::PhysicalSize<u32> = if let Ok(data) = std::fs::read_to_string(&size_file) {
                    if let Ok(saved) = serde_json::from_str::<serde_json::Value>(&data) {
                        let w = saved["width"].as_u64().unwrap_or(1400) as u32;
                        let h = saved["height"].as_u64().unwrap_or(840) as u32;
                        tauri::PhysicalSize::new(w.max(1024).min(1920), h.max(600).min(1200))
                    } else {
                        tauri::PhysicalSize::new(1400, 840)
                    }
                } else {
                    // 首次启动：按屏幕物理像素动态计算
                    if let Ok(Some(monitor)) = window.current_monitor() {
                        let s = monitor.size();
                        let w = ((s.width as f64 * 0.73) as u32).max(1024).min(1920);
                        let h = ((s.height as f64 * 0.78) as u32).max(600).min(1200);
                        tauri::PhysicalSize::new(w, h)
                    } else {
                        tauri::PhysicalSize::new(1400, 840)
                    }
                };
                let _ = window.set_size(size);
                // 保存尺寸供下次启动
                let saved = serde_json::json!({"width": size.width, "height": size.height});
                let _ = std::fs::create_dir_all(&app_dir);
                let _ = std::fs::write(&size_file, saved.to_string());
                // set_size 以左上角为锚缩放，会破坏 center:true 的居中效果（且
                // visible:false 下 center 在 Windows 上不可靠）——尺寸就绪后显式居中再显示
                let _ = window.center();
                // 尺寸就绪后才显示窗口
                let _ = window.show();
            }

            // Build tray menu items
            let show_item = MenuItemBuilder::with_id("show", "显示/隐藏窗口").build(app)?;

            let console_item = CheckMenuItemBuilder::with_id("toggle_console", "显示命令行窗口")
                .checked(false) // default: hidden
                .build(app)?;
            let console_item = Arc::new(console_item);
            let console_item_clone = console_item.clone();

            let quit_item = MenuItemBuilder::with_id("quit", "退出").build(app)?;

            let menu = MenuBuilder::new(app)
                .item(&show_item)
                .item(console_item.as_ref())
                .item(&quit_item)
                .build()?;

            // Build tray icon
            let _tray = TrayIconBuilder::new()
                .icon(app.default_window_icon().cloned().unwrap())
                .tooltip("早睡 (EarlyZ)")
                .menu(&menu)
                .on_menu_event(move |app_handle, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(window) = app_handle.get_webview_window("main") {
                            if window.is_visible().unwrap_or(false) {
                                let _ = window.hide();
                            } else {
                                let _ = window.show();
                                let _ = window.set_focus();
                            }
                        }
                    }
                    "toggle_console" => {
                        if let Some(state) = app_handle.try_state::<AppState>() {
                            let mut show = state.show_console.lock().unwrap();
                            *show = !*show;
                            log::info!("Console toggled: show_console={}", *show);
                            let _ = console_item_clone.set_checked(*show);
                        }
                    }
                    "quit" => {
                        if let Some(state) = app_handle.try_state::<AppState>() {
                            if let Err(error) = shutdown_children(&state) {
                                log::warn!("Tray exit cleanup failed: {}", error);
                            }
                        }
                        app_handle.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(window) = app.get_webview_window("main") {
                            if window.is_visible().unwrap_or(false) {
                                let _ = window.hide();
                            } else {
                                let _ = window.show();
                                let _ = window.set_focus();
                            }
                        }
                    }
                })
                .build(app)?;

            Ok(())
        })
        .manage(app_state)
        .manage(UpdateTask::default())
        .invoke_handler(tauri::generate_handler![
            update_check_delta,
            update_apply_delta,
            sync_templates,
            save_file,
            save_file_base64,
            get_window_size,
            close_window,
                        minimize_window,
                        toggle_maximize,
                        exit_app,
            prepare_relaunch,
            app_relaunch,
            update_download_install,
            update_cancel,
            get_service_status,
            restart_service,
            get_local_state,
            set_local_setting,
            get_local_setting,
            get_format_history,
            add_format_record,
            delete_format_record,
            create_conversation,
            list_conversations,
            get_messages,
            add_message,
            update_conversation_title,
            delete_conversation,
            toggle_console,
            get_show_console,
            ensure_libreoffice,
            ensure_python,
            cancel_setup,
            download_ocr_models,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[cfg(test)]
mod startup_tests {
    use super::{
        deploy_vc_runtime_to, find_file_recursive, find_project_root, libreoffice_validation_path,
        lifecycle_proof, normalize_single_archive_root, parse_content_range, replace_directory,
        rewrite_venv_config, sha256, templates_cache_dir, verify_engine_integrity, verify_sha256,
        VC_RUNTIME_DLLS,
    };

    #[test]
    fn template_cache_uses_the_resolved_data_root_without_nesting() {
        let roots = [
            std::path::PathBuf::from("D:/fixture/install/data"),
            std::path::PathBuf::from("D:/fixture/custom-data"),
            std::path::PathBuf::from("D:/fixture/target/debug/dev-data"),
            std::path::PathBuf::from("D:/fixture/legacy-fallback"),
        ];
        for data_dir in roots {
            let cache = templates_cache_dir(&data_dir);
            assert_eq!(cache, data_dir.join("earlyz-templates").join("current"));
            assert!(!cache.starts_with(data_dir.join("data")));
        }
    }

    #[test]
    fn packaged_engine_is_found_from_resources_not_the_data_directory() {
        let root = std::env::temp_dir().join(format!("earlyz-resource-root-test-{}", std::process::id()));
        let install = root.join("install");
        let engine = install.join("earlyz").join("server").join("server.exe");
        let data = install.join("data");
        std::fs::create_dir_all(engine.parent().unwrap()).unwrap();
        std::fs::create_dir_all(&data).unwrap();
        std::fs::write(&engine, b"resource-marker-fixture").unwrap();
        assert_eq!(find_project_root(&install), install);
        assert_eq!(find_project_root(&data), install);
        assert_ne!(find_project_root(&data), data);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn engine_integrity_check_accepts_matching_and_rejects_tampered() {
        let root =
            std::env::temp_dir().join(format!("earlyz-engine-integrity-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        let f = root.join("server.exe");
        std::fs::write(&f, b"fake-engine-bytes").unwrap();
        let digest = sha256::hex(&sha256::sha256(b"fake-engine-bytes"));
        // dev / dist 缺失：空哈希 → 跳过校验（不阻断开发链路）
        assert!(verify_engine_integrity(&f, "").is_ok());
        // 哈希匹配 → Ok
        assert!(verify_engine_integrity(&f, &digest).is_ok());
        // 期望值与文件不符（篡改/陈旧 dist）→ Err（fail-closed）
        let tampered = "0".repeat(64);
        let err = verify_engine_integrity(&f, &tampered).unwrap_err();
        assert!(err.contains("引擎完整性校验失败"), "unexpected error: {}", err);
        // 文件无法读取 → 同样 Err（校验不通过不放行）
        let missing = root.join("nope.exe");
        assert!(verify_engine_integrity(&missing, &digest).is_err());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn lifecycle_hmac_proof_is_action_and_challenge_bound() {
        let token = "7f".repeat(32);
        let challenge = "ab".repeat(32);
        let lifecycle = lifecycle_proof(&token, "lifecycle", &challenge);
        let shutdown = lifecycle_proof(&token, "shutdown", &challenge);
        assert_eq!(lifecycle.len(), 64);
        assert_eq!(shutdown.len(), 64);
        assert_ne!(lifecycle, shutdown);
        assert_ne!(
            lifecycle,
            lifecycle_proof(&token, "lifecycle", &"cd".repeat(32))
        );
    }

    #[test]
    fn recursively_finds_soffice_without_assuming_msi_layout() {
        let root = std::env::temp_dir().join(format!("earlyz-lo-test-{}", std::process::id()));
        let nested = root.join("unexpected").join("layout").join("program");
        std::fs::create_dir_all(&nested).unwrap();
        let expected = nested.join("soffice.exe");
        std::fs::write(&expected, b"test").unwrap();

        let found = find_file_recursive(&root, "soffice.exe", 8);
        assert_eq!(found.as_deref(), Some(expected.as_path()));

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn libreoffice_uses_console_launcher_for_health_validation() {
        let root = std::env::temp_dir().join(format!("earlyz-lo-cli-test-{}", std::process::id()));
        let program = root.join("program");
        std::fs::create_dir_all(&program).unwrap();
        let soffice_exe = program.join("soffice.exe");
        let soffice_com = program.join("soffice.com");
        std::fs::write(&soffice_exe, b"gui-entry").unwrap();
        std::fs::write(&soffice_com, b"console-entry").unwrap();

        assert_eq!(libreoffice_validation_path(&soffice_exe), soffice_com);

        std::fs::remove_file(program.join("soffice.com")).unwrap();
        assert_eq!(libreoffice_validation_path(&soffice_exe), soffice_exe);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn recursive_lookup_returns_none_when_file_is_absent() {
        let root = std::env::temp_dir().join(format!("earlyz-lo-empty-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();

        assert!(find_file_recursive(&root, "soffice.exe", 8).is_none());

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn sha256_verification_fails_closed() {
        let good = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        assert!(verify_sha256(b"abc", good).is_ok());
        assert!(verify_sha256(b"tampered", good).is_err());
        assert!(verify_sha256(b"abc", "bad").is_err());
    }

    #[test]
    fn content_range_must_match_a_valid_bounded_segment() {
        assert_eq!(parse_content_range("bytes 100-199/1000"), Some((100, 1000)));
        assert_eq!(parse_content_range("bytes 0-999/1000"), Some((0, 1000)));
        assert_eq!(parse_content_range("bytes 200-100/1000"), None);
        assert_eq!(parse_content_range("bytes 0-1000/1000"), None);
        assert_eq!(parse_content_range("bytes */1000"), None);
        assert_eq!(parse_content_range("garbage"), None);
    }

    /// 联网集成门禁：显式运行，不加入默认离线单测。
    #[test]
    #[ignore]
    fn vc_runtime_package_downloads_verifies_and_extracts() {
        let root = std::env::temp_dir().join(format!(
            "earlyz-vc-runtime-test-{}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&root);
        deploy_vc_runtime_to(&root).unwrap();
        for dll in VC_RUNTIME_DLLS {
            let path = root.join(dll);
            assert!(path.is_file(), "missing {}", path.display());
            assert!(path.metadata().unwrap().len() > 0, "empty {}", path.display());
        }
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn staging_directory_replaces_destination_and_removes_backup() {
        let root =
            std::env::temp_dir().join(format!("earlyz-replace-test-{}", std::process::id()));
        let destination = root.join("component");
        let staging = root.join("component.staging");
        std::fs::create_dir_all(&destination).unwrap();
        std::fs::create_dir_all(&staging).unwrap();
        std::fs::write(destination.join("version.txt"), b"old").unwrap();
        std::fs::write(staging.join("version.txt"), b"new").unwrap();

        replace_directory(&staging, &destination).unwrap();
        assert_eq!(
            std::fs::read(destination.join("version.txt")).unwrap(),
            b"new"
        );
        assert!(!staging.exists());

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn archive_single_root_is_flattened_before_validation() {
        let root =
            std::env::temp_dir().join(format!("earlyz-normalize-test-{}", std::process::id()));
        let staging = root.join("python.staging");
        let nested = staging.join("python");
        std::fs::create_dir_all(&nested).unwrap();
        std::fs::write(nested.join("python.exe"), b"fixture").unwrap();

        normalize_single_archive_root(&staging, std::path::Path::new("python.exe")).unwrap();
        assert!(staging.join("python.exe").is_file());
        assert!(!staging.join("python").exists());

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn venv_config_is_relocated_to_current_managed_python() {
        let root =
            std::env::temp_dir().join(format!("earlyz-venv-cfg-test-{}", std::process::id()));
        let venv = root.join("earlyz-venv");
        let python = root.join("python").join("python.exe");
        std::fs::create_dir_all(&venv).unwrap();
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();

        rewrite_venv_config(&venv, &python).unwrap();
        let cfg = std::fs::read_to_string(venv.join("pyvenv.cfg")).unwrap();
        assert!(cfg.contains(&python.to_string_lossy().to_string()));
        assert!(!cfg.contains("AppData\\Roaming\\EarlyZ"));

        std::fs::remove_dir_all(root).unwrap();
    }
}
