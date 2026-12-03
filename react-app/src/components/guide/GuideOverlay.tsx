// 现场高亮引导浮层（小样 C 形态 · 方案定稿 §2）
// - 光圈直切不拖尾；浮泡位移 250ms linear；首次落位不做动画（避免从角上滑入）
// - 暗场由光圈盒阴影铺满（pointer-events:none）→ 页面其余部分仍可点，弹层只能由按钮退出
// - 目标元素缺失自动跳步；全部缺失则静默结束
// - 卡型分叉文案：step.keyByCard（如设置组模型步）
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useGuideStore } from "@/stores/guide";
import { visibleSteps } from "@/lib/guide/groups";
import { useT } from "@/lib/i18n";

interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
}

export function GuideOverlay() {
  const activeGroupId = useGuideStore((s) => s.activeGroupId);
  const stepIndex = useGuideStore((s) => s.stepIndex);
  const cardType = useGuideStore((s) => s.cardType);
  const setStepIndex = useGuideStore((s) => s.setStepIndex);
  const stop = useGuideStore((s) => s.stop);
  const { t } = useT();

  const steps = useMemo(
    () => (activeGroupId ? visibleSteps(activeGroupId, cardType) : []),
    [activeGroupId, cardType],
  );
  const step = steps[stepIndex] ?? null;

  const [rect, setRect] = useState<Rect | null>(null);
  const [bubblePos, setBubblePos] = useState<{ top: number; left: number } | null>(null);
  const [placed, setPlaced] = useState(false);
  const bubbleRef = useRef<HTMLDivElement>(null);

  // 目标定位（缺失自动跳步）
  useEffect(() => {
    if (!step) {
      setRect(null);
      return;
    }
    const el = document.querySelector<HTMLElement>(`[data-guide="${step.anchor}"]`);
    if (!el) {
      if (stepIndex < steps.length - 1) setStepIndex(stepIndex + 1);
      else stop();
      return;
    }
    const measure = () => {
      const r = el.getBoundingClientRect();
      setRect({ top: r.top, left: r.left, width: r.width, height: r.height });
    };
    try {
      el.scrollIntoView({ block: "nearest", inline: "nearest" });
    } catch {
      /* ignore */
    }
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [step, stepIndex, steps.length, setStepIndex, stop]);

  // 浮泡落位（渲染后按自身尺寸避让）
  useLayoutEffect(() => {
    if (!rect || !bubbleRef.current) return;
    const bh = bubbleRef.current.offsetHeight;
    const bw = bubbleRef.current.offsetWidth;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let top = rect.top - bh - 14;
    if (top < 8) top = rect.top + rect.height + 14;
    top = Math.min(Math.max(8, top), vh - bh - 8);
    const left = Math.min(Math.max(8, rect.left + rect.width / 2 - bw / 2), vw - bw - 8);
    setBubblePos({ top, left });
    if (!placed) setPlaced(true);
  }, [rect, stepIndex, placed]);

  // 组切换时重置落位态
  useEffect(() => {
    setPlaced(false);
    setBubblePos(null);
  }, [activeGroupId]);

  if (!activeGroupId || !step) return null;

  const isLast = stepIndex >= steps.length - 1;
  const titleKey = step.keyByCard ? step.keyByCard[cardType] : step.key;

  return (
    <>
      {rect && (
        <div
          className="pointer-events-none fixed z-[80] rounded-xl"
          style={{
            top: rect.top - 3,
            left: rect.left - 3,
            width: rect.width + 6,
            height: rect.height + 6,
            boxShadow:
              "0 0 0 3px var(--primary), 0 0 0 9999px rgba(14,20,33,0.58), 0 0 40px rgba(73,75,214,0.4)",
          }}
          data-testid="guide-ring"
        />
      )}

      <div
        ref={bubbleRef}
        className="fixed z-[81] w-[296px] rounded-[14px] border border-border bg-card px-4 py-3.5 text-card-foreground shadow-[0_18px_50px_rgba(14,20,33,0.35)]"
        style={{
          top: bubblePos?.top ?? -9999,
          left: bubblePos?.left ?? -9999,
          opacity: bubblePos ? 1 : 0,
          transition: placed ? "top .25s linear, left .25s linear" : "none",
        }}
        data-testid="guide-bubble"
      >
        <div className="mb-1.5 text-[11px] tracking-[0.12em] text-muted-foreground">
          {t(`guide.${activeGroupId}.name`)} · {t("guide.stepOf", { n: stepIndex + 1, total: steps.length })}
        </div>
        <h4 className="mb-1 text-sm font-semibold">{t(`${titleKey}.h`)}</h4>
        <p className="text-xs leading-relaxed text-muted-foreground">{t(`${titleKey}.p`)}</p>
        <div className="mt-3 flex items-center justify-between">
          <div className="flex gap-1.5">
            {steps.map((_, i) => (
              <span
                key={i}
                className={`h-1.5 rounded-full transition-all duration-200 ${i === stepIndex ? "w-[22px] bg-[var(--primary)]" : "w-1.5 bg-border"}`}
              />
            ))}
          </div>
          <div className="flex items-center gap-2">
            {stepIndex > 0 && (
              <button
                className="rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
                onClick={() => setStepIndex(stepIndex - 1)}
                data-testid="guide-prev"
              >
                {t("guide.prev")}
              </button>
            )}
            <button
              className="text-xs text-muted-foreground transition-colors hover:text-foreground"
              onClick={stop}
              data-testid="guide-skip"
            >
              {t("guide.skip")}
            </button>
            <button
              className="rounded-lg bg-[var(--primary)] px-3.5 py-1.5 text-xs font-semibold text-white transition-opacity hover:opacity-90"
              onClick={() => (isLast ? stop() : setStepIndex(stepIndex + 1))}
              data-testid="guide-next"
            >
              {isLast ? t("guide.done") : t("guide.next")}
            </button>
          </div>
        </div>
      </div>
    </>
  );
}
