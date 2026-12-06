// ChatMessage — Vue 版 ChatMessage.vue（496 行）完整平移 → React
// 行为对照：
//   · 消息渲染：agent → marked（gfm+breaks）；user → 纯文本（pre-wrap 防注入）
//   · 文件卡 / 规格卡 / 结构化错误卡 / Fixer 诊断卡：逐条 1:1
//   · 进场动画 messageIn（0.25s）→ motion initial/animate + T_NORMAL（全库 linear 口径）
//   · 结果卡 / 动作按钮区（下载/撤销/纠错）/ planBasis 分组：自 Vue ChatView.vue
//     #actions 插槽 + DownloadButton.vue 内联平移（契约 ChatMessageProps 驱动）
//   · 新增（契约）：streaming 闪烁光标、result 成功/失败结果卡、planBasis 展开（组件自管）
import { useEffect, useMemo, useState } from "react";
import { renderSafeMarkdown, openMarkdownLink } from "@/lib/safe-markdown";
import { motion } from "motion/react";
import { T_NORMAL } from "@/lib/motion";
import { useT } from "@/lib/i18n";
import { downloadResult } from "@/lib/api";
import TextShimmer from "@/components/TextShimmer";
import { useGuideStore } from "@/stores/guide";
import type { ChatMessageProps } from "@/app/chat-contracts";

/* ═══ 导出类型（与 Vue 版 ChatMessage.vue 的导出对齐） ═══ */

export interface WriterErrorItem {
  message: string;
  suggestion: string;
}

export interface FixerDiagItem {
  code: string;
  action_index: number;
  severity: string; // "error" | "warning" | "info"
  detail: string;
  expected?: unknown;
  actual?: unknown;
  suggestion?: string;
}

/**
 * CJK 加粗修复（CommonMark flanking 规则缺陷）：
 * 「**内容」** 后紧跟汉字」时，closing `**` 前是全角标点 → marked 判定为
 * "不可关闭"（flanking 规则：closing delimiter 左侧须为空白/起始或右侧为
 * 标点/空白；全角标点不属于空白，后接汉字 → 拒绝关闭），字面 `**` 泄漏。
 * 修复：在闭合 `**` 前插入零宽空格（U+200B）——使其满足 "左侧空白" 判定，
 * 视觉零影响（零宽），仅此一处场景触发，不做全局污染。
 * 2026-09-20: 用户反馈表格单元格内 "**没有「新插入一张图片」**这个动作"
 * 显示字面星号，实测 marked v18 复现。
 */
function preprocessCjkMarkdown(md: string): string {
  // 模式：`**` + 内容(1-28字符, 不含表格竖线) + 全角标点 + `**` + 紧跟中文/全角字符
  // b 限长: 曾因 [^*\n]+? 回溯跨整个表格单元格, ZWSP 插到 `，**` 之间而非 `」**` 之间
  // (2026-09-20 实测踩坑: 表格内 "**排版文档**（……），**没有「新插入一张图片」**这"
  // 的 closing ** 被 `，`+`**` 抢先匹配), 限长 28 + 禁 | 后不再误配.
  return md.replace(
    /(\*\*)([^*\n|]{1,28}?)([\u3000-\u303F\uFF00-\uFFEF])(\*\*)(?=[\u4e00-\u9fff\uFF00-\uFFEF])/g,
    (_m, a: string, b: string, p: string, c: string) => a + b + p + "\u200B" + c,
  );
}

/* ═══ 纯函数（与 Vue 版 1:1） ═══ */

