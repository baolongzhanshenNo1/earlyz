// 状态点信号源（红点系统 v1，2026-10-13）
//
// 只放「跨组件共享、需要主动写入」的信号；纯派生状态（如任务运行中 = chatIsSending
// + chatTaskConvId）不放 store，由消费方从 session store 现读，避免双份真相。
import { create } from "zustand";

interface IndicatorsState {
  /** 有可用新版本（启动检查 / 设置内手动检查写入；更新完成或确认最新后清空） */
  updateVersion: string | null;
  setUpdateVersion: (v: string | null) => void;
  /** 排版任务完成但用户不在该会话（切回该会话即清） */
  convUnseen: Record<number, boolean>;
  markConvUnseen: (convId: number) => void;
  clearConvUnseen: (convId: number) => void;
  /** 任务需要人处理（blocked/failed）——红点，静态不闪；进该会话即清 */
  convAttention: Record<number, "blocked" | "failed">;
  markConvAttention: (convId: number, kind: "blocked" | "failed") => void;
  clearConvAttention: (convId: number) => void;
}

export const useIndicatorsStore = create<IndicatorsState>()((set) => ({
  updateVersion: null,
  setUpdateVersion: (v) => set({ updateVersion: v }),

  convUnseen: {},
  markConvUnseen: (convId) =>
    set((s) => (s.convUnseen[convId] ? s : { convUnseen: { ...s.convUnseen, [convId]: true } })),
  clearConvUnseen: (convId) =>
    set((s) => {
      if (!s.convUnseen[convId]) return s;
      const next = { ...s.convUnseen };
      delete next[convId];
      return { convUnseen: next };
    }),

  convAttention: {},
  markConvAttention: (convId, kind) =>
    set((s) =>
      s.convAttention[convId] === kind
        ? s
        : { convAttention: { ...s.convAttention, [convId]: kind } },
    ),
  clearConvAttention: (convId) =>
    set((s) => {
      if (!s.convAttention[convId]) return s;
      const next = { ...s.convAttention };
      delete next[convId];
      return { convAttention: next };
    }),
}));

/* ═══ 纯函数（优先级/可见性判定，供组件与探针共用） ═══ */

export type GearIndicator = "alert" | "update" | null;

/**
 * 设置齿轮的点（单点位双语义，优先级：环境异常 > 更新可用）。
 * 同时存在时只显红点——更新信息不丢，进设置页「更新与日志」仍可见。
 */
export function resolveGearIndicator(
  envHealthy: boolean | null,
  updateVersion: string | null,
): GearIndicator {
  if (envHealthy === false) return "alert";
  if (updateVersion) return "update";
  return null;
}

export type ConvIndicator = "running" | "attention" | "unseen" | null;

/**
 * 会话项的点。正在看的会话不亮任何点（任务态由对话区本身呈现）；
 * 运行中优先于完成未看（同一会话二者不会并存的场景更多，保留一条语义即可）。
 */
export function resolveConvIndicator(
  convId: number,
  runningConvId: number | null,
  activeConvId: number | null,
  unseen: Record<number, boolean>,
  attention: Record<number, "blocked" | "failed"> = {},
): ConvIndicator {
  if (runningConvId === convId && activeConvId !== convId) return "running";
  // 需要人处理优先于「有新结果」：失败/缺条件的会话必须一眼看见
  if (attention[convId]) return "attention";
  if (unseen[convId]) return "unseen";
  return null;
}

/* ═══ 探针/支持调试钩子（内置应用内调试与 CDP 探针使用；客户端本身不受信，无风控影响） ═══ */
if (typeof window !== "undefined") {
  (window as unknown as Record<string, unknown>).__ezIndicators = useIndicatorsStore;
}
