// tauri-wrapper.mjs — `pnpm tauri` 的转发壳（2026-10-09 安全审计）
// `dev` 子命令自动追加 --config <earlyz-app>/tauri.dev.conf.json：dev 使用独立
// identifier（com.earlyz.desktop.dev），WebView2 配置/日志/缓存与安装版隔离，
// 不再共用 %LOCALAPPDATA%\com.earlyz.desktop；其余子命令（build / icon 等）
// 原样透传，发布行为不变。
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const appDir = path.dirname(path.dirname(fileURLToPath(import.meta.url))) // earlyz-app/
const cliJs = path.join(appDir, 'node_modules', '@tauri-apps', 'cli', 'tauri.js')
const devConf = path.join(appDir, 'tauri.dev.conf.json')

const args = process.argv.slice(2)
const finalArgs =
  args[0] === 'dev' ? ['dev', '--config', devConf, ...args.slice(1)] : args

if (process.env.EARLYZ_WRAPPER_DEBUG === '1') {
  console.error(`[tauri-wrapper] node ${cliJs} ${finalArgs.join(' ')}`)
}

const result = spawnSync(process.execPath, [cliJs, ...finalArgs], {
  stdio: 'inherit',
  cwd: appDir,
})
process.exit(result.status ?? 1)
