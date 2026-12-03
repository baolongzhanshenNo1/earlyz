/**
 * 颜文字吉祥物（2026-11-21 用户拍板：A 元气 + D 摆烂 两套人格都要）
 *
 * 口径：
 * - 一个情绪 = 一组脸，同一情绪内每 2.5s 换一张（对齐 Hermes 子 agent 的节奏），
 *   让吉祥物「活着」，但跨情绪不做轮播，避免状态含义漂移。
 * - 字体：只有微软雅黑 / MS Gothic 这两个系统字库能吃下这些字形（๑ 走泰文、
 *   ̀ 走日文），所以 .cc-face 单独钉 font-family，不跟正文链。
 * - 换脸时宽度会变（16px 下 60px 到 103px），状态行不做固定槽位：脸多宽就多宽，
 *   标签跟着平移一次，不抖。
 */
export const MASCOT_TICK_MS = 2500;

export const MASCOT_FACES = {
  /** 开工 / 思考：元气备战 ⇄ 摆烂摸鱼 */
  think: ["(๑•̀ω•́)✧", "(￣▽￣)ゞ"],
  /** 干活：咬着牙搬砖 ⇄ 嘴上摆烂手上不停 */
  work: ["(๑•̀ㅂ•́)✧", "(っ˘ω˘ς)"],
  /** 等待 / 卡住：举手呼叫 ⇄ 摊手 */
  wait: ["(」°ロ°)」", "¯\\_(ツ)_/¯"],
  /** 搞定：欢呼 ⇄ 得意 */
  done: ["(ﾉ≧∀≦)ﾉ", "(๑>◡<๑)۶"],
  /** 出错：委屈 ⇄ 翻桌 */
  err: ["(｡•́︿•̀｡)", "(╯°□°)╯︵ ┻━┻"],
} as const;

export type MascotMood = keyof typeof MASCOT_FACES;

/** 状态行文案（2026-11-21 用户要求「连文案一起萌」）：旁白负责情绪，detail 保持事实 */
export const MASCOT_LABELS: Record<"think" | "work", string> = {
  think: "想一想…",
  work: "搬砖中…",
};

export const MASCOT_DONE_LABEL = "搞定";
