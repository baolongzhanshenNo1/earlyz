// HelpSupportModal — 帮助中心 / 联系支持 弹窗面板（居中于 早睡 (EarlyZ) 窗口）
// React 版：自 Vue 版 HelpSupportModal.vue 1:1 平移（scoped CSS 全量平移，class 名保留）
// 动效口径（2026-08-29 拍板）：遮罩 fade .24s 进/.2s 出 + blur；面板进场 SPRING_MODAL（弹窗进场豁免），退场 .18s linear
import { createPortal } from "react-dom";
import { useT } from "@/lib/i18n";
import { useGuideStore } from "@/stores/guide";
import { GUIDE_GROUPS } from "@/lib/guide/groups";
import { TERMS_URL, PRIVACY_URL } from "@/lib/api";
import { invoke } from "@/lib/tauri";
import { useNativeDialog } from "@/hooks/use-native-dialog";
import qqQr from "@/assets/qq-support-qr.jpg";
import taobaoQr from "@/assets/taobao-shop-qr.png";

export interface HelpSupportModalProps {
  mode: "help" | "support"; // 指示初始页签（挂载即打开）
  onClose: () => void;
}

// 面板宽度走 CSS（.hs-dlg min(560px, calc(100vw-48px))）

// 大模型官网（帮助中心可跳转）
const MODEL_LINKS = [
  { name: "DeepSeek 开放平台", url: "https://platform.deepseek.com/" },
  { name: "OpenAI API", url: "https://platform.openai.com/" },
  { name: "Moonshot Kimi 开放平台", url: "https://platform.moonshot.cn/" },
  { name: "智谱 AI 开放平台", url: "https://open.bigmodel.cn/" },
  { name: "通义千问（阿里云百炼）", url: "https://bailian.aliyun.com/" },
];

