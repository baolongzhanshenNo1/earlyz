// Dashboard 主视图（React 版）：1:1 平移 earlyz-app/src/views/DashboardView.vue（1074 行）
// 服务状态轮询（8s）、排版历史、剩余积分环、启动 Word / 重启服务 操作全部等价保留
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@/lib/tauri";
import { useAuthStore, useEmail, useIsLoggedIn } from "@/stores/auth";

// ── 类型定义（与源文件一致）──
interface ServiceStatus {
  name: string;
  running: boolean;
  port: number;
  pid: number | null;
}

interface FormatRecord {
  id: number;
  filename: string;
  tool: string;
  fixed_count: number;
  remaining: number;
  template_name: string | null;
  status: string;
  created_at: string;
  spec_version: number | null;
  spec_hash: string | null;
}

interface LocalState {
  device_id: string;
  activated: boolean;
  credits: number;
  plan: string;
}

/** 规范源版本戳（mtimeMs → 短日期，ADR-018：产物可追溯用的哪一版模板） */
function specVersionLabel(v: number | null | undefined): string {
  if (!v) return "";
  try {
    const d = new Date(v);
    const p = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  } catch {
    return "";
  }
}

// ── 工具函数（与源文件一致）──
function formatDate(iso: string): string {
  if (!iso) return "";
  return iso.replace("T", " ").slice(0, 16);
}

function formatRelativeDate(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso.replace(" ", "T") + (iso.includes("Z") ? "" : "Z"));
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "刚刚";
  if (diffMins < 60) return `${diffMins} 分钟前`;
  if (diffHours < 24) return `${diffHours} 小时前`;
  if (diffDays < 7) return `${diffDays} 天前`;
  return formatDate(iso);
}

function toolLabel(tool: string): string {
  const map: Record<string, string> = {
    thesis: "论文排版",
    gov_doc: "公文排版",
    tech_doc: "技术文档",
    contract: "合同审查",
    translate: "文档翻译",
  };
  return map[tool] || tool;
}

function toolColor(tool: string): string {
  const map: Record<string, string> = {
    thesis: "accent-blue",
    gov_doc: "accent-red",
    tech_doc: "accent-green",
    contract: "accent-orange",
    translate: "accent-purple",
  };
  return map[tool] || "accent-default";
}

function statusLabel(s: string): string {
  const map: Record<string, string> = {
    done: "成功",
    success: "成功",
    failed: "失败",
    pending: "处理中",
    processing: "处理中",
  };
  return map[s] || s;
}

function statusClass(s: string): string {
  if (s === "done" || s === "success") return "success";
  if (s === "failed") return "failed";
  return "pending";
}

