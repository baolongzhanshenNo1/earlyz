// WelcomeView：全屏欢迎页（登录/注册门面，2026-09-22 登录注册重构）
// 左：品牌区（夜底 #0E1421 + 黄月 #ffd76a + slogan + 品牌锁定组合）
// 右：AuthCard（单源登录/注册卡）
// 软门槛：可跳过登录直接试用；会员动作经 ?reason=member&next=<path> 拉起，登录后跳回
import { useNavigate, useSearchParams } from "react-router-dom";
import { useState } from "react";
import AuthCard from "@/components/AuthCard";
import elaryzLogo from "@/assets/elaryz_logo.png";

export default function WelcomeView() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  // 关闭退场动画中（2026-10-04：叉/「先去试试」先淡出再跳转，避免页面瞬间消失）
  const [closing, setClosing] = useState(false);

  const reason =
    searchParams.get("reason") === "member" ? "此操作需要登录，登录后继续" : null;
  const rawNext = searchParams.get("next") || "/";
  // 仅接受应用内路径（防外部跳转）
  const next =
    rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/";

  // ✕/「先去试试」的落点：next 若是登录后专属页（如 /account，来自登录守卫）会把未登录用户弹回欢迎页成环，
  // 白名单内回原页，否则兜底回主界面。
  const closeTo = ["/", "/home", "/market", "/editor", "/doc-history", "/subscription"].includes(next) ? next : "/";

  // 关闭退场（叉 / 「先去试试」共用）：先播淡出动画再跳转，不再瞬间切页
  function closePage(to: string) {
    if (closing) return;
    const reduce = typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce) { navigate(to); return; }
    setClosing(true);
    window.setTimeout(() => navigate(to), 240);
  }

  // （已登录自动收尾已移交 AuthCard 内部 effect——注册成功即登录，旧的整页守卫
  //  会把「验证邮箱」步当场踢下台，2026-09-23 修复：注册流必须停在验证步）
  return (
    <div className={"welcome" + (closing ? " closing" : "")}>
      {/* 透明拖动区不占布局；此页不显示主窗口的关闭/最小化/最大化控件。 */}
      <div className="welcome-drag" data-tauri-drag-region aria-hidden="true" />

      {/* 叉掉欢迎页：回到进入前的页面（无历史则回主界面） */}
      <button
        className="page-close"
        type="button"
        title="关闭此页"
        aria-label="关闭登录注册页"
        onClick={() => closePage(closeTo)}
      >
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
          <path d="M2 2l8 8M10 2l-8 8" />
        </svg>
      </button>

      {/* 左：品牌区 */}
      <aside className="brand-panel">
        <div className="brand-inner">
          <div className="moon-wrap">
            <div className="moon" />
            <span className="zz z1">z</span>
            <span className="zz z2">z</span>
            <span className="zz z3">z</span>
          </div>
          <h1 className="slogan">排版完，今晚早睡</h1>
          <p className="slogan-en">Done early. Sleep early.</p>
        </div>
        <div className="brand-foot">
          <img src={elaryzLogo} alt="早睡 (EarlyZ)" style={{ width: 230 }} />
        </div>
      </aside>

      {/* 右：登录/注册 */}
      <section className="form-panel">
        <AuthCard
          reason={reason}
          onSuccess={() => navigate(next, { replace: true })}
        />
        <button className="skip-link" onClick={() => closePage("/")}>
          先去试试，稍后再登录
        </button>
      </section>

      <style>{`
.welcome {
  position: relative; isolation: isolate;
  display: flex; height: 100vh; height: 100dvh; width: 100%; overflow: hidden;
  background: var(--content-bg);
}
/* 关闭退场：叉 / 「先去试试」→ 整页淡出微缩后跳转（2026-10-04） */
.welcome.closing { animation: welcome-out .24s linear both; }
@keyframes welcome-out {
  from { opacity: 1; transform: scale(1); }
  to { opacity: 0; transform: scale(.985); }
}
@media (prefers-reduced-motion: reduce) { .welcome.closing { animation: none; } }
.welcome-drag {
  position: absolute; top: 0; left: 0; right: 64px; height: 32px; z-index: 10;
  -webkit-app-region: drag; user-select: none;
}

/* ── 左品牌区（夜底 + 黄月） ── */
.brand-panel {
  width: 46%; min-width: 380px; flex-shrink: 0;
  background: #0E1421; position: relative; overflow: hidden;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  padding: 48px 40px;
}
.brand-inner {
  display: flex; flex-direction: column; align-items: center;
}
.moon-wrap { position: relative; width: 150px; height: 150px; margin-bottom: 34px; }
.moon {
  width: 132px; height: 132px; border-radius: 50%;
  background: #ffd76a;
  box-shadow: 0 0 60px 18px rgba(255, 215, 106, .32), 0 0 130px 44px rgba(255, 215, 106, .14);
}
.zz {
  position: absolute; color: #ffd76a; font-weight: 700; opacity: .8;
  animation: zz-float 2.4s linear infinite;
}
.zz.z1 { font-size: 15px; right: 2px; top: 10px; animation-delay: 0s; }
.zz.z2 { font-size: 12px; right: -8px; top: 34px; animation-delay: .8s; }
.zz.z3 { font-size: 10px; right: -14px; top: 54px; animation-delay: 1.6s; }
@keyframes zz-float {
  0% { transform: translateY(4px); opacity: .25; }
  50% { opacity: .85; }
  100% { transform: translateY(-10px); opacity: .1; }
}
.slogan {
  margin: 0; color: #FDE9EF; font-size: 32px; font-weight: 700; letter-spacing: .04em;
}
.slogan-en {
  margin: 12px 0 0; color: rgba(253, 233, 239, .5); font-size: 13.5px; letter-spacing: .12em;
}
.brand-foot {
  position: absolute; bottom: 34px; left: 0; right: 0;
  display: flex; justify-content: center;
}

/* ── 右表单区 ── */
.form-panel {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  justify-content: safe center;
  padding: 36px 32px 28px; min-width: 0; overflow-y: auto;
  /* 去掉滚动条（2026-10-04 用户点名），保留内容超高时的可滚动性 */
  scrollbar-width: none; -ms-overflow-style: none;
  /* 右侧氛围光：靛蓝 + 月黄，与左品牌区呼应 */
  background:
    radial-gradient(760px 480px at 84% 2%, rgba(73, 75, 214, .05), transparent 62%),
    radial-gradient(640px 460px at 8% 100%, rgba(255, 215, 106, .07), transparent 58%);
}
.form-panel::-webkit-scrollbar { display: none; }
.form-panel > .auth-wrap, .form-panel > .skip-link { flex-shrink: 0; }
.skip-link {
  margin-top: 14px; border: 0; cursor: pointer;
  color: var(--dm-accent); background: var(--dm-accent-soft);
  font-size: 12.5px; font-weight: 550; padding: 7px 16px; border-radius: 999px;
  text-decoration: none;
  transition: background .15s linear;
  /* 🔴 必须永远点得到（2026-12-06 用户报「点先去试试进不去」根因）：
     窗口 674px 高时带 ?reason= 提示条会把内容撑到 726px，跳过按钮被顶到
     y=666..698（视口外 24px）；而 .form-panel 隐藏了滚动条 → 用户看不出来要滚，
     点它等于点在空气里。sticky 把按钮钉在面板底部，任何窗口高度都可见可点。 */
  position: sticky; bottom: 12px; align-self: center;
  z-index: 3;
  box-shadow: 0 6px 18px rgba(0,0,0,.10);
}
/* 短窗口（≤720px 内容高）压缩纵向节奏：EarlyZ 默认窗口 1401×842@125% = 674 CSS px，
   带一条 ?reason= 提示条就撑到 726px → 卡片底部和跳过按钮一起被推出视口 */
@media (max-height: 720px) {
  .form-panel { padding-top: 18px; padding-bottom: 14px; }
  .form-panel .auth-card { padding-top: 24px; padding-bottom: 20px; }
  .skip-link { margin-top: 10px; }
}
.skip-link:hover { background: var(--dm-accent-line); }
.page-close {
  position: absolute; top: 16px; right: 16px; z-index: 11;
  width: 30px; height: 30px; border: 0; border-radius: 8px;
  display: flex; align-items: center; justify-content: center;
  background: transparent; color: var(--dm-tx-3); cursor: pointer;
  transition: background .15s linear, color .15s linear;
}
.page-close:hover { background: var(--surface-hover); color: var(--dm-tx-1); }
`}</style>
    </div>
  );
}
