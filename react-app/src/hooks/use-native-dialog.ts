// 原生 <dialog> 控制钩（settings / 公告等覆盖式弹窗共用）：
// - showModal()/close() 与外部 open 状态同步（含未开即关的收敛）
// - 退场：data-closing + transitionend 收尾（260ms 兜底），全库 linear 口径
// - ESC 走原生 cancel（调用方 onCancel 里 preventDefault + requestClose）
// - onClose 只在真正关掉后回调一次（已读标记/状态回收挂这里）
import { useCallback, useEffect, useRef, useState } from "react";

export function useNativeDialog(open: boolean, onClose: () => void) {
  const dlgRef = useRef<HTMLDialogElement>(null);
  const [closing, setClosing] = useState(false);
  const closingRef = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const d = dlgRef.current;
    if (!d) return;
    // 外部原生 close（任何绕过 requestClose 的路径）→ 回调 onClose 同步外部状态，防 store/本地态卡死
    const onNativeClose = () => {
      if (!closingRef.current) onCloseRef.current();
    };
    d.addEventListener("close", onNativeClose);
    return () => d.removeEventListener("close", onNativeClose);
  }, []);

  useEffect(() => {
    const d = dlgRef.current;
    if (!d) return;
    if (open && !d.open) {
      closingRef.current = false;
      setClosing(false);
      d.showModal();
    } else if (!open && d.open && !closingRef.current) {
      d.close(); // 外部状态先行关闭（如会话切换）→ 立即收敛，无动画
    }
  }, [open]);

  const requestClose = useCallback(() => {
    const d = dlgRef.current;
    if (!d || !d.open || closingRef.current) return;
    closingRef.current = true;
    setClosing(true);
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      d.removeEventListener("transitionend", handler);
      window.clearTimeout(timer);
      d.close();
      closingRef.current = false;
      setClosing(false);
      onCloseRef.current();
    };
    const handler = (ev: TransitionEvent) => {
      if (ev.target !== d) return;
      finish();
    };
    const timer = window.setTimeout(finish, 260); // 兜底：transitionend 被吞也能收尾
    d.addEventListener("transitionend", handler);
  }, []);

  return { dlgRef, closing, requestClose };
}
