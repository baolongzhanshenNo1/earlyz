// 新手引导状态（现场高亮式 · 方案定稿 2026-10-13）
//
// 规则（与方案定稿 §3/§4 一致）：
// - 一组 = 一页/一状态；自动播上限 1 次——**开播即记已看**（跳过/导航中断/走完都不再自动播；
//   重看走「使用指南」入口）。避免「导航打断 → 回来又弹」的循环打扰。
// - 老用户（引导系统首次运行时已有历史数据）预标记全部既有组为已看；未来新增组不在预标记
//   清单内 → 首访照常自动播一次 = 「本版新增自动播」机制。
// - 引擎分叉：按 engine_mode（local → byok 讲法，cloud → 云端讲法），2026-12-05 起与卡型无关。
// - 标记持久化：localStorage（earlyz-guide-seen / earlyz-guide-init）。
import { create } from "zustand";
import { GUIDE_GROUPS, groupById, routeGroupId } from "@/lib/guide/groups";

export type GuideCardType = "cloud" | "byok";

const SEEN_KEY = "earlyz-guide-seen";
const INIT_KEY = "earlyz-guide-init";

function loadSeen(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(SEEN_KEY);
    return raw ? (JSON.parse(raw) as Record<string, boolean>) : {};
  } catch {
    return {};
  }
}

function saveSeen(seen: Record<string, boolean>) {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify(seen));
  } catch {
    /* ignore */
  }
}

interface GuideState {
  cardType: GuideCardType;
  seen: Record<string, boolean>;
  /** 正在播放的组（null = 无） */
  activeGroupId: string | null;
  stepIndex: number;

  setCardType: (t: GuideCardType) => void;
  /** 启动时调用一次：老用户预标记既有组（只跑一次，靠 earlyz-guide-init 兜底） */
  init: (isExistingUser: boolean, version: string) => void;
  markSeen: (groupId: string) => void;
  /** 开始播放（自动/手动统一入口；调用即记已看） */
  start: (groupId: string) => void;
  setStepIndex: (i: number) => void;
  /** 关闭（跳过/走完/中断共用；不再弹的判定已由 start 记看完成） */
  stop: () => void;
  /** 路由变化：离开当前组 → 关闭；进入新页 → 首访自动播 */
  onRoute: (pathname: string) => void;
  /** 未看过则自动播放（有正在播的不打断） */
  tryAutoPlay: (groupId: string) => void;
}

export const useGuideStore = create<GuideState>()((set, get) => ({
  cardType: "cloud",
  seen: typeof window !== "undefined" ? loadSeen() : {},
  activeGroupId: null,
  stepIndex: 0,

  setCardType: (t) => set({ cardType: t }),

  init: (isExistingUser, version) => {
    try {
      if (localStorage.getItem(INIT_KEY)) return; // 只跑一次
      localStorage.setItem(INIT_KEY, version);
    } catch {
      /* ignore */
    }
    if (!isExistingUser) return; // 新用户：首访正常自动播
    const seen = get().seen;
    const next = { ...seen };
    let changed = false;
    for (const g of GUIDE_GROUPS) {
      if (!next[g.id]) {
        next[g.id] = true;
        changed = true;
      }
    }
    if (changed) {
      saveSeen(next);
      set({ seen: next });
    }
  },

  markSeen: (groupId) => {
    const next = { ...get().seen, [groupId]: true };
    saveSeen(next);
    set({ seen: next });
  },

  start: (groupId) => {
    get().markSeen(groupId);
    set({ activeGroupId: groupId, stepIndex: 0 });
  },

  setStepIndex: (i) => set({ stepIndex: Math.max(0, i) }),

  stop: () => set({ activeGroupId: null, stepIndex: 0 }),

  onRoute: (pathname) => {
    const active = get().activeGroupId;
    if (active) {
      const def = groupById(active);
      // result 组无 route（由结果卡出现触发），导航时一并关闭
      if (!def?.route || !pathname.startsWith(def.route)) get().stop();
    }
    const gid = routeGroupId(pathname);
    if (gid) get().tryAutoPlay(gid);
  },

  tryAutoPlay: (groupId) => {
    if (!get().seen[groupId] && !get().activeGroupId) get().start(groupId);
  },
}));

/* ═══ 探针钩子（与 __ezIndicators 同口径；客户端本身不受信，无风控影响） ═══ */
if (typeof window !== "undefined") {
  (window as unknown as Record<string, unknown>).__ezGuide = useGuideStore;
}
