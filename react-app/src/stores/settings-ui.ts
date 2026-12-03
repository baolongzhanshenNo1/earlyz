// 设置弹窗开关（覆盖式原生 <dialog>；设置不再占 /settings 路由——入口收敛：
// 侧栏齿轮 / 账户菜单「设置」→ openSettings()）。
import { create } from "zustand";

interface SettingsUiState {
  open: boolean;
  openSettings: () => void;
  closeSettings: () => void;
}

export const useSettingsUi = create<SettingsUiState>((set) => ({
  open: false,
  openSettings: () => set({ open: true }),
  closeSettings: () => set({ open: false }),
}));
