import { useEffect, useState } from "react";

/**
 * 预览生成中的「打盹遮罩」（2026-11-21 用户拍板）：
 * 8 张慵懒/摆烂脸轮换，3s 一张（比状态行 2.5s 更慢 = 更困）。
 * 脸池按用户挑定：打盹/睡着/眯一会儿/叹气/咸鱼/摆烂敬上/摊开/佛系。
 *
 * 只用文字 + CSS：不引图片、不发字体文件；字符全部落在微软雅黑单库
 * （fontTools 逐字查过 cmap，CDP 查过真实渲染字库 = 单库、零缺字）。
 */
const NAP_FACES = [
  "(￣o￣)",        // 打盹
  "(－ω－)",       // 睡着
  "(˘ω˘)",       // 眯一会儿
  "(´-ω-`)",     // 叹气
  "(っ˘ω˘ς)",     // 咸鱼
  "(￣▽￣)ゞ",      // 摆烂敬上
  "ヽ(´ー｀)ノ",     // 摊开
  "(¯▽¯)",       // 佛系
] as const;

const NAP_TICK_MS = 3000;

export function NapMask() {
  const [tick, setTick] = useState(0);
  const [sec, setSec] = useState(0);

  // 换脸：prefers-reduced-motion 下停在第一张，不轮换
  useEffect(() => {
    const reduce =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) return;
    const timer = window.setInterval(() => setTick((n) => n + 1), NAP_TICK_MS);
    return () => window.clearInterval(timer);
  }, []);

  // 已用秒数：挂载即等待开始（= pageSet.loading 变 true 那一刻），只报真实值
  useEffect(() => {
    const t0 = Date.now();
    const timer = window.setInterval(() => {
      setSec(Math.floor((Date.now() - t0) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="pv-nap" role="status" aria-live="polite" aria-busy="true">
      <div className="pv-nap-stage">
        <span className="pv-nap-face">{NAP_FACES[tick % NAP_FACES.length]}</span>
        <span className="pv-nap-z z1">z</span>
        <span className="pv-nap-z z2">z</span>
        <span className="pv-nap-z z3">Z</span>
      </div>
      <p className="pv-nap-cap">
        正在排版，打个盹就好…
        <em>已用 {sec} 秒</em>
      </p>
    </div>
  );
}
