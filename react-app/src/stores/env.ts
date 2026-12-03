// env.ts — 组件运行环境健康状态（§20/B2 /api/components 的全局投影）
// 用途：设置齿轮红点 + ChatView 发送前环境门禁（环境坏了先报环境，不误导成登录问题）
// 2026-09-20 客户实锤：旧版残留进程占 8765 → 组件异常；用户上传时却收到「请先登录」，
// 归因错误。此 store 让前端有统一的环境健康真相源。
import { create } from "zustand";
import { fetchComponents, type ComponentInfo } from "@/lib/api";

interface EnvState {
  components: ComponentInfo[];
  /** 轮询失败（本地服务不可达）→ 亦视为环境异常；区分于"还没检测" */
  failed: boolean;
  loading: boolean;
  lastChecked: number;
  refresh: () => Promise<void>;
}
export type { EnvState };

/** 探测一次组件清单（失败自动复检一次）：瞬态失败（服务启动/重启窗口）不亮红点——「检查完再亮」。 */
export async function probeComponents(): Promise<ComponentInfo[]> {
  try {
    return await fetchComponents();
  } catch {
    await new Promise((r) => setTimeout(r, 1500));
    return await fetchComponents();
  }
}

export const useEnvStore = create<EnvState>()((set, get) => ({
  components: [],
  failed: false,
  loading: false,
  lastChecked: 0,
  async refresh() {
    if (get().loading) return;
    set({ loading: true });
    try {
      const cs = await probeComponents();
      set({ components: cs, failed: false, lastChecked: Date.now() });
    } catch {
      // 服务不可达（复检后仍失败）：不覆盖旧 components（保留上次详情），但标记失败
      set({ failed: true, lastChecked: Date.now() });
    } finally {
      set({ loading: false });
    }
  },
}));

/** null=尚未检测；true=全部正常；false=存在异常或服务不可达 */
export function selectEnvHealthy(s: {
  components: ComponentInfo[];
  failed: boolean;
  lastChecked: number;
}): boolean | null {
  if (!s.lastChecked) return null; // 还没检测过
  if (s.failed) return false;
  if (!s.components.length) return false;
  return s.components.every((c) => c.status === "ok");
}

export const useEnvHealthy = () => useEnvStore(selectEnvHealthy);

/** 异常组件清单（label），用于提示文案 */
export const useEnvBadLabels = () =>
  useEnvStore((s) => {
    if (!s.lastChecked) return [];
    if (s.failed) return ["本地服务"];
    return s.components.filter((c) => c.status !== "ok").map((c) => c.label);
  });