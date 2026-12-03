// 全局通知：自 Vue 版 composables/notify.ts 平移，API 面一致（notify(type, msg, duration)）
// 底层换成 sonner（shadcn 组件），调用方零改动
// 2026-09-23 文案铁律：toast 禁底层用语——服务端原文/英文校验/网络栈错误一律转译成用户中文，
// 原始细节只进 console.error 留底，不进 UI。
import { toast } from "sonner";

export type NotifyType = "success" | "error" | "info" | "warning";

/** 中文原文=已面向用户；路径/URL=有意展示给用户；其余带英文的按技术原文转译 */
function looksTechnical(s: string): boolean {
  if (/[\u4e00-\u9fff]/.test(s)) return false;
  if (/^[A-Za-z]:[\\/]|:\/\/|\\\\|^\.{0,2}[\\/]/.test(s)) return false;
  return /[A-Za-z]/.test(s);
}

/** 技术原文 → 用户中文 */
function mapTechnical(s: string, hasPrefix: boolean): string {
  const t = s.toLowerCase();
  if (/failed to fetch|networkerror|load failed|net::|econn|etimedout|timed? ?out|timeout|socket hang up|err_connection|dns/.test(t))
    return "网络连接失败，请检查网络后重试";
  if (/string should|field required|validation|invalid|unprocessable|422|at least|must be|expected/.test(t))
    return "输入内容格式不正确，请检查后重试";
  if (/api error|internal server|bad gateway|service unavailable|http 5|50[0234]\b|502|503|504/.test(t))
    return "服务暂时不可用，请稍后重试";
  if (/unauthorized|\b401\b|jwt|token (is|has|expired)|not authenticated|expired/.test(t))
    return "登录状态已过期，请重新登录";
  if (/forbidden|\b403\b/.test(t)) return "没有权限执行该操作";
  if (/not found|\b404\b/.test(t)) return "没有找到对应的内容";
  return hasPrefix ? "请稍后重试" : "操作失败，请稍后重试";
}

/** 「中文前缀: 技术原文」→「中文前缀: 用户中文」；中文原文原样保留 */
function toUserText(message: string): string {
  const m = message || "";
  const sepIdx = m.search(/[:：]/);
  const prefix = sepIdx > 0 && sepIdx <= 12 ? m.slice(0, sepIdx + 1) : "";
  const rest = prefix ? m.slice(sepIdx + 1).trim() : m;
  if (!looksTechnical(rest)) return m;
  return prefix ? prefix + " " + mapTechnical(rest, true) : mapTechnical(rest, false);
}

export function notify(type: NotifyType, message: string, duration = 3500) {
  // 只转译 error：success/info 的路径展示（如导出去向）是有意的用户内容
  const text = type === "error" ? toUserText(message) : message;
  if (text !== message) console.error("[notify raw]", message);
  toast[type](text, { duration });
}
