// 主题（React 版）：自 Vue 版 composables/theme.ts 平移
// 差异：Vue 用 html[data-theme] 属性 → React 用 .dark class（Tailwind 策略，已配 @custom-variant dark）
import { create } from "zustand";

export type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "earlyz-theme";

export function applyTheme(t: Theme): void {
  document.documentElement.classList.toggle("dark", t === "dark");
  document.documentElement.style.colorScheme = t;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, t);
  } catch {
    /* localStorage unavailable */
  }
}

/** 读持久化主题并立即应用（必须在 React 挂载前调用，避免闪屏） */
export function initializeTheme(): Theme {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(THEME_STORAGE_KEY);
  } catch {
    /* ignore */
  }
  const t: Theme = saved === "dark" || saved === "light" ? saved : "light";
  applyTheme(t);
  useThemeStore.setState({ theme: t });
  return t;
}

interface ThemeState {
  theme: Theme;
  setTheme: (t: Theme) => void;
}

export const useThemeStore = create<ThemeState>()((set) => ({
  theme: "light",
  setTheme: (t) => {
    applyTheme(t);
    set({ theme: t });
  },
}));
