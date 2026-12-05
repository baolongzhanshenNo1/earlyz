// AppShell：应用外壳（对标 Linear 左栏 + 顶部窗口栏）
// 启动门：阶段3 接入 SplashView（流星 v3.1 + 四段时序）——appReady=false 时仅渲染 Splash，ready 后挂载主界面
import { useEffect, useState } from "react";
import { Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { invoke } from "@/lib/tauri";
import { isTauri } from "@/lib/tauri";
import { useAuthStore, useIsLoggedIn } from "@/stores/auth";
import { useEnvStore } from "@/stores/env";
import { useGuideStore } from "@/stores/guide";
import { initSessionPersistence, triggerNewSession } from "@/stores/session";
import Sidebar, { type NavItem } from "@/app/Sidebar";
import SplashView from "@/views/SplashView";
import SettingsView from "@/views/SettingsView";
import AccountView from "@/views/AccountView";
import { GuideOverlay } from "@/components/guide/GuideOverlay";

export default function AppShell() {
  const [appReady, setAppReady] = useState(false); // Splash onReady 后置 true
  const [appVersion, setAppVersion] = useState("");
  const navigate = useNavigate();
  const authInit = useAuthStore((s) => s.init);
  const isLoggedIn = useIsLoggedIn();

  // 首次启动欢迎页（2026-09-23 拍板）：资源加载完成后必须自动进 /welcome 登录注册页——
  // 可跳过（✕/先去试试），但不能不显示；展示即写标记，之后启动不再自动进（入口留侧边栏）。
  const [firstLaunch] = useState(() => localStorage.getItem("earlyz.welcomeSeen") !== "1");
  useEffect(() => {
    if (firstLaunch) localStorage.setItem("earlyz.welcomeSeen", "1");
  }, [firstLaunch]);

  // 版本号（Tauri 环境才可查）
  useEffect(() => {
    if (!isTauri) return;
    import("@tauri-apps/api/app")
      .then((m) => m.getVersion())
      .then((v) => setAppVersion(v))
      .catch(() => {});
  }, []);

  // 会话持久化恢复 + 认证初始化
  useEffect(() => {
    if (!isTauri) return;
    initSessionPersistence().catch((e: unknown) =>
      console.warn("会话恢复失败:", e),
    );
    authInit().catch(() => {});
  }, [authInit]);

  // 环境健康轮询（设置齿轮红点 + 发送前环境门禁的真相源）：
  // 「检查完再亮」——Splash 完成（服务已就绪）后才首次探测，避免启动窗口的瞬态失败先亮红点；
  // 之后每 60s 刷新，覆盖「服务重启/组件损坏」的滞后场景（失败已在 store 内复检一次再判定）。
  const refreshEnv = useEnvStore((s) => s.refresh);
  useEffect(() => {
    if (!isTauri || !appReady) return;
    refreshEnv().catch(() => {});
    const timer = setInterval(() => refreshEnv().catch(() => {}), 60_000);
    return () => clearInterval(timer);
  }, [refreshEnv, appReady]);

  // ── 新手引导（方案定稿 2026-10-13）─────────────────────────────
  // ① 启动初始化：老用户（引导系统首次运行时本机已有数据）预标记既有组为已看，不打扰；
  //    未来新增组不在预标记清单内 → 首访照常自动播一次（「本版新增自动播」机制）。
  const guideInit = useGuideStore((s) => s.init);
  useEffect(() => {
    if (!isTauri || !appReady) return;
    let existing = false;
    try {
      existing = !!localStorage.getItem("earlyz-active-conv");
    } catch {
      /* ignore */
    }
    guideInit(existing, appVersion || "0.0.0");
  }, [guideInit, appReady, appVersion]);

  // ② 引导分叉：按引擎模式决定讲法（本地 = 先填自己的 Key；云端 = 激活即用）。
  //    2026-12-05 付费面收敛后不再看卡型——本地引擎免费、人人可用，与买没买卡无关。
  const guideSetCardType = useGuideStore((s) => s.setCardType);

  // ③ 路由触发：登录后进入某页 → 该组首访自动播一次（离开当前组所在路由自动关闭）
  const location = useLocation();
  const guideOnRoute = useGuideStore((s) => s.onRoute);
  // 引擎模式存在 localStorage（设置页写入）：路由切换时重新取一次，切完引擎回来看引导即最新
  useEffect(() => {
    guideSetCardType(localStorage.getItem("engine_mode") === "cloud" ? "cloud" : "byok");
  }, [location.pathname, guideSetCardType]);
  useEffect(() => {
    if (!appReady || !isLoggedIn) return;
    guideOnRoute(location.pathname);
  }, [location.pathname, appReady, isLoggedIn, guideOnRoute]);

  // Ctrl+N 快捷键 → 新建排版
  useEffect(() => {
    function onKeydown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        navigate("/");
        triggerNewSession();
      }
    }
    window.addEventListener("keydown", onKeydown);
    return () => window.removeEventListener("keydown", onKeydown);
  }, [navigate]);

  const navItems: NavItem[] = [
    { key: "new", labelKey: "nav.new", icon: "plus", kind: "primary" },
    // 内置模板已下架（2026-08-07）：模板市场导航隐藏
    // { key: "templates", labelKey: "nav.templates", icon: "grid", kind: "route", path: "/templates" },
    { key: "subscription", labelKey: "nav.subscription", icon: "card", kind: "route", path: "/subscription" },
    // 批量排版已下架（2026-08-12）
    // { key: "batch", labelKey: "nav.batch", icon: "stack", kind: "route", path: "/batch" },
    { key: "history", labelKey: "nav.history", icon: "history", kind: "route", path: "/products" },
  ];

  if (!appReady) return <SplashView onReady={() => setAppReady(true)} />;

  // 首启且未登录：Splash 资源加载完成（appReady）→ 进欢迎页；已登录/非首启直进主界面
  if (firstLaunch && !isLoggedIn) return <Navigate to="/welcome" replace />;

  return (
    <div className="app-shell flex h-screen w-screen overflow-hidden">
      <div className="flex h-full w-full">
        <Sidebar navItems={navItems} appVersion={appVersion} />
        <main className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--content-bg)]">
          {/* 窗口栏（Tauri drag region） */}
          <header
            className="flex h-7 flex-shrink-0 select-none items-center"
            data-tauri-drag-region
            style={{ ["WebkitAppRegion" as string]: "drag" } as React.CSSProperties}
          >
            <div className="flex-1" data-tauri-drag-region />
            <div
              className="flex"
              data-tauri-drag-region="false"
              style={{ WebkitAppRegion: "no-drag" } as React.CSSProperties}
            >
              <button
                className="flex h-6 w-11 items-center justify-center text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)]"
                title="最小化"
                onClick={() => isTauri && invoke("minimize_window").catch(console.error)}
              >
                <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2"><path d="M1.5 6h9" /></svg>
              </button>
              <button
                className="flex h-6 w-11 items-center justify-center text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)]"
                title="最大化/还原"
                onClick={() => isTauri && invoke("toggle_maximize").catch(console.error)}
              >
                <svg width="10" height="10" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2"><rect x="1.5" y="1.5" width="9" height="9" rx="1" /></svg>
              </button>
              <button
                className="flex h-6 w-11 items-center justify-center text-muted-foreground transition-colors duration-150 hover:bg-red-500/10 hover:text-red-500"
                title="关闭"
                onClick={() => isTauri && invoke("exit_app").catch(console.error)}
              >
                <svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2"><path d="M2 2l8 8M10 2l-8 8" /></svg>
              </button>
            </div>
          </header>
          {/* 内容区 */}
          <div className="flex min-h-0 flex-1 overflow-hidden">
            <div className="min-h-0 flex-1 overflow-hidden">
              <Outlet />
            </div>
          </div>
        </main>
      </div>
      {/* 新手引导浮层（现场高亮式 · 方案定稿 2026-10-13） */}
      <GuideOverlay />
      {/* 设置：覆盖式原生 <dialog>（2026-11-25 重建，齿轮/账户菜单唤起；不再占 /settings 路由） */}
      <SettingsView />
      {/* 账号：覆盖式原生 <dialog>（2026-11-26 与设置同体系，账户条唤起；不再占 /account 路由） */}
      <AccountView />
    </div>
  );
}
