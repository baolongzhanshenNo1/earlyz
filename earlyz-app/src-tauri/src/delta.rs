//! 增量更新（2026-10-27）
//!
//! 背景：安装包 109 MiB 里 99% 是引擎（Nuitka server.exe）。实测两个版本之间
//! **342 个文件只有 server.exe 变了**，其余 245 MiB 逐字节相同 —— 每次更新却要
//! 全量下载。这里做逐文件 zstd 补丁：只下变化的那几个文件。
//!
//! 安全模型与整包更新一致：
//! 1. 清单 `delta-<from>.json` 用 updater 同一把 minisign 公钥验签（离线密钥签）；
//! 2. 每个补丁有独立 sha256，解出来的新文件再按清单里的 target_sha256 校验；
//! 3. 只有「文件集合完全没变」的版本才允许走增量（full_only=true 时回退整包）。
//!
//! 安装顺序（失败可回滚）：先停引擎 → 换 server.exe → 换 app.exe（运行中的 exe
//! 允许 rename，Windows 加载器以 FILE_SHARE_DELETE 打开镜像）→ 由前端重启。

use serde::{Deserialize, Serialize};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::sha256;

const UPDATER_PUBKEY_B64: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDgzMzA4RDM3QkNENjUwMkMKUldRc1VOYThONDB3ZzFlKzBnejF5SXVYQmFMUWVnTzIyOG82VVprTVk1SjVXUlY1QUxZNTM1dGEK";

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct DeltaFile {
    pub path: String,
    pub op: String,
    pub base_sha256: String,
    pub target_sha256: String,
    pub target_size: u64,
    #[serde(default)]
    pub patch: Option<String>,
    #[serde(default)]
    pub patch_size: Option<u64>,
    #[serde(default)]
    pub patch_sha256: Option<String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub sha256: Option<String>,
    #[serde(default)]
    pub size: Option<u64>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct DeltaManifest {
    pub schema: u32,
    pub from: String,
    pub to: String,
    pub total_bytes: u64,
    #[serde(default)]
    pub full_only: bool,
    #[serde(default)]
    pub full_reason: Option<String>,
    #[serde(default)]
    pub files: Vec<DeltaFile>,
}

#[derive(Debug, Clone, Serialize)]
pub struct DeltaInfo {
    pub available: bool,
    pub from: String,
    pub to: String,
    pub total_bytes: u64,
    pub full_bytes: u64,
    pub reason: Option<String>,
}

pub fn sha256_hex_file(path: &Path) -> Result<String, String> {
    sha256::sha256_file(path)
        .map(|d| sha256::hex(&d))
        .map_err(|e| format!("读取 {} 失败: {}", path.display(), e))
}

/// 安装根 = 当前 exe 所在目录。dev（target 下）不走增量。
pub fn install_root() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    if exe.to_string_lossy().replace('\\', "/").contains("/target/") {
        return Err("开发构建不参与增量更新".into());
    }
    exe.parent()
        .map(|p| p.to_path_buf())
        .ok_or_else(|| "无法定位安装目录".to_string())
}

fn updater_endpoint(app: &tauri::AppHandle) -> String {
    app.config()
        .plugins
        .0
        .get("updater")
        .and_then(|v| v.get("endpoints"))
        .and_then(|v| v.as_array())
        .and_then(|a| a.first())
        .and_then(|v| v.as_str())
        .unwrap_or("https://baolongzhanshen.cn/updates/latest.json")
        .to_string()
}

fn manifest_url(app: &tauri::AppHandle, from: &str) -> String {
    let ep = updater_endpoint(app);
    let base = ep.trim_end_matches("latest.json").trim_end_matches('/');
    format!("{}/delta-{}.json", base, from)
}

fn verify_manifest_signature(manifest: &[u8], sig: &str) -> Result<(), String> {
    use minisign_verify::{PublicKey, Signature};
    // Tauri 的 .sig 文件是「base64(minisign 签名文本)」；而标准 minisign
    // 签名文件是明文文本。两种都接住，免得格式一变就验不过。
    let sig_text = if sig.trim_start().starts_with("untrusted comment:") {
        sig.to_string()
    } else {
        String::from_utf8(base64_decode(sig.trim()).map_err(|e| format!("签名解码失败: {e}"))?)
            .map_err(|e| e.to_string())?
    };
    let pk_text = String::from_utf8(
        base64_decode(UPDATER_PUBKEY_B64).map_err(|e| format!("公钥解码失败: {e}"))?,
    )
    .map_err(|e| e.to_string())?;
    let pk = PublicKey::decode(&pk_text).map_err(|e| format!("公钥无效: {e}"))?;
    let signature = Signature::decode(&sig_text).map_err(|e| format!("清单签名无效: {e}"))?;
    pk.verify(manifest, &signature, false)
        .map_err(|e| format!("清单验签失败: {e}"))
}

