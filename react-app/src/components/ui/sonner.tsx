"use client"

import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react"
import { Toaster as Sonner, type ToasterProps } from "sonner"

const Toaster = ({ ...props }: ToasterProps) => {
  return (
    <Sonner
      theme="dark"
      className="toaster group"
      icons={{
        success: <CircleCheckIcon className="size-4" />,
        info: <InfoIcon className="size-4" />,
        warning: <TriangleAlertIcon className="size-4" />,
        error: <OctagonXIcon className="size-4" />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          // 深色玻璃浮层（2026-09-23 焕新）：亮暗主题统一深底，类型色只点在图标片上
          "--normal-bg": "rgba(23, 26, 30, 0.92)",
          "--normal-text": "#f2f4f7",
          "--normal-border": "rgba(255, 255, 255, 0.09)",
          "--border-radius": "12px",
          "--font-size": "13px",
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

export { Toaster }
