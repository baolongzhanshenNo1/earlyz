// Sidebar：左侧导航栏（对标 Linear 左栏结构）
// 与 Vue 版 App.vue 侧栏 1:1：brand / 动作行 / 搜索 / 会话记录 / 底部服务栏
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useT } from "@/lib/i18n";
import { invoke, isTauri } from "@/lib/tauri";
import { isImeComposing } from "@/lib/ime";
import HelpSupportModal from "@/components/HelpSupportModal";
import { BrandIconTile } from "@/components/BrandLogo";
import {
  switchConversation,
  triggerNewSession,
  deleteConversation,
} from "@/stores/session";
import { useSessionStore, renameConversation, type ConversationItem } from "@/stores/session";
import { useEnvHealthy } from "@/stores/env";
import { useSettingsUi } from "@/stores/settings-ui";
import { useNativeDialog } from "@/hooks/use-native-dialog";
import { useAccountUi } from "@/stores/account-ui";
import {
  useIndicatorsStore,
  resolveGearIndicator,
  resolveConvIndicator,
} from "@/stores/indicators";
import { IndicatorDot } from "@/components/ui/indicator-dot";
import { useIsLoggedIn, useEmail } from "@/stores/auth";
import { notify } from "@/lib/notify";
import {
  fetchLatestAnnouncement,
  isAnnouncementUnread,
  markAnnouncementRead,
  type Announcement,
} from "@/lib/announcements";

export interface NavItem {
  key: string;
  labelKey: string;
  icon: "plus" | "grid" | "card" | "stack" | "history";
  kind: "primary" | "route";
  path?: string;
  shortcutKey?: string;
}

const ICONS: Record<NavItem["icon"], React.ReactNode> = {
  plus: (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <line x1="12" y1="5" x2="12" y2="19" />
      <line x1="5" y1="12" x2="19" y2="12" />
    </svg>
  ),
  grid: (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </svg>
  ),
  card: (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <line x1="2" y1="10" x2="22" y2="10" />
    </svg>
  ),
  stack: (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 2 2 7l10 5 10-5-10-5z" />
      <path d="M2 12l10 5 10-5" />
      <path d="M2 17l10 5 10-5" />
    </svg>
  ),
  history: (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="9" />
      <polyline points="12 7 12 12 16 14" />
    </svg>
  ),
};

interface SvcStatus {
  name: string;
  running: boolean;
}

