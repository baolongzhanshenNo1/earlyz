// 认证/会员 store：自 Vue 版 stores/auth.ts（pinia）1:1 平移 → zustand
// 派生值（isLoggedIn/isByok/createdAt 等）改为 selector hook 导出
import { create } from "zustand";
import {
  login as apiLogin,
  loginByEmailCode as apiLoginCode,
  register as apiRegister,
  logout as apiLogout,
  getMe,
  getMembership,
  getAuthToken,
  setAuthToken,
  setRefreshToken,
  refreshToken as apiRefresh,
  clearAuthToken,
  syncTemplates,
  type AuthUser,
  type MembershipInfo,
  type TokenResponse,
} from "@/lib/api";

interface AuthState {
  user: AuthUser | null;
  token: string | null;
  membership: MembershipInfo | null;
  loading: boolean;
  error: string | null;
  init: () => Promise<void>;
  login: (em: string, pw: string) => Promise<void>;
  loginWithCode: (em: string, code: string) => Promise<void>;
  register: (ticket: string, pw: string) => Promise<void>;
  logout: () => Promise<void>;
  loadMembership: () => Promise<void>;
}

export const useAuthStore = create<AuthState>()((set, get) => {
  // 2026-09-27：用户信息本地缓存——服务端 5xx/断网时用它兜住 UI（不清登录态），
  // 服务恢复后 init() 会用 getMe 真实数据覆盖
  const USER_CACHE_KEY = 'earlyz.user_cache'
  function readUserCache(): AuthUser | null {
    try {
      const raw = localStorage.getItem(USER_CACHE_KEY)
      return raw ? (JSON.parse(raw) as AuthUser) : null
    } catch {
      return null
    }
  }
  function writeUserCache(u: AuthUser | null) {
    try {
      if (u) localStorage.setItem(USER_CACHE_KEY, JSON.stringify(u))
      else localStorage.removeItem(USER_CACHE_KEY)
    } catch {
      /* ignore */
    }
  }

  /** 应用令牌：设 token+user，落持久化，再 getMe 刷新完整字段 */
  async function _applyToken(res: TokenResponse) {
    set({ token: res.access_token, user: res.user });
    await setAuthToken(res.access_token);
    await setRefreshToken(res.refresh_token);
    // 用 getMe 刷新确保拿到 created_at 等完整字段
    try {
      const u = await getMe();
      set({ user: u });
      writeUserCache(u);
    } catch {
      /* 保留 res.user */
    }
    // 内置模板包（2026-09-26）：登录态变化即重新同步——模板资产在服务端，
    // 拉不到就没有内置模板（用户自己上传的模板不受影响）。不阻塞登录流程。
    syncTemplates(true).catch(() => {});
  }

  return {
    user: null,
    token: null,
    membership: null,
    loading: false,
    error: null,

    /** 启动：读已存令牌 → 拉用户+会员；access 失效则用 refresh 续 */
    async init() {
      set({ loading: true, error: null });
      try {
        const existing = await getAuthToken();
        if (!existing) return;
        set({ token: existing });
        // 有登录态 → 启动即同步内置模板包（无离线宽限：失败则本次会话没有内置模板）
        syncTemplates(true).catch(() => {});
        try {
          const u = await getMe();
          set({ user: u });
          writeUserCache(u);
        } catch (e) {
          // 2026-09-27 修复：只有 401/403（令牌确实失效）才允许进入「续期/登出」分支；
          // 5xx/429（服务故障）与网络错误一律保留登录态——此前 auth 服务池耗尽返回 500，
          // 会被当成熟登录失效清掉 token，用户每次重启都被踢下线。
          const status = (e as { status?: number })?.status;
          if (status !== 401 && status !== 403) {
            set({ user: get().user ?? readUserCache(), error: (e as Error).message || "授权服务暂时不可用" });
            return;
          }
          // access 过期，尝试 refresh
          const refreshed = await apiRefresh();
          if (refreshed) {
            await _applyToken(refreshed);
          } else {
            await clearAuthToken();
            writeUserCache(null);
            set({ token: null, user: null });
            return;
          }
        }
        await get().loadMembership();
      } catch (e: unknown) {
        set({ error: (e as Error).message || "初始化失败" });
      } finally {
        set({ loading: false });
      }
    },

    async loadMembership() {
      if (!get().token) return;
      try {
        set({ membership: await getMembership() });
      } catch {
        set({ membership: null });
      }
    },

    async login(em: string, pw: string) {
      set({ loading: true, error: null });
      try {
        const res = await apiLogin(em, pw);
        await _applyToken(res);
        await get().loadMembership();
      } catch (e: unknown) {
        set({ error: (e as Error).message || "登录失败" });
        throw e;
      } finally {
        set({ loading: false });
      }
    },

    async loginWithCode(em: string, code: string) {
      set({ loading: true, error: null });
      try {
        const res = await apiLoginCode(em, code);
        await _applyToken(res);
        await get().loadMembership();
      } catch (e: unknown) {
        set({ error: (e as Error).message || "登录失败" });
        throw e;
      } finally {
        set({ loading: false });
      }
    },

    async register(ticket: string, pw: string) {
      set({ loading: true, error: null });
      try {
        const res = await apiRegister(ticket, pw);
        await _applyToken(res);
        await get().loadMembership();
      } catch (e: unknown) {
        set({ error: (e as Error).message || "注册失败" });
        throw e;
      } finally {
        set({ loading: false });
      }
    },

    async logout() {
      await apiLogout();
      writeUserCache(null);
      set({ token: null, user: null, membership: null });
    },
  };
});

/* ── 派生 selector hooks（对应 pinia computed）── */

export const useIsLoggedIn = () =>
  useAuthStore((s) => !!s.token && !!s.user);

export const useEmail = () => useAuthStore((s) => s.user?.email ?? "");

export const useIsMember = () => useAuthStore((s) => s.membership?.active ?? false);

export const useDaysRemaining = () =>
  useAuthStore((s) => s.membership?.days_remaining ?? 0);

export const useMembershipExpiresAt = () =>
  useAuthStore((s) => s.membership?.membership_expires_at ?? null);

export const usePlanName = () => useAuthStore((s) => s.membership?.plan ?? "");

export const useIsByok = () =>
  useAuthStore((s) => (s.membership?.plan ?? "").endsWith("-byok"));

export const useTokenBalance = () =>
  useAuthStore((s) => s.membership?.token_balance ?? 0);

export const useTokenTotal = () =>
  useAuthStore((s) => s.membership?.token_total ?? 0);

/** 从 JWT crt 字段读取注册时间（绕过 API 序列化问题，逐行平移自 pinia 版） */
export const useJwtCreatedAt = () =>
  useAuthStore((s) => {
    try {
      const t = s.token;
      if (!t) return null;
      const parts = t.split(".");
      if (parts.length < 3) return null;
      // JWT 用 base64url (-_ 代替 +/)，需要转成标准 base64
      let b64 = parts[1]!.replace(/-/g, "+").replace(/_/g, "/");
      while (b64.length % 4) b64 += "=";
      const payload = JSON.parse(atob(b64));
      const crt = payload.crt;
      return crt ? new Date(crt).toLocaleDateString() : null;
    } catch {
      return null;
    }
  });
