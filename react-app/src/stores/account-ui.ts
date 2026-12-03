// 账号面板开关（覆盖式原生 <dialog>；账号不再占 /account 路由——入口收敛：侧栏账户条）。
import { create } from "zustand";

interface AccountUiState {
  open: boolean;
  openAccount: () => void;
  closeAccount: () => void;
}

export const useAccountUi = create<AccountUiState>((set) => ({
  open: false,
  openAccount: () => set({ open: true }),
  closeAccount: () => set({ open: false }),
}));