export default function DashboardView() {
  // ── Auth store ──
  const auth = useAuthStore();
  const isLoggedIn = useIsLoggedIn();
  const email = useEmail();

  // ── 响应式状态（vue ref → useState）──
  const [services, setServices] = useState<ServiceStatus[]>([]);
  const [formatHistory, setFormatHistory] = useState<FormatRecord[]>([]);
  const [localCredits, setLocalCredits] = useState(0);
  const [localPlan, setLocalPlan] = useState("Free");

  const [loading, setLoading] = useState(true);
  const [launchingWord, setLaunchingWord] = useState(false);
  const [restartingService, setRestartingService] = useState<string | null>(null);

  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  // ── 计算属性（vue computed → useMemo）──
  const allServicesOnline = useMemo(
    () => services.length > 0 && services.every((s) => s.running),
    [services],
  );

  const onlineCount = useMemo(
    () => services.filter((s) => s.running).length,
    [services],
  );

  const totalCount = services.length;

  /** 真实 credits：优先API，fallback本地 */
  const dashboardCredits = useMemo(() => {
    if (isLoggedIn && auth.user) return (auth.user as any).credits ?? localCredits;
    return localCredits;
  }, [isLoggedIn, auth.user, localCredits]);

  const planCredits = useMemo(() => {
    const planMap: Record<string, number> = { Free: 100, Lite: 500, Pro: 2000, Max: 10000 };
    return planMap[localPlan] || 100;
  }, [localPlan]);

  // ── 数据加载 ──
  const loadDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const [statuses, history, localState] = await Promise.all([
        invoke<ServiceStatus[]>("get_service_status").catch(() => [] as ServiceStatus[]),
        invoke<FormatRecord[]>("get_format_history", { limit: 50 }).catch(() => [] as FormatRecord[]),
        invoke<LocalState>("get_local_state").catch(() => null as LocalState | null),
      ]);

      if (statuses.length) setServices(statuses);
      if (history.length) setFormatHistory(history);
      if (localState) {
        setLocalCredits(localState.credits);
        setLocalPlan(localState.plan || "Free");
      }
    } catch (e) {
      console.error("Dashboard load error:", e);
    } finally {
      setLoading(false);
    }
  }, []);

  // ── 生命周期（onMounted / onUnmounted → useEffect）──
  useEffect(() => {
    void auth.init();
    void loadDashboard();

    pollTimer.current = setInterval(async () => {
      try {
        setServices(await invoke<ServiceStatus[]>("get_service_status"));
      } catch {
        // 静默失败
      }
    }, 8000);

    return () => {
      if (pollTimer.current) clearInterval(pollTimer.current);
    };
  }, [auth, loadDashboard]);

  // ── 操作处理 ──
  async function handleOpenWord() {
    setLaunchingWord(true);
    try {
      await invoke<string>("launch_word");
    } catch {
      // Word 可能已经在运行
    }
    setTimeout(() => {
      setLaunchingWord(false);
    }, 2000);
  }

  async function handleRestartService(name: string) {
    setRestartingService(name);
    try {
      const svcKey = name.toLowerCase().includes("python")
        ? "python"
        : name.toLowerCase().includes("node")
          ? "node"
          : "";
      if (svcKey) {
        await invoke<string>("restart_service", { name: svcKey });
      }
      await new Promise((r) => setTimeout(r, 1500));
      setServices(await invoke<ServiceStatus[]>("get_service_status"));
    } catch (e) {
      console.error(`重启 ${name} 失败:`, e);
    } finally {
      setRestartingService(null);
    }
  }

  return (
    <div className="dashboard">
      {/* ═══ 服务状态面板 ═══ */}
      <section className="section">
        <div className="section-header">
          <div className="section-title">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <rect x="2" y="2" width="20" height="8" rx="2" />
              <rect x="2" y="14" width="20" height="8" rx="2" />
              <circle cx="6" cy="6" r="1" fill="currentColor" />
              <circle cx="6" cy="18" r="1" fill="currentColor" />
            </svg>
            服务状态
          </div>
          <div className="section-actions">
            <span className={`status-summary ${allServicesOnline ? "online" : "warning"}`}>
              <span className={`pulse-dot ${allServicesOnline ? "online" : "warning"}`}></span>
              {allServicesOnline ? "全部在线" : `${onlineCount}/${totalCount} 在线`}
            </span>
          </div>
        </div>

        <div className="service-grid">
          {services.map((svc) => (
            <div
              key={svc.name}
              className={`service-card ${!svc.running ? "offline" : ""}`}
            >
              <div className="svc-top">
                <div className={`svc-icon ${!svc.running ? "is-offline" : ""}`}>
                  {svc.name === "Python" ? (
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" />
                    </svg>
                  ) : svc.name === "Node" ? (
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <circle cx="12" cy="12" r="10" />
                      <path d="M12 2a10 10 0 109.95 9" />
                    </svg>
                  ) : svc.name === "COM Bridge" ? (
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M4 4h16v16H4zM8 8h8M8 12h8M8 16h4" />
                    </svg>
                  ) : (
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z" />
                    </svg>
                  )}
                </div>
                <div className="svc-info">
                  <div className="svc-name">{svc.name}</div>
                  <div className="svc-port">端口 {svc.port}</div>
                </div>
                <div className="svc-status">
                  <span className={`svc-dot ${svc.running ? "up" : "down"}`}></span>
                  <span className="svc-label">{svc.running ? "运行中" : "已停止"}</span>
                </div>
              </div>
              <div className="svc-bottom">
                {svc.pid ? (
                  <span className="svc-pid">PID {svc.pid}</span>
                ) : (
                  <span className="svc-pid">&mdash;</span>
                )}
                {!svc.running && (
                  <button
                    className="btn-restart"
                    disabled={restartingService === svc.name}
                    onClick={() => handleRestartService(svc.name)}
                  >
                    {restartingService === svc.name ? (
                      <svg className="spinner" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                        <circle cx="12" cy="12" r="10" strokeOpacity="0.2" />
                        <path d="M12 2a10 10 0 019.95 9" strokeLinecap="round" />
                      </svg>
                    ) : (
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                        <polyline points="23 4 23 10 17 10" />
                        <path d="M20.49 15a9 9 0 11-2.12-9.36L23 10" />
                      </svg>
                    )}
                    {restartingService === svc.name ? "重启中" : "重启"}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* ═══ 剩余积分卡片 ═══ */}
      {isLoggedIn && (
        <section className="section section--credits">
          <div className="section-header">
            <div className="section-title">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <circle cx="12" cy="12" r="10" />
                <path d="M12 6v6l4 2" />
              </svg>
              剩余积分
            </div>
            <span className="section-actions">
              <span className="credits-badge">{dashboardCredits} / {planCredits}</span>
            </span>
          </div>
          <div className="credits-body">
            <div className="credits-ring-mini">
              <svg width="64" height="64" viewBox="0 0 64 64">
                <circle cx="32" cy="32" r="28" fill="none" stroke="var(--border-subtle)" strokeWidth="5" />
                <circle
                  cx="32"
                  cy="32"
                  r="28"
                  fill="none"
                  stroke="url(#dash-grad)"
                  strokeWidth="5"
                  strokeLinecap="round"
                  strokeDasharray={`${(dashboardCredits / planCredits) * 176} 176`}
                  transform="rotate(-90 32 32)"
                />
                <defs>
                  <linearGradient id="dash-grad" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0%" stopColor="var(--primary)" />
                    <stop offset="100%" stopColor="var(--secondary)" />
                  </linearGradient>
                </defs>
              </svg>
              <div className="ring-mini-overlay">
                <span className="ring-mini-number">{dashboardCredits}</span>
                <span className="ring-mini-label">credits</span>
              </div>
            </div>
            <div className="credits-detail">
              <div className="credits-info-row">
                <span className="credits-info-label">账户</span>
                <span className="credits-info-value">{email}</span>
              </div>
              <div className="credits-info-row">
                <span className="credits-info-label">身份</span>
                <span className="credits-info-value">
                  <span className="role-tag">用户</span>
                </span>
              </div>
              <div className="credits-progress-bar">
                <div
                  className="credits-progress-fill"
                  style={{ width: `${(dashboardCredits / planCredits) * 100}%` }}
                ></div>
              </div>
              <div className="credits-progress-label">
                已用 {planCredits - dashboardCredits} / 总计 {planCredits}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* ═══ 内容行：打开 Word + 排版历史 ═══ */}
      <div className="content-row">
        {/* 开始排版 */}
        <section className="section section--launch">
          <div className="section-header">
            <div className="section-title">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
              </svg>
              开始排版
            </div>
          </div>

          <div className="launch-body">
            <p className="launch-desc">
              启动 Microsoft Word，在工具栏中使用 <strong>AI 排版</strong> 开始格式化文档
            </p>
            <button className="btn primary lg" disabled={launchingWord} onClick={handleOpenWord}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <rect x="2" y="3" width="20" height="18" rx="2" />
                <path d="M8 21V3l8 9-8 9" />
              </svg>
              {launchingWord ? "启动中..." : "打开 Microsoft Word"}
            </button>
          </div>
        </section>

        {/* 排版历史 */}
        <section className="section section--history">
          <div className="section-header">
            <div className="section-title">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <circle cx="12" cy="12" r="10" />
                <polyline points="12 6 12 12 16 14" />
              </svg>
              排版历史
            </div>
            <div className="section-actions">
              <span className="record-count">{formatHistory.length} 条记录</span>
            </div>
          </div>

          <div className="history-scroll">
            {/* 加载中 */}
            {loading ? (
              <div className="empty-state">
                <div className="loading-ring"></div>
                <p>加载中...</p>
              </div>
            ) : !formatHistory.length ? (
              /* 空状态 */
              <div className="empty-state">
                <svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1" opacity="0.15">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                </svg>
                <p className="empty-title">暂无排版记录</p>
                <p className="empty-hint">完成首次排版后，记录会显示在这里</p>
              </div>
            ) : (
              /* 列表 */
              <div className="history-list">
                {formatHistory.map((record) => (
                  <div key={record.id} className="history-item">
                    <div className="hi-left">
                      <div className="hi-filename" title={record.filename}>{record.filename}</div>
                      <div className="hi-meta">
                        <span className={`hi-tool ${toolColor(record.tool)}`}>{toolLabel(record.tool)}</span>
                        {!!record.fixed_count && <span className="hi-fixed">修复 {record.fixed_count} 项</span>}
                        {record.template_name && <span className="hi-template">{record.template_name}</span>}
                        {!!record.spec_version && (
                          <span
                            className="hi-ver"
                            title={`模板版本戳：${record.spec_version}（${record.spec_hash?.slice(0, 8) ?? ""}…）`}
                          >
                            模板 {specVersionLabel(record.spec_version)} 版
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="hi-right">
                      <span className={`hi-status ${statusClass(record.status)}`}>
                        {statusLabel(record.status)}
                      </span>
                      <span className="hi-time" title={formatDate(record.created_at)}>
                        {formatRelativeDate(record.created_at)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>

      <style>{`/* DashboardView.vue <style scoped> 1:1 平移（class 名保留） */
/* ═══ 容器 ═══ */
.dashboard {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 24px;
  overflow-y: auto;
  overflow-x: hidden;
}

/* ═══ Section 通用 ═══ */
.section {
  background: var(--surface-hover);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  display: flex;
  flex-direction: column;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--surface-hover);
  flex-shrink: 0;
}

.section-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}

.section-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* ═══ 状态摘要 ═══ */
.status-summary {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  padding: 3px 10px;
  border-radius: 10px;
  font-weight: 500;
}

.status-summary.online {
  background: var(--success-soft);
  color: var(--success);
}

.status-summary.warning {
  background: var(--warning-soft);
  color: var(--warning);
}

.pulse-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  flex-shrink: 0;
}

.pulse-dot.online {
  background: var(--success);
  box-shadow: 0 0 5px var(--success);
}

.pulse-dot.warning {
  background: var(--warning);
  box-shadow: 0 0 5px var(--warning);
}

/* ═══ 服务卡片网格 ═══ */
.service-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 1px;
  background: var(--border-subtle);
  border-top: 1px solid var(--border-subtle);
}

.service-card {
  background: var(--surface-low);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: background 0.2s linear;
}

.service-card:hover {
  background: var(--surface-hover);
}

.service-card.offline {
  opacity: 0.65;
}

.svc-top {
  display: flex;
  align-items: center;
  gap: 10px;
}

.svc-icon {
  width: 34px;
  height: 34px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  color: var(--success);
  background: var(--success-soft);
  transition: all 0.3s linear;
}

.svc-icon.is-offline {
  color: var(--text-muted);
  background: var(--surface-hover);
}

.svc-info {
  flex: 1;
  min-width: 0;
}

.svc-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.svc-port {
  font-size: 10.5px;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.svc-status {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}

.svc-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.svc-dot.up {
  background: var(--success);
  box-shadow: 0 0 5px var(--success);
}

.svc-dot.down {
  background: var(--danger);
  box-shadow: 0 0 4px var(--danger);
}

.svc-label {
  font-size: 10.5px;
  color: var(--text-muted);
}

.svc-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.svc-pid {
  font-size: 10px;
  color: var(--surface-press);
  font-variant-numeric: tabular-nums;
}

.btn-restart {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: none;
  padding: 3px 10px;
  border-radius: 5px;
  font-size: 11px;
  cursor: pointer;
  background: var(--warning-soft);
  color: var(--warning);
  transition: all 0.15s linear;
}

.btn-restart:hover {
  background: var(--surface-press);
}

.btn-restart:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* ═══ 内容行（开始排版 + 排版历史） ═══ */
.content-row {
  display: flex;
  gap: 14px;
  flex: 1;
  min-height: 0;
}

.section--launch {
  flex: 1;
  min-width: 0;
}

.section--history {
  width: 420px;
  flex-shrink: 0;
}

/* ═══ 开始排版 ═══ */
.launch-body {
  padding: 24px 18px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 18px;
  flex: 1;
}

.launch-desc {
  font-size: 12.5px;
  color: var(--text-muted);
  text-align: center;
  line-height: 1.6;
  max-width: 300px;
  margin: 0;
}

.launch-desc strong {
  color: var(--text-muted);
}

/* ═══ 按钮 ═══ */
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border: none;
  border-radius: 7px;
  cursor: pointer;
  font-size: 12px;
  font-weight: 500;
  padding: 6px 14px;
  white-space: nowrap;
  transition: all 0.15s linear;
}

.btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.btn:active:not(:disabled) {
  transform: scale(0.97);
}

/* ═══ 排版历史 ═══ */
.history-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
}

.record-count {
  font-size: 10.5px;
  color: var(--text-muted);
  background: var(--surface-hover);
  padding: 2px 8px;
  border-radius: 6px;
}

/* 空状态 */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px 20px;
  text-align: center;
  gap: 6px;
  height: 100%;
}

.empty-state p {
  font-size: 12.5px;
  color: var(--text-muted);
}

.empty-title {
  font-size: 13px !important;
  color: var(--text-muted) !important;
}

.empty-hint {
  font-size: 11px !important;
  color: var(--surface-press) !important;
}

.loading-ring {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 2px solid var(--surface-press);
  border-top-color: var(--primary);
  animation: spin 0.7s linear infinite;
  margin-bottom: 4px;
}

/* 历史列表 */
.history-list {
  display: flex;
  flex-direction: column;
}

.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 14px;
  border-bottom: 1px solid var(--surface-hover);
  transition: background 0.12s linear;
  gap: 12px;
}

.history-item:hover {
  background: var(--surface-hover);
}

.history-item:last-child {
  border-bottom: none;
}

.hi-left {
  flex: 1;
  min-width: 0;
}

.hi-filename {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  margin-bottom: 3px;
}

.hi-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.hi-tool {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 3px;
  white-space: nowrap;
  font-weight: 500;
}

.hi-tool.accent-blue {
  background: var(--brand-accent-soft);
  color: var(--primary-container);
}

.hi-tool.accent-red {
  background: var(--danger-soft);
  color: var(--danger);
}

.hi-tool.accent-green {
  background: var(--success-soft);
  color: var(--success);
}

.hi-tool.accent-orange {
  background: var(--warning-soft);
  color: var(--warning);
}

.hi-tool.accent-purple {
  background: var(--info-soft);
  color: var(--info);
}

.hi-tool.accent-default {
  background: var(--surface-hover);
  color: var(--text-muted);
}

.hi-fixed {
  font-size: 10.5px;
  color: var(--text-muted);
}

.hi-template {
  font-size: 10px;
  color: var(--text-muted);
  max-width: 80px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hi-ver {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--brand-accent-soft);
  color: var(--brand-accent-hi);
  white-space: nowrap;
}

.hi-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.hi-status {
  font-size: 10px;
  padding: 2px 7px;
  border-radius: 6px;
  font-weight: 600;
  white-space: nowrap;
}

.hi-status.success {
  background: var(--success-soft);
  color: var(--success);
}

.hi-status.failed {
  background: var(--danger-soft);
  color: var(--danger);
}

.hi-status.pending {
  background: var(--warning-soft);
  color: var(--warning);
}

.hi-time {
  font-size: 10.5px;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

/* ═══ 剩余积分卡片 ═══ */
.section--credits {
  flex: 0 0 auto;
}

.credits-badge {
  font-size: 11px;
  color: var(--primary-container);
  background: var(--brand-accent-soft);
  padding: 2px 10px;
  border-radius: 8px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.credits-body {
  display: flex;
  align-items: center;
  gap: 20px;
  padding: 16px 18px;
}

.credits-ring-mini {
  position: relative;
  flex-shrink: 0;
}

.ring-mini-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}

.ring-mini-number {
  font-size: 16px;
  font-weight: 800;
  color: var(--text);
  line-height: 1.1;
}

.ring-mini-label {
  font-size: 9px;
  color: var(--text-muted);
  text-transform: uppercase;
}

.credits-detail {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.credits-info-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.credits-info-label {
  font-size: 11px;
  color: var(--text-muted);
  width: 32px;
  flex-shrink: 0;
}

.credits-info-value {
  font-size: 12px;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.role-tag {
  font-size: 10px;
  padding: 1px 7px;
  border-radius: 4px;
  background: var(--brand-accent-soft);
  color: var(--primary-container);
}

.credits-progress-bar {
  height: 4px;
  background: var(--surface-press);
  border-radius: 2px;
  overflow: hidden;
  margin-top: 2px;
}

.credits-progress-fill {
  height: 100%;
  background: var(--brand-gradient);
  border-radius: 2px;
  transition: width 0.6s linear;
}

.credits-progress-label {
  font-size: 10px;
  color: var(--text-muted);
}

/* ═══ 动画 ═══ */
@keyframes spin {
  to { transform: rotate(360deg); }
}

.spinner {
  animation: spin 0.8s linear infinite;
}
`}</style>
    </div>
  );
}
