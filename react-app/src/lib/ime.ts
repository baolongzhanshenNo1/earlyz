/** 输入法（CJK）组合态判定：组合中的 Enter 是「选候选字」，不是提交/换行。
 *
 *  isComposing 覆盖 Chrome/Edge/Firefox；
 *  keyCode 229（VK_PROCESSKEY）兜 Safari 的事件顺序错位（compositionend 先到、isComposing 已复位）。
 *  依据 modern-web-guidance/forms/ime-safe-enter-submit。
 */
export function isImeComposing(native: KeyboardEvent): boolean {
  return native.isComposing || native.keyCode === 229
}
