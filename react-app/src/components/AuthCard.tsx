// AuthCard：登录/注册卡片（单源组件，2026-09-22 登录注册重构）
// 只在 /welcome 全屏欢迎页使用；从 AccountView 抽出表单逻辑与样式
// 视觉修复：「D」头像 → 早睡 Z 标；无英文 eyebrow；密码提示按模式区分
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { PasswordInput } from "@/components/PasswordInput";
import { useAuthStore, useIsLoggedIn } from "@/stores/auth";
import { notify } from "@/lib/notify";
import { invoke } from "@/lib/tauri";
import { TERMS_URL, PRIVACY_URL, sendEmailCode, verifyRegisterCode } from "@/lib/api";
import elaryzLogo from "@/assets/elaryz_logo.png";

interface AuthCardProps {
  /** 「此操作需要登录」提示条文案（会员动作拉起时传入） */
  reason?: string | null;
  /** 登录/注册成功回调（跳回触发点） */
  onSuccess?: () => void;
  /** 卡片下方附加内容（可选） */
  children?: ReactNode;
}

export default function AuthCard({ reason, onSuccess, children }: AuthCardProps) {
  const login = useAuthStore((s) => s.login);
  const loginWithCode = useAuthStore((s) => s.loginWithCode);
  const register = useAuthStore((s) => s.register);

  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  // 邮箱 = 本地部分 + 后缀（2026-09-23）：默认 qq.com，可选常用后缀或自定义
  const [emailUser, setEmailUser] = useState("");
  const [emailDomain, setEmailDomain] = useState("qq.com");
  const domainOptionsId = useId();
  const loginEmail =
    emailUser.trim() && emailDomain.trim()
      ? `${emailUser.trim()}@${emailDomain.trim().replace(/^@/, "")}`
      : "";
  const [loginPassword, setLoginPassword] = useState("");
  const [loginConfirm, setLoginConfirm] = useState("");
  // 错误提示单通道 = toast（2026-09-23 用户拍板：toast 是唯一提示通道，行内红条已删）
  const [, setLoginError] = useState<string | null>(null);
  const [loginLoading, setLoginLoading] = useState(false);
  const [agreeAuthTerms, setAgreeAuthTerms] = useState(false);
  const [codeLogin, setCodeLogin] = useState(false); // 登录方式：false=密码 true=验证码
  const [emailCode, setEmailCode] = useState("");
  const [codeSending, setCodeSending] = useState(false);
  const [codeCooldown, setCodeCooldown] = useState(0);
  const [regStep, setRegStep] = useState<"verify" | "password">("verify"); // 注册流程（先验后建号）：verify=验证邮箱 password=设置密码
  const [regTicket, setRegTicket] = useState(""); // 邮箱验证票据（/register/verify 签发，10 分钟）
  const isLoggedIn = useIsLoggedIn();

  // 切换方向（登录↔注册 / 注册步骤 前进·后退）→ 内容滑动方向 + 卡片高度平滑过渡（2026-10-04）
  const [swapDir, setSwapDir] = useState<"fwd" | "back">("fwd");
  const cardRef = useRef<HTMLDivElement | null>(null);
  const swapRef = useRef<HTMLDivElement | null>(null);
  const leaveHostRef = useRef<HTMLDivElement | null>(null);
  const lastCardH = useRef(0);

  // 模式/步骤切换时卡片高度平滑过渡（内容高度变化不再瞬跳；支持动画中途被打断）
  // 切换前的高度由 captureH() 在事件处理里捕获（渲染后 DOM 已是新高度，事后无法回读旧值）
  useLayoutEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const prev = lastCardH.current;
    el.style.transition = "none";
    el.style.height = "";
    const h = el.offsetHeight; // 新内容自然高度
    el.style.transition = "";
    lastCardH.current = 0;
    if (!prev || Math.abs(h - prev) < 1) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    el.style.height = prev + "px";
    el.style.overflow = "hidden";
    void el.offsetHeight;
    el.style.transition = "height .26s cubic-bezier(.22, .75, .28, 1)";
    el.style.height = h + "px";
    const done = () => {
      el.style.transition = "";
      el.style.height = "";
      el.style.overflow = "";
      el.removeEventListener("transitionend", done);
    };
    el.addEventListener("transitionend", done);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authMode, regStep]);

  // 已登录态进入卡片 → 视为流程完成，直接送回目标（原 WelcomeView 整页守卫的职责迁移至此）
  // 先验后建号下注册完成才登录，验证/设密码两步都在未登录态，不会被这守卫踢下台
  useEffect(() => {
    if (isLoggedIn) onSuccess?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoggedIn]);

  // 登录 / 注册共用：后缀原框可选常用值，也可直接输入，不再另起自定义输入行。
  const emailField = (
    <div className="field">
      <label>邮箱</label>
      <div className="email-row">
        <input
          type="text"
          inputMode="email"
          placeholder="邮箱名"
          disabled={loginLoading}
          autoComplete="email"
          value={emailUser}
          onChange={(e) => setEmailUser(e.target.value.replace(/[@\s]/g, ""))}
        />
        <div className="email-domain">
          <span className="domain-prefix" aria-hidden="true">@</span>
          <input
            type="text"
            className="domain-input"
            list={domainOptionsId}
            aria-label="邮箱后缀"
            title="选择或输入邮箱后缀"
            placeholder="选择或输入后缀"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            disabled={loginLoading}
            value={emailDomain}
            onChange={(e) => setEmailDomain(e.target.value.replace(/[@\s]/g, ""))}
          />
          <datalist id={domainOptionsId}>
            {["qq.com", "163.com", "126.com", "gmail.com", "outlook.com", "hotmail.com", "foxmail.com", "sina.com"].map((domain) => (
              <option key={domain} value={domain} />
            ))}
          </datalist>
        </div>
      </div>
    </div>
  );

  function startCooldown() {
    setCodeCooldown(60);
    const t = setInterval(() => {
      setCodeCooldown((v) => {
        if (v <= 1) {
          clearInterval(t);
          return 0;
        }
        return v - 1;
      });
    }, 1000);
  }

  async function handleSendCode(purpose: "register" | "verify" | "login") {
    if (!loginEmail) return;
    setCodeSending(true);
    try {
      await sendEmailCode(loginEmail, purpose);
      notify("success", "验证码已发送，请查收邮箱");
      startCooldown();
    } catch (e: unknown) {
      notify("error", "发送失败: " + ((e as { message?: string }).message || ""));
    } finally {
      setCodeSending(false);
    }
  }

  /** 注册第一步：验证邮箱换注册票据（先验后建号，此时还没有账号） */
  async function handleVerifyRegister() {
    setLoginError(null);
    if (!loginEmail) {
      notify("error", "请先填写邮箱");
      return;
    }
    if (emailCode.length !== 6) {
      notify("error", "请输入 6 位邮箱验证码");
      return;
    }
    setLoginLoading(true);
    try {
      const ticket = await verifyRegisterCode(loginEmail, emailCode);
      setRegTicket(ticket);
      prepareSwap("fwd");
      setRegStep("password");
      setLoginError(null);
    } catch (e: unknown) {
      const msg = (e as { message?: string }).message || "";
      setLoginError(msg || "验证失败");
      notify("error", "验证失败: " + msg);
    } finally {
      setLoginLoading(false);
    }
  }

  /** 注册第二步：票据 + 密码 → 创建账号（建号即已验证） */
  async function handleRegisterPassword() {
    setLoginError(null);
    if (loginPassword !== loginConfirm) {
      notify("error", "两次密码不一致");
      return;
    }
    if (!regTicket) {
      notify("error", "请先完成邮箱验证");
      prepareSwap("back");
      setRegStep("verify");
      return;
    }
    if (!agreeAuthTerms) {
      notify("error", "请先阅读并同意《服务条款》与《隐私政策》");
      return;
    }
    setLoginLoading(true);
    try {
      await register(regTicket, loginPassword);
      notify("success", "注册成功！获得3次免费排版");
      onSuccess?.();
    } catch (e: unknown) {
      const msg = (e as { message?: string }).message || "";
      setLoginError(msg || "注册失败");
      notify("error", "注册失败: " + msg);
    } finally {
      setLoginLoading(false);
    }
  }

  /** 收不到验证码：人工兜底通道（写信给支持邮箱） */
  function contactSupport() {
    void openUrl("mailto:3394833611@qq.com?subject=早睡注册验证收不到邮件");
  }

  /** 打开外部链接（系统浏览器；浏览器环境回退 window.open） */
  async function openUrl(url: string) {
    try {
      await invoke("plugin:shell|open", { path: url });
    } catch {
      window.open(url, "_blank");
    }
  }

  /** 登录表单提交（注册流程见 handleVerifyRegister / handleRegisterPassword） */
  async function handleSubmit() {
    setLoginError(null);
    if (!loginEmail) {
      notify("error", "请填写邮箱");
      return;
    }
    if (codeLogin && emailCode.length !== 6) {
      notify("error", "请输入 6 位邮箱验证码");
      return;
    }
    setLoginLoading(true);
    try {
      if (codeLogin) {
        await loginWithCode(loginEmail, emailCode);
      } else {
        await login(loginEmail, loginPassword);
      }
      notify("success", "登录成功");
      onSuccess?.();
    } catch (e: unknown) {
      const msg = (e as { message?: string }).message || "";
      setLoginError(msg || "登录失败");
      notify("error", "登录失败: " + msg);
    } finally {
      setLoginLoading(false);
    }
  }

  /** 切换动效：捕获高度 + 旧内容克隆滑出（页面切走），并定方向 */
  function prepareSwap(dir: "fwd" | "back") {
    lastCardH.current = cardRef.current?.offsetHeight ?? 0; // 高度平滑过渡用
    setSwapDir(dir);
    const src = swapRef.current;
    const host = leaveHostRef.current;
    if (!src || !host) return;
    host.replaceChildren();
    const clone = src.cloneNode(true) as HTMLElement;
    // 受控输入的实际值在 property 里（属性可能是空的），克隆体逐一复制
    const srcInputs = src.querySelectorAll("input");
    clone.querySelectorAll("input").forEach((ci, i) => {
      const si = srcInputs[i] as HTMLInputElement | undefined;
      if (si) { ci.value = si.value; ci.checked = si.checked; }
    });
    clone.classList.add(dir === "fwd" ? "leave-fwd" : "leave-back");
    host.appendChild(clone);
    window.setTimeout(() => {
      if (host.contains(clone)) host.removeChild(clone);
    }, 360);
  }

  function switchMode(m: "login" | "register") {
    prepareSwap(m === "register" ? "fwd" : "back");
    setAuthMode(m);
    setLoginError(null);
    setRegStep("verify");
    setRegTicket("");
    setEmailCode("");
  }

  return (
    <div className="auth-wrap">
      <div className="auth-card" ref={cardRef}>
        {reason && <div className="reason-banner">{reason}</div>}
        <img className="logo-l" src={elaryzLogo} alt="早睡 (EarlyZ)" />
        {/* 登录↔注册 / 注册步骤切换 = 页面切走：新内容滑入 + 旧内容克隆滑出（2026-10-04） */}
        <div className="auth-swap-wrap">
        <div className="auth-leave" ref={leaveHostRef} aria-hidden="true"></div>
        <div className="auth-swap" key={`${authMode}-${regStep}`} data-dir={swapDir} ref={swapRef}>
        <h2>{authMode === "register" ? "创建 早睡 (EarlyZ) 账号" : "欢迎回到 早睡 (EarlyZ)"}</h2>
        <p className="sub">
          {authMode === "register"
            ? regStep === "verify"
              ? "第一步：验证邮箱（验证通过后才创建账号）"
              : "第二步：设置密码，注册即送 3 次完整排版任务"
            : "登录以同步你的会员与排版历史"}
        </p>

        {authMode === "register" ? (
          <form
            className="auth-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (regStep === "verify") {
                void handleVerifyRegister();
              } else {
                void handleRegisterPassword();
              }
            }}
          >
            {regStep === "verify" ? (
              <>
                {emailField}
                <div className="field">
                  <label>邮箱验证码</label>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      style={{ flex: 1 }}
                      inputMode="numeric"
                      maxLength={6}
                      placeholder="6 位数字"
                      disabled={loginLoading}
                      value={emailCode}
                      onChange={(e) => setEmailCode(e.target.value.replace(/\D/g, ""))}
                    />
                    <button
                      type="button"
                      className="btn"
                      style={{ minHeight: 36 }}
                      disabled={loginLoading || codeSending || codeCooldown > 0 || !loginEmail}
                      onClick={() => void handleSendCode("register")}
                    >
                      {codeCooldown > 0 ? `${codeCooldown}s` : codeSending ? "发送中…" : "发送验证码"}
                    </button>
                  </div>
                </div>
                <div className="free-hint" style={{ marginTop: -4 }}>
                  <a onClick={() => contactSupport()}>收不到验证码？联系支持</a>
                </div>
                
                <button
                  type="submit"
                  className="btn primary block"
                  style={{ marginTop: 6 }}
                  disabled={loginLoading || emailCode.length !== 6}
                >
                  {loginLoading ? <span>处理中…</span> : <span>下一步</span>}
                </button>
                <div className="free-hint" style={{ marginTop: 10 }}>
                  已有账号？
                  <a onClick={() => switchMode("login")}>去登录</a>
                </div>
              </>
            ) : (
              <>
                <div className="field">
                  <label>密码</label>
                  <PasswordInput
                    placeholder="至少 6 位"
                    disabled={loginLoading}
                    autoComplete="new-password"
                    value={loginPassword}
                    onChange={(e) => setLoginPassword(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>确认密码</label>
                  <PasswordInput
                    placeholder="再次输入密码"
                    disabled={loginLoading}
                    autoComplete="new-password"
                    value={loginConfirm}
                    onChange={(e) => setLoginConfirm(e.target.value)}
                  />
                </div>
                <label className="terms-check auth-terms">
                  <input
                    type="checkbox"
                    disabled={loginLoading}
                    checked={agreeAuthTerms}
                    onChange={(e) => setAgreeAuthTerms(e.target.checked)}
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
                  type="submit"
                  className="btn primary block"
                  style={{ marginTop: 6 }}
                  disabled={loginLoading || !agreeAuthTerms}
                >
                  {loginLoading ? <span>处理中…</span> : <span>注册并领取免费额度</span>}
                </button>
                <div className="free-hint" style={{ marginTop: 10 }}>
                  <a onClick={() => { prepareSwap("back"); setRegStep("verify"); }}>上一步</a>
                  <span style={{ margin: "0 6px" }}>·</span>
                  已有账号？
                  <a onClick={() => switchMode("login")}>去登录</a>
                </div>
              </>
            )}
          </form>
        ) : (
          <>
        {/* 2026-09-25 入口单源收敛：注册唯一入口=底部「立即注册领 3 次免费」，顶部登录/注册切换组已删 */}
        <form
          className="auth-form"
          onSubmit={(e) => {
            e.preventDefault();
            void handleSubmit();
          }}
        >
          {emailField}
          {!codeLogin && (
            <div className="field">
              <label>密码</label>
              <PasswordInput
                placeholder="输入密码"
                disabled={loginLoading}
                autoComplete="current-password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
              />
            </div>
          )}
          {authMode === "login" && codeLogin && (
            <div className="field">
              <label>邮箱验证码</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  style={{ flex: 1 }}
                  inputMode="numeric"
                  maxLength={6}
                  placeholder="6 位数字"
                  disabled={loginLoading}
                  value={emailCode}
                  onChange={(e) => setEmailCode(e.target.value.replace(/\D/g, ""))}
                />
                <button
                  type="button"
                  className="btn"
                  style={{ minHeight: 36 }}
                  disabled={loginLoading || codeSending || codeCooldown > 0 || !loginEmail}
                  onClick={() => void handleSendCode("login")}
                >
                  {codeCooldown > 0
                    ? `${codeCooldown}s`
                    : codeSending
                      ? "发送中…"
                      : "发送验证码"}
                </button>
              </div>
            </div>
          )}
          {authMode === "login" && (
            <div className="free-hint" style={{ marginTop: -4 }}>
              <a
                onClick={() => {
                  setCodeLogin(!codeLogin);
                  setEmailCode("");
                }}
              >
                {codeLogin ? "改用密码登录" : "忘记密码？用验证码登录"}
              </a>
            </div>
          )}

          <label className="terms-check auth-terms">
            <input
              type="checkbox"
              disabled={loginLoading}
              checked={agreeAuthTerms}
              onChange={(e) => setAgreeAuthTerms(e.target.checked)}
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
            type="submit"
            className="btn primary block"
            style={{ marginTop: 6 }}
            disabled={loginLoading || !agreeAuthTerms}
          >
            {loginLoading ? (
              <span>处理中…</span>
            ) : (
              <span>登录</span>
            )}
          </button>
        </form>

        <div className="free-hint">
          还没有账号？
          <a onClick={() => switchMode("register")}>立即注册领 3 次免费</a>
        </div>
          </>
        )}
        </div>
        </div>
        <p className="auth-foot">
          <span className="svc">
            <span className="dot"></span>原始文件在本机处理；选择云端引擎时仅发送完成排版所需上下文
          </span>
        </p>
        {children}
      </div>

      <style>{`/* 登录卡样式（自 AccountView 迁移，class 名保留） */
.auth-wrap { max-width: 420px; margin: 0 auto; width: 100%; }
.auth-card {
  /* 页面互推动画需两层不透明互相遮挡 → 卡面取 --dm-surface 的等效实色（亮/暗两套） */
  --auth-page: color-mix(in srgb, var(--content-bg) 97.5%, #000 2.5%);
  background: var(--auth-page); box-shadow: var(--dm-ring), 0 12px 32px rgba(16, 18, 28, .07);
  border-radius: var(--dm-radius-lg); padding: 32px 30px 26px; overflow: hidden;
}
.dark .auth-card { --auth-page: color-mix(in srgb, var(--content-bg) 96.2%, #fff 3.8%); }
.reason-banner {
  margin: -6px 0 14px; padding: 9px 12px; border-radius: 8px;
  background: var(--dm-accent-soft); color: var(--dm-accent);
  font-size: 12.5px; text-align: center;
}
.logo-l {
  width: 150px; height: auto; display: block; margin: 0 auto 16px;
}
.auth-card h2 { text-align: center; font-size: 21px; margin-bottom: 5px; font-weight: 650; letter-spacing: -.01em; color: var(--dm-tx-1); }
.auth-card .sub { text-align: center; color: var(--dm-tx-3); font-size: 12.5px; margin-bottom: 20px; }
.auth-form { display: flex; flex-direction: column; gap: 14px; }
/* 登录/注册/注册步骤切换 = 页面切走：新内容滑入 + 旧内容克隆滑出（2026-10-04 用户点名）
   两层各带不透明底色互相遮挡（iOS 式页面互推），不做透明度渐变以免混杂 */
.auth-swap-wrap { position: relative; overflow: hidden; margin: 0 -6px; padding: 0 6px; }
.auth-leave { position: absolute; top: 0; left: 6px; right: 6px; pointer-events: none; }
.auth-swap, .auth-leave > * { background: var(--auth-page); }
.auth-swap { animation: auth-in-fwd .3s cubic-bezier(.32, .72, .28, 1); }
.auth-swap[data-dir="back"] { animation-name: auth-in-back; }
.auth-leave .leave-fwd { animation: auth-out-fwd .3s cubic-bezier(.32, .72, .28, 1) both; }
.auth-leave .leave-back { animation: auth-out-back .3s cubic-bezier(.32, .72, .28, 1) both; }
@keyframes auth-in-fwd { from { transform: translateX(100%); } }
@keyframes auth-in-back { from { transform: translateX(-100%); } }
@keyframes auth-out-fwd { to { transform: translateX(-100%); } }
@keyframes auth-out-back { to { transform: translateX(100%); } }
@media (prefers-reduced-motion: reduce) {
  .auth-swap, .auth-leave .leave-fwd, .auth-leave .leave-back { animation: none; }
  .auth-leave { display: none; }
}
.field { display: flex; flex-direction: column; gap: 6px; }
.field label { font-size: 12px; color: var(--dm-tx-4); font-weight: 510; }
.field input {
  padding: 10px 12px; border: none; border-radius: 6px; outline: none;
  background: var(--dm-surface-2); box-shadow: var(--dm-ring);
  color: var(--dm-tx-1); font-size: 13px; font-family: inherit;
}
.field input:focus { box-shadow: 0 0 0 1px var(--dm-accent-line), 0 0 0 4px var(--dm-accent-soft); }
.field input::placeholder { color: var(--dm-tx-4); }
/* 后缀原框可编辑，@ 常驻前缀；常用候选由原生 datalist 提供。 */
.email-row { display: flex; gap: 8px; min-width: 0; }
.email-row > input { flex: 1; min-width: 0; }
.email-domain { position: relative; flex: 0 0 46%; min-width: 0; max-width: 164px; }
.domain-prefix { position: absolute; left: 10px; top: 50%; transform: translateY(-50%); color: var(--dm-tx-3); font-size: 13px; pointer-events: none; }
.field .domain-input { width: 100%; min-width: 0; padding-left: 21px; padding-right: 8px; font-size: 12.5px; }
.domain-input::-webkit-calendar-picker-indicator { opacity: .65; cursor: pointer; }
.login-err { font-size: 12px; color: var(--dm-danger); background: var(--danger-soft); padding: 8px 11px; border-radius: 7px; }
.free-hint { margin-top: 16px; text-align: center; font-size: 12.5px; color: var(--dm-tx-2); display: flex; align-items: center; justify-content: center; gap: 5px; }
.free-hint .ic-gift { color: var(--dm-accent); flex-shrink: 0; }
.free-hint b { color: var(--dm-accent); }
.free-hint a { color: var(--dm-accent); cursor: pointer; text-decoration: none; }
.auth-foot { text-align: center; margin: 18px -30px -26px; padding: 13px 30px 14px; border-top: 1px solid var(--dm-bd-sub); background: var(--dm-surface-2); font-size: 11.5px; color: var(--dm-tx-3); line-height: 1.6; text-wrap: balance; }
.auth-foot .svc { margin-top: 0; }
.svc {
  display: inline-flex; align-items: center; gap: 7px; font-size: 12px; color: var(--dm-tx-3);
  margin-top: 8px; justify-content: center;
}
.svc .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--dm-ok); box-shadow: 0 0 7px var(--dm-ok); }
.terms-check { display: flex; align-items: center; gap: 5px; margin-top: 14px; font-size: 12px; color: var(--dm-tx-3); cursor: pointer; user-select: none; flex-wrap: wrap; }
.terms-check input { accent-color: var(--dm-accent); cursor: pointer; }
.terms-check a { color: var(--dm-accent); text-decoration: none; }
/* 按钮：统一全局 .btn 体系（react-app 无全局 .btn 时自足） */
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 39px; padding: 0 15px; border: 0; border-radius: 10px;
  background: var(--dm-surface-2); box-shadow: var(--dm-ring);
  color: var(--dm-tx-2); font: inherit; font-weight: 550; cursor: pointer;
  transition: transform .16s linear, background .16s linear, box-shadow .16s linear, filter .16s linear;
}
.btn:hover:not(:disabled) { background: var(--dm-surface-3); transform: translateY(-1px); }
.btn:active:not(:disabled) { transform: translateY(0); }
.btn.primary, .btn.primary:hover:not(:disabled) { background: var(--primary); color: #fff; box-shadow: 0 8px 20px rgba(73, 75, 214, .28); }
.dark .btn.primary, .dark .btn.primary:hover:not(:disabled) { color: #14161c; box-shadow: 0 8px 20px rgba(0, 0, 0, .38); }
.btn.primary:hover:not(:disabled) { filter: brightness(1.06); }
.btn.block { width: 100%; }
.btn:disabled { opacity: .55; cursor: default; transform: none; }
`}</style>
    </div>
  );
}
