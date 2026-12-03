// 阶段1 地基验证页：i18n / theme / motion / auth / session 全链路烟雾测试
// 阶段2 换成 AppShell + react-router。
import { useState } from "react";
import { motion } from "motion/react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Progress } from "@/components/ui/progress";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useT } from "@/lib/i18n";
import { useThemeStore } from "@/lib/theme";
import { isTauri } from "@/lib/tauri";
import { useShallow } from "zustand/react/shallow";
import { useAuthStore } from "@/stores/auth";
import { useSessionStore } from "@/stores/session";
import { T_FAST } from "@/lib/motion";

function MotionDemo() {
  const [run, setRun] = useState(false);
  return (
    <div className="flex items-center gap-3">
      <Button variant="outline" size="sm" onClick={() => setRun((v) => !v)}>
        线性动画
      </Button>
      <motion.div
        className="h-2 w-20 rounded-full bg-primary"
        animate={{ x: run ? 120 : 0 }}
        transition={T_FAST}
        data-testid="motion-linear"
      />
    </div>
  );
}

export default function App() {
  const { t, locale, toggleLocale } = useT();
  const theme = useThemeStore((s) => s.theme);
  const setTheme = useThemeStore((s) => s.setTheme);
  const authState = useAuthStore(
    useShallow((s) => ({
      user: s.user,
      token: !!s.token,
      membership: !!s.membership,
    })),
  );
  const sessionState = useSessionStore(
    useShallow((s) => ({
      activeConversationId: s.activeConversationId,
      messages: s.chatMessages.length,
    })),
  );

  return (
    <div className="flex h-screen items-center justify-center bg-background text-foreground">
      <div className="w-[560px] rounded-lg border bg-card p-8 shadow-sm">
        <div className="flex items-center justify-between">
          <h1 className="text-2xl font-semibold tracking-tight">{t("brand.name")}</h1>
          <Badge variant="secondary">地基层 P1</Badge>
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          {t("brand.tagline")} · locale={locale} · tauri={String(isTauri)}
        </p>
        <Separator className="my-6" />

        <div className="flex flex-wrap items-center gap-3">
          <Button
            size="sm"
            variant="outline"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          >
            切换{theme === "dark" ? "亮色" : "暗色"}
          </Button>
          <Button size="sm" variant="outline" onClick={toggleLocale}>
            EN/中文
          </Button>
          <MotionDemo />
        </div>

        <div className="mt-6 grid gap-3 text-sm">
          <div className="rounded border p-3 font-mono text-xs">
            auth: user={authState.user ? "✓" : "—"} token={authState.token ? "✓" : "—"} membership={authState.membership ? "✓" : "—"}
            <br />
            session: conv={String(sessionState.activeConversationId)} msgs={String(sessionState.messages)}
          </div>
          <div className="grid gap-2">
            <Label htmlFor="demo-input">输入框</Label>
            <Input id="demo-input" placeholder="试试输入…" />
          </div>
          <div className="flex items-center gap-3">
            <Switch id="demo-switch" />
            <Label htmlFor="demo-switch">开关</Label>
          </div>
          <Progress value={62} />
          <div className="flex items-center gap-3">
            <Button>主操作</Button>
            <Button variant="secondary">次要</Button>
            <Button variant="ghost">幽灵</Button>
            <Button variant="destructive">危险</Button>
          </div>
        </div>

        <Tabs defaultValue="a" className="mt-6">
          <TabsList>
            <TabsTrigger value="a">页签甲</TabsTrigger>
            <TabsTrigger value="b">页签乙</TabsTrigger>
          </TabsList>
          <TabsContent value="a" className="pt-3 text-sm text-muted-foreground">
            甲内容
          </TabsContent>
          <TabsContent value="b" className="pt-3 text-sm text-muted-foreground">
            乙内容
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
