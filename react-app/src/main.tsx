import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "@/components/ui/sonner";
import { initializeTheme } from "@/lib/theme";
import { installContextMenuGuard } from "@/lib/context-menu";
import { router } from "@/app/router";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
  },
});

// 主题必须在 React 挂载前应用，避免闪屏
initializeTheme();
// 右键守卫：拦掉 WebView2 的 Edge 页面菜单（放行输入框与有选中文字的场景）
installContextMenuGuard();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <Toaster position="top-right" />
    </QueryClientProvider>
  </StrictMode>,
);
