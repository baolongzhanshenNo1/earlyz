import { useEffect, useState } from "react";
import { MASCOT_FACES, MASCOT_TICK_MS, type MascotMood } from "@/lib/mascot";

/**
 * 颜文字吉祥物：一个情绪一组脸，组内每 2.5s 换一张。
 * 只更新自己这一帧，不惊动父组件（ChatView 每个 tick 重渲染会带崩长列表滚动）。
 */
export function MascotFace({
  mood,
  className = "",
}: {
  mood: MascotMood;
  className?: string;
}) {
  const frames = MASCOT_FACES[mood];
  const [tick, setTick] = useState(0);

  useEffect(() => {
    setTick(0);
    if (frames.length < 2) return;
    const reduce =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const timer = window.setInterval(
      () => setTick((n) => n + 1),
      MASCOT_TICK_MS,
    );
    return () => window.clearInterval(timer);
  }, [mood, frames.length]);

  return (
    <span className={`cc-face ${className}`.trim()} data-mood={mood} aria-hidden="true">
      {frames[tick % frames.length]}
    </span>
  );
}
