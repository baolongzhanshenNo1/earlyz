// 新手引导探针（CDP · WebView2 9333）——验证方案 §9 验收口径的可自动化部分
// 用法: node scripts/probe_guide.cjs
// 前提: app 以 WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333 启动
const http = require("http");

const CDP = "127.0.0.1:9333";

function getJson(path) {
  return new Promise((resolve, reject) => {
    http.get({ host: "127.0.0.1", port: 9333, path }, (res) => {
      let d = "";
      res.on("data", (c) => (d += c));
      res.on("end", () => {
        try { resolve(JSON.parse(d)); } catch (e) { reject(e); }
      });
    }).on("error", reject);
  });
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function main() {
  const list = await getJson("/json/list");
  const page = list.find((t) => t.type === "page" && (t.url || "").includes("tauri.localhost"));
  if (!page) { console.log("FAIL: 未找到应用的 CDP 页面目标"); process.exit(1); }
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  const send = (method, params) => new Promise((res) => {
    const myId = ++id;
    pending.set(myId, res);
    ws.send(JSON.stringify({ id: myId, method, params }));
  });
  const evalJs = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { error: r.result.exceptionDetails.text };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  const out = [];
  const step = (name, ok, extra) => { out.push(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  -> " + extra : ""}`); };

  // 等应用就绪（__ezGuide 挂上 = store 已加载）
  let ready = false;
  for (let i = 0; i < 40; i++) {
    if (await evalJs("!!window.__ezGuide")) { ready = true; break; }
    await sleep(2000);
  }
  step("store 挂载（window.__ezGuide）", ready);
  if (!ready) { console.log(out.join("\n")); process.exit(1); }

  // 状态快照
  const snap0 = await evalJs("JSON.stringify({seen: __ezGuide.getState().seen, active: __ezGuide.getState().activeGroupId, card: __ezGuide.getState().cardType, init: localStorage.getItem('earlyz-guide-init')})");
  out.push("  初始状态: " + snap0);

  // 模拟「新用户首访」：自锁 init（跳过老用户预标记）+ 清 seen → 重载 → work 组自动播
  await evalJs("localStorage.setItem('earlyz-guide-init','probe'); localStorage.removeItem('earlyz-guide-seen'); 1");
  await send("Page.reload", {});
  await sleep(4000);
  let reloaded = false;
  for (let i = 0; i < 30; i++) {
    if (await evalJs("!!window.__ezGuide")) { reloaded = true; break; }
    await sleep(2000);
  }
  step("重载后 store 恢复", reloaded);
  // 等应用过 Splash + 登录态就绪（聊天输入区可见 = 主界面挂载）
  let chatReady = false;
  for (let i = 0; i < 45; i++) {
    if (await evalJs("!!document.querySelector('[data-guide=\"a-input\"]')")) { chatReady = true; break; }
    await sleep(2000);
  }
  step("主界面就绪（聊天区可见）", chatReady);

  // 登录态代理信号（自动播的门 = appReady && isLoggedIn；登录未恢复时自动播按设计不触发）
  const userCache = await evalJs("!!localStorage.getItem('earlyz.user_cache')");
  out.push(`  登录态代理（user_cache 存在）: ${userCache}`);

  // 直测 store 链路：onRoute('/') → routeGroupId → tryAutoPlay → start（不依赖 AppShell 的门）
  await evalJs("__ezGuide.getState().stop(); 1");
  await evalJs("__ezGuide.getState().onRoute('/'); 1");
  await sleep(600);
  const active = await evalJs("__ezGuide.getState().activeGroupId");
  if (active !== "work") {
    const dbg = await evalJs("JSON.stringify({path: location.pathname, seen: __ezGuide.getState().seen, init: localStorage.getItem('earlyz-guide-init')})");
    out.push("  调试: " + dbg);
  }
  step("onRoute('/') → work 组自动播（store 链路）", active === "work", String(active));
  const ring = await evalJs("!!document.querySelector('[data-testid=\"guide-ring\"]')");
  step("光圈渲染（guide-ring）", ring === true);
  const bubbleTitle = await evalJs("document.querySelector('[data-testid=\"guide-bubble\"] h4')?.textContent || ''");
  step("浮泡标题非空", !!bubbleTitle, String(bubbleTitle));
  const seenOnStart = await evalJs("!!__ezGuide.getState().seen.work");
  step("开播即记已看（seen.work）", seenOnStart === true);

  // 走完 3 步（云端卡；本地卡为 4 步——循环点到关闭为止）
  for (let i = 0; i < 6; i++) {
    const done = await evalJs("__ezGuide.getState().activeGroupId === null");
    if (done) break;
    await evalJs("document.querySelector('[data-testid=\"guide-next\"]')?.click(); 1");
    await sleep(400);
  }
  const closed = await evalJs("__ezGuide.getState().activeGroupId === null");
  step("走完自动关闭", closed === true);

  // 二次进入不再播（tryAutoPlay 尊重 seen）
  await evalJs("__ezGuide.getState().tryAutoPlay('work'); 1");
  await sleep(300);
  const noReplay = await evalJs("__ezGuide.getState().activeGroupId === null");
  step("二次进入不再自动播", noReplay === true);

  // 重看可播（手动 start 无视 seen）
  await evalJs("__ezGuide.getState().start('work'); 1");
  await sleep(500);
  const manual = await evalJs("__ezGuide.getState().activeGroupId === 'work'");
  step("重看可播（手动 start）", manual === true);
  await evalJs("__ezGuide.getState().stop(); 1");

  // 帮助面板重看按钮存在（需打开帮助弹窗；仅探测 DOM 按钮数 = 0 时跳过不判 FAIL）
  const replayBtns = await evalJs("document.querySelectorAll('[data-testid^=\"guide-replay-\"]').length");
  out.push(`  帮助面板重看按钮（未打开面板时 0 为预期）: ${replayBtns}`);

  const card = await evalJs("__ezGuide.getState().cardType");
  out.push(`  卡型分叉当前值: ${card}（本地卡应包含 byok 前置步）`);

  console.log(out.join("\n"));
  const fails = out.filter((l) => l.startsWith("FAIL")).length;
  console.log(`\n${fails === 0 ? "全部通过" : fails + " 项失败"}`);
  process.exit(fails === 0 ? 0 : 1);
}

main().catch((e) => { console.log("探针异常: " + (e && e.message)); process.exit(1); });
