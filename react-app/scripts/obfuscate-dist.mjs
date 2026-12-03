/**
 * 产物混淆（P2a，2026-09-27）：对 `vite build` 后的 `dist/assets/*.js` 做**保守档**混淆。
 *
 * 目的：破解者读不到业务逻辑 / 接口路径 / 文案组织方式（抬高「改 JS 跳过闸门」的成本）。
 * 真正的钱在服务端（额度、模板包），这层只是加摩擦，所以口径偏保守——先保证不炸。
 *
 * 开：compact / stringArray(base64) / 标识符 hex / simplify
 * 关：controlFlowFlattening（显著变慢）、deadCodeInjection（易炸）、selfDefending（与二次处理冲突）、
 *     debugProtection（反调试——用户明确不做）、renameGlobals（React 全局易炸）
 *
 * 任一步失败 → 构建失败（不许静默发未混淆产物）。
 * `SKIP_OBFUSCATE=1` 仅本地快速调试用；**发布路径不许设**（beforeBuildCommand 走 pnpm build）。
 */
import { readdirSync, readFileSync, writeFileSync, statSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import JavaScriptObfuscator from 'javascript-obfuscator';

const DIST = join(process.cwd(), 'dist', 'assets');
const OPTIONS = {
  compact: true,
  controlFlowFlattening: false,
  deadCodeInjection: false,
  debugProtection: false,
  disableConsoleOutput: false,
  identifierNamesGenerator: 'hexadecimal',
  renameGlobals: false,
  selfDefending: false,
  simplify: true,
  splitStrings: false,
  stringArray: true,
  stringArrayEncoding: ['base64'],
  stringArrayThreshold: 0.75,
  unicodeEscapeSequence: false,
  sourceMap: false,
  target: 'browser',
};

if (process.env.SKIP_OBFUSCATE === '1') {
  console.log('[obfuscate] SKIP_OBFUSCATE=1 → 跳过（仅限本地调试，别用在发布）');
  process.exit(0);
}

const files = readdirSync(DIST).filter((f) => f.endsWith('.js'));
if (!files.length) {
  console.error('[obfuscate] dist/assets 下没有 .js —— 先跑 vite build');
  process.exit(1);
}

let before = 0;
let after = 0;
for (const f of files) {
  const p = join(DIST, f);
  const src = readFileSync(p, 'utf8');
  const b = statSync(p).size;
  let out;
  try {
    out = JavaScriptObfuscator.obfuscate(src, OPTIONS).getObfuscatedCode();
  } catch (e) {
    console.error(`[obfuscate] ${f} 混淆失败：${e?.message || e}`);
    process.exit(1);
  }
  // 语法门：混淆产物必须是可解析的 ESM（用 node --check 判，不用 new Function——那是 CJS 口径）
  const probe = `${p}.obfcheck.mjs`;
  writeFileSync(probe, out, 'utf8');
  const chk = spawnSync(process.execPath, ['--check', probe], { encoding: 'utf8' });
  rmSync(probe, { force: true });
  if (chk.status !== 0) {
    console.error(`[obfuscate] ${f} 混淆产物语法不合法：\n${(chk.stderr || '').slice(0, 600)}`);
    process.exit(1);
  }
  writeFileSync(p, out, 'utf8');
  before += b;
  after += Buffer.byteLength(out);
  console.log(`[obfuscate] ${f}  ${(b / 1024).toFixed(1)}KB → ${(Buffer.byteLength(out) / 1024).toFixed(1)}KB`);
}
console.log(
  `[obfuscate] 完成：${files.length} 个 chunk，${(before / 1024 / 1024).toFixed(2)}MB → ${(after / 1024 / 1024).toFixed(2)}MB`,
);
