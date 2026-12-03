"""更新后重启必须用应用自建命令，不能再调 plugin:process|relaunch（2026-11-07 线上事故）。

实测（安装版 0.1.89 → 0.1.90 增量更新）：增量下载 24.6 MB、验签、落盘全部成功，
最后一步报 `自动重启失败: Command 'process::relaunch' not allowed by ACL!`。
根因：这个 Tauri 版本里 process 插件注册的命令名是 `restart`（权限
`process:allow-restart`），ACL 清单里根本没有 `relaunch`；前端直接
`invoke("plugin:process|relaunch")` 必然被拒 → 用户卡在「需要重启」。

修法：lib.rs 自建 `app_relaunch` 命令（`app.restart()`），前端改调它——自建命令不走 ACL。
本测试锁死这层关系，防止有人「顺手改回插件的 relaunch」再犯一次。
"""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIB = REPO / "earlyz-app" / "src-tauri" / "src" / "lib.rs"
VIEW = REPO / "react-app" / "src" / "views" / "SettingsView.tsx"


def test_relaunch_command_defined_and_registered():
    src = LIB.read_text(encoding="utf-8")
    assert "fn app_relaunch(app: tauri::AppHandle)" in src, "缺 app_relaunch 命令"
    assert "app.restart()" in src, "app_relaunch 必须调用 app.restart()"
    assert "            app_relaunch,\n" in src, "app_relaunch 未注册进 invoke_handler"


def test_frontend_uses_app_relaunch_not_plugin_relaunch():
    src = VIEW.read_text(encoding="utf-8")
    assert 'invoke("app_relaunch")' in src, "更新重启没调 app_relaunch"
    # 允许出现在注释里说明事故，但不能再有真正的调用
    assert 'await invoke("plugin:process|relaunch")' not in src, (
        "仍然在调 plugin:process|relaunch —— 该命令在本版本不存在，会被 ACL 拒绝"
    )


def test_capability_keeps_process_restart():
    """process:allow-restart 仍应保留（重启链路其它地方可能用到）。"""
    cap = (REPO / "earlyz-app" / "src-tauri" / "capabilities" / "default.json").read_text(
        encoding="utf-8")
    assert "process:allow-restart" in cap
