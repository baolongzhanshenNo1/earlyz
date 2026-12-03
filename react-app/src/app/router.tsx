// 路由表：与 Vue 版 router/index.ts 1:1 对齐（react-router v7）
import { createBrowserRouter, Navigate } from "react-router-dom";
import AppShell from "@/app/AppShell";
import ChatView from "@/views/ChatView";
import TemplateMarketView from "@/views/TemplateMarketView";
import SubscriptionView from "@/views/SubscriptionView";
import BatchFormatView from "@/views/BatchFormatView";
import ProductsView from "@/views/ProductsView";
import WelcomeView from "@/views/WelcomeView";
import HistoryView from "@/views/HistoryView";
import DashboardView from "@/views/DashboardView";
import ResultView from "@/views/ResultView";

export const router = createBrowserRouter([
  // 全屏欢迎页（登录/注册门面）：AppShell 外独立路由（2026-09-22 登录注册重构）
  { path: "/welcome", element: <WelcomeView /> },
  {
    element: <AppShell />,
    children: [
      { path: "/", element: <ChatView /> },
      { path: "/templates", element: <TemplateMarketView /> },
      { path: "/subscription", element: <SubscriptionView /> },
      { path: "/batch", element: <BatchFormatView /> },
      { path: "/products", element: <ProductsView /> },
      { path: "/history", element: <HistoryView /> },
      { path: "/dashboard", element: <DashboardView /> },
      { path: "/result/:id", element: <ResultView /> },
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);
