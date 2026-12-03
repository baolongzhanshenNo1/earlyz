// i18n 逻辑层：自 Vue 版 i18n/index.ts 平移（vue ref → zustand）
// 用法：const { t, locale, setLocale, toggleLocale } = useT()
import { useCallback, useMemo } from "react";
import { create } from "zustand";
import { messages, type Locale } from "./dict";

export type { Locale };
export type TranslateParams = Record<string, string | number>;

const STORAGE_KEY = "earlyz-locale";

function initialLocale(): Locale {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "zh" || saved === "en") return saved;
  } catch {
    /* ignore */
  }
  return "zh"; // 默认中文
}

interface I18nState {
  locale: Locale;
  setLocale: (l: Locale) => void;
  toggleLocale: () => void;
}

export const useI18nStore = create<I18nState>()((set, get) => ({
  locale: initialLocale(),
  setLocale: (l) => {
    try {
      localStorage.setItem(STORAGE_KEY, l);
    } catch {
      /* ignore */
    }
    document.documentElement.lang = l === "zh" ? "zh-CN" : "en";
    set({ locale: l });
  },
  toggleLocale: () => get().setLocale(get().locale === "zh" ? "en" : "zh"),
}));

/** 非响应式翻译（事件回调里用；渲染时请用 useT()） */
export function translate(key: string, params?: TranslateParams): string {
  const locale = useI18nStore.getState().locale;
  return translateWith(locale, key, params);
}

function translateWith(
  locale: Locale,
  key: string,
  params?: TranslateParams,
): string {
  const dict = messages[locale];
  let s = dict[key] ?? messages.zh[key] ?? key;
  if (params) {
    for (const k of Object.keys(params)) {
      s = s.replace(new RegExp(`\\{${k}\\}`, "g"), String(params[k]));
    }
  }
  return s;
}

/** 响应式翻译 hook：locale 变更自动重渲染 */
export function useT() {
  const locale = useI18nStore((s) => s.locale);
  const t = useMemo(
    () => (key: string, params?: TranslateParams) =>
      translateWith(locale, key, params),
    [locale],
  );
  const setLocale = useI18nStore((s) => s.setLocale);
  const toggleLocale = useI18nStore((s) => s.toggleLocale);
  const cbSetLocale = useCallback((l: Locale) => setLocale(l), [setLocale]);
  const cbToggle = useCallback(() => toggleLocale(), [toggleLocale]);
  return { t, locale, setLocale: cbSetLocale, toggleLocale: cbToggle };
}
