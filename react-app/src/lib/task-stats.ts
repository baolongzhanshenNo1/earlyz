import type { TraceProgress, TraceStats } from "../stores/session";

export type TaskStatId =
  | "rounds"
  | "steps"
  | "model"
  | "tools"
  | "first-token"
  | "throughput"
  | "cache"
  | "input"
  | "output";

export interface TaskStatItem {
  id: TaskStatId;
  label: string;
  value: string;
}

function fmtDur(ms: number): string {
  if (!ms || ms <= 0) return "0s";
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}s`;
  return `${Math.floor(sec / 60)}m${String(sec % 60).padStart(2, "0")}s`;
}

function fmtTok(n: number): string {
  if (!n || n <= 0) return "0";
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
  return String(n);
}

/** 构建九项真实任务统计；分组、单位和响应式布局由展示层负责。 */
export function buildTaskStats(
  stats: TraceStats = {},
  progress: TraceProgress | null = null,
  isSending = false,
): TaskStatItem[] {
  const llm = stats.llm;
  const actions = stats.actions ?? progress?.actions;
  const hasActivity = Boolean(llm?.requests || actions || isSending);
  // 任务用时：优先服务端终值（含工具与渲染耗时）；运行中在最近一次进度基数上本地推进
  // ——长编译/长思考期间没有新事件，计时也持续走动（2026-10-08 用户报「实际用时比
  // 显示的任务用时要久」：LLM 路径整篇编译期间该值停在旧值）。
  const liveExtra =
    isSending && progress?.at ? Math.max(0, Date.now() - progress.at) / 1000 : 0;
  const toolMs = Math.round(
    Number(stats.elapsed_s ?? (progress ? (progress.elapsed ?? 0) + liveExtra : 0)) * 1000,
  );
  const modelMs = llm?.duration_ms ?? 0;
  const firstMs = llm?.first_token_avg_ms ?? 0;
  // 保留原统计口径：只用输出 token，生成窗口扣除首 token 等待。
  // 缺失模型耗时不能展示 NaN 或伪造的速度。
  const tokps = firstMs > 0 && modelMs > 0 && (llm?.completion_tokens ?? 0) > 0
    ? Math.round(llm!.completion_tokens! / Math.max((modelMs - firstMs) / 1000, 0.05))
    : 0;
  const cache = (llm?.cache_hit_tokens ?? 0) > 0 && (llm?.prompt_tokens ?? 0) > 0
    ? `${Math.round((llm!.cache_hit_tokens! / llm!.prompt_tokens!) * 100)}%`
    : "--%";

  return [
    { id: "rounds", label: "轮次", value: hasActivity ? "1" : "--" },
    { id: "steps", label: "步骤", value: llm?.requests ? String(llm.requests) : hasActivity ? String(actions ?? "--") : "--" },
    { id: "model", label: "模型", value: modelMs > 0 ? fmtDur(modelMs) : "--" },
    { id: "tools", label: "工具调用", value: toolMs > 0 ? fmtDur(toolMs) : "--" },
    { id: "first-token", label: "首 token 平均", value: firstMs > 0 ? `${(firstMs / 1000).toFixed(1)}s` : "--" },
    { id: "throughput", label: "速度", value: `${tokps || "--"} token/s` },
    { id: "cache", label: "缓存命中", value: cache },
    { id: "input", label: "输入", value: `${llm?.prompt_tokens ? fmtTok(llm.prompt_tokens) : "--"} token` },
    { id: "output", label: "输出", value: `${llm?.completion_tokens ? fmtTok(llm.completion_tokens) : "--"} token` },
  ];
}

/**
 * 统计条回填取数（Vue 原版 restoreStatsFromMessages 1:1 平移，2026-10-08）：
 * 从最后一条携带 result.stats 的 agent 回复取统计（历史会话也有数据）；
 * 无记录返回 null（调用方落 -- 占位）。扫描自尾向前、首个命中即返回
 * （与 Vue 逐条 finishTraceStats 的终态一致——最后一条命中者胜出）。
 */
export function pickRestoredStats(
  msgs: ReadonlyArray<{ role: string; result?: { stats?: unknown } | undefined }>,
): Record<string, unknown> | null {
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i]!;
    if (m.role === "agent" && m.result?.stats) {
      return m.result.stats as Record<string, unknown>;
    }
  }
  return null;
}