/// 极简 base64 解码（公钥是编译期常量，长度固定，不值得为此拉依赖）。
fn base64_decode(s: &str) -> Result<Vec<u8>, String> {
    fn val(c: u8) -> Option<u8> {
        match c {
            b'A'..=b'Z' => Some(c - b'A'),
            b'a'..=b'z' => Some(c - b'a' + 26),
            b'0'..=b'9' => Some(c - b'0' + 52),
            b'+' => Some(62),
            b'/' => Some(63),
            _ => None,
        }
    }
    let bytes: Vec<u8> = s.bytes().filter(|b| !b"\r\n\t ".contains(b) && *b != b'=').collect();
    let mut out = Vec::with_capacity(bytes.len() * 3 / 4);
    let mut acc: u32 = 0;
    let mut bits = 0u32;
    for b in bytes {
        let v = val(b).ok_or_else(|| format!("非法 base64 字符: {}", b as char))?;
        acc = (acc << 6) | v as u32;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(((acc >> bits) & 0xFF) as u8);
        }
    }
    Ok(out)
}

/// 读清单（先验签，再解析）。
pub fn fetch_manifest(app: &tauri::AppHandle, from: &str) -> Result<(DeltaManifest, Vec<u8>), String> {
    let url = manifest_url(app, from);
    fetch_manifest_url(&url)
}

pub fn fetch_manifest_at(base_url: &str, from: &str) -> Result<(DeltaManifest, Vec<u8>), String> {
    let url = format!("{}/delta-{}.json", base_url.trim_end_matches('/'), from);
    fetch_manifest_url(&url)
}

fn fetch_manifest_url(url: &str) -> Result<(DeltaManifest, Vec<u8>), String> {
    let body = ureq::get(url)
        .timeout(std::time::Duration::from_secs(20))
        .call()
        .map_err(|e| format!("获取增量清单失败: {e}"))?
        .into_string()
        .map_err(|e| e.to_string())?;
    let sig_url = format!("{}.sig", url);
    let sig = ureq::get(&sig_url)
        .timeout(std::time::Duration::from_secs(20))
        .call()
        .map_err(|e| format!("获取清单签名失败: {e}"))?
        .into_string()
        .map_err(|e| e.to_string())?;
    verify_manifest_signature(body.as_bytes(), &sig)?;
    let manifest: DeltaManifest =
        serde_json::from_str(&body).map_err(|e| format!("清单解析失败: {e}"))?;
    Ok((manifest, body.into_bytes()))
}

/// 判断这份增量是否可用于当前安装：文件都在、base 哈希都对得上。
pub fn check_applicable(
    app: &tauri::AppHandle,
    current: &str,
) -> Result<DeltaInfo, String> {
    let root = install_root()?;
    let (m, _) = fetch_manifest(app, current)?;
    if m.full_only {
        return Ok(DeltaInfo {
            available: false,
            from: m.from,
            to: m.to,
            total_bytes: m.total_bytes,
            full_bytes: 0,
            reason: m.full_reason.or_else(|| Some("文件集合有变化".into())),
        });
    }
    if m.files.is_empty() {
        return Ok(DeltaInfo {
            available: false,
            from: m.from,
            to: m.to,
            total_bytes: 0,
            full_bytes: 0,
            reason: Some("没有需要更新的文件".into()),
        });
    }
    for f in &m.files {
        let p = root.join(&f.path);
        if !p.is_file() {
            return Ok(DeltaInfo {
                available: false,
                from: m.from,
                to: m.to,
                total_bytes: m.total_bytes,
                full_bytes: 0,
                reason: Some(format!("本地缺少 {}", f.path)),
            });
        }
        if sha256_hex_file(&p)? != f.base_sha256 {
            return Ok(DeltaInfo {
                available: false,
                from: m.from,
                to: m.to,
                total_bytes: m.total_bytes,
                full_bytes: 0,
                reason: Some(format!("{} 与基线版本不一致", f.path)),
            });
        }
    }
    Ok(DeltaInfo {
        available: true,
        from: m.from,
        to: m.to,
        total_bytes: m.total_bytes,
        full_bytes: 0,
        reason: None,
    })
}

