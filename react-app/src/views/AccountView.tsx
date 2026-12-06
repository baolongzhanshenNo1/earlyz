// AccountView（React 版）：1:1 平移 earlyz-app/src/views/AccountView.vue（557 行）
// 会员状态卡（唯一权威视图）、免费额度环形、设备指纹、激活码弹窗等价保留；登录/注册已迁 AuthCard
// 2026-09-22 登录注册重构：未登录 → /welcome 欢迎页；本视图只保留已登录账户管理
// 样式：源文件 <style scoped> 全量平移 → 组件内 <style>；class 名保留
// 动效：全库 linear（含弹窗 ez-fade/ez-modal-in 等价 transition，无 spring）
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { PasswordInput } from "@/components/PasswordInput";
import { isImeComposing } from "@/lib/ime";
import { AnimatePresence, motion, type Variants } from "motion/react";
import { LINEAR } from "@/lib/motion";
import { useNativeDialog } from "@/hooks/use-native-dialog";
import { useAccountUi } from "@/stores/account-ui";
import { invoke, isTauri } from "@/lib/tauri";
import { notify } from "@/lib/notify";
import {
  getFreeUsage,
  activateCard,
  getDeviceFp,
  sendEmailCode,
  verifyEmailCode,
  exportAccount,
  deleteAccount,
  changePassword,
  setAuthToken,
  TERMS_URL,
  PRIVACY_URL,
} from "@/lib/api";
import {
  useAuthStore,
  useIsLoggedIn,
  useEmail,
  useIsMember,
  useDaysRemaining,
  useMembershipExpiresAt,
  usePlanName,
  useIsByok,
  useTokenBalance,
  useTokenTotal,
} from "@/stores/auth";

// ── 类型（与源文件一致）──
interface LocalState {
  device_id: string;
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
}

// ── 工具函数（与源文件一致）──
const formatTokens = (value: number) => value.toLocaleString("zh-CN");

// 会员档位标签（源文件 computed memberPlan 平移）
const PLAN_LABELS: Record<string, string> = { day: "日卡", week: "周卡", month: "月卡" };

// ── 激活弹窗过渡：源 CSS ez-fade（遮罩 .24s 进/.2s 出）+ ez-modal-in keyframes
// （.32s linear，opacity 60% 即 192ms 到位；leave .18s linear）→ 逐值等价平移，全 linear
const overlayVariants: Variants = {
  hidden: { opacity: 0, transition: { opacity: { duration: 0.2, ease: LINEAR } } },
  shown: { opacity: 1, transition: { opacity: { duration: 0.24, ease: LINEAR } } },
};

const modalVariants: Variants = {
  hidden: {
    opacity: 0,
    y: 8,
    scale: 0.97,
    transition: {
      opacity: { duration: 0.18, ease: LINEAR },
      y: { duration: 0.18, ease: LINEAR },
      scale: { duration: 0.18, ease: LINEAR },
    },
  },
  shown: {
    opacity: 1,
    y: 0,
    scale: 1,
    transition: {
      opacity: { duration: 0.192, ease: LINEAR }, // 60% of .32s（ez-modal-in 60% 关键帧）
      y: { duration: 0.32, ease: LINEAR },
      scale: { duration: 0.32, ease: LINEAR },
    },
  },
};

