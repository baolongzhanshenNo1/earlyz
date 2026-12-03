// 引擎完整性基线（P1，2026-10-09）：打包时把 build-nuitka/server.dist/server.exe 的
// sha256 以 EARLYZ_ENGINE_SHA256 编入二进制；运行期由 lib.rs 在拉起引擎前核对。
// dev 构建（dist 不存在）为空串 → 跳过校验。任何引擎文件变化都会触发 app 重编译
// （rerun-if-changed），杜绝「app 拿旧引擎哈希拦新引擎」的假失败。
include!("src/sha256.rs");

fn main() {
    let engine = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("build-nuitka")
        .join("server.dist")
        .join("server.exe");
    let mut engine_sha = String::new();
    if engine.is_file() {
        match sha256_file(&engine) {
            Ok(d) => {
                engine_sha = hex(&d);
                println!("cargo:rerun-if-changed={}", engine.display());
            }
            Err(e) => println!("cargo:warning=engine sha256 failed: {e}"),
        }
    } else {
        println!(
            "cargo:warning=engine dist not found ({}): integrity check disabled in this build",
            engine.display()
        );
    }
    println!("cargo:rustc-env=EARLYZ_ENGINE_SHA256={engine_sha}");
    tauri_build::build()
}
