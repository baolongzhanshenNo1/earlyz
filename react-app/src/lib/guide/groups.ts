// 新手引导组定义（方案定稿 2026-10-13 §5；文案 key 在 lib/i18n/dict.ts 的 guide.* 段）
//
// 锚点约定：目标元素加 data-guide="<anchor>"；播放时 document.querySelector 定位。
// 组与路由：work/hist/subs/sett/acct 挂路由；result 不挂路由——由「结果卡首次出现」触发。
// 引擎分叉（2026-12-05 起按引擎模式，不看卡型）：byokOnly/cloudOnly 步在播放前按 cardType 过滤（设置组模型步 = 两条互斥的
//   variant key，取整步替换语义，见 visibleSteps 的 variant 处理）。
import type { GuideCardType } from "@/stores/guide";

export interface GuideStepDef {
  /** data-guide 锚点 id */
  anchor: string;
  /** i18n key 前缀：<key>.h（标题）/ <key>.p（正文）；variant 步另见 keyByCard */
  key: string;
  /** 仅本地引擎（用自己的 Key）可见 */
  byokOnly?: boolean;
  /** 仅云端卡可见 */
  cloudOnly?: boolean;
  /**
   * 按卡型取不同文案（如同一步在云端/本地卡下讲不同的话）：
   * { cloud: "guide.x.cloud", byok: "guide.x.byok" }
   */
  keyByCard?: Record<GuideCardType, string>;
}

export interface GuideGroupDef {
  id: string;
  /** 所属路由（result 组为空 = 非路由触发） */
  route?: string;
  steps: GuideStepDef[];
}

export const GUIDE_GROUPS: GuideGroupDef[] = [
  {
    id: "work",
    route: "/",
    steps: [
      // 本地引擎前置：先填 Key（云端引擎用户过滤掉此步）
      { anchor: "a-settings", key: "guide.work.byok0", byokOnly: true },
      { anchor: "a-input", key: "guide.work.1" },
      { anchor: "a-upload", key: "guide.work.2" },
      { anchor: "a-send", key: "guide.work.3" },
    ],
  },
  {
    id: "result",
    steps: [
      { anchor: "a-result-card", key: "guide.result.1" },
      { anchor: "a-result-download", key: "guide.result.2" },
    ],
  },
  {
    id: "hist",
    route: "/products",
    steps: [
      { anchor: "h-row", key: "guide.hist.1" },
      { anchor: "h-search", key: "guide.hist.2" },
    ],
  },
  {
    id: "subs",
    route: "/subscription",
    steps: [
      { anchor: "s-plans", key: "guide.subs.1" },
      { anchor: "s-activate", key: "guide.subs.2" },
    ],
  },
  {
    id: "sett",
    route: "/settings",
    steps: [
      { anchor: "set-tabs", key: "guide.sett.1" },
      { anchor: "set-services", key: "guide.sett.services" },
      { anchor: "set-feedback", key: "guide.sett.feedback" },
      { anchor: "set-models", key: "guide.sett.2", keyByCard: { cloud: "guide.sett.2.cloud", byok: "guide.sett.2.byok" } },
      { anchor: "set-update", key: "guide.sett.3" },
    ],
  },
  {
    // 模型配置细化组（无路由：切到「模型设置」页签时触发，锚点全部在该页签内）
    id: "models",
    steps: [
      {
        anchor: "set-model-cfg",
        key: "guide.models.1",
        keyByCard: { cloud: "guide.models.1.cloud", byok: "guide.models.1.byok" },
      },
      { anchor: "set-add-provider", key: "guide.models.2", byokOnly: true },
    ],
  },
  {
    id: "acct",
    route: "/account",
    steps: [
      { anchor: "acc-email", key: "guide.acct.1" },
      { anchor: "acc-license", key: "guide.acct.2" },
    ],
  },
];

export function groupById(id: string): GuideGroupDef | null {
  return GUIDE_GROUPS.find((g) => g.id === id) ?? null;
}

/** 路由 → 组（/result/:id 等不在表内：result 组由结果卡出现触发） */
export function routeGroupId(pathname: string): string | null {
  if (pathname === "/") return "work";
  if (pathname.startsWith("/products")) return "hist";
  if (pathname.startsWith("/subscription")) return "subs";
  if (pathname.startsWith("/settings")) return "sett";
  if (pathname.startsWith("/account")) return "acct";
  return null;
}

/** 按卡型过滤后的步（byokOnly/cloudOnly） */
export function visibleSteps(groupId: string, cardType: GuideCardType): GuideStepDef[] {
  const def = groupById(groupId);
  if (!def) return [];
  return def.steps.filter((s) => {
    if (s.byokOnly && cardType !== "byok") return false;
    if (s.cloudOnly && cardType !== "cloud") return false;
    return true;
  });
}
