// SubscriptionView（React 版）：1:1 平移 earlyz-app/src/views/SubscriptionView.vue（606 行）
// 会员订阅页：双线定价卡（早睡 (EarlyZ) LLM / 本地LLM）、发牌动画、3D tilt + sheen 扫光 + holo 全息层、
// 确认购买弹框、激活码弹框、激活成功反馈、全部购买渠道抽屉。
// 平移差异：
//  - Vue Transition/transition 类 → motion/react AnimatePresence（时长取源 CSS 值，全 linear）
//  - sheen 扫光源为 ease-in-out → 按全库动效口径改 linear（唯一曲线改动）
//  - earlyz-theme.css 尚未全量平移进 index.css：缺失 --dm-* token、全局 .btn 体系、plan-holo 全息层
//    在组件 <style> 内兜底（值逐字取自 earlyz-theme.css；React 端主题 class 为 .dark）
import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { invoke } from "@/lib/tauri";
import { isImeComposing } from "@/lib/ime";
import { useNativeDialog } from "@/hooks/use-native-dialog";
import { PLAN_DEFS, type PlanInfo } from "@/lib/plans";
import { activateCard, PRIVACY_URL, TERMS_URL } from "@/lib/api";
import {
  useAuthStore,
  useDaysRemaining,
  useIsByok,
  useIsLoggedIn,
  useIsMember,
} from "@/stores/auth";
import { notify as toast } from "@/lib/notify";
import taobaoQr from "@/assets/taobao-shop-qr.png";

/** 打开外部链接（系统浏览器） */
const openUrl = (url: string) => invoke("plugin:shell|open", { path: url });

function priceAmount(price: string): string {
  return price.match(/[0-9.]+/)?.[0] ?? price;
}

/** 折扣节省金额：origPrice - price，无折扣返回空串 */
function savedAmount(plan: { origPrice?: string; price: string }): string {
  if (!plan.origPrice) return "";
  const orig = Number(priceAmount(plan.origPrice));
  const now = Number(priceAmount(plan.price));
  if (!Number.isFinite(orig) || !Number.isFinite(now) || orig <= now) return "";
  return String(Math.round(orig - now));
}

/** 单张定价卡：A 素面克制（2026-11-26 用户拍板）——发牌进场保留，3D tilt/扫光/holo 全息层退役 */
function PlanCard({
  plan,
  onConfirm,
}: {
  plan: PlanInfo;
  onConfirm: (plan: PlanInfo) => void;
}) {
  const rarity = plan.days === 7 ? "rare" : plan.days === 30 ? "gold" : "common";

  return (
    <article
      className={`plan ${rarity}${plan.hero ? " hero" : ""}${plan.discount ? " discount-on" : ""}`}
      data-guide="s-plans"
      style={{ "--plan-color": plan.color } as CSSProperties}
    >
      {plan.badge && <span className="badge">{plan.badge}</span>}
      <div className="plan-name">{plan.label}</div>
      <div className="price">
        {plan.discount && <span className="discount-tag">{plan.discount}</span>}
        <span className="price-now"><span>¥</span><b>{priceAmount(plan.price)}</b></span>
        <span className="orig-group">{plan.origPrice && <s className="orig-price">¥{priceAmount(plan.origPrice)}</s>}<small>/ {plan.days} 天</small></span>
      </div>
      <div className="perday">{plan.perday}{savedAmount(plan) && <em className="save-tip">立省 ¥{savedAmount(plan)}</em>}</div>
      <ul>
        {plan.features.map(f => <li key={f}><span className="check">✓</span>{f}</li>)}
      </ul>
      <button
        className={`btn block${plan.hero && plan.payUrl ? " primary" : ""}`}
        disabled={!plan.payUrl}
        onClick={() => onConfirm(plan)}
      >
        {plan.payUrl ? '在线购买' : '即将上架'}
      </button>
      <div className="channel-caption">{plan.payUrl ? '外部安全支付 · 自动发激活码' : '等待官方商品链接'}</div>
    </article>
  )
}

/** 确认购买弹窗：原生 <dialog>（2026-11-26 与设置/公告/账号同体系；confirm-holo 随 A 素面克制退役） */
function ConfirmPurchaseModal({
  plan,
  onClose,
  onPay,
}: {
  plan: PlanInfo;
  onClose: () => void;
  onPay: (plan: PlanInfo) => void;
}) {
  const { dlgRef, closing, requestClose } = useNativeDialog(true, onClose);
  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg cfm-dlg"
      aria-labelledby="confirm-title"
      data-testid="confirm-purchase-dlg"
      data-closing={closing || undefined}
      onCancel={(e) => { e.preventDefault(); requestClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) requestClose(); }}
    >
      <div
        className={`confirm-card ${plan.days === 7 ? 'rare' : plan.days === 30 ? 'gold' : 'common'}${plan.discount ? ' discount-on' : ''}`}
        style={{ '--plan-color': plan.color } as CSSProperties}
      >
        {plan.badge && <span className="badge">{plan.badge}</span>}
        <div className="plan-name">{plan.label}</div>
        <div className="price">
          {plan.discount && <span className="discount-tag">{plan.discount}</span>}
          <span className="price-now"><span>¥</span><b>{priceAmount(plan.price)}</b></span>
          <span className="orig-group">{plan.origPrice && <s className="orig-price">¥{priceAmount(plan.origPrice)}</s>}<small>/ {plan.days} 天</small></span>
        </div>
        <div className="perday">{plan.perday}{savedAmount(plan) && <em className="save-tip">立省 ¥{savedAmount(plan)}</em>}</div>
        <ul>
          {plan.features.map(f => <li key={f}><span className="check">✓</span>{f}</li>)}
        </ul>
      </div>
      <div style={{ display: "flex", justifyContent: "center", marginBottom: 8 }}>
        <span className="ez-panel-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="9" cy="20" r="1.5" />
            <circle cx="17" cy="20" r="1.5" />
            <path d="M3 4h2l2.5 11h10L20 8H6" />
          </svg>
        </span>
      </div>
      <h2 id="confirm-title">确认购买 {plan.label}</h2>
      <p className="confirm-tip">确认后将打开官方支付页面，付款完成激活码即时到账</p>
      <div className="confirm-actions">
        <button className="btn" onClick={requestClose}>我再看看</button>
        <button className="btn primary" onClick={() => { onPay(plan); requestClose(); }}>确认支付</button>
      </div>
    </dialog>
  );
}

