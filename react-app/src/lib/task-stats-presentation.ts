import type { TaskStatId, TaskStatItem } from "./task-stats";

const GROUPS = [
  { id: "flow", label: "任务流程", ids: ["rounds", "steps", "tools"] },
  { id: "model", label: "模型表现", ids: ["model", "first-token", "throughput"] },
  { id: "usage", label: "用量", ids: ["cache", "input", "output"] },
] as const;

const PRESENTATION: Record<TaskStatId, { label: string; detail: string }> = {
  rounds: { label: "轮次", detail: "本次任务的轮次统计。任务尚未开始时不显示数值。" },
  steps: { label: "步骤", detail: "优先显示本次任务的模型请求数；模型统计缺失时，退回显示已记录的动作数。" },
  tools: { label: "任务用时", detail: "任务开始后累计的处理时间。" },
  model: { label: "模型用时", detail: "本次任务中模型请求累计使用的时间。" },
  "first-token": { label: "首字等待", detail: "模型请求发出后，到首个 token 返回的平均等待时间。" },
  throughput: { label: "输出速度", detail: "模型每秒生成的输出 token 数，不把输入 token 计入输出速度。" },
  cache: { label: "缓存命中", detail: "命中缓存的输入 token 占全部输入 token 的比例，不包含输出。" },
  input: { label: "输入", detail: "本次任务累计发送给模型的输入 token 数，K 表示千。" },
  output: { label: "输出", detail: "本次任务累计由模型生成的输出 token 数，K 表示千。" },
};

export interface PresentedTaskStat extends TaskStatItem {
  detail: string;
  number: string;
  unit: string;
  missing: boolean;
}

/**
 * 展示层统一的数值/单位拆分：数字与时间分隔符留在数值层，
 * 单位层放量级后缀与单位标记——
 *   `12s` → `12`+`s`；`1m12s` → `1:12`+`min`；`438.0K token` → `438.0`+`K token`。
 * 只影响呈现层级，不改动 task-stats 的指标计算；原始 value 原样保留（tooltip/aria 辅助读数）。
 */
function splitNumberUnit(value: string): { number: string; unit: string } {
  // token 计数：`N token` / `N token/s`；K/M 量级后缀并入单位层，不再混进大号数字。
  const token = value.match(/^(\d+(?:\.\d+)?)([KM])?\s+(token(?:\/s)?)$/);
  if (token) {
    const scale = token[2] ? `${token[2]} ` : "";
    return { number: token[1]!, unit: `${scale}${token[3]!}` };
  }
  // 复合时长用 min:sec，避免分钟单位夹在大号数字中；原始值仍用于辅助读数。
  const minutes = value.match(/^(\d+)m(\d{2})s$/);
  if (minutes) return { number: `${minutes[1]}:${minutes[2]}`, unit: "min" };
  // 秒与百分比：`12s` / `2.7s` / `91%`
  const tail = value.match(/^(.+?)(s|%)$/);
  if (tail) return { number: tail[1]!, unit: tail[2]! };
  return { number: value, unit: "" };
}

/** 纯展示层：保留原值供辅助阅读；不重算指标、不触碰上游统计。 */
export function presentTaskStat(item: TaskStatItem): PresentedTaskStat {
  const presentation = PRESENTATION[item.id];
  const missing = item.value.includes("--");
  const { number, unit } = missing ? { number: "—", unit: "" } : splitNumberUnit(item.value);
  return { ...item, ...presentation, number, unit, missing };
}

export function groupTaskStats(items: readonly TaskStatItem[]) {
  const byId = new Map(items.map(item => [item.id, presentTaskStat(item)]));
  return GROUPS.map(group => ({
    id: group.id,
    label: group.label,
    items: group.ids.flatMap(id => {
      const item = byId.get(id);
      return item ? [item] : [];
    }),
  }));
}
