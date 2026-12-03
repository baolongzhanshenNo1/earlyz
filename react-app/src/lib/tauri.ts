// Tauri 桥接薄封装：所有 invoke/listen 收口于此，方便统一 mock 与错误处理
import { invoke as tauriInvoke } from "@tauri-apps/api/core";
import { listen as tauriListen, type UnlistenFn } from "@tauri-apps/api/event";

/** Tauri IPC Channel（进度流/事件回传用；从核心包直出，避免各处重复 import） */
export { Channel } from "@tauri-apps/api/core";

/** 是否运行在 Tauri WebView 内（纯浏览器 dev/探针时为 false → 上层可走 mock） */
export const isTauri =
  typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export async function invoke<T>(
  cmd: string,
  args?: Record<string, unknown>,
): Promise<T> {
  return tauriInvoke<T>(cmd, args);
}

export function listen<T>(
  event: string,
  handler: (payload: T) => void,
): Promise<UnlistenFn> {
  return tauriListen<T>(event, (e) => handler(e.payload));
}
