/**
 * 右键守卫（2026-11-21 用户拍板 A 方案）
 *
 * 问题：Tauri 里 WebView2 默认会在整页弹 Edge 的页面菜单
 * （返回 / 刷新 / 另存为 / 打印 / 更多工具 / 检查），看起来像半成品；
 * 更危险的是「刷新」——它会重载整个 SPA，把正在跑的任务和预览状态直接丢掉。
 *
 * 策略（放行两类，其余全拦）：
 *  1. 可编辑控件（输入框 / 文本域 / contenteditable）：保留原生菜单，
 *     否则用户右键粘贴就没了；
 *  2. 当前有选中文字：保留原生菜单，右键复制是基本需求；
 *  3. `[data-ctx-menu]`：以后挂自绘菜单的挂点，预留放行。
 *
 * 注意：拦掉之后 debug 版也没有「检查」了；调试走 CDP（9333 端口）。
 */
const EDITABLE_SELECTOR =
  'input, textarea, select, [contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]';

export function installContextMenuGuard(): void {
  window.addEventListener("contextmenu", (e) => {
    const target = e.target as HTMLElement | null;
    if (target?.closest(EDITABLE_SELECTOR)) return;
    if (target?.closest("[data-ctx-menu]")) return;
    if (window.getSelection()?.toString().trim()) return;
    e.preventDefault();
  });
}