/** 激活码兑换弹窗：原生 <dialog>；activating（请求中）期间拒绝关闭 */
function ActivateCodeModal({
  activating,
  codeInput,
  agreeTerms,
  onCodeInput,
  onAgree,
  onSubmit,
  onClose,
  onOpenChannels,
}: {
  activating: boolean;
  codeInput: string;
  agreeTerms: boolean;
  onCodeInput: (v: string) => void;
  onAgree: (v: boolean) => void;
  onSubmit: () => void;
  onClose: () => void;
  onOpenChannels: () => void;
}) {
  const { dlgRef, closing, requestClose } = useNativeDialog(true, onClose);
  const guardedClose = () => { if (!activating) requestClose(); };
  // 弹窗打开后聚焦输入框（React autoFocus 在 showModal 前触发不生效）
  useEffect(() => {
    const inp = dlgRef.current?.querySelector<HTMLInputElement>('.code-input');
    if (dlgRef.current?.open && inp) inp.focus();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg act-dlg"
      aria-labelledby="activate-title"
      data-testid="activate-dlg"
      data-closing={closing || undefined}
      onCancel={(e) => { e.preventDefault(); guardedClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) guardedClose(); }}
    >
      <div className="pill-brand"><span></span>兑换路径</div>
      <div style={{ display: "flex", alignItems: "flex-start", gap: 14, marginBottom: 6 }}>
        <span className="ez-panel-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M4 8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4z" />
            <path d="M13 7v2M13 11v2M13 15v2" />
          </svg>
        </span>
        <h2 id="activate-title" style={{ flex: 1, margin: 0 }}>输入你的激活码</h2>
        <button
          className="ez-panel-x"
          aria-label="关闭"
          data-testid="sub-activate-close-x"
          onClick={guardedClose}
        >
          ×
        </button>
      </div>
      <p>在官方店铺付款后自动发货获得，兑换后有效期将叠加到当前账号。</p>
      <input
        className="code-input"
        placeholder="EZ-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
        disabled={activating}
        value={codeInput}
        onChange={(e) => onCodeInput(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          if (isImeComposing(e.nativeEvent)) return;
          onSubmit();
        }}
      />
      <label className="terms-check">
        <input type="checkbox" checked={agreeTerms} disabled={activating} onChange={(e) => onAgree(e.target.checked)} />
        <span>我已阅读并同意</span>
        <a href="#" onClick={(e) => { e.preventDefault(); void openUrl(TERMS_URL) }}>《服务条款》</a>
        <span>和</span>
        <a href="#" onClick={(e) => { e.preventDefault(); void openUrl(PRIVACY_URL) }}>《隐私政策》</a>
      </label>
      <button
        className="btn primary block activate-submit"
        disabled={activating || !agreeTerms}
        onClick={onSubmit}
      >{activating ? '激活中…' : '激活并叠加时长'}</button>
      <button className="modal-link" onClick={onOpenChannels}>还没有激活码？查看全部官方购买渠道</button>
    </dialog>
  );
}

/** 激活成功反馈弹窗：原生 <dialog> */
function ActivateSuccessModal({
  addedDays,
  daysLeft,
  onClose,
}: {
  addedDays: number;
  daysLeft: number | null;
  onClose: () => void;
}) {
  const { dlgRef, closing, requestClose } = useNativeDialog(true, onClose);
  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg suc-dlg"
      aria-labelledby="success-title"
      data-testid="success-dlg"
      data-closing={closing || undefined}
      onCancel={(e) => { e.preventDefault(); requestClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) requestClose(); }}
    >
      <div className="success-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><path d="M8 12.5l2.7 2.7L16 9.5"/></svg>
      </div>
      <div style={{ display: "flex", justifyContent: "center", marginBottom: 8 }}>
        <span className="ez-panel-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="9" />
            <path d="M8.5 12.5l2.5 2.5 4.5-5" />
          </svg>
        </span>
      </div>
      <h2 id="success-title">激活成功</h2>
      <p className="success-desc">会员时长已叠加到当前账号，立即开始排版</p>
      <div className="success-meta">
        <div><span>本次新增</span><b>+{addedDays} 天</b></div>
        <div><span>当前剩余</span><b>{daysLeft} 天</b></div>
      </div>
      <button className="btn primary block activate-submit" onClick={requestClose}>开始使用</button>
    </dialog>
  );
}