export default function AccountView() {
  const navigate = useNavigate();

  // ── 覆盖式账号面板（原生 <dialog>；2026-11-26 与设置/公告同体系，不再占 /account 路由） ──
  const accountOpen = useAccountUi((s) => s.open);
  const closeAccountUi = useAccountUi((s) => s.closeAccount);
  const { dlgRef, closing: accClosing, requestClose: accRequestClose } = useNativeDialog(accountOpen, closeAccountUi);

  // ── Auth store（selector hooks 对应 pinia computed）──
  const init = useAuthStore((s) => s.init);
  const logout = useAuthStore((s) => s.logout);
  const loadMembership = useAuthStore((s) => s.loadMembership);
  const isLoggedIn = useIsLoggedIn();

  // 未登录却开着账号面板（会话过期/退出登录的残留）：直接收起面板，**不要**在这里 Navigate
  // 到 /welcome——AppShell 是常驻路由，面板状态是内存态；用 <Navigate> 当守卫会形成
  // 「进主界面→面板立即把用户踢回欢迎页→点先去试试→再被踢回」的死循环（2026-12-06 排查）。
  useEffect(() => {
    if (!isLoggedIn && accountOpen) closeAccountUi();
  }, [isLoggedIn, accountOpen, closeAccountUi]);
  const email = useEmail();
  const uid = useAuthStore((s) => s.user?.uid);
  const memberActive = useIsMember();
  const daysLeft = useDaysRemaining();
  const tokenBalance = useTokenBalance();
  const tokenTotal = useTokenTotal();
  const membership = useAuthStore((s) => s.membership);
  const plan = usePlanName();
  const isByok = useIsByok();
  const expiresAt = useMembershipExpiresAt();

  const memberPlan = useMemo(() => PLAN_LABELS[plan] || "激活卡", [plan]);

  const expiresText = useMemo(() => {
    if (!expiresAt) return "";
    try {
      return new Date(expiresAt).toLocaleDateString();
    } catch {
      return expiresAt;
    }
  }, [expiresAt]);


  // ── 额度展示口径：优先用服务端下发的百分比/篇数；老服务端缺字段时按同一口径兜底 ──
  const quota = useMemo(() => {
    const paperTokens = membership?.unit_paper_tokens ?? 24_000;
    const bookTokens = membership?.unit_book_tokens ?? 190_000;
    const paperPages = membership?.unit_paper_pages ?? 60;
    const bookPages = membership?.unit_book_pages ?? 180;
    const taskLimit = membership?.task_token_limit ?? 1_000_000;
    const usedPct =
      membership?.used_pct ??
      (tokenTotal > 0 ? Math.floor(((tokenTotal - tokenBalance) * 100) / tokenTotal) : 0);
    const papers =
      membership?.papers_remaining ?? Math.floor(Math.max(tokenBalance, 0) / paperTokens);
    const books = membership?.books_remaining ?? Math.floor(Math.max(tokenBalance, 0) / bookTokens);
    // 「单篇最高 N 页」是产品承诺，不由 token 反推：30 万档对应 180 页，100 万档对应 300 页
    const maxPages = taskLimit >= 1_000_000 ? 300 : 180;
    return { paperTokens, bookTokens, paperPages, bookPages, taskLimit, usedPct, papers, books, maxPages };
  }, [membership, tokenBalance, tokenTotal]);

  // ── 额度明细展开（2026-11-21：主显百分比+篇数，token 数字收进明细）──
  const [quotaDetail, setQuotaDetail] = useState(false);

  // ── 免费额度（方案 A 环形图用）──
  const [freeUsed, setFreeUsed] = useState(0);
  const [freeTotal, setFreeTotal] = useState(3);
  const [deviceFp, setDeviceFp] = useState("");

  // ── 激活码 ──
  const [showActivateInput, setShowActivateInput] = useState(false);
  const [activateCode, setActivateCode] = useState("");
  const [agreeTerms, setAgreeTerms] = useState(false);
  const [activateLoading, setActivateLoading] = useState(false);
  // 错误提示单通道 = toast（2026-09-23 拍板）；占位状态与源文件一致
  const [, setActivateError] = useState<string | null>(null);
  const [, setActivateSuccess] = useState<string | null>(null);

  // ── 邮箱验证 / 导出 / 注销（2026-09-23 账号体系批）──
  const emailVerified = useAuthStore((s) => s.user?.email_verified);
  const [verifySending, setVerifySending] = useState(false);
  const [verifySent, setVerifySent] = useState(false);
  const [showVerifyInput, setShowVerifyInput] = useState(false);
  const [verifyCode, setVerifyCode] = useState("");
  const [showDelete, setShowDelete] = useState(false);
  const [delPw, setDelPw] = useState("");
  const [delMode, setDelMode] = useState<"pw" | "code">("pw"); // 注销确认：密码 / 邮箱验证码（忘记密码也能注销）
  const [delCode, setDelCode] = useState("");
  const [delBusy, setDelBusy] = useState(false);
  const [delErr, setDelErr] = useState<string | null>(null);
  // ── 修改密码（2026-09-23）：旧密码或邮箱验证码二选一，改后服务端撤销全部会话 → 前端同步登出 ──
  const [showPw, setShowPw] = useState(false);
  const [pwMode, setPwMode] = useState<"old" | "code">("old");
  const [pwOld, setPwOld] = useState("");
  const [pwCode, setPwCode] = useState("");
  const [pwNew, setPwNew] = useState("");
  const [pwNew2, setPwNew2] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwErr, setPwErr] = useState<string | null>(null);
  // ── 安全弹窗共用：登录验证码（purpose=login）发送与冷却 ──
  const [secSending, setSecSending] = useState(false);
  const [secCooldown, setSecCooldown] = useState(0);

  /** 打开外部链接（系统浏览器；浏览器环境回退 window.open） */
  async function openUrl(url: string) {
    try {
      await invoke("plugin:shell|open", { path: url });
    } catch {
      window.open(url, "_blank");
    }
  }

  const refreshFreeUsage = useCallback(async () => {
    try {
      const fu = await getFreeUsage();
      setFreeUsed(fu.used_count);
      setFreeTotal(fu.quota);
    } catch {
      /* offline — keep defaults */
    }
  }, []);

  const loadDeviceFp = useCallback(async () => {
    try {
      setDeviceFp(await getDeviceFp());
    } catch {
      setDeviceFp("（无法获取）");
    }
  }, []);

  // ── 数据加载（源文件 loadLocalData：get_local_state + get_format_history。
  // 源模板未渲染 localState/formatHistory，仅保留调用与兜底）──
  const loadLocalData = useCallback(async () => {
    try {
      await Promise.all([
        invoke<LocalState | null>("get_local_state").catch(() => null),
        invoke<FormatRecord[]>("get_format_history", { limit: 50 }).catch(() => []),
      ]);
    } catch (e) {
      console.error("Account data load error:", e);
    }
  }, []);

  // ── 生命周期（onMounted → useEffect）──
  useEffect(() => {
    void init();
    void loadLocalData();
    void refreshFreeUsage();
    void loadDeviceFp();
  }, [init, loadLocalData, refreshFreeUsage, loadDeviceFp]);


  // ── 邮箱验证 / 导出 / 注销 ──
  async function handleSendVerify() {
    if (!email) return;
    setVerifySending(true);
    try {
      await sendEmailCode(email, "verify");
      setVerifySent(true);
      setShowVerifyInput(true);
      notify("success", "验证邮件已发送，请查收");
    } catch (e: unknown) {
      notify("error", "发送失败: " + ((e as { message?: string }).message || ""));
    } finally {
      setVerifySending(false);
    }
  }

  async function handleConfirmVerify() {
    if (!email || verifyCode.length !== 6) return;
    try {
      await verifyEmailCode(email, verifyCode);
      notify("success", "邮箱验证成功，现在可以激活卡密了");
      setShowVerifyInput(false);
      setVerifyCode("");
      await init(); // 刷新 user.email_verified
    } catch (e: unknown) {
      notify("error", "验证失败: " + ((e as { message?: string }).message || ""));
    }
  }

  async function handleExport() {
    try {
      const blob = await exportAccount();
      const filename = `earlyz-account-${uid || "me"}.json`;
      // Tauri：原生保存对话框选定位置 → Rust 写盘 → 明示完整落盘路径（2026-09-23：下载去向必须明确）
      if (isTauri) {
        const { save } = await import("@tauri-apps/plugin-dialog");
        const path = await save({
          defaultPath: filename,
          filters: [{ name: "JSON", extensions: ["json"] }],
        });
        if (!path) return; // 用户取消保存
        await invoke("save_file", { path, content: await blob.text() });
        notify("success", "已导出到 " + path);
        return;
      }
      // 浏览器回退：交给浏览器下载（默认下载目录）
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
      notify("success", `已导出（浏览器默认下载目录，文件名 ${filename}）`);
    } catch (e: unknown) {
      notify("error", "导出失败: " + ((e as { message?: string }).message || ""));
    }
  }

  /** 安全弹窗共用：发登录验证码（purpose=login —— 改密码/注销的确认通道，服务端只认 login 码） */
  async function handleSendLoginCode() {
    if (!email) return;
    setSecSending(true);
    try {
      await sendEmailCode(email, "login");
      notify("success", "验证码已发送，请查收邮箱");
      setSecCooldown(60);
      const t = setInterval(() => {
        setSecCooldown((v) => {
          if (v <= 1) {
            clearInterval(t);
            return 0;
          }
          return v - 1;
        });
      }, 1000);
    } catch (e: unknown) {
      notify("error", "发送失败: " + ((e as { message?: string }).message || ""));
    } finally {
      setSecSending(false);
    }
  }

  /** 修改密码：旧密码或邮箱验证码二选一；服务端改后撤销全部会话 → 前端同步登出 */
  async function handleChangePw() {
    setPwErr(null);
    if (pwNew.length < 6) {
      setPwErr("新密码至少 6 位");
      return;
    }
    if (pwNew !== pwNew2) {
      setPwErr("两次输入的新密码不一致");
      return;
    }
    if (pwMode === "old" ? !pwOld : pwCode.length !== 6) {
      setPwErr(pwMode === "old" ? "请输入旧密码" : "请输入 6 位邮箱验证码");
      return;
    }
    setPwBusy(true);
    try {
      await changePassword(pwNew, pwMode === "old" ? { oldPassword: pwOld } : { code: pwCode });
      notify("success", "密码已修改，请重新登录");
      setShowPw(false);
      await logout();
    } catch (e: unknown) {
      setPwErr((e as { message?: string }).message || "修改失败");
    } finally {
      setPwBusy(false);
    }
  }

  /** 注销：密码或邮箱验证码确认 → 立即匿名化，不可恢复 */
  async function handleDelete() {
    setDelErr(null);
    if (delMode === "pw" ? !delPw : delCode.length !== 6) {
      setDelErr(delMode === "pw" ? "请输入登录密码" : "请输入 6 位邮箱验证码");
      return;
    }
    setDelBusy(true);
    try {
      await deleteAccount(delMode === "pw" ? { password: delPw } : { code: delCode });
      notify("success", "账号已注销并匿名化");
      setShowDelete(false);
      await logout();
    } catch (e: unknown) {
      setDelErr((e as { message?: string }).message || "注销失败");
    } finally {
      setDelBusy(false);
    }
  }

  // ── 退出登录 ──
  async function handleLogout() {
    await logout();
    notify("info", "已退出登录");
  }

  // ── 激活码 ──
  async function handleActivate() {
    // 检测顺序（2026-09-23 拍板）：①邮箱验证（页面承诺「激活卡密前需完成」）②码空 ③码格式 ④提交
    if (!emailVerified) {
      notify("error", "请先完成邮箱验证，再激活卡密");
      return;
    }
    const code = activateCode.trim();
    if (!code) {
      notify("error", "请输入激活码");
      return;
    }
    if (code.length < 8 || /\s/.test(code)) {
      notify("error", "激活码格式不正确，请核对后重新输入");
      return;
    }
    setActivateError(null);
    setActivateSuccess(null);
    setActivateLoading(true);
    try {
      const result = await activateCard(code);
      if (result.error) {
        setActivateError(result.error);
        notify("error", "激活失败: " + result.error);
      } else {
        // 2026-10-12 事故：激活响应里带了新 access_token（含 plan claim），必须落盘。
        // 否则引擎继续用「激活前签发、没有 plan」的旧令牌 → 本地卡会员被判成云端
        // 会员 → 跑云端撞 token_quota=0 → 报「会员 Token 额度已用完」。
        if (result.access_token) {
          await setAuthToken(result.access_token);
          useAuthStore.setState({ token: result.access_token });
        }
        setActivateSuccess("激活成功！会员有效期至 " + (result.membership_expires_at || "—"));
        notify("success", "激活成功！会员有效期已叠加");
        setActivateCode("");
        setShowActivateInput(false);
        await loadMembership();
        await refreshFreeUsage();
      }
    } catch (e: unknown) {
      const msg = (e as { message?: string }).message || "";
      setActivateError(msg || "激活失败");
      notify("error", "激活失败: " + msg);
    } finally {
      setActivateLoading(false);
    }
  }

  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg"
      aria-label="账号"
      data-testid="account-panel"
      data-closing={accClosing || undefined}
      onCancel={(e) => { e.preventDefault(); accRequestClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) accRequestClose(); }}
    >
      <div className="sw-head">
        <h2 className="sw-title">账号</h2>
        <button className="sw-x" onClick={accRequestClose} aria-label="关闭账号面板">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div className="sw-content">
      <div className="account acc-page">
      {/* ═══ 未登录：面板已由上面的 effect 收起（不再用 Navigate 当路由守卫） ═══ */}

      {/* ═══ 已登录：身份 + 会员状态 + 免费额度 + 设备 + 历史 ═══ */}
      {isLoggedIn && (
        <>
          {/* 身份 */}
          <div className="card id-card" data-guide="acc-email">
            <div className="avatar">{(email || "?")[0].toUpperCase()}</div>
            <div>
              <div className="id-email">{email}</div>
              <div className="tiny">UID {uid || "—"}</div>
              {!emailVerified && (
                <div className="tiny" style={{ color: "var(--dm-danger)" }}>
                  邮箱未验证（激活卡密前需完成）
                </div>
              )}
            </div>
            <span className={memberActive ? "pill brand" : "pill"}>
              <span className="dot"></span>
              {memberActive
                ? isByok
                  ? "本地引擎"
                  : "云端会员"
                : "免费用户"}
            </span>
            <span className="spacer"></span>
            {!emailVerified && (
              <button
                className="btn ghost sm"
                disabled={verifySending}
                onClick={() => void handleSendVerify()}
              >
                {verifySending ? "发送中…" : verifySent ? "重新发送" : "验证邮箱"}
              </button>
            )}
            <button className="btn ghost sm" onClick={() => void handleLogout()}>
              退出登录
            </button>
          </div>

          {/* 邮箱验证：发码后展开输入 */}
          {showVerifyInput && (
            <div
              className="card"
              style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}
            >
              <span className="tiny">
                验证邮件已发至 {email}，输入 6 位验证码：
              </span>
              <input
                style={{
                  width: 130, padding: "8px 10px", borderRadius: 6, border: "none",
                  background: "var(--dm-surface-2)", boxShadow: "var(--dm-ring)",
                  color: "var(--dm-tx-1)", outline: "none",
                }}
                maxLength={6}
                inputMode="numeric"
                placeholder="000000"
                value={verifyCode}
                onChange={(e) => setVerifyCode(e.target.value.replace(/\D/g, ""))}
              />
              <button
                className="btn ghost sm"
                disabled={verifyCode.length !== 6}
                onClick={() => void handleConfirmVerify()}
              >
                确认验证
              </button>
              <button className="btn ghost sm" onClick={() => void handleSendVerify()}>
                重新发送
              </button>
            </div>
          )}

          {/* 账号安全：改密码 / 导出 / 注销 */}
          <div className="card">
            <div className="sec-title">账号安全</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <button
                className="btn ghost sm"
                onClick={() => {
                  setShowPw(true);
                  setPwErr(null);
                  setPwOld("");
                  setPwCode("");
                  setPwNew("");
                  setPwNew2("");
                  setPwMode("old");
                }}
              >
                修改密码
              </button>
              <button className="btn ghost sm" onClick={() => void handleExport()}>
                导出我的数据
              </button>
              <button
                className="btn ghost sm"
                style={{ color: "var(--dm-danger)" }}
                onClick={() => {
                  setShowDelete(true);
                  setDelErr(null);
                  setDelPw("");
                  setDelCode("");
                  setDelMode("pw");
                }}
              >
                注销账号
              </button>
              <span className="tiny">改密码与注销需密码或邮箱验证码确认</span>
            </div>
          </div>

          <div className="grid-2-1">
            {/* 会员状态 */}
            <div className="card">
              <div className="sec-title">会员状态 · 唯一权威视图</div>
              <div className="kv">
                <span className="k">当前档位</span>
                <span className="v accent">{memberActive ? memberPlan : "—"}</span>
              </div>
              <div className="kv">
                <span className="k">有效期至</span>
                <span className="v dm-mono">{expiresText || "—"}</span>
              </div>
              <div className="kv">
                <span className="k">剩余时长</span>
                <span className="v">{memberActive ? daysLeft + " 天" : "—"}</span>
              </div>
              {/* 额度（2026-11-21 用户拍板）：主显「百分比 + 还能排几篇」，token 数字收进明细。
                  百分比的权威源是 /api/membership（服务端算）；q.* 缺字段时只是老服务端的兜底。 */}
              {memberActive && (
                isByok ? (
                  <div className="kv">
                    <span className="k">Token 额度</span>
                    <span className="v">不适用（本地引擎用你自己的 Key）</span>
                  </div>
                ) : (
                  <div className="quota-meter">
                    <div className="quota-ring">
                      <svg width="78" height="78">
                        <circle cx="39" cy="39" r="32" fill="none" stroke="var(--dm-surface-3)" strokeWidth="6" />
                        <circle
                          cx="39" cy="39" r="32" fill="none"
                          stroke="var(--dm-accent)" strokeWidth="6" strokeLinecap="round"
                          strokeDasharray={201}
                          strokeDashoffset={201 - (quota.usedPct / 100) * 201}
                        />
                      </svg>
                      <div className="ctr">
                        <b>{quota.usedPct}%</b>
                        <span>已用</span>
                      </div>
                    </div>
                    <div className="qm-body">
                      <div className="qm-main">
                        还可排约 <b>{quota.papers}</b> 篇论文
                      </div>
                      <div className="qm-sub">
                        或约 {quota.books} 份 {quota.bookPages} 页标书
                      </div>
                      <div className="qm-hint">按文档篇幅和排版要求估算</div>
                      <button type="button" className="qm-toggle" onClick={() => setQuotaDetail((v) => !v)}>
                        {quotaDetail ? "收起额度说明" : "额度说明"}
                      </button>
                      {quotaDetail && (
                        <div className="qm-mono">
                          剩余 {formatTokens(tokenBalance)} / 共 {formatTokens(tokenTotal)} tokens
                          <br />
                          按一篇 {quota.paperPages} 页论文 {formatTokens(quota.paperTokens)} tokens 估算
                          <br />
                          单篇最多 {quota.maxPages} 页 · 单任务上限 {formatTokens(quota.taskLimit)} tokens
                        </div>
                      )}
                    </div>
                  </div>
                )
              )}
              <div className="kv">
                <span className="k">续期方式</span>
                <span className="v">激活码叠加</span>
              </div>
              <div style={{ display: "flex", gap: 8, marginTop: 14 }}>
                <button
                  className="btn primary sm"
                  style={{ flex: 1 }}
                  onClick={() => navigate("/subscription")}
                >
                  续期 / 升级
                </button>
                <button
                  className="btn sm"
                  style={{ flex: 1 }}
                  onClick={() => {
                    setShowActivateInput(true);
                    setActivateError(null);
                    setActivateSuccess(null);
                  }}
                >
                  输入激活码
                </button>
              </div>
            </div>

            {/* 免费额度 */}
            <div className="card">
              <div className="sec-title">免费额度</div>
              <div className="quota-card">
                <div className="quota-ring">
                  <svg width="78" height="78">
                    <circle
                      cx="39"
                      cy="39"
                      r="32"
                      fill="none"
                      stroke="var(--dm-surface-3)"
                      strokeWidth="6"
                    />
                    <circle
                      cx="39"
                      cy="39"
                      r="32"
                      fill="none"
                      stroke="var(--dm-accent)"
                      strokeWidth="6"
                      strokeLinecap="round"
                      strokeDasharray={201}
                      strokeDashoffset={201 - (freeUsed / Math.max(freeTotal, 1)) * 201}
                    />
                  </svg>
                  <div className="ctr">
                    <b>{freeUsed}</b>
                    <span>/ {freeTotal} 次</span>
                  </div>
                </div>
                <div>
                  <div
                    style={{
                      color: "var(--dm-tx-1)",
                      fontWeight: 510,
                      fontSize: 13,
                      marginBottom: 2,
                    }}
                  >
                    云端排版试用
                  </div>
                  <div className="tiny">
                    只有云端引擎计次；本地引擎用自己的 Key，不计次
                    <br />
                    免费额度保留至会员到期
                  </div>
                  <div className="dots">
                    {Array.from({ length: freeTotal }, (_, i) => i + 1).map((i) => (
                      <i key={i} className={i <= freeUsed ? "on" : ""}></i>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* 在线设备 */}
          <div className="card" style={{ marginTop: 16 }} data-guide="acc-license">
            <div className="sec-title">在线设备 · 最多 2 台</div>
            <div className="device-row">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
                <rect x="3" y="4" width="18" height="12" rx="2" />
                <path d="M8 20h8" />
              </svg>
              <div>
                <div style={{ color: "var(--dm-tx-1)", fontSize: 13, fontWeight: 510 }}>
                  本机 · 当前设备
                </div>
                <div className="tiny">设备指纹: {deviceFp || "加载中…"}</div>
              </div>
              <span className="pill ok" style={{ marginLeft: "auto" }}>
                <span className="dot"></span>当前设备
              </span>
            </div>
          </div>
        </>
      )}

      {/* 激活码弹窗（ez-fade 遮罩 + ez-modal-in 面板，全 linear） */}
      <AnimatePresence>
        {showActivateInput && (
          <motion.div
            key="activate-modal"
            className="modal-overlay"
            variants={overlayVariants}
            initial="hidden"
            animate="shown"
            exit="hidden"
            onClick={(e) => {
              if (e.target === e.currentTarget) setShowActivateInput(false);
            }}
          >
            <motion.section
              className="modal"
              variants={modalVariants}
              initial="hidden"
              animate="shown"
              exit="hidden"
            >
              <div style={{ display: "flex", alignItems: "flex-start", gap: 14, marginBottom: 6 }}>
                <span className="ez-panel-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M4 8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4z" />
                    <path d="M13 7v2M13 11v2M13 15v2" />
                  </svg>
                </span>
                <h2 style={{ flex: 1, margin: 0 }}>输入激活码</h2>
                <button
                  className="ez-panel-x"
                  aria-label="关闭"
                  data-testid="activate-close-x"
                  onClick={() => setShowActivateInput(false)}
                >
                  ×
                </button>
              </div>
              <p>在官方店铺付款后自动发货获得，兑换后有效期将叠加到当前账号。</p>
              <input
                className="code-input"
                placeholder="EZ-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
                disabled={activateLoading}
                value={activateCode}
                onChange={(e) => setActivateCode(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    if (isImeComposing(e.nativeEvent)) return;
                    void handleActivate();
                  }
                }}
              />
              <label className="terms-check">
                <input
                  type="checkbox"
                  disabled={activateLoading}
                  checked={agreeTerms}
                  onChange={(e) => setAgreeTerms(e.target.checked)}
                />
                <span>我已阅读并同意</span>
                <a
                  href="#"
                  onClick={(e) => {
                    e.preventDefault();
                    void openUrl(TERMS_URL);
                  }}
                >
                  《服务条款》
                </a>
                <span>和</span>
                <a
                  href="#"
                  onClick={(e) => {
                    e.preventDefault();
                    void openUrl(PRIVACY_URL);
                  }}
                >
                  《隐私政策》
                </a>
              </label>
              <button
                className="btn primary block"
                style={{ marginTop: 16 }}
                disabled={activateLoading || !activateCode.trim() || !agreeTerms}
                onClick={() => void handleActivate()}
              >
                {activateLoading ? "激活中…" : "激活并叠加时长"}
              </button>
            </motion.section>
          </motion.div>
        )}

        {showPw && (
          <motion.div
            key="pw-modal"
            className="modal-overlay"
            variants={overlayVariants}
            initial="hidden"
            animate="shown"
            exit="hidden"
            onClick={(e) => {
              if (e.target === e.currentTarget) setShowPw(false);
            }}
          >
            <motion.section
              className="modal"
              variants={modalVariants}
              initial="hidden"
              animate="shown"
              exit="hidden"
            >
              <div style={{ display: "flex", alignItems: "flex-start", gap: 14, marginBottom: 6 }}>
                <span className="ez-panel-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="5" y="11" width="14" height="9" rx="2" />
                    <path d="M8 11V8a4 4 0 0 1 8 0v3" />
                  </svg>
                </span>
                <h2 style={{ flex: 1, margin: 0 }}>修改密码</h2>
              </div>
              <p>用旧密码或邮箱验证码确认身份；修改成功后需重新登录。</p>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {pwMode === "old" ? (
                  <PasswordInput
                    className="modal-input"
                    placeholder="旧密码"
                    disabled={pwBusy}
                    value={pwOld}
                    onChange={(e) => setPwOld(e.target.value)}
                  />
                ) : (
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      className="modal-input"
                      style={{ flex: 1 }}
                      inputMode="numeric"
                      maxLength={6}
                      placeholder="6 位邮箱验证码"
                      disabled={pwBusy}
                      value={pwCode}
                      onChange={(e) => setPwCode(e.target.value.replace(/\D/g, ""))}
                    />
                    <button
                      className="btn"
                      disabled={pwBusy || secSending || secCooldown > 0}
                      onClick={() => void handleSendLoginCode()}
                    >
                      {secCooldown > 0 ? `${secCooldown}s` : secSending ? "发送中…" : "发送验证码"}
                    </button>
                  </div>
                )}
                <button
                  className="modal-link"
                  style={{ margin: 0 }}
                  disabled={pwBusy}
                  onClick={() => {
                    setPwMode(pwMode === "old" ? "code" : "old");
                    setPwErr(null);
                  }}
                >
                  {pwMode === "old" ? "没有旧密码？用邮箱验证码" : "改用旧密码"}
                </button>
                <PasswordInput
                  className="modal-input"
                  placeholder="新密码（至少 6 位）"
                  disabled={pwBusy}
                  value={pwNew}
                  onChange={(e) => setPwNew(e.target.value)}
                />
                <PasswordInput
                  className="modal-input"
                  placeholder="再输入一次新密码"
                  disabled={pwBusy}
                  value={pwNew2}
                  onChange={(e) => setPwNew2(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      if (isImeComposing(e.nativeEvent)) return;
                      void handleChangePw();
                    }
                  }}
                />
              </div>
              {pwErr && <div className="activate-msg error">{pwErr}</div>}
              <button
                className="btn primary block"
                style={{ marginTop: 16 }}
                disabled={pwBusy}
                onClick={() => void handleChangePw()}
              >
                {pwBusy ? "提交中…" : "确认修改"}
              </button>
              <button className="modal-link" onClick={() => setShowPw(false)}>
                取消
              </button>
            </motion.section>
          </motion.div>
        )}

        {showDelete && (
          <motion.div
            key="delete-modal"
            className="modal-overlay"
            variants={overlayVariants}
            initial="hidden"
            animate="shown"
            exit="hidden"
            onClick={(e) => {
              if (e.target === e.currentTarget) setShowDelete(false);
            }}
          >
            <motion.section
              className="modal"
              variants={modalVariants}
              initial="hidden"
              animate="shown"
              exit="hidden"
            >
              <div style={{ display: "flex", alignItems: "flex-start", gap: 14, marginBottom: 6 }}>
                <span className="ez-panel-icon danger" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 3 2.5 20h19z" />
                    <path d="M12 10v4M12 17.5v.01" />
                  </svg>
                </span>
                <h2 style={{ flex: 1, margin: 0 }}>注销账号</h2>
              </div>
              <p>
                注销后账号立即匿名化：会员作废、排版历史清除，不可恢复；激活记录按法规以匿名形式留存。如需留档请先「导出我的数据」。请输入密码或邮箱验证码确认。
              </p>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {delMode === "pw" ? (
                  <PasswordInput
                    className="modal-input"
                    placeholder="登录密码"
                    disabled={delBusy}
                    value={delPw}
                    onChange={(e) => setDelPw(e.target.value)}
                  />
                ) : (
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      className="modal-input"
                      style={{ flex: 1 }}
                      inputMode="numeric"
                      maxLength={6}
                      placeholder="6 位邮箱验证码"
                      disabled={delBusy}
                      value={delCode}
                      onChange={(e) => setDelCode(e.target.value.replace(/\D/g, ""))}
                    />
                    <button
                      className="btn"
                      disabled={delBusy || secSending || secCooldown > 0}
                      onClick={() => void handleSendLoginCode()}
                    >
                      {secCooldown > 0 ? `${secCooldown}s` : secSending ? "发送中…" : "发送验证码"}
                    </button>
                  </div>
                )}
                <button
                  className="modal-link"
                  style={{ margin: 0 }}
                  disabled={delBusy}
                  onClick={() => {
                    setDelMode(delMode === "pw" ? "code" : "pw");
                    setDelErr(null);
                  }}
                >
                  {delMode === "pw" ? "忘记密码？用邮箱验证码" : "改用密码确认"}
                </button>
              </div>
              {delErr && <div className="activate-msg error">{delErr}</div>}
              <button
                className="btn danger block"
                style={{ marginTop: 16 }}
                disabled={delBusy}
                onClick={() => void handleDelete()}
              >
                {delBusy ? "注销中…" : "确认注销（不可恢复）"}
              </button>
              <button className="modal-link" onClick={() => setShowDelete(false)}>
                取消
              </button>
            </motion.section>
          </motion.div>
        )}
      </AnimatePresence>

      <style>{`/* AccountView.vue <style scoped> 1:1 平移（class 名保留） */
.account {
  height: 100%; overflow-y: auto;
  padding: 22px 28px 32px;
  display: flex; flex-direction: column; gap: 18px;
}


/* ── 共享组件 ── */
.card {
  background: var(--dm-surface); box-shadow: var(--dm-ring);
  border-radius: var(--dm-radius-lg); padding: 18px 20px;
}
.sec-title {
  font-size: 12px; letter-spacing: .08em; text-transform: uppercase;
  color: var(--dm-tx-4); font-weight: 510; margin-bottom: 12px;
}
.tiny { font-size: 11.5px; color: var(--dm-tx-4); line-height: 1.5; }
.spacer { flex: 1; }
.grid-2-1 { display: grid; grid-template-columns: 1.4fr 1fr; gap: 16px; }

/* 按钮：统一走全局 .btn 体系（自 earlyz-theme.css 平移，react-app 无全局 .btn 时自足） */
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 39px; padding: 0 15px; border: 0; border-radius: 10px;
  background: var(--dm-surface-2); box-shadow: var(--dm-ring);
  color: var(--dm-tx-2); font: inherit; font-weight: 550; cursor: pointer;
  transition: transform .16s linear, background .16s linear, box-shadow .16s linear, filter .16s linear;
}
.btn:hover:not(:disabled) { background: var(--dm-surface-3); transform: translateY(-1px); }
.btn:active:not(:disabled) { transform: translateY(0); }
.btn.primary { background: var(--primary-container); color: var(--on-primary-container); box-shadow: 0 10px 24px var(--brand-accent-line); }
.btn.primary:hover:not(:disabled) { filter: brightness(1.04); }
.btn.secondary { background: var(--surface-hover); box-shadow: var(--dm-ring); }
.btn.ghost { background: transparent; box-shadow: none; }
.btn.ghost:hover:not(:disabled) { background: var(--surface-hover); }
.btn.danger { background: var(--danger-soft); color: var(--dm-danger); box-shadow: none; }
.btn.block { width: 100%; }
.btn.sm { min-height: 31px; padding: 0 13px; border-radius: 8px; font-size: 12.5px; }
.btn.lg { min-height: 47px; padding: 0 22px; border-radius: 12px; font-size: 15px; }
.btn:disabled { opacity: .55; cursor: default; transform: none; }

/* 全局工具类（自 earlyz-theme.css 平移） */
.dm-mono {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}

/* 身份卡 */
.id-card { display: flex; align-items: center; gap: 16px; }
.avatar {
  width: 40px; height: 40px; border-radius: 50%; flex-shrink: 0;
  background: var(--dm-accent-soft); box-shadow: inset 0 0 0 1px var(--dm-accent-line);
  color: var(--dm-accent); display: grid; place-items: center;
  font-size: 16px; font-weight: 600;
}
.id-email { color: var(--dm-tx-1); font-weight: 590; font-size: 15px; }
.id-label { font-size: 13px; color: var(--dm-tx-3); }

/* KV */
.kv { display: flex; justify-content: space-between; align-items: center; padding: 9px 0;
  box-shadow: 0 -1px 0 0 var(--dm-bd-sub) inset; font-size: 13px; }
.kv:first-child { box-shadow: none; }
.kv .k { color: var(--dm-tx-3); }
.kv .v { color: var(--dm-tx-1); font-weight: 510; }
.kv .v.accent { color: var(--dm-accent); }
.kv .v.mono { font-family: 'JetBrains Mono', monospace; font-size: 12px; }

/* 免费额度环形 */
/* 会员额度面板（2026-11-21）：圆环百分比 + 篇数；token 明细折叠 */
.quota-meter { display: flex; align-items: center; gap: 16px; padding: 12px 0 4px; }
.qm-body { min-width: 0; }
.qm-main { font-size: 13.5px; font-weight: 510; color: var(--dm-tx-1); }
.qm-main b { font-size: 19px; font-weight: 620; color: var(--dm-accent); margin: 0 2px; font-variant-numeric: tabular-nums; }
.qm-sub { margin-top: 3px; font-size: 11px; line-height: 16px; color: var(--dm-tx-3); }
.qm-hint { margin-top: 2px; font-size: 10.5px; line-height: 15px; color: var(--dm-tx-4); }
.qm-toggle {
  margin-top: 6px; padding: 0; border: 0; background: none; cursor: pointer;
  font: inherit; font-size: 11px; color: var(--dm-accent);
}
.qm-toggle:hover { text-decoration: underline; }
.qm-mono {
  margin-top: 6px; font-family: 'JetBrains Mono', monospace;
  font-size: 10.5px; line-height: 16px; color: var(--dm-tx-4); font-variant-numeric: tabular-nums;
}
.quota-card { display: flex; align-items: center; gap: 18px; }
.quota-ring { position: relative; width: 78px; height: 78px; flex-shrink: 0; }
.quota-ring svg { transform: rotate(-90deg); }
.quota-ring .ctr {
  position: absolute; inset: 0; display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 2px; text-align: center; line-height: 1;
}
.quota-ring .ctr b { font-size: 22px; color: var(--dm-tx-1); font-weight: 590; line-height: 1; display: block; }
.quota-ring .ctr span { font-size: 10px; color: var(--dm-tx-4); line-height: 1; display: block; }
.dots { display: flex; gap: 6px; margin-top: 8px; }
.dots i { width: 22px; height: 6px; border-radius: 3px; background: var(--dm-surface-3); }
.dots i.on { background: var(--dm-accent); box-shadow: 0 0 8px var(--brand-accent-line); }

/* Pill */
.pill {
  display: inline-flex; align-items: center; gap: 6px; font-size: 11px;
  padding: 3px 10px; border-radius: 9999px; box-shadow: var(--dm-ring); color: var(--dm-tx-3);
}
.pill.brand { color: var(--primary); background: var(--brand-accent-soft); box-shadow: inset 0 0 0 1px var(--brand-accent-line); }
.pill.ok { color: var(--dm-ok); background: var(--dm-ok-soft); box-shadow: inset 0 0 0 1px var(--success-soft); }
.pill .dot { width: 6px; height: 6px; border-radius: 50%; }
.pill.brand .dot { background: var(--primary); }
.pill.ok .dot { background: var(--dm-ok); }
.pill.sm { font-size: 10.5px; }

/* 设备 */
.device-row {
  display: flex; align-items: center; gap: 12px; padding: 12px 0;
  box-shadow: 0 -1px 0 0 var(--dm-bd-sub) inset;
}
.device-row:first-child { box-shadow: none; padding-top: 0; }
.device-row svg { width: 20px; height: 20px; color: var(--dm-tx-4); flex-shrink: 0; }

/* 历史表 */
.history-section { margin-top: 2px; }
.tbl { width: 100%; border-collapse: collapse; font-size: 13px; }
.tbl th { text-align: left; font-size: 11px; letter-spacing: .06em; text-transform: uppercase;
  color: var(--dm-tx-4); font-weight: 500; padding: 0 12px 10px; }
.tbl td { padding: 11px 12px; color: var(--dm-tx-2); box-shadow: 0 -1px 0 0 var(--dm-bd-sub) inset; }
.tbl tr:hover td { background: var(--dm-surface); }
.tbl .fname { color: var(--dm-tx-1); font-weight: 510; }

.empty-overlay { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 24px; }
.loading-ring { width: 20px; height: 20px; border: 2px solid var(--dm-surface-3); border-top-color: var(--dm-accent); border-radius: 50%; animation: spin .7s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ── 激活码 ── */
.activate-section {
  margin-top: 14px;
  padding: 14px;
  background: var(--dm-surface-2);
  border-radius: var(--dm-radius);
  box-shadow: var(--dm-ring);
}
.activate-field {
  display: flex; gap: 8px; align-items: center;
}
.activate-field input {
  flex: 1;
  padding: 8px 12px;
  border: none; border-radius: 6px;
  background: var(--dm-surface);
  color: var(--dm-tx-1);
  font-size: 13px; font-family: 'JetBrains Mono', monospace;
  outline: none;
  box-shadow: inset 0 0 0 1px var(--dm-accent-line);
}
.activate-field input:focus { box-shadow: 0 0 0 1px var(--dm-accent-line), 0 0 0 3px var(--dm-accent-soft); }
.activate-field input::placeholder { color: var(--dm-tx-4); font-family: inherit; }
.activate-msg {
  margin-top: 10px; padding: 8px 11px; border-radius: 7px;
  font-size: 12.5px; line-height: 1.5;
}
.activate-msg.error { color: var(--dm-danger); background: var(--danger-soft); }
.activate-msg.success { color: var(--dm-ok); background: var(--dm-ok-soft); }

/* ── 激活弹窗 ── */
.modal-overlay {
  position: fixed; inset: 0; z-index: 9000;
  background: rgba(15, 17, 20, 0.42); backdrop-filter: blur(6px) saturate(1.1);
  display: grid; place-items: center;
}
.modal {
  width: 440px; max-width: 92vw; padding: 22px;
  border: 1px solid var(--dm-line); border-radius: 14px;
  background: var(--dm-bg-2); box-shadow: 0 24px 70px -12px rgba(0, 0, 0, 0.28), 0 0 0 1px rgba(0, 0, 0, 0.03);
}
.modal h2 { margin: 0 0 6px; font-size: 15px; font-weight: 600; color: var(--dm-tx-1); }
.modal > p { margin: 0 0 18px; color: var(--dm-tx-4); font-size: 12.5px; line-height: 1.6; }
/* 危险确认钮（注销）：实心红、白字——危险操作必须一眼可见（2026-09-23；主题 danger #93000a 过暗曾被评「发灰」，改警示亮度红） */
.btn.danger.block { background: #d32f2f; color: #fff; border: 0; }
.btn.danger.block:hover { background: #b71c1c; }
.btn.danger.block:disabled { opacity: .55; }
.code-input {
  width: 100%; padding: 14px 12px; border: 1px solid var(--dm-line); border-radius: 8px; outline: none;
  background: var(--dm-surface);
  color: var(--dm-tx-1); text-align: center; font-size: 16px;
  letter-spacing: .1em; text-transform: uppercase; font-family: inherit;
}
.code-input:focus { border-color: var(--dm-accent-line); box-shadow: 0 0 0 3px var(--dm-accent-soft); }
.modal-input {
  width: 100%; padding: 11px 12px; border: 1px solid var(--dm-line); border-radius: 8px; outline: none;
  background: var(--dm-surface);
  color: var(--dm-tx-1); font-size: 13.5px; font-family: inherit;
}
.modal-input:focus { border-color: var(--dm-accent-line); box-shadow: 0 0 0 3px var(--dm-accent-soft); }
.modal-input::placeholder { color: var(--dm-tx-4); }
.terms-check { display: flex; align-items: center; gap: 5px; margin-top: 14px; font-size: 12px; color: var(--dm-tx-3); cursor: pointer; user-select: none; flex-wrap: wrap; }
.terms-check input { accent-color: var(--dm-accent); cursor: pointer; }
.terms-check a { color: var(--dm-accent); text-decoration: none; }
.terms-check a:hover { color: var(--dm-accent); }
.modal-link {
  display: block; width: 100%; margin-top: 14px; border: 0; background: none;
  color: var(--dm-accent); cursor: pointer; font: inherit; font-size: 12px; text-align: center;
}

/* 激活弹窗弹出/收起（配合全局 ez-fade 遮罩过渡；React 端由 AnimatePresence/motion 等价实现） */
.ez-fade-enter-active .modal { animation: ez-modal-in .32s linear both; }
.ez-fade-leave-active .modal { transition: opacity .18s linear, transform .18s linear; transform: translateY(8px) scale(0.97); }
@keyframes ez-modal-in {
  from { opacity: 0; transform: translateY(12px) scale(0.96); }
  60%  { opacity: 1; }
  to   { opacity: 1; transform: translateY(0) scale(1); }
}
`}</style>
      </div>
      </div>
    </dialog>
  );
}