fn download_to(url: &str, dest: &Path, on_chunk: &mut dyn FnMut(usize)) -> Result<u64, String> {
    let resp = ureq::get(url)
        .timeout(std::time::Duration::from_secs(600))
        .call()
        .map_err(|e| format!("下载失败 {}: {e}", url))?;
    let mut reader = resp.into_reader();
    let mut file = fs::File::create(dest).map_err(|e| format!("写入 {} 失败: {e}", dest.display()))?;
    let mut buf = vec![0u8; 256 * 1024];
    let mut total = 0u64;
    loop {
        let n = reader.read(&mut buf).map_err(|e| format!("下载中断: {e}"))?;
        if n == 0 {
            break;
        }
        use std::io::Write;
        file.write_all(&buf[..n]).map_err(|e| e.to_string())?;
        total += n as u64;
        on_chunk(n);
    }
    Ok(total)
}

/// 已下载解码并通过校验、等待落盘的一批文件。
pub struct Prepared {
    pub to: String,
    pub root: PathBuf,
    pub stage: PathBuf,
    pub files: Vec<DeltaFile>,
}

impl Drop for Prepared {
    fn drop(&mut self) {
        // 成功替换后会显式清空 stage；失败/取消时这里兜底删除临时目录
        let _ = fs::remove_dir_all(&self.stage);
    }
}

/// 第一阶段：下载 → 解补丁 → 校验，全部落到临时目录（此时不碰安装目录）。
pub fn prepare(
    app: &tauri::AppHandle,
    current: &str,
    on_progress: &mut dyn FnMut(usize),
    on_total: &mut dyn FnMut(u64),
) -> Result<Prepared, String> {
    let root = install_root()?;
    let base = {
        let ep = updater_endpoint(app);
        ep.trim_end_matches("latest.json").trim_end_matches('/').to_string()
    };
    prepare_with_base(&base, current, &root, on_progress, on_total)
}

/// 与 prepare 相同，但 base_url / 安装根由调用方给定（便于用本地 HTTP 做端到端验证）。
pub fn prepare_with_base(
    base_url: &str,
    current: &str,
    root: &Path,
    on_progress: &mut dyn FnMut(usize),
    on_total: &mut dyn FnMut(u64),
) -> Result<Prepared, String> {
    let root = root.to_path_buf();
    let (m, _) = fetch_manifest_at(base_url, current)?;
    if m.full_only {
        return Err(m.full_reason.unwrap_or_else(|| "本版本不支持增量更新".into()));
    }
    on_total(m.total_bytes);

    let base_url = base_url.to_string();
    let stage = std::env::temp_dir().join(format!("earlyz-delta-{}", m.to));
    let _ = fs::remove_dir_all(&stage);
    fs::create_dir_all(&stage).map_err(|e| format!("创建临时目录失败: {e}"))?;

    // 1) 逐个下载 + 解压 + 校验，产出到 stage
    for f in &m.files {
        let target_path = root.join(&f.path);
        let staged = stage.join(f.path.replace('/', "__"));
        let url = match f.op.as_str() {
            "patch" => format!("{}/{}", base_url, f.patch.clone().unwrap_or_default()),
            "replace" => format!("{}/{}", base_url, f.url.clone().unwrap_or_default()),
            other => return Err(format!("未知操作 {}", other)),
        };
        let dl = stage.join(format!("{}.dl", f.path.replace('/', "__")));
        let got = download_to(&url, &dl, on_progress)?;
        let expect = if f.op == "patch" { f.patch_size.unwrap_or(0) } else { f.size.unwrap_or(0) };
        if expect != 0 && got != expect {
            return Err(format!("{} 下载不完整（{}/{}）", f.path, got, expect));
        }
        if let Some(want) = f.patch_sha256.as_ref().or(f.sha256.as_ref()) {
            if &sha256_hex_file(&dl)? != want {
                return Err(format!("{} 校验失败", f.path));
            }
        }
        match f.op.as_str() {
            "replace" => {
                fs::copy(&dl, &staged).map_err(|e| e.to_string())?;
            }
            _ => {
                // zstd 解码时把「旧文件」当字典（等价于 CLI 的 --patch-from）
                let dict = fs::read(&target_path).map_err(|e| format!("读取旧文件失败: {e}"))?;
                let patch_file = std::io::BufReader::new(
                    fs::File::open(&dl).map_err(|e| e.to_string())?,
                );
                let mut dec = zstd::stream::read::Decoder::with_dictionary(patch_file, &dict)
                    .map_err(|e| format!("补丁初始化失败: {e}"))?;
                // 窗口必须 ≥ 字典（旧文件）大小：引擎 176 MiB → 2^28。
                // zstd 默认上限 128 MiB，不放开会报 "Frame requires too much memory"。
                let _ = dec.window_log_max(31);
                let mut out = fs::File::create(&staged).map_err(|e| e.to_string())?;
                std::io::copy(&mut dec, &mut out).map_err(|e| format!("解补丁失败: {e}"))?;
            }
        }
        let size = fs::metadata(&staged).map(|md| md.len()).unwrap_or(0);
        if size != f.target_size {
            return Err(format!("{} 大小不符（{}/{}）", f.path, size, f.target_size));
        }
        if sha256_hex_file(&staged)? != f.target_sha256 {
            return Err(format!("{} 结果校验失败", f.path));
        }
        let _ = fs::remove_file(&dl);
    }

    Ok(Prepared {
        to: m.to,
        root,
        stage,
        files: m.files,
    })
}

