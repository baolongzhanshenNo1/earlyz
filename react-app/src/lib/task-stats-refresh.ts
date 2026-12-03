/**
 * done 后延迟补拉的代际保护骨架（ChatView 用）。
 *
 * 统计条的模型数据在任务 done 后才由服务端结算，前端在 done 后延迟补拉；
 * 延迟窗口与网络窗口内任务可能已停止、会话已切走或已开始新任务——
 * 因此全程两段归属校验：延迟到达（发起请求前）与网络返回后各验一次，
 * 任一环节失守即放弃写回，避免上一任务的数值覆盖当前任务的统计展示。
 *
 * 纯 TS、无 React / Store 依赖，便于可执行回归测试直接驱动。
 */

export type DeferredStatsRefreshOutcome =
  | "stale" // 归属校验失败（停止 / 切会话 / 新任务）→ 丢弃
  | "empty" // 补拉无数据或失败 → 保持原样
  | "kept" // 当前已有模型统计 → 不覆盖
  | "applied"; // 已写回合并统计

export interface DeferredStatsRefreshOptions {
  /** 延迟毫秒数（生产 2000） */
  delayMs: number;
  /** 归属校验：仅当仍是发起补拉的那个任务时为 true */
  isCurrentTask: () => boolean;
  /** 拉取远端统计（失败 / 无数据返回 null） */
  fetchStats: () => Promise<Record<string, unknown> | null>;
  /** 当前展示是否已有模型统计（有则不覆盖） */
  hasLlmStats: () => boolean;
  /** 写回合并后的统计 */
  applyStats: (remote: Record<string, unknown>) => void;
}

/** 发起延迟补拉；返回结果仅供测试观测，产品调用可忽略。 */
export function deferredStatsRefresh(
  opts: DeferredStatsRefreshOptions,
): Promise<DeferredStatsRefreshOutcome> {
  return new Promise((resolve) => {
    setTimeout(async () => {
      // 第一段：延迟到达后先验归属（停止 / 切会话 / 新任务后一概拒绝，连请求都不发）。
      if (!opts.isCurrentTask()) {
        resolve("stale");
        return;
      }
      let remote: Record<string, unknown> | null = null;
      try {
        remote = await opts.fetchStats();
      } catch {
        resolve("empty");
        return;
      }
      // 第二段：网络返回后再验归属（等待期间的任务切换不得写回）。
      if (!opts.isCurrentTask()) {
        resolve("stale");
        return;
      }
      if (!remote) {
        resolve("empty");
        return;
      }
      if (opts.hasLlmStats()) {
        resolve("kept");
        return;
      }
      opts.applyStats(remote);
      resolve("applied");
    }, opts.delayMs);
  });
}