/** 全部购买渠道：原生 <dialog>（2026-11-26 由右侧抽屉换壳，内容 1:1 保留） */
function ChannelsModal({
  primaryPayUrl,
  taobaoQr,
  onClose,
  onOpenPay,
}: {
  primaryPayUrl: string;
  taobaoQr: string;
  onClose: () => void;
  onOpenPay: (url: string) => void;
}) {
  const { dlgRef, closing, requestClose } = useNativeDialog(true, onClose);
  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg chn-dlg"
      aria-labelledby="channels-title"
      data-testid="channels-dlg"
      data-closing={closing || undefined}
      onCancel={(e) => { e.preventDefault(); requestClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) requestClose(); }}
    >
      <header className="drawer-head">
        <span className="ez-panel-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M4 9v11h16V9" />
            <path d="M3 9l1.5-5h15L21 9" />
            <path d="M9 20v-6h6v6" />
          </svg>
        </span>
        <div><h2 id="channels-title">全部官方购买渠道</h2><p>推荐链动小铺在线付款，自动秒发激活码；淘宝店铺已上线，闲鱼即将开放</p></div>
        <button className="close" aria-label="关闭购买渠道" onClick={requestClose}>×</button>
      </header>

      <section className="primary-store">
        <div className="store-mark">链</div>
        <div><h3>链动小铺（推荐）</h3><p>{primaryPayUrl ? '在线选套餐付款，激活码即时到账' : '官方商品链接正在配置'}</p></div>
        <button
          className={`btn${primaryPayUrl ? ' primary' : ''}`}
          disabled={!primaryPayUrl}
          onClick={() => onOpenPay(primaryPayUrl)}
        >{primaryPayUrl ? '前往购买' : '购买入口配置中'}</button>
      </section>

      <div className="divider"><span>其他渠道</span></div>
      <section className="qr-grid">
        <article className="qr-card">
          <h3>淘宝官方店铺</h3><p>淘宝 App 扫码直达官方店铺</p>
          <div className="qr-live">
            <img src={taobaoQr} alt="淘宝官方店铺二维码" />
            <span>打开淘宝扫码</span>
          </div>
        </article>
        <article className="qr-card">
          <h3>闲鱼官方店铺</h3><p>该渠道即将上架，敬请期待</p>
          <div className="qr-placeholder" aria-label="闲鱼官方店铺即将上架">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
            <b>即将上架</b><span>开放后展示官方店铺入口</span>
          </div>
        </article>
      </section>
      <p className="drawer-note">所有渠道均来自官方，开放后自动更新，不做模拟展示。</p>
    </dialog>
  );
}

