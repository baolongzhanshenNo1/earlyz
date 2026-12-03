// 任务状态展示层（2026-11-06，P1）
//
// 边界：前端**不推断**任务状态——状态一律读后端 tasks 表（GET /api/tasks/state）。
// 本文件只做两件事：①把状态映射成"要不要打扰人"；②断线任务的本地登记与取回。
// 「进度不是状态」：这里的任何函数都不接受 actions/elapsed 之类的进度参数。

import type { RemoteTaskState } from "./api";

/** 需要人处理的三态：只有这三种才亮角标/提醒。 */
export const ATTENTION_STATES = ["waiting_person", "blocked", "failed"] as const;

export type TaskStateName = RemoteTaskState["state"];

/** 是否该打扰人（working/done/cancelled 都不打扰）。 */
export function needsAttention(state?: TaskStateName | null): boolean {
  return !!state && (ATTENTION_STATES as readonly string[]).includes(state);
}

/** 断线后任务跑完、结果可看（唤醒态）。 */
export function isReviewReady(s: RemoteTaskState | null | undefined): boolean {
  return !!s && s.state === "waiting_person" && (s.substate ?? "") === "review";
}

/** 唤醒消息正文（没有产物路径时也要说人话，不编造进度）。 */
export function wakeMessage(s: RemoteTaskState): string {
  const out = s.result?.output || "";
  const name = out.split(/[\\/]/).pop() || "";
  if (name) return `上次排版已在你离开后完成，结果：${name}。可继续修改或导出。`;
  if (s.result?.success === false) return "上次排版未完成，原因见任务记录。";
  return "上次排版已在你离开后结束，可查看结果。";
}

/* ── 断线任务登记（localStorage，仅存 taskId；不存内容/路径） ── */

const KEY_PREFIX = "earlyz:pendingTask:";

export function rememberPendingTask(convId: number | null, taskId: string): void {
  if (convId === null || !taskId) return;
  try {
    localStorage.setItem(KEY_PREFIX + convId, taskId);
  } catch {
    /* 隐私模式/配额满：退化为"不恢复"，不影响主流程 */
  }
}

export function takePendingTask(convId: number | null): string | null {
  if (convId === null) return null;
  try {
    const v = localStorage.getItem(KEY_PREFIX + convId);
    return v || null;
  } catch {
    return null;
  }
}

export function clearPendingTask(convId: number | null, taskId?: string): void {
  if (convId === null) return;
  try {
    if (taskId) {
      const cur = localStorage.getItem(KEY_PREFIX + convId);
      if (cur && cur !== taskId) return; // 已被新任务覆盖，别误删
    }
    localStorage.removeItem(KEY_PREFIX + convId);
  } catch {
    /* ignore */
  }
}