export default function Sidebar({
  navItems,
  appVersion,
}: {
  navItems: NavItem[];
  appVersion: string;
}) {
  const { t } = useT();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchQuery, setSearchQuery] = useState("");
  // 会话重命名（双击标题触发内联编辑）
  const [renamingId, setRenamingId] = useState<number | null>(null);
  const [renamingText, setRenamingText] = useState("");
  const [helpSupportMode, setHelpSupportMode] = useState<"help" | "support" | null>(null);
  const [services, setServices] = useState<SvcStatus[]>([]);
    const conversations = useSessionStore((s) => s.conversations);
    const envHealthy = useEnvHealthy();
  // 红点系统 v1：更新可用 / 会话完成未看 / 任务运行中（运行中从 session store 现读，不双份真相）
  const updateVersion = useIndicatorsStore((s) => s.updateVersion);
  const convUnseen = useIndicatorsStore((s) => s.convUnseen);
  const convAttention = useIndicatorsStore((s) => s.convAttention);
  const runningConvId = useSessionStore((s) => (s.chatIsSending ? s.chatTaskConvId : null));
  const gearIndicator = resolveGearIndicator(envHealthy, updateVersion);
  const isLoggedIn = useIsLoggedIn();
  const email = useEmail();
  const [announcement, setAnnouncement] = useState<Announcement | null>(null);
  const [announceOpen, setAnnounceOpen] = useState(false);
  const [announceUnread, setAnnounceUnread] = useState(false);

  // ── 侧栏几何（2026-11-26 用户拍板：内容不变，补可拖宽 + 可收起图标轨） ──
  // 宽度 232–420 可拖（右缘手柄，双击复位）；收起态 = 64px 图标轨（Claude 桌面端同款）；
  // 两者都持久化 localStorage。展开↔收起走 .15s linear 宽度过渡（拖动中禁用避免跟手延迟）。
  const SIDEBAR_MIN = 232;
  const SIDEBAR_MAX = 420;
  const SIDEBAR_DEFAULT = 256;
  const SIDEBAR_RAIL = 64;
  const clampSideW = (v: number) => Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(v)));
  const [sideW, setSideW] = useState<number>(() => {
    try {
      const raw = Number(localStorage.getItem("earlyz.sidebar.w"));
      return Number.isFinite(raw) && raw > 0 ? clampSideW(raw) : SIDEBAR_DEFAULT;
    } catch {
      return SIDEBAR_DEFAULT;
    }
  });
  const [sideCollapsed, setSideCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem("earlyz.sidebar.collapsed") === "1";
    } catch {
      return false;
    }
  });
  const [sideDragging, setSideDragging] = useState(false);
  // 拖拽走 window 级监听：WebView2 下 setPointerCapture 的重定向不可靠（pointermove 不回拖柄），
  // window 监听不依赖 capture，pointerup/pointercancel 也必达——拖宽与光标钉清理都挂这里。
  useEffect(() => {
    if (!sideDragging) return;
    const mv = (e: PointerEvent) => setSideW(clampSideW(e.clientX));
    const up = () => {
      setSideDragging(false);
      document.documentElement.classList.remove("sb-resize-dragging");
    };
    window.addEventListener("pointermove", mv);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    return () => {
      window.removeEventListener("pointermove", mv);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
    };
  }, [sideDragging]);
  const searchRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    try {
      localStorage.setItem("earlyz.sidebar.w", String(sideW));
    } catch {}
  }, [sideW]);
  useEffect(() => {
    try {
      localStorage.setItem("earlyz.sidebar.collapsed", sideCollapsed ? "1" : "0");
    } catch {}
  }, [sideCollapsed]);
  function toggleSidebar() {
    setSideCollapsed((c) => !c);
  }

  // 公告拉取 + 未读态（对标 Vue App.vue：启动拉取，铃铛常驻，无公告点击给空态反馈）
  useEffect(() => {
    let alive = true;
    fetchLatestAnnouncement()
      .then((res) => {
        if (!alive) return;
        const ann = (res as { announcement?: Announcement | null }).announcement ?? null;
        setAnnouncement(ann);
        setAnnounceUnread(!!ann && isAnnouncementUnread(ann));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  // ── 公告：关闭即已读（×/ESC/遮罩同一条 requestClose 收口）；控制逻辑走共享钩 ──
  const annDlg = useNativeDialog(
    announceOpen,
    useCallback(() => {
      if (announcement) markAnnouncementRead(announcement);
      setAnnounceUnread(false);
      setAnnounceOpen(false);
    }, [announcement]),
  );

  function openAnnouncement() {
    // 即时反馈（点击先切状态再异步加载）：点铃铛立即开面板（缓存内容或骨架），后台再刷新——
    // 旧实现先等 fetch 回来才开（超时上限 9s），「点了没反应」就是它。
    // 每次打开都后台重拉一次：运行期间换公告，面板开着时内容原地更新
    // （2026-10-25 实测：服务器已换新公告，应用里仍是启动那刻的旧文案）。
    setAnnounceOpen(true);
    void fetchLatestAnnouncement()
      .then((res) => {
        const ann = (res as { announcement?: Announcement | null }).announcement ?? null;
        setAnnouncement(ann);
        setAnnounceUnread(!!ann && isAnnouncementUnread(ann));
        if (!ann && !announcement) {
          setAnnounceOpen(false);
          notify("info", "当前没有公告");
        }
      })
      .catch(() => {
        if (!announcement) {
          setAnnounceOpen(false);
          notify("info", "当前没有公告");
        }
      });
  }
  const activeConversationId = useSessionStore((s) => s.activeConversationId);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 服务状态轮询（静默失败）
  useEffect(() => {
    if (!isTauri) return;
    loadServiceStatus();
    pollRef.current = setInterval(loadServiceStatus, 30000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  async function loadServiceStatus() {
    try {
      setServices(await invoke<SvcStatus[]>("get_service_status"));
    } catch {
      /* 静默失败 */
    }
  }

  const allServicesOnline = services.length > 0 && services.every((s) => s.running);
  const currentPath = location.pathname;

  const isActive = useCallback(
    (path?: string) => {
      if (!path) return false;
      if (path === "/") return currentPath === "/";
      return currentPath.startsWith(path);
    },
    [currentPath],
  );

  function onAction(item: NavItem) {
    if (item.key === "new") {
      if (location.pathname !== "/") navigate("/");
      triggerNewSession();
    } else if (item.path) {
      navigate(item.path);
    }
  }

  function goHome() {
    navigate("/");
    triggerNewSession();
  }

  async function onConvClick(conv: ConversationItem) {
    // Vue 1:1: 非首页先回 Chat 路由，再切会话（否则产物/订阅页点击会话无反馈）
    if (location.pathname !== "/") navigate("/");
    await switchConversation(conv.id);
  }

  async function onConvDelete(convId: number) {
    await deleteConversation(convId);
  }

  /** 双击会话 → 内联重命名；Enter/失焦提交，Esc 取消 */
  function startRename(conv: ConversationItem) {
    setRenamingId(conv.id);
    setRenamingText(conv.title);
  }
  async function commitRename(convId: number) {
    const t = renamingText.trim();
    setRenamingId(null);
    if (t && t !== conversations.find((c) => c.id === convId)?.title) {
      await renameConversation(convId, t);
    }
  }

  // 搜索过滤会话
  const q = searchQuery.trim().toLowerCase();
  const visibleConvs = q
    ? conversations.filter((c) => (c.title || "").toLowerCase().includes(q))
    : conversations;

  return (
    <aside
      className="relative flex flex-shrink-0 select-none flex-col border-r border-[var(--sidebar-border)] bg-[var(--sidebar-bg)]"
      style={{
        width: sideCollapsed ? SIDEBAR_RAIL : sideW,
        transition: sideDragging ? "none" : "width .15s linear",
      }}
    >
      {/* Brand（收起态只剩展开按钮；展开态点击品牌回首页） */}
      <div
        className={`flex cursor-pointer items-center gap-2.5 px-4 pt-[18px] pb-3.5 ${sideCollapsed ? "justify-center px-0" : ""}`}
        onClick={sideCollapsed ? toggleSidebar : goHome}
      >
        {sideCollapsed ? (
          <button
            data-testid="sidebar-toggle"
            title="展开侧栏"
            aria-label="展开侧栏"
            className="flex h-[26px] w-[26px] items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
            onClick={(e) => { e.stopPropagation(); toggleSidebar(); }}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></svg>
          </button>
        ) : (
          <>
            <div className="flex h-[34px] w-[34px] flex-shrink-0 items-center justify-center rounded-[9px]">
              <BrandIconTile size={34} />
            </div>
            <div className="flex min-w-0 flex-1 flex-col">
              <span className="text-[15px] font-bold leading-none text-[var(--text)]">{t("brand.name")}</span>
              <span className="mt-1 text-[10.5px] leading-none text-muted-foreground">{t("brand.tagline")}</span>
            </div>
            <button
              data-testid="sidebar-toggle"
              title="收起侧栏"
              aria-label="收起侧栏"
              className="flex h-[26px] w-[26px] flex-shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
              onClick={(e) => { e.stopPropagation(); toggleSidebar(); }}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></svg>
            </button>
          </>
        )}
      </div>

      {/* 顶部动作行 */}
      <nav className="flex flex-col gap-px px-2 pt-1 pb-2 border-b border-[var(--border-subtle)]">
        {navItems.map((item) => (
          <button
            key={item.key}
            title={sideCollapsed ? t(item.labelKey) : undefined}
            className={`flex items-center gap-2.5 rounded-[9px] px-3 py-[9px] text-[13px] transition-colors duration-150 ${
              sideCollapsed ? "justify-center px-0" : ""
            } ${
              item.kind === "primary"
                ? "bg-[var(--primary-container)] text-[var(--on-primary-container)] font-medium hover:brightness-[1.04]"
                : isActive(item.path)
                  ? "bg-[var(--surface-hover)] text-[var(--text)]"
                  : "text-muted-foreground hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
            }`}
            onClick={() => onAction(item)}
          >
            <span className="flex-shrink-0 text-current opacity-90">{ICONS[item.icon]}</span>
            {!sideCollapsed && <span className="flex-1 text-left">{t(item.labelKey)}</span>}
            {/* 红点系统 v1：公告指定菜单（会员订阅）未读时亮红点（announcements.highlight） */}
            {item.key === "subscription" && announceUnread && announcement?.highlight === "subscription" && (
              <IndicatorDot kind="unread" size={7} className="self-center" title="有相关公告" testId="nav-subscription-dot" />
            )}
            {!sideCollapsed && item.shortcutKey && (
              <span className="text-[10.5px] text-muted-foreground">{t(item.shortcutKey)}</span>
            )}
          </button>
        ))}
      </nav>

      {/* 搜索框（收起态 = 图标按钮，点击展开并聚焦） */}
      {sideCollapsed ? (
        <div className="flex justify-center border-b border-[var(--border-subtle)] pb-2.5">
          <button
            data-testid="sidebar-search-rail"
            title="搜索对话（展开侧栏）"
            aria-label="搜索对话（展开侧栏）"
            className="flex h-8 w-8 items-center justify-center rounded-[9px] text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
            onClick={() => {
              setSideCollapsed(false);
              window.setTimeout(() => searchRef.current?.focus(), 170);
            }}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.5" y2="16.5" /></svg>
          </button>
        </div>
      ) : (
      <div className="relative mx-3 mt-2.5 mb-1.5">
        <svg
          className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground"
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        >
          <circle cx="11" cy="11" r="7" />
          <line x1="21" y1="21" x2="16.5" y2="16.5" />
        </svg>
        <input
          ref={searchRef}
          className="w-full rounded-[9px] border border-[var(--border-subtle)] bg-[var(--surface-hover)] py-2 pl-[32px] pr-2.5 text-[12.5px] text-[var(--text)] outline-none placeholder:text-muted-foreground focus:border-[var(--outline)]"
          type="text"
          placeholder={t("sidebar.searchPlaceholder")}
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
        />
      </div>
      )}

      {/* 记录区（收起态整段隐藏：主区有会话上下文，图标轨无列表——Claude 同款） */}
      {sideCollapsed ? (
        <div className="min-h-0 flex-1" />
      ) : (
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <section className="mb-3">
          <div className="px-2 pt-1.5 pb-1 text-[11px] font-semibold tracking-wide text-muted-foreground">
            {t("sidebar.recent")}
          </div>
          {visibleConvs.length > 0 ? (
            visibleConvs.map((conv) => (
              <div
                key={conv.id}
                className={`group flex w-full cursor-pointer items-center gap-[7px] rounded-lg px-2.5 py-2 text-[12.5px] transition-colors duration-150 ${
                  conv.id === activeConversationId
                    ? "bg-[var(--surface-selected)] text-[var(--text)]"
                    : "text-muted-foreground hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
                }`}
                role="button"
                tabIndex={0}
                onClick={() => onConvClick(conv)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onConvClick(conv);
                  }
                }}
              >
                <svg className="flex-shrink-0 opacity-70" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                  <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                </svg>
                {renamingId === conv.id ? (
                  <input
                    className="flex-1 rounded border border-[var(--outline)] bg-[var(--surface-hover)] px-1.5 py-0.5 text-[12.5px] text-[var(--text)] outline-none"
                    value={renamingText}
                    autoFocus
                    onChange={(e) => setRenamingText(e.target.value)}
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        if (isImeComposing(e.nativeEvent)) return; // 中文改名时回车选候选 ≠ 提交
                        void commitRename(conv.id);
                      } else if (e.key === "Escape") {
                        setRenamingId(null);
                      }
                    }}
                    onBlur={() => void commitRename(conv.id)}
                  />
                ) : (
                  <span
                    className="flex-1 truncate"
                    onDoubleClick={(e) => {
                      e.stopPropagation();
                      startRename(conv);
                    }}
                    title="双击重命名"
                  >
                    {conv.title}
                  </span>
                )}
                {/* 红点系统 v1：会话项状态点——排版进行中（呼吸）/ 已有新结果（切回即清） */}
                {(() => {
                  const ind = resolveConvIndicator(conv.id, runningConvId, activeConversationId, convUnseen, convAttention);
                  if (ind === "running")
                    return <IndicatorDot kind="brand" size={7} pulse className="self-center" title="排版进行中" testId={`conv-running-${conv.id}`} />;
                  if (ind === "attention")
                    return <IndicatorDot kind="alert" size={7} className="self-center" title="任务需要你处理" testId={`conv-attention-${conv.id}`} />;
                  if (ind === "unseen")
                    return <IndicatorDot kind="brand" size={7} className="self-center" title="已有新结果，点击查看" testId={`conv-unseen-${conv.id}`} />;
                  return null;
                })()}
                <button
                  className="flex h-5 w-5 items-center justify-center rounded text-muted-foreground opacity-0 transition-opacity duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--danger)] group-hover:opacity-100"
                  title="删除对话"
                  onClick={(e) => {
                    e.stopPropagation();
                    onConvDelete(conv.id);
                  }}
                >
                  ×
                </button>
              </div>
            ))
          ) : (
            <div className="px-2 py-2 text-[12px] text-muted-foreground">
              {q ? t("sidebar.noResults") ?? "无结果" : t("sidebar.noConversations")}
            </div>
          )}
        </section>
      </div>
      )}

      {/* 底部：账户入口 + Help + Support + Service Status（收起态全部图标化，红点/提示保留） */}
      <div className={`mt-auto flex flex-col border-t border-[var(--border-subtle)] px-2 pb-4 pt-2 ${sideCollapsed ? "items-center gap-1" : "gap-0.5"}`}>
        {/* 账户入口（2026-09-22 单源收敛：未登录 → /welcome 欢迎页；已登录 → 账号面板） */}
        <button
          className={`flex items-center gap-2 rounded-lg text-[12.5px] text-[var(--text-muted)] transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)] ${sideCollapsed ? "h-9 w-9 justify-center" : "px-2.5 py-2"}`}
          data-testid="account-entry"
          title={sideCollapsed ? (isLoggedIn ? email : "登录 / 注册") : undefined}
          onClick={() => (isLoggedIn ? useAccountUi.getState().openAccount() : navigate("/welcome"))}
        >
          {isLoggedIn ? (
            <>
              <span className="flex h-[18px] w-[18px] flex-shrink-0 items-center justify-center rounded-full bg-[var(--primary-container)] text-[10px] font-semibold text-[var(--on-primary-container)]">
                {(email || "?")[0].toUpperCase()}
              </span>
              {!sideCollapsed && <span className="flex-1 truncate text-left">{email}</span>}
            </>
          ) : (
            <>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <circle cx="12" cy="8" r="4" />
                <path d="M4 20c0-4 4-7 8-7s8 3 8 7" />
              </svg>
              {!sideCollapsed && <span>登录 / 注册</span>}
            </>
          )}
        </button>
        <button
          className={`flex items-center gap-2 rounded-lg text-[12.5px] text-[var(--text-muted)] transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)] ${sideCollapsed ? "h-9 w-9 justify-center" : "px-2.5 py-2"}`}
          title={sideCollapsed ? t("sidebar.help") : undefined}
          onClick={() => setHelpSupportMode("help")}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
            <circle cx="12" cy="12" r="10" />
            <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
            <line x1="12" y1="17" x2="12.01" y2="17" />
          </svg>
          {!sideCollapsed && <span>{t("sidebar.help")}</span>}
        </button>
        <button
          className={`flex items-center gap-2 rounded-lg text-[12.5px] text-[var(--text-muted)] transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)] ${sideCollapsed ? "h-9 w-9 justify-center" : "px-2.5 py-2"}`}
          title={sideCollapsed ? t("sidebar.support") : undefined}
          onClick={() => setHelpSupportMode("support")}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
          {!sideCollapsed && <span>{t("sidebar.support")}</span>}
        </button>

        {/* Service Online 栏（svc-bar 探针锚点：gap 16px 在 App.vue 的 .footer-service-bar 内） */}
        <div
          className={
            sideCollapsed
              ? "mt-1.5 flex flex-col items-center gap-2 rounded-[10px] bg-[var(--surface-container)] py-2.5"
              : "mt-1.5 flex items-center justify-between rounded-[10px] bg-[var(--surface-container)] px-3 py-2.5 text-[12px] font-medium text-[var(--text)]"
          }
        >
          <div className={sideCollapsed ? "flex flex-col items-center gap-2" : "flex items-center gap-2"}>
            <span
              className={`h-[7px] w-[7px] rounded-full ${
                allServicesOnline ? "bg-[var(--success)] shadow-[0_0_6px_var(--success)]" : "bg-[var(--danger)] shadow-[0_0_6px_var(--danger)]"
              }`}
              data-testid="svc-dot"
              title={sideCollapsed ? (allServicesOnline ? t("sidebar.online") : t("sidebar.offline")) : undefined}
            />
            {!sideCollapsed && <span>{allServicesOnline ? t("sidebar.online") : t("sidebar.offline")}</span>}
            {!sideCollapsed && appVersion && (
              <span className="text-[11.5px] tabular-nums text-muted-foreground" title={`早睡 版本 v${appVersion}`}>
                v{appVersion}
              </span>
            )}
          </div>
          <div className={sideCollapsed ? "flex flex-col items-center gap-1.5" : "flex items-center gap-1.5"}>
            {/* 公告铃铛：常驻入口（无公告时点击给空态反馈） */}
            <button
              className="relative flex h-[26px] w-[26px] items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
              title="公告"
              data-testid="announcement-bell"
              onClick={openAnnouncement}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9" />
                <path d="M10 21h4" />
              </svg>
              {announceUnread && (
                <IndicatorDot kind="unread" className="absolute right-1 top-1" title="有未读公告" testId="announce-dot" />
              )}
            </button>
            {/* 设置齿轮 */}
                        <button
                          className="relative flex h-[26px] w-[26px] items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-[var(--surface-hover)] hover:text-[var(--text)]"
                          title="设置"
                          data-guide="a-settings"
                          data-testid="settings-gear"
                          onClick={() => useSettingsUi.getState().openSettings()}
                        >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                              <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
                              <circle cx="12" cy="12" r="3" />
                            </svg>
                            {/* 红点系统 v1（2026-10-13）：单点位双语义——环境异常（红）> 更新可用（品牌色），
                                判定见 resolveGearIndicator；更新信息进设置页仍可见，不丢 */}
                            {gearIndicator === "alert" && (
                              <IndicatorDot
                                kind="alert"
                                className="absolute right-0.5 top-0.5"
                                title="排版环境异常，点击查看"
                                testId="gear-alert-dot"
                              />
                            )}
                            {gearIndicator === "update" && (
                              <IndicatorDot
                                kind="brand"
                                className="absolute right-0.5 top-0.5"
                                title={updateVersion ? `有新版本可用（v${updateVersion}）` : "有新版本可用"}
                                testId="gear-update-dot"
                              />
                            )}
                          </button>
          </div>
        </div>
      </div>
    
      {/* 拖宽手柄：右缘 6px 热区，拖动调宽 232–420px、双击复位 256；收起态隐藏 */}
      {!sideCollapsed && (
        <div
          role="separator"
          aria-orientation="vertical"
          data-testid="sidebar-resize-handle"
          className="sb-resizer absolute right-0 top-0 z-10 h-full w-[6px] transition-colors duration-150 hover:bg-[var(--surface-hover)]"
          onPointerDown={(e) => {
            e.preventDefault();
            (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
            setSideDragging(true);
            document.documentElement.classList.add("sb-resize-dragging");
          }}
          onDoubleClick={() => setSideW(SIDEBAR_DEFAULT)}
        />
      )}

      {/* 公告面板：覆盖式原生 <dialog>（2026-11-25 重建：点铃铛即时开、后台刷新原地更新；
          关闭即已读——×/ESC/遮罩同一条 requestClose 收口；常驻 DOM，由 showModal 控制显隐） */}
      <dialog
        ref={annDlg.dlgRef}
        className="settings-dlg ann-dlg"
        aria-label="早睡公告"
        data-testid="announcement-panel"
        data-closing={annDlg.closing || undefined}
        onCancel={(e) => { e.preventDefault(); annDlg.requestClose(); }}
        onClick={(e) => { if (e.target === annDlg.dlgRef.current) annDlg.requestClose(); }}
      >
        <div className="sw-head">
          <h2 className="sw-title">官方公告</h2>
          <button
            className="sw-x"
            title="标记已读并关闭"
            aria-label="标记已读并关闭"
            data-testid="announcement-close-x"
            onClick={annDlg.requestClose}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
          </button>
        </div>
        <div className="ann-body">
          {announcement ? (
            <>
              <h3 className="ann-title">{announcement.title}</h3>
              <p className="ann-text whitespace-pre-wrap">{announcement.body}</p>
              <p className="ann-time">{new Date(announcement.published_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })}</p>
            </>
          ) : (
            <div className="ann-skeleton" aria-hidden="true">
              <div className="ann-sk-line w70" />
              <div className="ann-sk-line" />
              <div className="ann-sk-line w50" />
            </div>
          )}
        </div>
      </dialog>


    
      {helpSupportMode && (
        <HelpSupportModal mode={helpSupportMode} onClose={() => setHelpSupportMode(null)} />
      )}
    </aside>
  );
}