function formatTime(ts: number): string {
  const d = new Date(ts);
  const h = d.getHours().toString().padStart(2, "0");
  const m = d.getMinutes().toString().padStart(2, "0");
  return `${h}:${m}`;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** 决策依据链（C1）：plan_details 按依据规则聚合（按 source 分组，actions 去重列表） */
function planBasis(
  details?: Array<{ action: string; source: string; risk: string }>,
): Array<{ source: string; count: number; actions: string[] }> {
  if (!details || !details.length) return [];
  const groups = new Map<string, { count: number; actions: string[] }>();
  for (const d of details) {
    const key = d.source || "规范规则";
    const g = groups.get(key) ?? { count: 0, actions: [] };
    g.count += 1;
    if (!g.actions.includes(d.action)) g.actions.push(d.action);
    groups.set(key, g);
  }
  return [...groups.entries()].map(([source, g]) => ({ source, ...g }));
}

/* ═══ 组件 ═══ */

export function ChatMessage(props: ChatMessageProps) {
  const { msg, streaming, shimmer = false } = props;
  const { t } = useT();
  const [downloading, setDownloading] = useState(false);
  // 2026-10-08：PDF 产物额外提供 Word 下载（导出 PDF 后产物指针即 PDF——
  // 用户报「下载被强制改成 pdf」；同轮 docx 与 pdf 同名同目录，直接派生）
  const [downloadingWord, setDownloadingWord] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  // 展开态自管（2026-09-23 单源收敛：排版依据唯一入口 = 本结果卡）
  const [basisOpen, setBasisOpen] = useState(false);

  const isAgent = msg.role === "agent";

  // agent 消息渲染 markdown；user 消息保持纯文本（避免渲染用户输入的标记/注入）
  const renderedHtml = useMemo(
    () =>
      isAgent
        ? renderSafeMarkdown(preprocessCjkMarkdown(msg.content || ""))
        : "",
    [isAgent, msg.content],
  );

  const groups = useMemo(() => planBasis(msg.result?.planDetails), [msg.result?.planDetails]);

  // 本次处理明细（fix_details 结构化 → dsh 式行列表；上限 12 与后端一致）
  const ops = useMemo(() => (msg.result?.fixDetails ?? []).slice(0, 12), [msg.result?.fixDetails]);

  // 结果卡：msg.result 存在即展示（契约）
  const result = msg.result;

  // 新手引导：结果卡首次出现 → 触发「排版结果」组（每组自动播一次；见 stores/guide.ts）
  useEffect(() => {
    if (result?.success) useGuideStore.getState().tryAutoPlay("result");
  }, [result]);
  const resultFilename = result?.filename;
  const failText =
    typeof result?.error === "string" && result.error
      ? result.error
      : typeof result?.message === "string" && result.message
        ? result.message
        : "排版失败";

  const handleDownload = async () => {
    if (downloading || !resultFilename) return;
    setDownloading(true);
    try {
      await downloadResult(resultFilename);
    } catch (err) {
      console.error("Download failed:", err);
    } finally {
      setDownloading(false);
    }
  };

  const handleDownloadWord = async () => {
    if (downloadingWord || !resultFilename) return;
    setDownloadingWord(true);
    try {
      await downloadResult(resultFilename.replace(/\.pdf$/i, ".docx"));
    } catch (err) {
      console.error("Download word failed:", err);
    } finally {
      setDownloadingWord(false);
    }
  };

  // docx 轮次的派生「下载 PDF」（2026-10-08 B 方案：每轮 Word+PDF 同茎成对，
  // 卡片双格式可选；PDF 按钮恒在 Word 按钮之前——用户指定顺序）
  const handleDownloadPdf = async () => {
    if (downloadingPdf || !resultFilename) return;
    setDownloadingPdf(true);
    try {
      await downloadResult(resultFilename.replace(/\.docx?$/i, ".pdf"));
    } catch (err) {
      console.error("Download pdf failed:", err);
    } finally {
      setDownloadingPdf(false);
    }
  };

  // 下载按钮文案：按产物格式写清楚（2026-10-08 用户报「下载」看不出下的是什么格式）
  const resultLabel = resultFilename
    ? /\.pdf$/i.test(resultFilename)
      ? t("products.downloadPdf")
      : /\.docx?$/i.test(resultFilename)
        ? t("products.downloadWord")
        : t("products.download")
    : t("products.download");

  const toggleBasis = () => setBasisOpen(!basisOpen);

  return (
    <motion.div
      className={`chat-message ${msg.role}`}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={T_NORMAL}
    >
      {/* 源文件 <style scoped> 全量平移（:deep() 在 React 无作用域隔离，直接展开为普通选择器） */}
      <style precedence="chat-message" href="chat-message-css">
        {CSS}
      </style>

      <div className="bubble-wrapper">
        <div className="bubble">
          {/* File attachment (user)：目标文档 + 模板都显示 */}
          {msg.role === "user" && msg.file && (
            <div className="file-attachment">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
              </svg>
              <span className="file-name">{msg.file.name}</span>
              <span className="file-size">{formatFileSize(msg.file.size)}</span>
            </div>
          )}
          {msg.role === "user" && msg.spec && (
            <div className="file-attachment spec-attachment">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
              </svg>
              <span className="file-name">{msg.spec.name}</span>
              <span className="file-size">模板 · {formatFileSize(msg.spec.size)}</span>
            </div>
          )}

          {/* Content */}
          {isAgent ? (
            shimmer ? (
              /* 等待占位（如「思考中…」）：文字扫光代替静态灰字（移植 Text Shimmer） */
              <div className="bubble-content">
                <TextShimmer>{msg.content}</TextShimmer>
              </div>
            ) : (
              <div
                className="bubble-content markdown"
                onClick={openMarkdownLink}
                dangerouslySetInnerHTML={{ __html: renderedHtml }}
              />
            )
          ) : (
            <div className="bubble-content">{msg.content}</div>
          )}

          {/* Streaming 光标（契约新增：流式输出时内容后闪烁） */}
          {isAgent && streaming && <span className="streaming-cursor" aria-hidden="true" />}

          {/* 结果卡（2026-09-27 dsh 式重设：文件行（图标着色示状态）+ 依据行 + 下载） */}
          {isAgent && result && (
            <div className={`result-card ${result.success ? "success" : "fail"}`} data-guide="a-result-card">
              <div className="rf-file">
                <span className={`rf-icon ${result.success ? "ok" : "bad"}`}>
                  {result.success ? (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                      <polyline points="14 2 14 8 20 8" />
                    </svg>
                  ) : (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <circle cx="12" cy="12" r="10" />
                      <line x1="15" y1="9" x2="9" y2="15" />
                      <line x1="9" y1="9" x2="15" y2="15" />
                    </svg>
                  )}
                </span>
                <span className="rf-body">
                  <span className="rf-name">{result.success ? resultFilename || "排版结果" : "排版失败"}</span>
                  <span className={`rf-meta${result.success ? "" : " rf-fail"}`}>
                    {result.success ? "排版完成 · 可直接下载" : failText}
                  </span>
                </span>
              </div>

              {/* 本次处理（fix_details → dsh 式行列表：左标签 + 右计数，2026-09-27 由正文文本列表改） */}
              {ops.length > 0 && (
                <div className="rf-ops">
                  {ops.map((o, i) => (
                    <div key={`${o.label}-${i}`} className="rf-op-row">
                      <span className="rf-op-label">{o.label}</span>
                      {o.count ? <span className="rf-op-count">×{o.count}</span> : null}
                    </div>
                  ))}
                </div>
              )}

              {/* 排版依据（C1 决策依据链）：默认收起，点开看"为什么这么改" */}
              {groups.length > 0 && (
                <div className="plan-basis">
                  <button className="plan-basis-toggle" onClick={toggleBasis}>
                    {t("chat.planBasis")}（{groups.length} 类依据）
                    <svg
                      className={basisOpen ? "open" : ""}
                      width="10"
                      height="10"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      style={{ transition: "transform .2s linear" }}
                    >
                      <polyline points="6 9 12 15 18 9" />
                    </svg>
                  </button>
                  {basisOpen && (
                    <div className="plan-basis-body">
                      {groups.map((b) => (
                        <div key={b.source} className="plan-basis-row">
                          <span className="plan-basis-source">{b.source}</span>
                          <span className="plan-basis-count">{b.count} 处</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* 结果卡动作：success → 下载 */}
              {result.success && resultFilename && (
                <div className="action-row" data-guide="a-result-download">
                  {/* PDF 在 Word 之前（用户指定顺序）：docx 轮次派生 PDF 按钮 */}
                  {/\.docx?$/i.test(resultFilename) && (
                    <button
                      className="download-btn"
                      disabled={downloadingPdf}
                      onClick={handleDownloadPdf}
                      title={t("products.downloadPdf")}
                    >
                      {!downloadingPdf ? (
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                          <polyline points="7 10 12 15 17 10" />
                          <line x1="12" y1="15" x2="12" y2="3" />
                        </svg>
                      ) : (
                        <svg className="spinner" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <circle cx="12" cy="12" r="10" strokeOpacity="0.25" />
                          <path d="M12 2a10 10 0 0 1 10 10" strokeLinecap="round" />
                        </svg>
                      )}
                      <span>{downloadingPdf ? t("common.loading") : t("products.downloadPdf")}</span>
                    </button>
                  )}
                  <button
                    className="download-btn"
                    disabled={downloading}
                    onClick={handleDownload}
                    title={resultLabel}
                  >
                    {!downloading ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                        <polyline points="7 10 12 15 17 10" />
                        <line x1="12" y1="15" x2="12" y2="3" />
                      </svg>
                    ) : (
                      <svg className="spinner" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                        <circle cx="12" cy="12" r="10" strokeOpacity="0.25" />
                        <path d="M12 2a10 10 0 0 1 10 10" strokeLinecap="round" />
                      </svg>
                    )}
                    <span>{downloading ? t("common.loading") : resultLabel}</span>
                  </button>
                  {/\.pdf$/i.test(resultFilename) && (
                    <button
                      className="download-btn"
                      disabled={downloadingWord}
                      onClick={handleDownloadWord}
                      title={t("products.downloadWord")}
                    >
                      {!downloadingWord ? (
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                          <polyline points="7 10 12 15 17 10" />
                          <line x1="12" y1="15" x2="12" y2="3" />
                        </svg>
                      ) : (
                        <svg className="spinner" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <circle cx="12" cy="12" r="10" strokeOpacity="0.25" />
                          <path d="M12 2a10 10 0 0 1 10 10" strokeLinecap="round" />
                        </svg>
                      )}
                      <span>{downloadingWord ? t("common.loading") : t("products.downloadWord")}</span>
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Structured error cards (Writer failures) */}
          {isAgent && msg.errors && msg.errors.length > 0 && (
            <div className="error-cards">
              <div className="error-cards-title">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--danger)" strokeWidth="2" strokeLinecap="round">
                  <circle cx="12" cy="12" r="10" />
                  <line x1="12" y1="8" x2="12" y2="12" />
                  <line x1="12" y1="16" x2="12.01" y2="16" />
                </svg>
                <span>{msg.errors.length} 个操作失败</span>
              </div>
              {msg.errors.map((err, i) => (
                <div key={i} className="error-card">
                  <div className="error-card-header">
                    <span className="error-badge">失败 #{i + 1}</span>
                    <span className="error-msg">{err.message}</span>
                  </div>
                  {err.suggestion && (
                    <div className="error-suggestion">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--warning)" strokeWidth="2" strokeLinecap="round">
                        <line x1="12" y1="2" x2="12" y2="6" />
                        <line x1="12" y1="18" x2="12" y2="22" />
                        <line x1="4.93" y1="4.93" x2="7.76" y2="7.76" />
                        <line x1="16.24" y1="16.24" x2="19.07" y2="19.07" />
                        <line x1="2" y1="12" x2="6" y2="12" />
                        <line x1="18" y1="12" x2="22" y2="12" />
                        <line x1="4.93" y1="19.07" x2="7.76" y2="16.24" />
                        <line x1="16.24" y1="7.76" x2="19.07" y2="4.93" />
                      </svg>
                      <span>{err.suggestion}</span>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Fixer diagnostic cards */}
          {isAgent && msg.diagnostics && msg.diagnostics.length > 0 && (
            <div className="diag-cards">
              <div className="diag-cards-title">
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke={msg.diagnostics.length === 0 ? "var(--success)" : "var(--warning)"}
                  strokeWidth="2"
                  strokeLinecap="round"
                >
                  <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                  <line x1="12" y1="9" x2="12" y2="13" />
                  <line x1="12" y1="17" x2="12.01" y2="17" />
                </svg>
                <span>{msg.diagnostics.length} 个诊断问题</span>
              </div>
              {msg.diagnostics.map((diag, i) => (
                <div key={i} className={`diag-card diag-${diag.severity}`}>
                  <div className="diag-card-header">
                    <span className={`diag-badge severity-${diag.severity}`}>{diag.severity}</span>
                    <span className="diag-code">{diag.code}</span>
                    <span className="diag-action-idx">#{diag.action_index}</span>
                  </div>
                  <div className="diag-detail">{diag.detail}</div>
                  {diag.suggestion && (
                    <div className="diag-suggestion">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--info)" strokeWidth="2" strokeLinecap="round">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
                        <line x1="12" y1="17" x2="12.01" y2="17" />
                      </svg>
                      <span>{diag.suggestion}</span>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          </div>

        {/* Timestamp */}
        <div className="timestamp">{formatTime(msg.timestamp)}</div>
      </div>
    </motion.div>
  );
}

export default ChatMessage;

/* ═══ 样式：源文件 <style scoped> 全量平移 + ChatView #actions/DownloadButton 相关 CSS ═══ */
const CSS = `
.chat-message {
  display: flex;
  gap: 10px;
  max-width: 85%;
}

/* ── Agent (left-aligned) ── */
.chat-message.agent {
  align-self: flex-start;
  flex-direction: row;
}

/* ── User (right-aligned) ── */
.chat-message.user {
  align-self: flex-end;
  flex-direction: row;
  justify-content: flex-end;
}
.chat-message.user .bubble-wrapper {
  align-items: flex-end;
}

/* ── Avatar（保留，Vue 版同样未在模板中使用） ── */
.avatar {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}
.agent-avatar {
  background: var(--brand-gradient);
  color: var(--text-on-brand);
}
.user-avatar {
  background: var(--surface-hover);
  color: var(--text-muted);
}

/* ── Bubble wrapper ── */
.bubble-wrapper {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

/* ── Bubble ── */
.bubble {
  padding: 10px 15px;
  border-radius: 16px;
  line-height: 1.55;
  font-size: 13.5px;
  word-break: break-word;
}

/* ── Agent：纯文本流（dsh 式：无气泡、无边框） ── */
.chat-message.agent .bubble {
  background: transparent;
  border-radius: 0;
  padding: 0 2px;
  color: var(--text);
  font-size: 14px;
  max-width: 100%;
}
.chat-message.agent .bubble-content.markdown p {
  font-size: 14px;
}

/* ── User：右上浅紫圆角（dsh 式） ── */
.chat-message.user .bubble {
  background: var(--brand-accent-soft);
  color: var(--text);
  border-top-right-radius: 4px;
}

/* ── Bubble content ── */
.bubble-content {
  white-space: pre-wrap;
}

/* ── Markdown 渲染（agent 消息）——2026-09-27 对齐 dsh MarkdownText 排版口径 ── */
.bubble-content.markdown {
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 24px;
}
.bubble-content.markdown p {
  margin: 16px 0;
}
.bubble-content.markdown > *:first-child,
.bubble-content.markdown p:first-child {
  margin-top: 0 !important;
}
.bubble-content.markdown > *:last-child,
.bubble-content.markdown p:last-child {
  margin-bottom: 0 !important;
}
.bubble-content.markdown h1,
.bubble-content.markdown h2,
.bubble-content.markdown h3 {
  margin: 32px 0 16px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.bubble-content.markdown h4 {
  margin: 16px 0;
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.bubble-content.markdown h1 { font-size: 17px; }
.bubble-content.markdown h2 { font-size: 15.5px; }
.bubble-content.markdown h3 { font-size: 14.5px; }
.bubble-content.markdown h4 { font-size: 13.5px; }
.bubble-content.markdown ul,
.bubble-content.markdown ol {
  margin: 16px 0;
  padding-left: 18px;
}
.bubble-content.markdown li:not(:first-child) {
  margin-top: 6px;
}
.bubble-content.markdown li::marker {
  line-height: 24px;
  color: var(--text-muted);
}
.bubble-content.markdown li > p { margin: 8px 0; }
.bubble-content.markdown li > *:first-child { margin-top: 0; }
.bubble-content.markdown li > *:last-child { margin-bottom: 0; }
.bubble-content.markdown strong {
  font-weight: 600;
  color: var(--text);
}
.bubble-content.markdown em { font-style: italic; }
.bubble-content.markdown a {
  color: var(--primary);
  font-weight: 500;
  text-decoration: none;
}
.bubble-content.markdown a:hover,
.bubble-content.markdown a:focus {
  text-decoration: underline dotted var(--primary);
  text-underline-offset: 3px;
}
.bubble-content.markdown :not(pre) > code {
  background: var(--surface-hover);
  border: 0.5px solid var(--border-subtle);
  padding: 0 5px;
  border-radius: 6px;
  font-family: 'Consolas', 'Monaco', monospace;
  font-size: 0.875em;
}
.bubble-content.markdown pre {
  background: var(--surface-press);
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 10px 12px;
  margin: 16px 0;
  overflow-x: auto;
}
.bubble-content.markdown pre code {
  background: none;
  border: none;
  padding: 0;
  font-size: 12.5px;
  line-height: 1.5;
}
.bubble-content.markdown hr {
  border: none;
  height: 0.5px;
  background: var(--border-subtle);
  margin: 32px 0;
}
.bubble-content.markdown blockquote {
  margin: 16px 0 0;
  padding-left: 14px;
  border-left: 2px solid var(--border-subtle);
  color: var(--text-muted);
}
.bubble-content.markdown table {
  border-collapse: collapse;
  margin: 16px 0;
  font-size: 13px;
}
.bubble-content.markdown th,
.bubble-content.markdown td {
  border: none;
  border-bottom: 0.5px solid var(--border-subtle);
  padding: 10px 16px;
  text-align: left;
}
.bubble-content.markdown th:first-child,
.bubble-content.markdown td:first-child { padding-left: 0; }
.bubble-content.markdown td:last-child { padding-right: 0; }
.bubble-content.markdown th {
  font-weight: 600;
}

/* ── Streaming 光标（契约新增） ── */
.streaming-cursor {
  display: inline-block;
  width: 7px;
  height: 14px;
  margin-left: 2px;
  vertical-align: -2px;
  border-radius: 2px;
  background: var(--primary);
  animation: cursorBlink 1s steps(1) infinite;
}
@keyframes cursorBlink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

/* ── 结果卡（2026-09-27 dsh 文件卡式：图标着色示状态，字阶 13.5/500 + 12 二级） ── */
.result-card {
  margin-top: 16px;
  padding: 12px 14px;
  border-radius: 16px;
  border: 0.5px solid var(--border-subtle);
  background: var(--surface-low, transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.result-card.fail {
  border-color: color-mix(in srgb, var(--danger) 40%, transparent);
}
.rf-file {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.rf-icon {
  flex: none;
  width: 30px;
  height: 30px;
  border-radius: 9px;
  display: grid;
  place-items: center;
}
.rf-icon.ok { background: var(--success-soft); color: var(--success); }
.rf-icon.bad { background: var(--danger-soft); color: var(--danger); }
.rf-body {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  gap: 1px;
}
.rf-name {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rf-meta {
  font-size: 12px;
  color: var(--text-muted);
}
.rf-meta.rf-fail {
  color: var(--danger);
  white-space: normal;
  word-break: break-word;
}

/* ── File attachment ── */
.file-attachment {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: var(--surface-hover);
  border-radius: 6px;
  padding: 5px 10px;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--info);
}
.spec-attachment {
  margin-left: 22px;
}
.file-name {
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-size {
  color: var(--text-muted);
}

/* ── Actions ── */
.bubble-actions {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}

/* ── Timestamp ── */
.timestamp {
  font-size: 10px;
  color: var(--text-muted);
  margin-top: 4px;
  padding: 0 4px;
}
.chat-message.agent .timestamp {
  text-align: left;
}
.chat-message.user .timestamp {
  text-align: right;
}

/* ── Structured error cards ── */
.error-cards,
.diag-cards {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle);
}
.error-cards-title,
.diag-cards-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-muted);
  margin-bottom: 8px;
}
.error-card,
.diag-card {
  background: var(--surface-hover);
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 8px 10px;
  margin-bottom: 6px;
  font-size: 12px;
}
.error-card-header,
.diag-card-header {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.error-badge,
.diag-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 600;
  text-transform: uppercase;
}
.error-badge {
  background: var(--danger-soft);
  color: var(--danger);
}
.diag-badge.severity-error {
  background: var(--danger-soft);
  color: var(--danger);
}
.diag-badge.severity-warning {
  background: var(--warning-soft);
  color: var(--warning);
}
.diag-badge.severity-info {
  background: var(--info-soft);
  color: var(--info);
}
.diag-code {
  font-family: 'Consolas', 'Monaco', monospace;
  font-size: 11px;
  color: var(--text-muted);
}
.diag-action-idx {
  font-size: 10px;
  color: var(--text-muted);
  margin-left: auto;
}
.error-msg {
  color: var(--text);
  font-size: 12px;
  word-break: break-word;
}
.diag-detail {
  color: var(--text-muted);
  line-height: 1.5;
}
.error-suggestion,
.diag-suggestion {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 6px;
  padding: 6px 8px;
  background: var(--warning-soft);
  border-radius: 6px;
  color: var(--text-muted);
  font-size: 11.5px;
  line-height: 1.5;
}
.diag-suggestion {
  background: var(--info-soft);
}
.error-suggestion svg,
.diag-suggestion svg {
  flex-shrink: 0;
  margin-top: 2px;
}
.diag-card.diag-error {
  border-color: var(--danger-soft);
}
.diag-card.diag-warning {
  border-color: var(--warning-soft);
}
.diag-card.diag-info {
  border-color: var(--info-soft);
}

/* ── 排版依据（C1 决策依据链）——2026-09-27 dsh 展开行式（细线分隔 + 静默字色） ── */
/* 本次处理明细（dsh 式行列表：左标签 + 右计数） */
.rf-ops {
  display: flex;
  flex-direction: column;
  gap: 3px;
  border-top: 0.5px solid var(--border-subtle);
  padding-top: 8px;
}
.rf-op-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  line-height: 20px;
}
.rf-op-label {
  color: var(--text);
  min-width: 0;
}
.rf-op-count {
  color: var(--text-muted);
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}
.plan-basis {
  border-top: 0.5px solid var(--border-subtle);
  padding-top: 2px;
}
.plan-basis-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 7px 0 3px;
  border: none;
  background: none;
  color: var(--text-muted);
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
  transition: color .15s linear;
}
.plan-basis-toggle:hover {
  color: var(--text);
}
.plan-basis-toggle svg.open {
  transform: rotate(180deg);
}
.plan-basis-body {
  padding: 6px 0 4px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.plan-basis-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}
.plan-basis-source {
  color: var(--text);
}
.plan-basis-count {
  color: var(--text-muted);
  flex-shrink: 0;
}

/* ── 动作行（撤销/纠错）——自 ChatView.vue ── */
.action-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.undo-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  background: var(--surface-hover);
  color: var(--text-muted);
  font-size: 12px;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.correction-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  background: var(--surface-hover);
  color: var(--text-muted);
  font-size: 12px;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.correction-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-container);
}
.undo-btn:hover:not(:disabled) {
  background: var(--warning-soft);
  border-color: var(--warning-soft);
  color: var(--warning);
}
.undo-btn:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}

/* ── 下载按钮 ——自 DownloadButton.vue ── */
.download-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  background: var(--brand-accent-soft);
  border: 1px solid var(--brand-accent-line);
  border-radius: var(--radius);
  color: var(--brand-accent-hi);
  font-size: 12.5px;
  font-weight: 500;
  font-family: inherit;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.download-btn:hover:not(:disabled) {
  background: var(--primary);
  color: var(--text-on-brand);
  border-color: var(--primary);
}
.download-btn:active:not(:disabled) {
  transform: scale(0.97);
}
.download-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.spinner {
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
`;