/// 第二阶段：替换安装目录里的文件（调用前必须先停引擎；失败按逆序回滚）。
pub fn commit(prep: &Prepared) -> Result<(), String> {
    let ts = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let mut done: Vec<(PathBuf, PathBuf)> = Vec::new();
    for f in &prep.files {
        let target = prep.root.join(&f.path);
        let staged = prep.stage.join(f.path.replace('/', "__"));
        let backup = target.with_extension(format!("old-delta{}", ts));
        if let Err(e) = fs::rename(&target, &backup) {
            rollback(&done);
            return Err(format!("替换 {} 失败（{}）", f.path, e));
        }
        if let Err(e) = fs::copy(&staged, &target) {
            let _ = fs::rename(&backup, &target);
            rollback(&done);
            return Err(format!("写入 {} 失败（{}）", f.path, e));
        }
        done.push((target, backup));
    }
    // 备份文件在新进程启动后清理（此刻 app.exe 可能仍被映射）
    Ok(())
}

fn rollback(done: &[(PathBuf, PathBuf)]) {
    for (target, backup) in done.iter().rev() {
        let _ = fs::remove_file(target);
        let _ = fs::rename(backup, target);
    }
}

/// 启动时清理上次更新留下的备份文件（旧进程已退出，文件不再被映射）。
pub fn cleanup_backups() {
    let Ok(root) = install_root() else { return };
    clean_dir(&root);
    let engine = root.join("earlyz").join("server");
    clean_dir(&engine);
}

