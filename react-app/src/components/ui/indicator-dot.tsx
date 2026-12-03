// 统一状态点原语（红点系统 v1，2026-10-13 用户拍板「重构红点系统，该有的状态全加上」）
//
// 语义三分（颜色即语义，全应用统一）：
//   alert  —— 环境/系统异常（危险红）：设置齿轮（环境异常）、服务状态 tab
//   unread —— 未读内容（危险红）：公告铃铛、公告指定的菜单（如会员订阅）
//   brand  —— 有内容待看（品牌色）：更新可用、会话完成未看、预览有改动、排版进行中
//
// 定位由调用方决定（父级 absolute + className，或行内 self-center）；
// 位置惯例：图标右上角 right-0.5/right-1 top-0.5/top-1；行内点靠右 self-center。
import { cn } from "@/lib/utils";

export type IndicatorKind = "alert" | "unread" | "brand";

const KIND_CLASS: Record<IndicatorKind, string> = {
  alert: "bg-[var(--danger,#ef4444)]",
  unread: "bg-[var(--danger,#ef4444)]",
  brand: "bg-[var(--primary)]",
};

export interface IndicatorDotProps {
  kind?: IndicatorKind;
  /** 直径 px：图标角标 8（默认）、行内/页签 7、小页签 6 */
  size?: number;
  /** 呼吸动效（进行中类状态用；静态状态绝不加，避免全屏都在闪） */
  pulse?: boolean;
  className?: string;
  title?: string;
  testId?: string;
}

export function IndicatorDot({
  kind = "alert",
  size = 8,
  pulse = false,
  className,
  title,
  testId,
}: IndicatorDotProps) {
  return (
    <span
      className={cn(
        "pointer-events-none flex-none rounded-full",
        KIND_CLASS[kind],
        pulse && "animate-pulse",
        className,
      )}
      style={{ width: size, height: size }}
      aria-hidden="true"
      title={title}
      data-testid={testId}
      data-indicator-kind={kind}
    />
  );
}