export default function HelpSupportModal({
  mode,
  onClose,
}: HelpSupportModalProps) {
  const { t } = useT();

  // ── 原生 <dialog> 壳（2026-11-26 与设置/公告同体系）：条件挂载即打开，退场动画后通知父级卸载 ──
  const { dlgRef, closing, requestClose } = useNativeDialog(true, onClose);
  function close() {
    requestClose();
  }

  // 外部链接跳转（系统浏览器；浏览器环境回退 window.open）
  async function openLink(url: string) {
    try {
      await invoke("plugin:shell|open", { path: url });
    } catch {
      window.open(url, "_blank");
    }
  }

  const modal = (
    <dialog
      ref={dlgRef}
      className="settings-dlg hs-dlg"
      aria-label={mode === "support" ? t("sidebar.support") : t("sidebar.help")}
      data-testid="hs-panel"
      data-closing={closing || undefined}
      onCancel={(e) => { e.preventDefault(); close(); }}
      onClick={(e) => { if (e.target === dlgRef.current) close(); }}
    >
            {/* ═══ 联系支持 ═══ */}
            {mode === "support" ? (
              <>
                <header className="ez-panel-head">
                  <span className="ez-panel-icon" aria-hidden="true">
                    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                    </svg>
                  </span>
                  <div>
                    <h2 className="ez-panel-title">{t("sidebar.support")}</h2>
                    <p className="ez-panel-sub">扫码加入 QQ 售后群，获取激活码兑换、排版问题解答与版本更新支持</p>
                  </div>
                  <div className="ez-panel-tools">
                    <span className="ez-kbd">Esc</span>
                    <button className="ez-panel-x" aria-label="关闭" data-testid="hs-close" onClick={close}>
                      ×
                    </button>
                  </div>
                </header>
                <div className="support-body">
                  <div className="qr-wrap">
                    <p className="qr-title">
                      <svg className="ic" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                      </svg>
                      QQ 售后群
                    </p>
                    <img src={qqQr} alt="QQ 售后群二维码" className="qr-img" />
                    <p className="qr-tip">
                      <svg
                        className="ic"
                        viewBox="0 0 24 24"
                        width="15"
                        height="15"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <rect x="3" y="3" width="7" height="7" rx="1.5" />
                        <rect x="14" y="3" width="7" height="7" rx="1.5" />
                        <rect x="3" y="14" width="7" height="7" rx="1.5" />
                        <path d="M14 14h3v3h-3zM21 14v.01M14 21h.01M17 18h4v3h-4z" />
                      </svg>
                      使用 QQ / 微信 扫一扫加入
                    </p>
                  </div>
                  <div className="qr-wrap">
                    <p className="qr-title">
                      <svg className="ic" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M4 9v11h16V9" />
                        <path d="M3 9l1.5-5h15L21 9" />
                        <path d="M9 20v-6h6v6" />
                      </svg>
                      官方淘宝店
                    </p>
                    <img src={taobaoQr} alt="淘宝官方店铺二维码" className="qr-img" />
                    <p className="qr-tip">
                      <svg
                        className="ic"
                        viewBox="0 0 24 24"
                        width="15"
                        height="15"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M3 9l1.5-5h15L21 9" />
                        <path d="M4 9v11h16V9" />
                        <path d="M9 20v-6h6v6" />
                      </svg>
                      打开淘宝扫码
                    </p>
                  </div>
                  <div className="support-note">
                    <p>
                      <b>进群后请提供：</b>
                    </p>
                    <ul>
                      <li>你的 早睡 (EarlyZ) 账号邮箱</li>
                      <li>遇到的问题描述（最好带截图）</li>
                      <li>使用的版本号（设置 → 更新与日志 可查看）</li>
                    </ul>
                  </div>
                </div>
              </>
            ) : (
              /* ═══ 帮助中心 ═══ */
              <>
                <header className="ez-panel-head">
                  <span className="ez-panel-icon" aria-hidden="true">
                    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <circle cx="12" cy="12" r="9" />
                      <path d="M9.5 9.5a2.5 2.5 0 0 1 4.8.9c0 1.6-2.3 2-2.3 3.4" />
                      <path d="M12 17h.01" />
                    </svg>
                  </span>
                  <div>
                    <h2 className="ez-panel-title">{t("sidebar.help")}</h2>
                    <p className="ez-panel-sub">快速上手 早睡 (EarlyZ)：配置本地 LLM、兑换激活码、了解排版能力</p>
                  </div>
                  <div className="ez-panel-tools">
                    <span className="ez-kbd">Esc</span>
                    <button className="ez-panel-x" aria-label="关闭" data-testid="hs-close" onClick={close}>
                      ×
                    </button>
                  </div>
                </header>
                <div className="help-body">
                  {/* 1. 本地 LLM 配置 */}
                  <section className="help-sec">
                    <h3>
                      <span className="step">1</span> 配置本地 LLM API Key
                    </h3>
                    <ol className="steps">
                      <li>
                        点击左下角 <b>设置</b>（齿轮图标）
                      </li>
                      <li>
                        进入「<b>模型设置</b>」选项卡
                      </li>
                      <li>选择你的模型厂商（如 DeepSeek / OpenAI）</li>
                      <li>
                        粘贴你的 <b>API Key</b>，点击「保存设置」
                      </li>
                      <li>点击「测试连接」，显示成功后即可开始排版</li>
                    </ol>
                    <p className="hint">
                      <svg
                        className="ic"
                        viewBox="0 0 24 24"
                        width="15"
                        height="15"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M12 3l7 3v6c0 4.4-3 8.4-7 9-4-.6-7-4.6-7-9V6l7-3z" />
                        <path d="M9 12l2 2 4-4" />
                      </svg>
                      本地引擎使用你自己的 API Key，数据不离开你的电脑；不收会员费、不计次，也不需要卡密。
                    </p>
                    <div className="links">
                      <span className="links-label">没有 API Key？前往官网注册：</span>
                      {MODEL_LINKS.map((link) => (
                        <a
                          key={link.url}
                          className="link-chip"
                          href="#"
                          onClick={(e) => {
                            e.preventDefault();
                            void openLink(link.url);
                          }}
                        >
                          {link.name}
                          <svg
                            className="ic-ext"
                            viewBox="0 0 24 24"
                            width="11"
                            height="11"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            aria-hidden="true"
                          >
                            <path d="M7 17 17 7M8 7h9v9" />
                          </svg>
                        </a>
                      ))}
                    </div>
                  </section>

                  {/* 2. 激活码兑换 */}
                  <section className="help-sec">
                    <h3>
                      <span className="step">2</span> 兑换激活码（卡密）
                    </h3>
                    <ol className="steps">
                      <li>
                        在店铺购买后，复制自动发放的 <b>激活码</b>
                      </li>
                      <li>
                        打开 早睡 (EarlyZ)，进入「<b>会员订阅</b>」页面
                      </li>
                      <li>
                        点击右上角「<b>我有激活码</b>」按钮
                      </li>
                      <li>粘贴激活码，点击「激活并叠加时长」</li>
                      <li>激活成功后会员状态立即生效，时长与额度自动叠加</li>
                    </ol>
                    <p className="hint warn">
                      <svg
                        className="ic"
                        viewBox="0 0 24 24"
                        width="15"
                        height="15"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M12 3 2.5 20h19L12 3z" />
                        <path d="M12 10v4M12 17.5v.01" />
                      </svg>
                      激活码只用于云端套餐（按 token 额度计费）；本地引擎免费，直接去「设置 → 模型设置」填 Key 即可。
                    </p>
                  </section>

                  {/* 3. 排版能力 */}
                  <section className="help-sec">
                    <h3>
                      <span className="step">3</span> 早睡 (EarlyZ) 能做什么
                    </h3>
                    <ul className="caps">
                      <li>
                        <svg
                          className="ic"
                          viewBox="0 0 24 24"
                          width="15"
                          height="15"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" />
                          <path d="M14 2v6h6M9 13h6M9 17h6" />
                        </svg>
                        学术论文 / 毕业论文整篇规范排版
                      </li>
                      <li>
                        <svg
                          className="ic"
                          viewBox="0 0 24 24"
                          width="15"
                          height="15"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M3 21h18M5 21V7l7-4 7 4v14M9 9h.01M15 9h.01M9 13h.01M15 13h.01M9 17h.01M15 17h.01" />
                        </svg>
                        公文 / 政府文书格式处理
                      </li>
                      <li>
                        <svg
                          className="ic"
                          viewBox="0 0 24 24"
                          width="15"
                          height="15"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" />
                          <path d="M14 2v6h6M9 13h6M9 17h5" />
                        </svg>
                        技术文档、合同审查与排版
                      </li>
                      <li>
                        <svg
                          className="ic"
                          viewBox="0 0 24 24"
                          width="15"
                          height="15"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <circle cx="12" cy="12" r="9" />
                          <path d="M3 12h18M12 3c2.5 2.6 4 5.6 4 9s-1.5 6.4-4 9c-2.5-2.6-4-5.6-4-9s1.5-6.4 4-9z" />
                        </svg>
                        中英互译排版
                      </li>
                      <li>
                        <svg
                          className="ic"
                          viewBox="0 0 24 24"
                          width="15"
                          height="15"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M14.7 6.3a4.5 4.5 0 0 0-6 6L3 18l3 3 5.7-5.7a4.5 4.5 0 0 0 6-6L14 13l-3-3 3.7-3.7z" />
                        </svg>
                        精细调整：字体、页眉页脚、页码、表格、图片、奇偶页
                      </li>
                    </ul>
                  </section>

                  {/* 4. 页面指引重看（新手引导 · 方案定稿 2026-10-13） */}
                  <section className="help-sec">
                    <h3>
                      <span className="step">4</span> {t("guide.panel.title")}
                    </h3>
                    <p className="hint">{t("guide.panel.desc")}</p>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      {GUIDE_GROUPS.map((g) => (
                        <button
                          key={g.id}
                          data-testid={`guide-replay-${g.id}`}
                          onClick={() => {
                            useGuideStore.getState().start(g.id);
                            onClose?.();
                          }}
                          style={{
                            border: "1px solid var(--dm-bd-1, rgba(127,127,127,.25))",
                            background: "transparent",
                            color: "var(--dm-tx-1)",
                            borderRadius: 8,
                            padding: "6px 12px",
                            fontSize: 12.5,
                            cursor: "pointer",
                          }}
                        >
                          {t(`guide.${g.id}.name`)}
                        </button>
                      ))}
                    </div>
                  </section>
                </div>
              </>
            )}

            {/* 底部仅内容链接（2026-09-23 重构：唯一关闭=右上角 ×，删冗余「关闭」按钮） */}
            <footer className="ez-panel-foot">
              <a
                className="ez-foot-link"
                href="#"
                onClick={(e) => {
                  e.preventDefault();
                  void openLink(TERMS_URL);
                }}
              >
                服务条款
              </a>
              <i>·</i>
              <a
                className="ez-foot-link"
                href="#"
                onClick={(e) => {
                  e.preventDefault();
                  void openLink(PRIVACY_URL);
                }}
              >
                隐私政策
              </a>
            </footer>
    </dialog>
  );

  return createPortal(
    <>
      {modal}
      {/* HelpSupportModal.vue <style scoped> 1:1 平移（class 名保留；Vue Transition 相关类由 motion 承担） */}
      <style>{`
/* 面板骨架走全局 ez-panel 体系（2026-09-23 统一重构）；以下仅保留内容样式 */

/* ── 内容语言（2026-09-23 二次重构：弃彩色盒/平涂紫钮/粗滚动条——色彩只点在图标上，层级靠字重留白） ── */
.support-body {
  padding: 22px; display: grid; grid-template-columns: 1fr 1fr; gap: 14px;
  overflow-y: auto;
}
.qr-wrap {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 18px 14px; border: 1px solid var(--dm-line); border-radius: 12px;
}
.qr-title { margin: 0 0 2px; display: inline-flex; align-items: center; gap: 6px; align-self: flex-start; font-size: 12px; font-weight: 600; color: var(--dm-tx-1); }
.qr-title .ic { color: var(--dm-accent); }
.qr-img { width: 210px; height: 210px; object-fit: contain; border-radius: 10px; display: block; background: #fff; padding: 8px; border: 1px solid var(--dm-line); box-sizing: border-box; }
.qr-tip { margin: 0; font-size: 12px; color: var(--dm-tx-4); display: inline-flex; align-items: center; gap: 5px; }
.support-note {
  grid-column: 1 / -1;
  padding: 13px 15px; border: 1px solid var(--dm-line); border-radius: 12px;
  font-size: 12.5px; color: var(--dm-tx-3); line-height: 1.8;
}
.support-note b { color: var(--dm-tx-1); font-weight: 600; font-size: 12px; }
.support-note ul { margin: 6px 0 0; padding: 0; list-style: none; }
.support-note li { position: relative; padding: 6px 0 6px 14px; border-top: 1px solid var(--dm-line); }
.support-note li::before { content: ""; position: absolute; left: 2px; top: 13px; width: 4px; height: 4px; border-radius: 999px; background: var(--dm-tx-4); }

/* ── 帮助中心 ── */
.help-body { padding: 22px 22px 24px; overflow-y: auto; display: flex; flex-direction: column; gap: 26px; }
.help-sec h3 {
  display: flex; align-items: center; gap: 8px; margin: 0 0 12px;
  font-size: 13px; font-weight: 600; letter-spacing: .01em; color: var(--dm-tx-1);
}
.step {
  display: inline-flex; align-items: center; justify-content: center;
  width: 18px; height: 18px; border-radius: 5px; flex-shrink: 0;
  border: 1px solid var(--dm-line); background: none;
  color: var(--dm-accent); font-size: 10.5px; font-weight: 600;
}
.steps { margin: 0; padding-left: 0; list-style: none; counter-reset: ezstep; }
.steps li { position: relative; padding: 7px 0 7px 34px; font-size: 12.5px; color: var(--dm-tx-3); line-height: 1.8; }
.steps li::before {
  counter-increment: ezstep; content: counter(ezstep, decimal-leading-zero);
  position: absolute; left: 0; top: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: .04em;
  color: var(--dm-tx-4); font-variant-numeric: tabular-nums;
}
.steps b { color: var(--dm-tx-2); font-weight: 600; }
.hint {
  margin: 12px 0 0 26px; padding: 9px 12px; border-radius: 10px;
  background: var(--dm-surface); color: var(--dm-tx-3);
  font-size: 12px; line-height: 1.7;
  display: flex; align-items: flex-start; gap: 7px;
}
.hint .ic { flex-shrink: 0; margin-top: 3px; color: var(--dm-ok); }
.hint.warn .ic { color: #d6822a; }
.links { margin: 14px 0 0 26px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.links-label { width: 100%; font-size: 11.5px; color: var(--dm-tx-4); }
.link-chip {
  padding: 5px 10px; border-radius: 8px; font-size: 12px; text-decoration: none;
  background: none;
  color: var(--dm-tx-2);
  border: 1px solid var(--dm-line);
  cursor: pointer; display: inline-flex; align-items: center; gap: 4px;
  transition: background .15s linear, border-color .15s linear, color .15s linear;
}
.link-chip:hover { background: var(--dm-surface); border-color: var(--dm-accent-line); color: var(--dm-tx-1); }
.ic-ext { flex-shrink: 0; color: var(--dm-tx-4); }
.caps { margin: 0; padding: 0; list-style: none; font-size: 12.5px; color: var(--dm-tx-3); line-height: 1.7; }
.caps li { display: flex; align-items: flex-start; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--dm-line); }
.caps li:last-child { border-bottom: 0; }
.caps .ic { flex-shrink: 0; margin-top: 2px; color: var(--dm-tx-4); }


      `}</style>
    </>,
    document.body,
  );
}
