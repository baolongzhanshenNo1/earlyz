/**
 * TextShimmer — 文字扫光（移植 `E:\Tools\UI\文本\Text Shimmer` 的 beui text-shimmer）
 *
 * 原实现（components/motion/text-shimmer.tsx + lib/text-shimmer.ts）：
 *   background-clip:text + 渐变 110deg(muted 30% / foreground 50% / muted 70%)
 *   + keyframes 200% → -200% linear infinite，默认 2.5s。
 *
 * 移植差异（只取手法，不引依赖）：
 *   · 参考件用 tailwind 类 + shadcn token（--muted-foreground/--foreground），这里换 EarlyZ token
 *     （--text-muted / --text），样式落 index.css 的 `.ez-shimmer`（单点定义 keyframes，
 *     避免参考件那种每个实例注入一份 <style> 的重复）；
 *   · prefers-reduced-motion 走 CSS 兜底（参考件用 !important 覆盖内联 animation，原因相同）。
 *
 * 用途：思考态文案（状态行「想一想…」、占位气泡「思考中…」）。
 * 代价：渐变把文字本身变成透明着色，**只可用于装饰性/等待性文案**，不可用于需要精确着色的正文；
 * 长文本扫光会显得晃，单行短语最合适。
 */
import type { CSSProperties, ElementType, ReactNode } from "react";

export interface TextShimmerProps {
  children: ReactNode;
  /** 一次扫光周期（秒），默认 2.0s（2026-12-06 调快：2.5s 用户反馈不明显） */
  duration?: number;
  className?: string;
  as?: ElementType;
}

export default function TextShimmer({
  children,
  duration = 2.0,
  className = "",
  as: Tag = "span",
}: TextShimmerProps) {
  const style: CSSProperties = { animationDuration: `${duration}s` };
  return (
    <Tag className={`ez-shimmer${className ? " " + className : ""}`} style={style}>
      {children}
    </Tag>
  );
}