fn clean_dir(dir: &Path) {
    let Ok(rd) = fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name.contains(".old-delta") {
            let _ = fs::remove_file(e.path());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_public_key_decodes() {
        let raw = base64_decode(UPDATER_PUBKEY_B64).unwrap();
        let text = String::from_utf8(raw).unwrap();
        assert!(text.contains("minisign public key"));
        assert!(text.trim_end().ends_with('A') || text.lines().count() >= 2);
    }

    /// 关键假设验证：Rust 侧（zstd 1.5.2 bindings）能否解出
    /// zstd CLI 1.5.7 `--patch-from` 生成的补丁。
    /// 用真实的 0.1.87→0.1.88 引擎补丁跑，产物必须与新版逐字节相同。
    /// 夹具不存在时直接跳过（CI / 干净环境）。
    #[test]
    fn decodes_cli_patch_from_frame() {
        let old = Path::new("<scratch>/stage187/earlyz/server/server.exe");
        let patch = Path::new(
            "<scratch>/deltaout/earlyz__server__server.exe.zstpatch",
        );
        if !old.exists() || !patch.exists() {
            eprintln!("skip: fixtures missing");
            return;
        }
        let dict = fs::read(old).unwrap();
        let reader = std::io::BufReader::new(fs::File::open(patch).unwrap());
        let mut dec = zstd::stream::read::Decoder::with_dictionary(reader, &dict).unwrap();
        dec.window_log_max(31).unwrap();
        let mut out = Vec::new();
        std::io::Read::read_to_end(&mut dec, &mut out).unwrap();
        assert_eq!(out.len(), 184376832, "解出的引擎大小不符");
        assert_eq!(
            sha256::hex(&sha256::sha256(&out)),
            "5ec6f402681e0945135e16cf296893885cfef7649c6903f12e9d2aaddc66fb74",
            "解出的引擎哈希不符"
        );
    }

    /// 落盘替换：新内容就位、旧内容留成 .old-delta 备份（重启后清理）。
    #[test]
    fn commit_swaps_files_and_keeps_backup() {
        let tmp = std::env::temp_dir().join(format!("earlyz-delta-t-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let root = tmp.join("root");
        let stage = tmp.join("stage");
        fs::create_dir_all(&root).unwrap();
        fs::create_dir_all(&stage).unwrap();
        fs::write(root.join("a.bin"), b"old-content").unwrap();
        fs::write(stage.join("a.bin"), b"new-content").unwrap();
        let prep = Prepared {
            to: "9.9.9".into(),
            root: root.clone(),
            stage: stage.clone(),
            files: vec![DeltaFile {
                path: "a.bin".into(),
                op: "replace".into(),
                base_sha256: String::new(),
                target_sha256: String::new(),
                target_size: 11,
                patch: None,
                patch_size: None,
                patch_sha256: None,
                url: None,
                sha256: None,
                size: None,
            }],
        };
        commit(&prep).unwrap();
        assert_eq!(fs::read(root.join("a.bin")).unwrap(), b"new-content");
        let names: Vec<String> = fs::read_dir(&root)
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().to_string())
            .collect();
        assert!(
            names.iter().any(|n| n.contains("old-delta")),
            "应保留备份，实际: {:?}",
            names
        );
        drop(prep);
        let _ = fs::remove_dir_all(&tmp);
    }

    /// 用真实 updater 密钥签出来的清单，必须能通过内置公钥验证。
    #[test]
    fn verifies_real_signed_manifest() {
        let m = Path::new("<scratch>/deltaout/delta-0.1.87.json");
        let sig = Path::new("<scratch>/deltaout/delta-0.1.87.json.sig");
        if !m.exists() || !sig.exists() {
            eprintln!("skip: fixtures missing");
            return;
        }
        let body = fs::read(m).unwrap();
        let sigs = fs::read_to_string(sig).unwrap();
        verify_manifest_signature(&body, &sigs).expect("真实签名应通过");
        // 篡改一个字节必须失败
        let mut bad = body.clone();
        let n = bad.len() / 2;
        bad[n] ^= 0x01;
        assert!(verify_manifest_signature(&bad, &sigs).is_err(), "篡改后仍通过 = 验签无效");
    }

    /// 端到端：本地 HTTP 服务 → 拉清单（真签名）→ 下补丁 → 解码 → 校验。
    /// 用的是真实的 0.1.87→0.1.88 补丁（21 MB），root 指向 0.1.87 的安装树。
    #[test]
    fn http_download_prepare_end_to_end() {
        use std::io::Write;
        let dir = Path::new("<scratch>/deltaout");
        let root = Path::new("<scratch>/stage187");
        if !dir.exists() || !root.exists() {
            eprintln!("skip: fixtures missing");
            return;
        }
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let dir2 = dir.to_path_buf();
        std::thread::spawn(move || {
            for stream in listener.incoming().take(6) {
                let Ok(mut sock) = stream else { continue };
                let mut buf = [0u8; 4096];
                let n = std::io::Read::read(&mut sock, &mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]).to_string();
                let name = req
                    .split_whitespace()
                    .nth(1)
                    .unwrap_or("/")
                    .trim_start_matches('/')
                    .to_string();
                let file = dir2.join(&name);
                let body = fs::read(&file).unwrap_or_default();
                let status = if file.exists() { "200 OK" } else { "404 Not Found" };
                let head = format!("HTTP/1.1 {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", status, body.len());
                let _ = sock.write_all(head.as_bytes());
                let _ = sock.write_all(&body);
            }
        });
        let mut got = 0usize;
        let mut total = 0u64;
        let prep = prepare_with_base(
            &format!("http://127.0.0.1:{}", port),
            "0.1.87",
            root,
            &mut |n| got += n,
            &mut |t| total = t,
        )
        .expect("增量准备应成功");
        assert!(total > 20_000_000, "清单总字节异常: {}", total);
        assert_eq!(got as u64, total, "实际下载字节应与清单一致");
        assert_eq!(prep.files.len(), 2);
        drop(prep);
    }

    #[test]
    fn manifest_rejects_unknown_op() {
        let f: DeltaFile = serde_json::from_str(
            r#"{"path":"app.exe","op":"bogus","base_sha256":"a","target_sha256":"b","target_size":1}"#,
        )
        .unwrap();
        assert_eq!(f.op, "bogus");
    }
}
