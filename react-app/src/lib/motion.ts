// Motion 全局预设 —— 动效口径（用户 2026-08-29 拍板）：
//   全库 linear；spring 豁免仅「启动页→主界面」「弹窗进场」两处，效果不佳按实际调整。
// 基准（对标 Linear/Stripe）：微交互 120-150ms、面板 200-280ms、页面切换 300ms。
import type { Transition } from "motion/react";

export const DURATION = {
  /** 微交互 hover/按压（对标 Linear） */
  fast: 0.15,
  /** 通用过渡 */
  normal: 0.25,
  /** 遮罩：进慢出快（对标 Stripe Modal） */
  overlayIn: 0.24,
  overlayOut: 0.2,
  /** 面板：进慢出快 */
  panelIn: 0.32,
  panelOut: 0.18,
  /** 页面切换 out-in */
  pageIn: 0.22,
  pageOut: 0.14,
  /** 下拉菜单/页签 */
  menu: 0.12,
  tab: 0.12,
} as const;

/** 线性曲线（全库默认） */
export const LINEAR = "linear" as const;

export const T_FAST: Transition = { duration: DURATION.fast, ease: LINEAR };
export const T_NORMAL: Transition = { duration: DURATION.normal, ease: LINEAR };
export const T_OVERLAY_IN: Transition = { duration: DURATION.overlayIn, ease: LINEAR };
export const T_OVERLAY_OUT: Transition = { duration: DURATION.overlayOut, ease: LINEAR };
export const T_PANEL_IN: Transition = { duration: DURATION.panelIn, ease: LINEAR };
export const T_PANEL_OUT: Transition = { duration: DURATION.panelOut, ease: LINEAR };
export const T_PAGE_IN: Transition = { duration: DURATION.pageIn, ease: LINEAR };
export const T_PAGE_OUT: Transition = { duration: DURATION.pageOut, ease: LINEAR };
export const T_MENU: Transition = { duration: DURATION.menu, ease: LINEAR };

/** ⚠️ spring 豁免 #1：启动页 → 主界面（唯一 useSpring 处之一） */
export const SPRING_PAGE_ENTER: Transition = {
  type: "spring",
  stiffness: 260,
  damping: 26,
  mass: 0.9,
};

/** ⚠️ spring 豁免 #2：弹窗进场 */
export const SPRING_MODAL: Transition = {
  type: "spring",
  stiffness: 340,
  damping: 30,
  mass: 0.9,
};