export default function SubscriptionView() {
  const auth = useAuthStore()
  const navigate = useNavigate()
  const isLoggedIn = useIsLoggedIn()
  const memberActive = useIsMember()
  const daysLeft = useDaysRemaining()
  const isByok = useIsByok()

  const earlyzPlans = PLAN_DEFS.filter(p => p.tier === 'earlyz')
  const byokPlans = PLAN_DEFS.filter(p => p.tier === 'byok')
  const primaryPayUrl = earlyzPlans.find(p => p.hero)?.payUrl || ''

  const [showChannels, setShowChannels] = useState(false)
  const [purchaseNotice, setPurchaseNotice] = useState('')
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)


  // ── 确认购买（点击卡片 → 放大确认）──
  const [confirmPlan, setConfirmPlan] = useState<PlanInfo | null>(null)

  // ── 激活码弹框 ──
  const [showActivate, setShowActivate] = useState(false)
  const [codeInput, setCodeInput] = useState('')
  const [agreeTerms, setAgreeTerms] = useState(false)
  const [activating, setActivating] = useState(false)
  // 与源文件保持一致的占位状态（错误/成功经由 notify toast 呈现，模板未渲染这两个字段）
  const [, setActivateError] = useState<string | null>(null)
  const [, setActivateSuccess] = useState<string | null>(null)

  // ── 激活成功反馈（购买闭环）──
  const [showActivateSuccess, setShowActivateSuccess] = useState(false)
  const [activateAddedDays, setActivateAddedDays] = useState(0)

  function notify(message: string) {
    setPurchaseNotice(message)
    if (noticeTimer.current) clearTimeout(noticeTimer.current)
    noticeTimer.current = setTimeout(() => { setPurchaseNotice('') }, 3200)
  }

  async function openPay(url: string) {
    if (!url) {
      notify('购买入口即将上架，请稍后重试')
      return
    }
    try {
      await invoke('plugin:shell|open', { path: url })
    } catch {
      notify('无法打开系统浏览器，请稍后重试')
    }
  }

  function openConfirm(plan: PlanInfo) { setConfirmPlan(plan) }

  /** 打开支付页（确认弹窗的「确认支付」已自带退场动画，这里不再关弹窗） */
  async function payPlan(plan: PlanInfo) {
    await openPay(plan.payUrl)
    if (plan.payUrl) notify('已打开支付页面，付款完成后回到本页兑换激活码')
  }

  function openChannels() { setShowChannels(true) }
  function closeChannels() { setShowChannels(false) }

  function openActivate() {
    if (!isLoggedIn) {
      navigate('/welcome?reason=member&next=/subscription')
      return
    }
    closeChannels()
    setCodeInput('')
    setActivateError(null)
    setActivateSuccess(null)
    setShowActivate(true)
  }

  function closeActivate() {
    if (!activating) setShowActivate(false)
  }

  async function submitActivate() {
    // 检测顺序（2026-09-23 拍板）：①邮箱验证 ②码空 ③码格式 ④提交
    if (!auth.user?.email_verified) {
      toast('error', '请先完成邮箱验证，再激活卡密')
      return
    }
    const code = codeInput.trim()
    if (!code) {
      toast('error', '请输入激活码')
      return
    }
    if (code.length < 8 || /\s/.test(code)) {
      toast('error', '激活码格式不正确，请核对后重新输入')
      return
    }
    setActivating(true)
    setActivateError(null)
    setActivateSuccess(null)
    try {
      const res = await activateCard(code)
      if (res.error) {
        toast('error', '激活失败: ' + res.error)
      } else {
        const added = Number(res.added_days ?? 0)
        setCodeInput('')
        closeActivate()
        await auth.loadMembership()
        // 购买成功反馈弹窗（购买闭环完成）
        setActivateAddedDays(added)
        setShowActivateSuccess(true)
      }
    } catch (error: unknown) {
      toast('error', error instanceof Error && error.message ? error.message : '激活失败，请稍后重试')
    } finally {
      setActivating(false)
    }
  }

  // Esc 关闭：渠道抽屉已换原生 <dialog>（cancel 自带），本页不再需要全局键盘监听

  // ── 挂载：拉取会员状态 ──
  useEffect(() => {
    void auth.loadMembership()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ── 卸载：清理通知定时器 ──
  useEffect(() => () => {
    if (noticeTimer.current) clearTimeout(noticeTimer.current)
  }, [])

  return (
    <div className="subscription-page">
      <style>{`/* ═══ SubscriptionView.vue <style scoped> 1:1 平移（class 名保留）═══ */
/* 曲线改动说明：sheen 扫光源 ease-in-out → linear（全库动效口径，2026-08-29 拍板） */
.subscription-page { height: 100%; overflow-y: auto; padding: 28px 34px 42px; color: var(--dm-tx-1); }

/* ── 设计 token 兜底：earlyz-theme.css 的 --dm-* 尚未全量平移进 index.css，组件内先按源值补齐 ── */
.subscription-page {
  --dm-bg-2: #f0f0eb;
  --dm-surface: #00000005;
  --dm-tx-1: #121411;
  --dm-tx-3: #464554;
  --dm-tx-4: #908fa0;
  --dm-line: #d2d2c8;
  --dm-ok: #2e7d32;
  --dm-ok-soft: #2e7d3214;
  --dm-accent: var(--primary);
  --dm-accent-soft: #494bd614;
  --dm-accent-line: #494bd659;
  --tertiary: #d97721;
  --overlay: #00000040;
  --outline-variant: #d2d2c8;
  --paper-noise: .05;
  --paper-highlight: #ffffff8c;
  --paper-highlight-opacity: .32;
}
.dark .subscription-page {
  --dm-bg-2: #1e201d;
  --dm-surface: #ffffff05;
  --dm-tx-1: #e3e3de;
  --dm-tx-3: #c7c4d7;
  --dm-tx-4: #62666d;
  --dm-line: #464554;
  --dm-ok: #81c784;
  --dm-ok-soft: #81c78414;
  --dm-accent: var(--primary);
  --dm-accent-soft: #c0c1ff1f;
  --dm-accent-line: #c0c1ff59;
  --tertiary: #ffb783;
  --overlay: #0009;
  --outline-variant: #464554;
  --paper-noise: .035;
  --paper-highlight: #ffffff14;
  --paper-highlight-opacity: .45;
}

/* ── 全局 .btn 体系兜底（earlyz-theme.css 尚未平移进 index.css；仅本页作用域生效）── */
.subscription-page .btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 36px; padding: 0 15px; border: 0; border-radius: 9px;
  background: color-mix(in srgb, var(--dm-tx-1) 6%, transparent); box-shadow: none;
  color: var(--dm-tx-1); font: inherit; font-weight: 550; cursor: pointer;
  transition: transform .15s linear, background .15s linear, box-shadow .15s linear, filter .15s linear;
}
.subscription-page .btn:hover:not(:disabled) { background: color-mix(in srgb, var(--dm-tx-1) 9%, transparent); transform: translateY(-1px); }
.subscription-page .btn:active:not(:disabled) { transform: translateY(0); }
.subscription-page .btn.primary { background: var(--primary); color: #fff; box-shadow: none; }
.subscription-page .btn.primary:hover:not(:disabled) { background: color-mix(in srgb, var(--primary) 88%, #000); filter: none; }
.subscription-page .btn.secondary { background: var(--surface-hover); box-shadow: var(--dm-ring); }
.subscription-page .btn.ghost { background: transparent; box-shadow: none; }
.subscription-page .btn.ghost:hover:not(:disabled) { background: var(--surface-hover); }
.subscription-page .btn.danger { background: var(--danger-soft); color: var(--dm-danger); box-shadow: none; }
.subscription-page .btn.block { width: 100%; }

/* ===== 订阅卡全息层退役（A 素面克制，2026-11-26）：plan-holo/confirm-holo 六套背案删除，
   span 已从 TSX 移除；确认弹窗卡片走 .confirm-card 素面规则 ===== */

/* ═══ 源文件 scoped CSS（以下原样） ═══ */
.page-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; margin-bottom: 24px; }
.eyebrow { color: var(--primary); font-size: 11px; font-weight: 650; letter-spacing: .12em; text-transform: uppercase; }
.page-head h1 { margin: 6px 0 8px; font-size: 27px; line-height: 1.15; letter-spacing: -.035em; }
.page-head p, .drawer-head p { margin: 0; color: var(--dm-tx-3); font-size: 12.5px; }
.head-actions { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; justify-content: flex-end; }
.status-chip { height: 39px; display: inline-flex; align-items: center; gap: 5px; border: 0; border-radius: 999px; padding: 0 12px; background: var(--dm-surface); box-shadow: var(--dm-ring); color: var(--dm-tx-3); cursor: pointer; }
.status-chip b { color: var(--dm-tx-1); }.status-chip b.accent { color: var(--primary); }.status-chip i { color: var(--dm-tx-4); font-style: normal; }
/* 按钮统一走全局 .btn 体系（earlyz-theme.css）——本页由上方 .subscription-page .btn 兜底 */
.channel-caption { margin-top: 8px; text-align: center; color: var(--dm-tx-4); font-size: 12px; }
.trust-strip { display: grid; grid-template-columns: repeat(3, 1fr); margin-bottom: 24px; border-radius: 12px; background: var(--surface-hover); box-shadow: var(--dm-ring); }
.trust-strip > div { min-height: 45px; display: flex; align-items: center; gap: 9px; padding: 10px 15px; color: var(--dm-tx-2); font-size: 12px; }.trust-strip > div + div { border-left: 1px solid var(--dm-line); }.check { color: var(--dm-tx-4); font-weight: 700; }
.plans { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 13px; margin-bottom: 16px; }
.plan {
  position: relative; display: flex; flex-direction: column;
  padding: 20px 18px 16px; border-radius: 12px;
  background: var(--card);
  box-shadow: inset 0 0 0 1px var(--dm-line), 0 1px 2px rgba(0, 0, 0, .04);
  overflow: hidden;
  animation: cardDeal .6s linear backwards;
  transition: transform .15s linear, box-shadow .15s linear;
}
/* A 素面克制：hover 上浮，不发 3D */
.plan:hover { transform: translateY(-3px); }
.plan.hero { background: color-mix(in srgb, var(--primary) 4%, var(--card)); box-shadow: inset 0 0 0 1.5px var(--primary), 0 4px 16px color-mix(in srgb, var(--primary) 12%, transparent); }
.plan.hero:hover { box-shadow: inset 0 0 0 1.5px var(--primary), 0 10px 28px color-mix(in srgb, var(--primary) 18%, transparent); }
/* ===== 全息光泽层退役（A 素面克制）：plan-holo/plan-sheen 已随 3D/扫光一起下线；
   confirm-holo 仍被确认弹窗使用，其 rarity 背景规则保留在上方 ===== */
.plan > * { position: relative; z-index: 1; }

/* 光效层：移入正向扫过（左→右），移出回扫（右→左），扫完即完全隐藏 */
.plan-sheen {
  position: absolute; inset: 0; border-radius: inherit; pointer-events: none; z-index: 2;
  background: linear-gradient(115deg, transparent 30%, rgba(255, 255, 255, .35) 45%, rgba(255, 255, 255, .55) 50%, rgba(255, 255, 255, .35) 55%, transparent 70%);
  transform: translateX(-130%); opacity: 0;
}
/* 曲线改动：源 ease-in-out → linear（全库动效口径） */
.plan-sheen.sweep-in { animation: sheenSweepIn .65s linear forwards; }
.plan-sheen.sweep-out { animation: sheenSweepOut .65s linear forwards; }
@keyframes sheenSweepIn {
  0%   { transform: translateX(-130%) skewX(-8deg); opacity: 0; }
  10%  { opacity: 1; }
  90%  { opacity: 1; }
  100% { transform: translateX(130%) skewX(-8deg); opacity: 0; }
}
@keyframes sheenSweepOut {
  0%   { transform: translateX(130%) skewX(-8deg); opacity: 0; }
  10%  { opacity: 1; }
  90%  { opacity: 1; }
  100% { transform: translateX(-130%) skewX(-8deg); opacity: 0; }
}
/* 金卡也参与扫光：sweep 统一白光（全息由 plan-holo 常驻，互不干扰） */
@keyframes prismFlow {
  0%   { background-position: 130% 0; }
  100% { background-position: -130% 0; }
}

/* 发牌进场：交错上浮翻起 */
@keyframes cardDeal {
  from { opacity: 0; transform: translateY(30px) rotateX(16deg) scale(.95); }
  to   { opacity: 1; transform: translateY(0) rotateX(0) scale(1); }
}
.plans .plan:nth-child(1) { animation-delay: .05s; }
.plans .plan:nth-child(2) { animation-delay: .15s; }
.plans .plan:nth-child(3) { animation-delay: .25s; }
.plan-group + .plan-group .plans .plan:nth-child(1) { animation-delay: .38s; }
.plan-group + .plan-group .plans .plan:nth-child(2) { animation-delay: .48s; }
.plan-group + .plan-group .plans .plan:nth-child(3) { animation-delay: .58s; }

/* 系统关闭动画：降级为静态卡片 */
@media (prefers-reduced-motion: reduce) {
  .subscription-page .plan { animation: none; }
  .subscription-page .plan-sheen { animation: none !important; opacity: 0; }
}
.badge { position: absolute; top: 14px; right: 14px; z-index: 2; padding: 3px 9px; border-radius: 999px; background: var(--primary); color: #fff; font-size: 11px; font-weight: 600; }.discount-tag { display: inline-flex; align-items: center; align-self: flex-start; margin-top: 2px; padding: 2px 9px; border-radius: 999px; box-shadow: inset 0 0 0 1px var(--dm-line); color: var(--dm-tx-3); font-size: 11px; white-space: nowrap; }.plan-name { color: var(--dm-tx-3); font-weight: 600; }.price { display: flex; align-items: baseline; gap: 3px; margin: 14px 0 2px; flex-wrap: wrap; }.price .price-now { display: inline-flex; align-items: baseline; }.price .price-now > span { color: var(--dm-tx-1); font-size: 15px; font-weight: 600; }.price .price-now b { color: var(--dm-tx-1); font-size: 34px; font-weight: 700; line-height: 1; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }.price .orig-price { position: relative; font-size: 12.5px; line-height: normal; color: var(--dm-tx-4); text-decoration: none; }.price .orig-price::after { content: ''; position: absolute; left: 0; right: 0; top: calc(50% - .5px); height: 1px; background: color-mix(in srgb, currentColor 62%, transparent); }.price small { color: var(--dm-tx-4); }.price .orig-group { display: inline-flex; align-items: baseline; gap: 3px; }.perday { display: flex; align-items: center; gap: 8px; margin-bottom: 0; color: var(--dm-tx-4); font-size: 11.5px; }.perday .save-tip { font-style: normal; padding: 0; border-radius: 0; background: none; color: var(--dm-accent); font-size: 11px; font-weight: 600; }
.plan ul { flex: 1; display: grid; align-content: start; gap: 9px; margin: 14px 0 18px; padding: 14px 0 0; border-top: 1px solid var(--dm-line); list-style: none; }.plan li { display: flex; gap: 8px; color: var(--dm-tx-2); font-size: 12.5px; }
.activation-path { display: flex; align-items: center; gap: 14px; padding: 16px 18px; border-radius: 14px; background: var(--dm-surface); box-shadow: var(--dm-ring); }.path-icon { width: 38px; height: 38px; flex: none; display: grid; place-items: center; border-radius: 10px; background: var(--dm-accent-soft); color: var(--dm-accent); }.path-icon svg { width: 18px; }.path-copy b { display: block; font-size: 13px; }.path-copy span { display: block; color: var(--dm-tx-3); font-size: 11.5px; }.path-actions { margin-left: auto; display: flex; gap: 9px; }
.disclosures { display: grid; grid-template-columns: 1fr 1fr; gap: 13px; margin-top: 22px; }.disclosures article { padding: 18px; border-radius: 14px; background: var(--surface-hover); box-shadow: var(--dm-ring); }.disclosures h2 { margin: 0 0 7px; font-size: 13px; }.disclosures p { margin: 0; color: var(--dm-tx-3); font-size: 11.5px; line-height: 1.7; }.disclosures strong { color: var(--dm-ok); }
.purchase-notice { position: fixed; z-index: 130; left: 50%; bottom: 28px; transform: translateX(-50%); max-width: 520px; padding: 10px 16px; border-radius: 10px; background: var(--dm-surface-3); box-shadow: var(--dm-ring), 0 16px 48px var(--overlay); color: var(--dm-tx-1); font-size: 12.5px; }
.toast-enter-active { transition: opacity .3s linear, transform .3s linear; }
.toast-leave-active { transition: opacity .2s linear, transform .2s linear; }
.toast-enter-from { opacity: 0; transform: translate(-50%, 12px); }
.toast-leave-to { opacity: 0; transform: translate(-50%, 8px); }

/* ═══ 弹窗进出场已全部由原生 <dialog> + .settings-dlg 家族承担（ez-fade 对照块与 overlay/drawer 壳退役） ═══ */
/* overlay/drawer 壳已退役（全部换原生 <dialog>）；以下保留抽屉内容样式 */
.drawer-head { display: flex; align-items: flex-start; gap: 14px; margin-bottom: 23px; }.drawer-head h2 { margin: 4px 0 6px; font-size: 21px; }.close { margin-left: auto; width: 28px; height: 28px; border: 0; border-radius: 8px; background: none; color: var(--dm-tx-4); font-size: 18px; cursor: pointer; transition: background .15s linear, color .15s linear; }.close:hover { background: var(--dm-surface); color: var(--dm-tx-1); }
.primary-store { display: flex; align-items: center; gap: 14px; padding: 18px; border-radius: 15px; background: var(--dm-accent-soft); box-shadow: inset 0 0 0 1px var(--dm-accent-line); }.store-mark { width: 46px; height: 46px; flex: none; display: grid; place-items: center; border-radius: 13px; background: var(--primary-container); color: var(--on-primary-container); font-weight: 750; }.primary-store h3,.qr-card h3 { margin: 0 0 3px; font-size: 14px; }.primary-store p,.qr-card p { margin: 0; color: var(--dm-tx-3); font-size: 11px; }.primary-store .btn { margin-left: auto; }
.divider { display: flex; align-items: center; gap: 12px; margin: 20px 0; color: var(--dm-tx-4); font-size: 11px; }.divider::before,.divider::after { content: ''; flex: 1; height: 1px; background: var(--dm-line); }.qr-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }.qr-card { padding: 17px; border-radius: 15px; background: var(--dm-surface); box-shadow: var(--dm-ring); }.qr-placeholder { min-height: 172px; margin-top: 13px; display: grid; place-items: center; align-content: center; text-align: center; border: 1px dashed var(--outline-variant); border-radius: 10px; background: var(--surface-hover); color: var(--dm-tx-4); }.qr-placeholder svg { width: 29px; margin-bottom: 8px; }.qr-placeholder b,.qr-placeholder span { display: block; }.qr-placeholder b { color: var(--dm-tx-2); font-size: 12px; }.qr-placeholder span { margin-top: 3px; font-size: 10.5px; }.qr-live { margin-top: 13px; display: flex; flex-direction: column; align-items: center; }.qr-live img { width: 158px; height: 158px; object-fit: contain; border-radius: 10px; background: #fff; padding: 7px; border: 1px solid var(--outline-variant); }.qr-live span { display: block; margin-top: 8px; font-size: 11px; color: var(--dm-tx-3); }.drawer-note { margin: 18px 0 0; color: var(--dm-tx-4); font-size: 10.5px; line-height: 1.7; }
.modal-overlay { display: grid; place-items: center; z-index: 9000; }
/* ═══ 购买流三弹窗：原生 <dialog> 壳（复用全局 .settings-dlg 家族，窄版覆写） ═══ */
.settings-dlg.cfm-dlg, .settings-dlg.suc-dlg { width: min(400px, calc(100vw - 48px)); height: fit-content; max-height: min(560px, calc(100vh - 64px)); padding: 22px; display: block; overflow-y: auto; }
.settings-dlg.act-dlg { width: min(440px, calc(100vw - 48px)); height: fit-content; max-height: min(620px, calc(100vh - 64px)); padding: 22px; display: block; overflow-y: auto; }
.settings-dlg.chn-dlg { width: min(680px, calc(100vw - 48px)); height: fit-content; max-height: calc(100vh - 64px); padding: 30px; display: block; overflow-y: auto; }
.cfm-dlg h2 { margin: 0 0 5px; font-size: 17px; text-align: center; }
.act-dlg h2 { margin: 0 0 6px; font-size: 18px; }
.suc-dlg { text-align: center; }
.suc-dlg h2 { margin: 0 0 5px; font-size: 19px; }
.act-dlg > p { margin: 0 0 20px; color: var(--dm-tx-3); font-size: 12.5px; line-height: 1.6; }
/* 确认购买（放大卡片）：A 素面克制——confirm-holo 已随 3D/扫光退役 */
.confirm-card { position: relative; overflow: hidden; margin-bottom: 16px; padding: 18px 20px 20px; border-radius: 12px; background: var(--card); box-shadow: inset 0 0 0 1px var(--dm-line); }
.confirm-card .badge { top: 12px; right: 12px; }
.confirm-card .price { margin-top: 10px; }
.confirm-card > *:not(.badge) { position: relative; z-index: 1; }
.confirm-card ul { display: grid; align-content: start; gap: 9px; margin: 14px 0 0; padding: 0; list-style: none; }
.confirm-card li { display: flex; gap: 8px; color: var(--dm-tx-2); font-size: 12.5px; }
.confirm-tip { margin: 0 0 16px; color: var(--dm-tx-3); font-size: 12.5px; line-height: 1.6; text-align: center; }
.confirm-actions { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
/* 激活成功反馈 */
/* 激活成功弹窗改用 .suc-dlg（原生 dialog 变体），本规则退役 */
.success-mark { width: 64px; height: 64px; margin: 4px auto 14px; display: grid; place-items: center; border-radius: 50%; background: var(--dm-ok-soft); color: var(--dm-ok); }
.success-mark svg { width: 34px; height: 34px; }
.success-desc { margin: 0; color: var(--dm-tx-3); font-size: 12.5px; }
.success-meta { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 17px 0 18px; }
.success-meta div { padding: 12px 10px; border-radius: 10px; background: var(--dm-surface); box-shadow: var(--dm-ring); }
.success-meta span { display: block; margin-bottom: 3px; color: var(--dm-tx-4); font-size: 11px; }
.success-meta b { color: var(--dm-ok); font-size: 17px; }.pill-brand { display: inline-flex; align-items: center; gap: 6px; margin-bottom: 12px; padding: 3px 10px; border-radius: 999px; background: var(--dm-accent-soft); color: var(--dm-accent); font-size: 11px; box-shadow: inset 0 0 0 1px var(--dm-accent-line); }.pill-brand span { width: 6px; height: 6px; border-radius: 50%; background: var(--dm-accent); }.code-input { width: 100%; padding: 14px 12px; border: 0; border-radius: 8px; outline: none; background: var(--dm-surface); box-shadow: var(--dm-ring); color: var(--dm-tx-1); text-align: center; font-size: 16px; letter-spacing: .1em; text-transform: uppercase; }.code-input:focus { box-shadow: 0 0 0 1px var(--dm-accent-line),0 0 0 4px var(--dm-accent-soft); }
.terms-check { display: flex; align-items: center; gap: 5px; margin-top: 14px; font-size: 12px; color: var(--dm-tx-3); cursor: pointer; user-select: none; flex-wrap: wrap; }
.terms-check input { accent-color: var(--dm-accent); cursor: pointer; }
.terms-check a { color: var(--dm-accent); text-decoration: none; }
.terms-check a:hover { color: var(--dm-accent); }.modal-error,.modal-success { margin-top: 12px; padding: 8px 11px; border-radius: 7px; font-size: 12px; }.modal-error { color: var(--dm-danger); background: var(--danger-soft); }.modal-success { color: var(--dm-ok); background: var(--dm-ok-soft); }.activate-submit { margin-top: 16px; }.modal-link { width: 100%; margin-top: 14px; border: 0; background: none; color: var(--dm-accent); cursor: pointer; font: inherit; font-size: 12px; }
@media (max-width: 1060px) { .page-head { flex-direction: column; }.head-actions { justify-content: flex-start; }.plans { grid-template-columns: 1fr; }.plan { min-height: 0; }.activation-path { align-items: flex-start; flex-wrap: wrap; }.path-actions { width: 100%; margin-left: 52px; }.trust-strip { grid-template-columns: 1fr; }.trust-strip > div + div { border-left: 0; border-top: 1px solid var(--dm-line); } }
@media (max-width: 720px) { .subscription-page { padding: 22px 18px 36px; }.disclosures,.qr-grid { grid-template-columns: 1fr; }.path-actions { margin-left: 0; flex-direction: column; }.path-actions .btn { width: 100%; }.primary-store { align-items: flex-start; flex-wrap: wrap; }.primary-store .btn { width: 100%; margin-left: 60px; } }
@media (prefers-reduced-motion: reduce) { .subscription-page *,.subscription-page *::before,.subscription-page *::after { transition: none !important; } }

/* ── 双线分组 ── */
.plan-group { margin-bottom: 32px; }
.group-title { font-size: 17px; font-weight: 600; color: var(--dm-tx-1); margin-bottom: 4px; }
.group-desc { font-size: 12.5px; color: var(--dm-tx-4); margin-bottom: 16px; }
.plan-note { margin-top: 12px; font-size: 12px; line-height: 1.6; color: var(--dm-tx-4); }
`}</style>

      <header className="page-head">
        <div>
          <div className="eyebrow">会员订阅</div>
          <h1>选择适合你的使用周期</h1>
          <p>激活后即可使用早睡提供的在线排版服务；已有 API Key 的话，也可以选本地版，只付工具费。</p>
        </div>
        <div className="head-actions">
          <button className="btn ghost" onClick={openActivate} data-guide="s-activate">我有激活码</button>
          <button className="btn" onClick={openChannels}>全部购买渠道</button>
          <button className="status-chip" onClick={() => navigate('/account')}>
            {memberActive ? (
              <>
                <span>当前</span><b className="accent">{isByok ? '本地版会员' : '云端会员'}</b><i>·</i><span>剩</span><b>{daysLeft} 天</b>
              </>
            ) : (
              <><span>当前</span><b>免费用户</b></>
            )}
          </button>
        </div>
      </header>

      <section className="trust-strip" aria-label="会员权益摘要">
        <div><span className="check">✓</span>云端版无需申请 Key，激活即用</div>
        <div><span className="check">✓</span>本地版用自己的 Key，费用更低</div>
        <div><span className="check">✓</span>在线付款后激活码即时到账</div>
        <div><span className="check">✓</span>文档仅用于排版分析，不留存原文</div>
      </section>

      {/* ═══ 早睡 (EarlyZ) LLM 会员 ═══ */}
      <section className="plan-group">
        <h2 className="group-title">早睡云端会员</h2>
        <p className="group-desc">激活后即可使用早睡提供的在线排版服务，无需申请 Key</p>
        <div className="plans">
          {earlyzPlans.map(plan => (
            <PlanCard key={plan.name} plan={plan} onConfirm={openConfirm} />
          ))}
        </div>
        <p className="plan-note">篇数按每篇 60 页估算。文档篇幅和排版要求不同，实际可排篇数会有差异。</p>
      </section>

      {/* ═══ 本地LLM会员 ═══ */}
      <section className="plan-group">
        <h2 className="group-title">本地版会员</h2>
        <p className="group-desc">使用自己的 Key，模型费用由服务商收取，不扣云端额度</p>
        <div className="plans">
          {byokPlans.map(plan => (
            <PlanCard key={plan.name} plan={plan} onConfirm={openConfirm} />
          ))}
        </div>
      </section>

      <section className="activation-path">
        <div className="path-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="4" y="7" width="16" height="13" rx="2"/><path d="M8 7V5a4 4 0 0 1 8 0v2M9 13h6"/></svg>
        </div>
        <div className="path-copy"><b>已在店铺购买？回来兑换激活码</b><span>复制店铺自动发放的激活码，会员时长会立即叠加到当前账号。</span></div>
        <div className="path-actions">
          <button className="btn" onClick={openChannels}>查看全部购买渠道</button>
          <button className="btn primary" onClick={openActivate}>兑换激活码</button>
        </div>
      </section>

      <section className="disclosures">
        <article><h2>会员说明</h2><p>云端版激活后即可使用早睡提供的排版服务。卡片上的篇数按每篇 60 页论文估算，实际可排篇数会随文档长度和排版要求变化。<strong>日卡、周卡单篇最多 180 页，月卡单篇最多 300 页。</strong>会员有效期内续卡，新卡天数和额度会加到当前会员里。本地版使用自己的模型服务，相关费用由模型服务商收取，不扣云端会员额度。</p></article>
        <article><h2>跨平台付款说明</h2><p>链动小铺为推荐购买渠道，点击直达真实商品付款页；淘宝官方店铺已上线，可在会员页扫码直达；闲鱼将在上架后展示官方店铺入口。</p></article>
      </section>

      {/* 购买通知（toast：enter .3s / leave .2s，全 linear） */}
      <AnimatePresence>
        {purchaseNotice && (
          <motion.div
            key="purchase-notice"
            className="purchase-notice"
            role="status"
            initial={{ opacity: 0, x: '-50%', y: 12 }}
            animate={{ opacity: 1, x: '-50%', y: 0 }}
            exit={{ opacity: 0, x: '-50%', y: 8, transition: { duration: 0.2, ease: 'linear' } }}
            transition={{ duration: 0.3, ease: 'linear' }}
          >
            {purchaseNotice}
          </motion.div>
        )}
      </AnimatePresence>

      {/* 确认购买（点击卡片放大确认）：原生 <dialog> */}
      {confirmPlan && (
        <ConfirmPurchaseModal
          plan={confirmPlan}
          onClose={() => setConfirmPlan(null)}
          onPay={payPlan}
        />
      )}

      {/* 激活成功反馈（购买闭环完成）：原生 <dialog> */}
      {showActivateSuccess && (
        <ActivateSuccessModal
          addedDays={activateAddedDays}
          daysLeft={daysLeft}
          onClose={() => setShowActivateSuccess(false)}
        />
      )}

      {/* 全部渠道：原生 <dialog> */}
      {showChannels && (
        <ChannelsModal
          primaryPayUrl={primaryPayUrl}
          taobaoQr={taobaoQr}
          onClose={() => setShowChannels(false)}
          onOpenPay={(url) => void openPay(url)}
        />
      )}

      {/* 激活码弹框：原生 <dialog> */}
      {showActivate && (
        <ActivateCodeModal
          activating={activating}
          codeInput={codeInput}
          agreeTerms={agreeTerms}
          onCodeInput={setCodeInput}
          onAgree={setAgreeTerms}
          onSubmit={() => void submitActivate()}
          onClose={() => setShowActivate(false)}
          onOpenChannels={openChannels}
        />
      )}
    </div>
  )
}
