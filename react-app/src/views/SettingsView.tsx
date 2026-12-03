// 设置视图（React 版）：1:1 平移 SettingsView.vue（五页签：更新与日志 / 服务状态 / 模型设置 / 账户 / 鸣谢）
//
// 平移说明（必然 React 化 / 评审项落地）：
//  - 路由：useSearchParams 读 ?tab=（Vue: $route.query.tab），replace 写回，支持前进/后退与深链
//  - 页签：源文件为自定义分段胶囊 nav（非 shadcn Tabs），class 名与 scoped CSS 全量保留
//  - P2 滑动指示器：active 药丸由 .tab-indicator 承载，left/width 0.13s linear 滑动（对标 Linear）
//    （Vue 版为原地药丸：.tab-btn.active 带 background/shadow；此处改为指示器滑动，文字强调保留）
//  - 动效：tabfade（enter .18s / leave .12s linear）、slidedown（.2s/.12s linear）→ motion AnimatePresence
//  - 主题：useThemeStore（.dark class，Vue 为 html data-theme 属性）
//  - 账户页签已移除（2026-09-22 登录注册重构）：账户入口收敛到侧边栏 → /account，登录/注册 → /welcome
//  - 更新重启：调应用自建命令 app_relaunch（plugin-process 的 command 名是 restart，
//    invoke("plugin:process|relaunch") 必被 ACL 拒绝）
//  - 设计 token：react-app 全局 index.css 尚未平移 earlyz-theme.css 的 dm-surface 层级 token，
//    本组件在 .settings 作用域内局部兜底（值与源一致），全局 token 落地后可删除
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { isImeComposing } from "@/lib/ime";
import { useGuideStore } from "@/stores/guide";
import { useSettingsUi } from "@/stores/settings-ui";
import { useNativeDialog } from "@/hooks/use-native-dialog";
import { ProviderManager } from "@/components/ProviderManager";
import { AnimatePresence, motion } from "motion/react";
import { check, type Update } from "@tauri-apps/plugin-updater";
import { getVersion } from "@tauri-apps/api/app";
import { Channel, invoke, isTauri } from "@/lib/tauri";
import { useT } from "@/lib/i18n";
import { useThemeStore } from "@/lib/theme";
import { useEnvStore, probeComponents, type EnvState } from "@/stores/env";
import { notify } from "@/lib/notify";
import { useIsMember, useIsByok } from "@/stores/auth";
import {
  TERMS_URL,
  PRIVACY_URL,
  downloadResult,
  fetchDiagnoseBlob,
  getFeedbackStatus,
  uploadFeedback,
  feedbackContentKey,
  getLastFeedbackUpload,
  setLastFeedbackUpload,
} from "@/lib/api";
import type { ComponentInfo } from "@/lib/api";
import { LINEAR, T_MENU } from "@/lib/motion";
import { assertTrustedUpdateMetadata } from "@/lib/updater-security";
import { useIndicatorsStore } from "@/stores/indicators";
import { IndicatorDot } from "@/components/ui/indicator-dot";
import elaryzLogo from "@/assets/elaryz_logo.png";

// ── 页签（与路由 ?tab= 双向同步，支持前进/后退与深链） ──
type TabKey = "updates" | "services" | "model" | "credits" | "feedback";

// ── 左导航分组（Claude 设置同款骨架：分组标签 + 条目胶囊；五页签内容不变只换壳） ──
const NAV_GROUPS: { label: string; keys: TabKey[] }[] = [
  { label: "应用", keys: ["updates", "services"] },
  { label: "引擎", keys: ["model"] },
  { label: "支持", keys: ["feedback", "credits"] },
];
const TABS: { key: TabKey; label: string; icon: ReactNode }[] = [
  {
    key: "updates",
    label: "更新与日志",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <polyline points="7 10 12 15 17 10" />
        <line x1="12" y1="15" x2="12" y2="3" />
      </svg>
    ),
  },
  {
    key: "services",
    label: "服务状态",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <rect x="2" y="3" width="20" height="14" rx="2" />
        <line x1="8" y1="21" x2="16" y2="21" />
        <line x1="12" y1="17" x2="12" y2="21" />
      </svg>
    ),
  },
  {
    key: "model",
    label: "模型设置",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <rect x="4" y="4" width="16" height="16" rx="2" />
        <rect x="9" y="9" width="6" height="6" />
        <line x1="9" y1="1" x2="9" y2="4" />
        <line x1="15" y1="1" x2="15" y2="4" />
        <line x1="9" y1="20" x2="9" y2="23" />
        <line x1="15" y1="20" x2="15" y2="23" />
        <line x1="20" y1="9" x2="23" y2="9" />
        <line x1="20" y1="14" x2="23" y2="14" />
        <line x1="1" y1="9" x2="4" y2="9" />
        <line x1="1" y1="14" x2="4" y2="14" />
      </svg>
    ),
  },
    {
    key: "feedback",
    label: "问题反馈",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" />
      </svg>
    ),
  },
  {
    key: "credits",
    label: "鸣谢",
    icon: (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 21s-7-4.35-9.5-8.5C.5 8.5 3 5 6.5 5c2.5 0 4 1.5 5.5 3 1.5-1.5 3-3 5.5-3 3.5 0 6 3.5 4.5 7.5C19 16.65 12 21 12 21z" />
      </svg>
    ),
  },
];

// ── 鸣谢（2026-10-05 定稿）：感谢信 + 流水线 + 五大支柱 + 伙伴清单 + 设计参考 ──
// 条目事实逐项核实（代码 import / package.json / license 字段）；desc 一律贡献口吻（缺了它早睡会失去什么）
interface CreditItem { name: string; license: string; desc: string; url: string }
const CREDIT_PILLARS: { name: string; license: string; quote: string; url: string; wide?: boolean }[] = [
  { name: "LibreOffice", license: "MPL-2.0", wide: true, quote: "把排版结果渲染成页面，让早睡能像老师批改一样逐页核对版式。没有它，「已验证」三个字只能停留在代码层面。", url: "https://www.libreoffice.org" },
  { name: "python-docx", license: "MIT", quote: "57 项排版操作的落笔之处。每处段距、字体与表格的修正，最终都经它写回 .docx。", url: "https://python-docx.readthedocs.io" },
  { name: "pypdfium2", license: "Apache-2.0 / BSD-3-Clause", quote: "逐页比对 PDF 版式与文字层，打印版式校验的底气。2026 年 9 月起接替 PyMuPDF。", url: "https://github.com/pypdfium2/pypdfium2" },
  { name: "Tauri 2", license: "Apache-2.0 / MIT", quote: "让早睡保持轻小的桌面应用形态，安全地跨过 Web 与系统之间的边界。", url: "https://tauri.app" },
  { name: "PaddleOCR", license: "Apache-2.0", quote: "扫描件与图片里的表格也能被识别、被排版。", url: "https://github.com/PaddlePaddle/PaddleOCR" },
];
const CREDIT_GROUPS: { id: string; group: string; blurb: string; items: CreditItem[] }[] = [
  {
    id: "sec-base",
    group: "排版引擎底座",
    blurb: "解析环节与工程脚手架",
    items: [
      { name: "Python", license: "PSF", desc: "排版引擎与自动化脚本的语言底座。", url: "https://www.python.org" },
      { name: "lxml", license: "BSD-3-Clause", desc: "OOXML 处理的基石，每一次样式读写都要经过它。", url: "https://lxml.de" },
      { name: "PyYAML", license: "MIT", desc: "模板规范（spec pack）与配置的解析者。", url: "https://pyyaml.org" },
      { name: "click", license: "BSD-3-Clause", desc: "让排版引擎的命令行入口干净利落。", url: "https://click.palletsprojects.com" },
      { name: "httpx", license: "BSD-3-Clause", desc: "模型与云服务请求的通道。", url: "https://www.python-httpx.org" },
      { name: "rich", license: "MIT", desc: "开发与调试时的终端输出美化。", url: "https://rich.readthedocs.io" },
      { name: "python-dotenv", license: "BSD-3-Clause", desc: "运行配置的加载器。", url: "https://github.com/theskumar/python-dotenv" },
      { name: "pytest", license: "MIT", desc: "完整回归测试的守护者，每次发版前的裁判。", url: "https://pytest.org" },
    ],
  },
  {
    id: "sec-ocr",
    group: "文字识别与图像",
    blurb: "让图片里的表格活过来",
    items: [
      { name: "ONNX Runtime", license: "MIT", desc: "本地 OCR 推理的加速引擎。", url: "https://onnxruntime.ai" },
      { name: "OpenCV", license: "Apache-2.0", desc: "扫描表单与表格检测的图像处理。", url: "https://opencv.org" },
      { name: "NumPy", license: "BSD-3-Clause", desc: "图像与表格处理中的数值计算。", url: "https://numpy.org" },
    ],
  },
  {
    id: "sec-ui",
    group: "桌面与界面",
    blurb: "用户摸得到的那一层",
    items: [
      { name: "@tauri-apps/api 与官方插件", license: "Apache-2.0 / MIT", desc: "对话框、文件系统、进程与更新器的系统能力。", url: "https://v2.tauri.app" },
      { name: "Microsoft Edge WebView2", license: "微软专有", desc: "承载早睡界面的 Web 视图引擎。", url: "https://developer.microsoft.com/microsoft-edge/webview2/" },
      { name: "React", license: "MIT", desc: "桌面界面的骨架。", url: "https://react.dev" },
      { name: "React Router", license: "MIT", desc: "页面之间的路由。", url: "https://reactrouter.com" },
      { name: "Zustand", license: "MIT", desc: "状态管理，界面与数据之间的安静中间人。", url: "https://github.com/pmndrs/zustand" },
      { name: "Tailwind CSS", license: "MIT", desc: "原子化样式系统。", url: "https://tailwindcss.com" },
      { name: "Radix UI", license: "MIT", desc: "弹层与菜单等无障碍 UI 原语。", url: "https://www.radix-ui.com" },
      { name: "Motion", license: "MIT", desc: "动效引擎——页面切换与面板进出的手感来源。", url: "https://motion.dev" },
      { name: "Lucide", license: "ISC", desc: "界面里的线条图标。", url: "https://lucide.dev" },
      { name: "marked", license: "MIT", desc: "对话与报告的 Markdown 渲染。", url: "https://marked.js.org" },
      { name: "Vite", license: "MIT", desc: "开发与构建工具。", url: "https://vitejs.dev" },
      { name: "TypeScript", license: "Apache-2.0", desc: "类型系统，每次重构时的护栏。", url: "https://www.typescriptlang.org" },
    ],
  },
];
const CREDIT_REFS: { name: string; license: string; quote: string; url: string }[] = [
  { name: "DeepSeek Harness", license: "MIT", quote: "对话流形态、单行状态输出与统计条的原型。早睡的界面从这里出发。", url: "https://github.com/deepseek-ai/deepseek-harness" },
  { name: "dsh-prompt-rail", license: "MIT", quote: "消息跳转条的产品语言来自它，我们只是把这份手感带进早睡。", url: "https://github.com/Zzzzkd/dsh-prompt-rail" },
  { name: "dsh-effort-slider", license: "BSD-3-Clause", quote: "推理等级滑块与火焰动效的蓝本。", url: "https://github.com/2768651338/dsh-effort-slider" },
];
// 许可证胶囊分档：宽松中性 / 弱著佐·专利提示 / 专有虚线
function licKind(lic: string): string {
  if (lic.includes("微软专有")) return "prop";
  if (lic.includes("Apache") || lic.includes("MPL")) return "hint";
  return "free";
}
// 字母牌：稳定散列取色 + 名字前两位，免逐项维护
const TILE_COLORS = ["#3776ab", "#18a303", "#2f6f9f", "#0f7bab", "#2b579a", "#6b7d3a", "#8a4fbf", "#b54747", "#007a5a", "#1b6da8", "#c44d58", "#18a5b5", "#7c3aed", "#556070", "#2f74c0"];
function tileColor(name: string): string {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return TILE_COLORS[h % TILE_COLORS.length];
}
function tileText(name: string): string {
  const clean = name.replace(/[^A-Za-z0-9]/g, "");
  return (clean.slice(0, 2) || name.slice(0, 2)).toUpperCase();
}
const TOTAL_CREDITS = CREDIT_PILLARS.length + CREDIT_GROUPS.reduce((n, g) => n + g.items.length, 0) + CREDIT_REFS.length;

// ── 更新清单安全门：实现已抽到 lib/updater-security.ts（可被 node 测试直接覆盖） ──

// ── 动效（全库 linear 决议；时长与 Vue 版 CSS 一致） ──
const TAB_FADE_IN = { duration: 0.18, ease: LINEAR };
const SLIDE_DOWN_IN = { duration: 0.2, ease: LINEAR };

// ── 错误对象转可读文本（避免 [object Object]） ──
function errText(e: unknown): string {
  return e && typeof e === "object"
    ? String((e as { message?: unknown })?.message || (e as { error?: unknown })?.error || JSON.stringify(e))
    : String(e || "?");
}

interface ServiceStatus { name: string; running: boolean; port: number; pid: number | null }

type EngineMode = "local" | "cloud";

/** 打开外部链接（系统浏览器） */
function openUrl(url: string) {
  return invoke("plugin:shell|open", { path: url });
}


/** 鸣谢页区块跳转：平滑滚动 + 闪烁定位 */
function jumpTo(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "start" });
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
}

/** update_download_install（Rust）事件：serde tag=event / content=data */
/** 下载进度行：已下载/总大小 + 实时速度（大小未知时不显示，绝不编造数字）。 */
function fmtMB(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}
function sizeLine(downloaded: number, total: number, bytesPerSec: number): string {
  const done = fmtMB(downloaded);
  const all = fmtMB(total);
  const size = all ? (done ? done + " / " + all : all) : done;
  const speed = bytesPerSec > 0 ? (bytesPerSec / (1024 * 1024)).toFixed(2) + " MB/s" : "";
  return [size, speed].filter(Boolean).join(" · ");
}

type UpdateEventPayload =
  | { event: "Started"; data?: { contentLength?: number } }
  | { event: "Progress"; data?: { chunkLength?: number } }
  | { event: "Finished" }
  | { event: "Installed" }
  | { event: "Failed"; data?: { message?: string } };

export default function SettingsView() {
  const { locale, toggleLocale } = useT();
  const theme = useThemeStore((s) => s.theme);
  const setTheme = useThemeStore((s) => s.setTheme);
  const isMember = useIsMember();
  const isByok = useIsByok();

  // ── 环境健康（env store 全局投影：服务状态 tab 红点数据源） ──
  // 与 Sidebar 齿轮红点同源；服务不可达（failed）时 tab 亦标红
  const envBadCount = useEnvStore((s: EnvState) =>
    !s.lastChecked ? 0
    : s.failed ? 1
    : s.components.filter((c) => c.status !== "ok").length,
  );

  // ── 页签：本地状态（设置已改为覆盖式弹窗，不再占 /settings 路由；?tab= 深链随路由退役） ──
  const [activeTab, setActiveTab] = useState<TabKey>("updates");

  // ── 弹窗开关：原生 <dialog>.showModal()——顶层压一切 z-index、ESC、焦点圈、滚动锁白送。
  //    进出场动画走 CSS（@starting-style + allow-discrete；overlayIn .24 / panelIn .32、
  //    出场 .18/.2s，全 linear，数值取自 lib/motion.ts DURATION）。控制逻辑在共享钩 useNativeDialog。 ──
  const settingsOpen = useSettingsUi((s) => s.open);
  const closeSettingsUi = useSettingsUi((s) => s.closeSettings);
  const { dlgRef, closing: dlgClosing, requestClose } = useNativeDialog(settingsOpen, closeSettingsUi);
  const [navQ, setNavQ] = useState("");

  // 新手引导：切到「模型设置」页签 → 触发「模型配置」细化组（云端=1 步提示，本地卡=2 步指引）
  useEffect(() => {
    if (activeTab === "model") useGuideStore.getState().tryAutoPlay("models");
  }, [activeTab]);

  // （2026-11-25 重建：顶部页签胶囊与滑动指示器退役——设置改覆盖式弹窗，左导航承担分区）

  // ── 更新与日志 ──
  const [appVersion, setAppVersion] = useState("");
  const [updateChecking, setUpdateChecking] = useState(false);
  const [updateMsg, setUpdateMsg] = useState("");
  const [updateMsgType, setUpdateMsgType] = useState<"ok" | "err">("ok");
  const [updateDownloading, setUpdateDownloading] = useState(false);
  const [updateInstalled, setUpdateInstalled] = useState(false);
  /** 已暂停下载（卡片保留，主按钮变「继续更新」）——2026-10-16 */
  const [updatePaused, setUpdatePaused] = useState(false);
  /** 下载 Promise 的落点：暂停时由 pauseUpdate 主动 resolve("cancelled") */
  const updateResolveRef = useRef<((o: "installed" | "failed" | "cancelled") => void) | null>(null);
  const [updateRelaunching, setUpdateRelaunching] = useState(false);
  const [updateAvailable, setUpdateAvailable] = useState<Update | null>(null);
  const [updateVersion, setUpdateVersion] = useState("");
  const [updateNotes, setUpdateNotes] = useState("");
  // 增量更新可下载字节数（null = 走整包）。2026-10-27：两版之间只有引擎变了，
  // 整包 109 MB → 增量 ~21 MB。
  const [updateDeltaBytes, setUpdateDeltaBytes] = useState<number | null>(null);
  // 红点系统 v1：把「更新可用」同步到全局（设置齿轮/更新与日志 tab 亮点）；手动检查结果也回写
  const setStoreUpdateVersion = useIndicatorsStore((s) => s.setUpdateVersion);
  const storeUpdateVersion = useIndicatorsStore((s) => s.updateVersion);
  const [logs, setLogs] = useState<{ time: string; level: string; msg: string; live?: boolean }[]>([]);
  const [diagnoseDownloading, setDiagnoseDownloading] = useState(false);
  // 问题反馈（2026-09-26）：诊断包上传 → 短码；截图可粘贴/拖拽
  // 短码 = 「本人 + 同内容」的幂等凭证：内容没变就一直复用（服务端 + 本地指纹双闸门）
  const [fbUploading, setFbUploading] = useState(false);
  const [fbCode, setFbCode] = useState(() => getLastFeedbackUpload()?.code || "");
  const [fbNote, setFbNote] = useState("");
  const [fbImages, setFbImages] = useState<File[]>([]);
  const [fbPreview, setFbPreview] = useState<string | null>(null);
  const fbPreviews = useMemo(() => fbImages.map((f) => URL.createObjectURL(f)), [fbImages]);
  useEffect(() => () => { fbPreviews.forEach((u) => URL.revokeObjectURL(u)); }, [fbPreviews]);
  // 查短码（2026-09-27）：用户拿旧短码回来确认是否传成功 / 问进度
  const [fbQuery, setFbQuery] = useState("");
  const [fbQueryBusy, setFbQueryBusy] = useState(false);
  const [fbQueryInfo, setFbQueryInfo] = useState<string | null>(null);

  function nowTime() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")} ${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}:${String(now.getSeconds()).padStart(2, "0")}`;
  }
  function addLog(level: string, msg: string) {
    setLogs((prev) => [...prev, { time: nowTime(), level, msg }]);
  }
  // 单行状态（dsh 模式）：进行中的进度原地刷新同一行、结束定格，不逐条追加刷屏
  function setLive(level: string, msg: string) {
    setLogs((prev) => {
      const last = prev[prev.length - 1];
      if (last?.live) {
        const next = prev.slice();
        next[next.length - 1] = { time: nowTime(), level, msg, live: true };
        return next;
      }
      return [...prev, { time: nowTime(), level, msg, live: true }];
    });
  }
  // dev 联调钩子（生产构建被剔除）：window.__syslog.{addLog,setLive} 直接驱动日志面板
  if (import.meta.env.DEV) {
    (window as unknown as { __syslog?: unknown }).__syslog = { addLog, setLive };
  }

  function fbPickImages(list: FileList | File[] | null) {
    if (!list) return;
    const next: File[] = [];
    for (const f of Array.from(list)) {
      if (!f.type.startsWith("image/")) continue;
      if (f.size > 10 * 1024 * 1024) {
        notify("error", `${f.name} 超过 10MB，已跳过`);
        continue;
      }
      next.push(f);
    }
    const merged = [...fbImages, ...next].slice(0, 5);
    if (fbImages.length + next.length > 5) notify("info", "截图最多 5 张");
    setFbImages(merged);
  }

  async function queryFeedbackCode() {
    const code = fbQuery.trim().toUpperCase();
    if (!code || fbQueryBusy) return;
    setFbQueryBusy(true);
    setFbQueryInfo(null);
    try {
      const st = await getFeedbackStatus(code);
      // 时间显示铁律：库内 UTC，展示一律北京时间（显式 timeZone，禁裸切片）
      const at = st.created_at
        ? new Date(st.created_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })
        : "—";
      setFbQueryInfo(`${st.code} · ${at} · ${st.status} · 附件 ${st.attachments.length} 个`);
    } catch (e) {
      setFbQueryInfo(errText(e));
    } finally {
      setFbQueryBusy(false);
    }
  }

  async function uploadDiagnose() {
    if (fbUploading) return;
    setFbUploading(true);
    try {
      // 诊断包取不到不挡反馈（2026-09-27）：引擎可能还在启动（Splash 期间），
      // 此时仍允许只传截图 + 描述，别把用户堵在门口。
      let diag: File | null = null;
      try {
        const blob = await fetchDiagnoseBlob();
        diag = new File([blob], "diagnose-latest.json", { type: "application/json" });
      } catch {
        if (fbImages.length === 0) {
          notify("error", "诊断包暂时取不到（排版服务启动中，请稍后重试）；也可以先加一张截图再上传。");
          return;
        }
        notify("info", "诊断包暂时取不到（排版服务启动中），本次只上传截图 + 描述");
      }
      // 截图重命名（2026-09-27）：不把用户原始文件名（可能含人名/客户名）传到服务端。
      // 只改名字不改字节 → 内容指纹（只算字节）不变，短码幂等不受影响。
      const shotFiles = fbImages.map((f, i) => {
        const ext = (f.name.split(".").pop() || "png").toLowerCase();
        return new File([f], `shot-${i + 1}.${ext}`, { type: f.type });
      });
      const files = diag ? [diag, ...shotFiles] : [...shotFiles];
      // 第一层闸门（本地）：内容指纹没变 → 连请求都不发，直接给上次的短码
      const key = await feedbackContentKey(files);
      const last = getLastFeedbackUpload();
      if (key && last && last.key === key) {
        setFbCode(last.code);
        notify("info", `内容没变，还是短码 ${last.code}`);
        return;
      }
      // 第二层闸门（服务端）：同人同内容幂等复用同一个短码
      const res = await uploadFeedback(files, fbNote, { app_version: appVersion });
      setFbCode(res.code);
      if (key) setLastFeedbackUpload({ key, code: res.code, at: new Date().toISOString() });
      notify("success", res.reused ? `内容与上次相同，短码仍是 ${res.code}` : `已上传，短码 ${res.code}`);
    } catch (e) {
      notify("error", "上传失败（可改用「导出到本地」发给我们）：" + errText(e));
    } finally {
      setFbUploading(false);
    }
  }

  async function copyFeedbackCode(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      notify("success", "短码已复制");
    } catch {
      notify("error", "复制失败，请手动记录短码");
    }
  }

  async function downloadDiagnose() {
    if (diagnoseDownloading) return;
    setDiagnoseDownloading(true);
    try {
      await downloadResult("diagnose-latest.json");
    } catch (e) {
      notify("error", "导出失败：" + errText(e));
    } finally {
      setDiagnoseDownloading(false);
    }
  }

  async function checkForUpdate() {
    setUpdateChecking(true);
    setUpdateMsg("");
    setUpdateAvailable(null);
    setUpdateInstalled(false);
    addLog("INFO", "正在检查更新...");
    try {
      const update = await check();
      if (update) {
        assertTrustedUpdateMetadata(update.rawJson);
        setUpdateAvailable(update);
        setUpdateVersion(update.version);
        setStoreUpdateVersion(update.version);
        const raw: { notes?: unknown } = update.rawJson || {};
        setUpdateNotes(raw.notes ? String(raw.notes) : "");
        addLog("INFO", "发现新版本: " + update.version);
        // 探测是否有增量包：有就只下变化的文件（失败静默回退整包）
        try {
          const d = await invoke<{ available: boolean; total_bytes: number; reason?: string }>("update_check_delta");
          if (d?.available && Number(d.total_bytes) > 0) {
            setUpdateDeltaBytes(Number(d.total_bytes));
            addLog("INFO", "可增量更新: " + (Number(d.total_bytes) / 1048576).toFixed(1) + " MB");
          } else {
            setUpdateDeltaBytes(null);
            if (d?.reason) addLog("INFO", "转为整包更新: " + d.reason);
          }
        } catch {
          setUpdateDeltaBytes(null);
        }
      } else {
        setUpdateDeltaBytes(null);
        setUpdateMsg("已是最新版本");
        setUpdateMsgType("ok");
        setStoreUpdateVersion(null);
        addLog("INFO", "已是最新版本");
      }
    } catch (e: unknown) {
      // Rust Err(String) 的 rejection 是裸字符串（不是 {message} 对象）——两种都接住，否则报错显示为空
      const m = typeof e === "string" ? e : String(e ?? "");
      setUpdateMsg(m || "检查失败");
      setUpdateMsgType("err");
      addLog("ERROR", "更新检查失败: " + m);
    } finally {
      setUpdateChecking(false);
    }
  }

  async function retryUpdateRelaunch() {
    setUpdateRelaunching(true);
    setUpdateMsg("");
    addLog("INFO", "更新已安装，正在清理本地服务并重启...");
    try {
      await invoke("prepare_relaunch");
      // 用应用自建命令重启：plugin-process 在本版本注册的命令名是 restart，
      // 直接 invoke("plugin:process|relaunch") 会被 ACL 拒绝（线上 0.1.89→0.1.90 实测：
      // 「自动重启失败: Command 'process::relaunch' not allowed by ACL!」）。
      await invoke("app_relaunch");
    } catch (e: unknown) {
      const detail = e && typeof e === "object" ? String((e as { message?: unknown })?.message || "") : String(e || "未知错误");
      const msg = "更新已安装，但自动重启失败。请重试重启，或手动退出后重新打开 早睡 (EarlyZ)。";
      setUpdateMsg(msg);
      setUpdateMsgType("err");
      addLog("ERROR", "自动重启失败: " + detail);
      notify("error", msg);
    } finally {
      setUpdateRelaunching(false);
    }
  }

  async function startUpdate() {
    const upd = updateAvailable;
    if (!upd || updateDownloading) return;
    setUpdateDownloading(true);
    setUpdateInstalled(false);
    setUpdatePaused(false);
    setUpdateMsg("");
    setUpdateMsgType("ok");
    const useDelta = updateDeltaBytes != null;
    addLog("INFO", (useDelta ? "开始增量下载: " : "开始下载更新: ") + updateVersion);
    let installedLocally = false;
    let paused = false;
    try {
      let total = 0;
      let downloaded = 0;
      let t0 = 0;   // 下载起点，用于估算实时速度
      const ch = new Channel<UpdateEventPayload>();
      // 下载托管在 Rust（update_download_install，立即返回 "started"）：进度/结果走事件。
      // 只有它能真正中断下载（官方插件 downloadAndInstall 无取消钩子：旧实现点「稍后」
      // 下载照跑、下完照样安装重启）。
      const outcome = await new Promise<"installed" | "failed" | "cancelled">((resolve) => {
        updateResolveRef.current = resolve;
        ch.onmessage = (ev) => {
          if (ev.event === "Started") {
            total = Number(ev.data?.contentLength || 0);
            t0 = Date.now();
            setLive("INFO", "下载中 " + sizeLine(downloaded, total, 0));
            setUpdateMsg("下载中 " + sizeLine(downloaded, total, 0));
          } else if (ev.event === "Progress") {
            downloaded += Number(ev.data?.chunkLength || 0);
            const pct = total ? Math.min(100, Math.round((downloaded / total) * 100)) : 0;
            const elapsed = t0 ? (Date.now() - t0) / 1000 : 0;
            const speed = elapsed > 0.5 ? downloaded / elapsed : 0;
            // 同一行原地刷新：百分比 + 已下载/总大小 + 实时速度
            setLive("INFO", "下载中 " + sizeLine(downloaded, total, speed));
            setUpdateMsg("下载中 " + pct + "% " + sizeLine(downloaded, total, speed));
          } else if (ev.event === "Finished") {
            setLive("INFO", "下载完成，验签中...");
          } else if (ev.event === "Installed") {
            resolve("installed");
          } else if (ev.event === "Failed") {
            const m = "更新失败: " + String(ev.data?.message || "未知错误");
            setUpdateMsg(m);
            setUpdateMsgType("err");
            addLog("ERROR", m);
            notify("error", m);
            resolve("failed");
          }
        };
        void invoke<string>(useDelta ? "update_apply_delta" : "update_download_install", { onEvent: ch }).catch((e: unknown) => {
          const m = "更新失败: " + errText(e);
          setUpdateMsg(m);
          setUpdateMsgType("err");
          addLog("ERROR", m);
          notify("error", m);
          resolve("failed");
        });
      });
      updateResolveRef.current = null;
      if (outcome === "cancelled") {
        paused = true;
        setUpdatePaused(true);
        setUpdateMsg("已暂停下载，点「继续更新」可重新开始");
        setUpdateMsgType("ok");
        addLog("INFO", "已暂停更新下载");
        return;
      }
      if (outcome === "failed") return; // 错误提示已就地给出、卡片已由 finally 清理
      setUpdateInstalled(true);
      installedLocally = true;
      setUpdateMsg("更新已安装，正在重启...");
      setUpdateMsgType("ok");
      addLog("INFO", "安装完成，正在重启...");
      await retryUpdateRelaunch();
    } catch (e: unknown) {
      const detail = e && typeof e === "object" ? String((e as { message?: unknown })?.message || "") : String(e || "未知错误");
      const msg = "更新失败: " + detail;
      setUpdateMsg(msg);
      setUpdateMsgType("err");
      addLog("ERROR", msg);
      notify("error", msg);
    } finally {
      setUpdateDownloading(false);
      // 暂停时保留卡片（可继续）；真失败/成功后清掉，避免对着失效的更新对象继续点
      if (!installedLocally && !paused) setUpdateAvailable(null);
    }
  }

  /** 暂停更新：真正中断 Rust 侧下载（abort 任务 → 连接断开、不安装） */
  async function pauseUpdate() {
    if (!updateDownloading) return;
    addLog("INFO", "暂停更新下载…");
    try {
      const cancelled = await invoke<boolean>("update_cancel");
      if (cancelled) updateResolveRef.current?.("cancelled");
      else addLog("INFO", "下载已结束（安装阶段不可取消）");
    } catch (e) {
      addLog("ERROR", "暂停更新失败: " + errText(e));
    }
  }

  /** 「稍后」：关闭更新卡片（下载中时由「暂停更新」接管，避免下载在后台悄悄继续） */
  function dismissUpdate() {
    setUpdateAvailable(null);
    setUpdateMsg("");
    setUpdatePaused(false);
  }

  // ── 服务状态 ──
  const [services, setServices] = useState<ServiceStatus[]>([]);
  const [loadingServices, setLoadingServices] = useState(true);
  const [restartingService, setRestartingService] = useState<string | null>(null);
  const [components, setComponents] = useState<ComponentInfo[]>([]);
  const [componentsLoading, setComponentsLoading] = useState(false);
  // 运行环境折叠：默认收成一行摘要（用户 08-29 拍板）
  const [envOpen, setEnvOpen] = useState(false);

  function serviceStatus(name: string): "online" | "offline" | "checking" {
    if (loadingServices && !services.length) return "checking";
    const svc = services.find((s) => s.name.toLowerCase().includes(name.toLowerCase()));
    return svc?.running ? "online" : "offline";
  }
  const pythonStatus = serviceStatus("python");
  const pythonStatusText = ({ online: "运行中", offline: "已停止", checking: "检测中…" } as const)[pythonStatus];

  function componentStatusDot(s: ComponentInfo["status"]): "online" | "offline" | "checking" {
    return s === "ok" ? "online" : s === "unchecked" ? "checking" : "offline";
  }

  // 折叠摘要：完整 → 「6 项全部正常」；否则「5/6 正常 · LibreOffice 缺失」
  const envSummary = (() => {
    if (componentsLoading && !components.length) return "检测中…";
    if (!components.length) return "暂无检测数据";
    const okCount = components.filter((c) => c.status === "ok").length;
    if (okCount === components.length) return `${components.length} 项全部正常`;
    const bad = components.filter((c) => c.status !== "ok").map((c) => c.label);
    return `${okCount}/${components.length} 正常 · ${bad.join("、")}异常`;
  })();
  const envSummaryDot = !components.length
    ? "checking"
    : components.every((c) => c.status === "ok")
      ? "online"
      : "offline";

  function loadServices() {
    setLoadingServices(true);
    try {
      invoke<ServiceStatus[]>("get_service_status")
        .then((s) => setServices(s))
        .catch(() => {});
    } finally {
      setLoadingServices(false);
    }
  }

  async function refreshComponents() {
    setComponentsLoading(true);
    try {
      const cs = await probeComponents();
      setComponents(cs);
      // 同步全局 env store（齿轮/服务状态 tab 红点数据源）——重新检测后红点即时更新，不等 60s 轮询
      useEnvStore.setState({ components: cs, failed: false, lastChecked: Date.now() });
    } catch {
      setComponents([]);
      useEnvStore.setState({ failed: true, lastChecked: Date.now() });
    }
    setComponentsLoading(false);
  }

  async function restartService(service: string) {
    setRestartingService(service);
    try {
      await invoke("restart_service", { name: "python" });
      await new Promise((r) => setTimeout(r, 1500));
      loadServices();
    } catch (e) {
      console.error("restart failed:", e);
    } finally {
      setRestartingService(null);
    }
  }

  // ── 通用设置 ──
  const [autoStart, setAutoStart] = useState(false);

  async function loadSettings() {
    try {
      const a = await invoke<string | null>("get_local_setting", { key: "auto_start" }).catch(() => null);
      if (a) setAutoStart(a === "true");
    } catch {
      /* ignore */
    }
  }

  function toggleAutoStart() {
    const next = !autoStart;
    setAutoStart(next);
    invoke("set_local_setting", { key: "auto_start", value: String(next) }).catch(() => {});
  }

  function onSetTheme(val: string) {
    if (val === "light" || val === "dark") setTheme(val);
  }

  // ── 模型设置：供应商管理已收敛到 <ProviderManager/>（模型配置重构 M3，2026-10-11） ──

  // ── 引擎模式 ──
  const [engineMode, setEngineMode] = useState<EngineMode>("local");
  const [engineMsg, setEngineMsg] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const engineLocked = isMember;
  // 云端引擎（免费试用选云端 / 云端会员锁定态）：模型由云端固定 → 模型配置区不可编辑、无需 Key
  const modelLocked = engineMode === "cloud";
  const engineLockReason = (() => {
    if (isMember && !isByok) return "云端会员使用云端引擎";
    if (isByok) return "本地版会员使用本地引擎";
    return "免费试用期（3 次排版）可在云端与本地引擎之间自由选择";
  })();

  function loadEngineSettings() {
    let mode: EngineMode;
    if (isMember && !isByok) {
      mode = "cloud"; // 云端 LLM → 云端
    } else if (isByok) {
      mode = "local"; // BYOK → 本地
    } else {
      // 免费试用：保留用户已选引擎（默认本地），可自由切换
      mode = localStorage.getItem("engine_mode") === "cloud" ? "cloud" : "local";
    }
    setEngineMode(mode);
    // 同步写 localStorage：authHeaders 读它传 X-Engine-Mode，
    // 必须与 UI 锁定一致，否则后端按残留旧值选引擎。
    localStorage.setItem("engine_mode", mode);
  }

  /** 免费试用引擎切换（云端/本地自由选择，立即生效） */
  async function pickEngine(mode: EngineMode) {
    if (engineLocked) return;
    setEngineMode(mode);
    try {
      localStorage.setItem("engine_mode", mode);
      setEngineMsg({ type: "ok", text: "已切换" });
    } catch (e: unknown) {
      const m = e && typeof e === "object" ? String((e as { message?: unknown })?.message || "") : "";
      setEngineMsg({ type: "err", text: m || "保存失败" });
    }
  }

  // ── 挂载：版本 + 服务/设置/模型加载 + 8s 服务轮询 ──
  useEffect(() => {
    (async () => {
      if (isTauri) {
        try {
          setAppVersion(await getVersion());
        } catch {
          setAppVersion("");
        }
      }
      await Promise.all([loadServices(), loadSettings()]);
      refreshComponents();
    })();
    const poll = setInterval(() => {
      invoke<ServiceStatus[]>("get_service_status")
        .then((s) => setServices(s))
        .catch(() => {});
    }, 8000);
    return () => clearInterval(poll);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 会员身份异步加载完成后重新推导引擎模式（Vue 仅 onMounted 一次，此处补齐竞态）
  useEffect(() => {
    loadEngineSettings();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isMember, isByok]);

  // （「填写 Key 自动拉模型」的旧交互已随表单重构移除：供应商表单内手动「获取模型」）

  return (
    <dialog
      ref={dlgRef}
      className="settings-dlg"
      aria-label="设置"
      data-closing={dlgClosing || undefined}
      onCancel={(e) => { e.preventDefault(); requestClose(); }}
      onClick={(e) => { if (e.target === dlgRef.current) requestClose(); }}
    >
      <div className="sw-head">
        <h2 className="sw-title">设置</h2>
        <button className="sw-x" onClick={requestClose} aria-label="关闭设置">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div className="sw-body">
        <nav className="sw-nav" aria-label="设置分区" data-guide="set-tabs">
          <div className="sw-search">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
            <input value={navQ} onChange={(e) => setNavQ(e.target.value)} placeholder="搜索设置" />
          </div>
          {NAV_GROUPS.map((g) => {
            const items = TABS.filter((tb) => g.keys.includes(tb.key) && tb.label.includes(navQ.trim()));
            if (items.length === 0) return null;
            return (
              <div key={g.label}>
                <div className="sw-grp">{g.label}</div>
                {items.map((tb) => (
                  <button
                    key={tb.key}
                    role="tab"
                    aria-selected={activeTab === tb.key}
                    className={"sw-item" + (activeTab === tb.key ? " on" : "")}
                    data-guide={tb.key === "model" ? "set-models" : tb.key === "updates" ? "set-update" : tb.key === "services" ? "set-services" : tb.key === "feedback" ? "set-feedback" : undefined}
                    onClick={() => setActiveTab(tb.key)}
                  >
                    <span className="sw-ico">{tb.icon}</span>
                    {tb.label}
                    {/* 红点系统 v1：服务状态=环境异常（红）、更新与日志=更新可用（品牌色） */}
                    {tb.key === "services" && envBadCount > 0 && (
                      <IndicatorDot kind="alert" size={7} className="sw-dot" title={`${envBadCount} 项组件异常`} testId="tab-services-dot" />
                    )}
                    {tb.key === "updates" && storeUpdateVersion && (
                      <IndicatorDot kind="brand" size={7} className="sw-dot" title={`有新版本可用（v${storeUpdateVersion}）`} testId="tab-updates-dot" />
                    )}
                  </button>
                ))}
              </div>
            );
          })}
        </nav>

        <div className="sw-content">
          <div className="settings sw-page">
        {/* tabfade out-in：enter .18s / leave .12s linear（Vue Transition name="tabfade" mode="out-in"） */}
        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={activeTab}
            className="tab-pane"
            initial={{ opacity: 0, y: 6, transition: TAB_FADE_IN }}
            animate={{ opacity: 1, y: 0, transition: TAB_FADE_IN }}
            exit={{ opacity: 0, y: -4, transition: T_MENU }}
          >
            {/* ══ Tab: 更新与日志 ══ */}
            {activeTab === "updates" && (
              <>
                {/* 软件更新 */}
                <section className="card">
                  <div className="uc-top">
                    <div className="uc-logo">
                      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M23 4v6h-6" />
                        <path d="M1 20v-6h6" />
                        <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10" />
                        <path d="M20.49 15a9 9 0 0 1-14.85 3.36L1 14" />
                      </svg>
                    </div>
                    <div className="uc-titles">
                      <h3>软件更新</h3>
                      <p>当前版本 {appVersion ? "v" + appVersion : "未知"}</p>
                    </div>
                    {!updateAvailable && !updateInstalled && (
                      <button
                        className="btn primary"
                        onClick={() => void checkForUpdate()}
                        disabled={updateChecking || updateDownloading}
                      >
                        {updateChecking ? "检查中…" : "检查更新"}
                      </button>
                    )}
                  </div>

                  {/* slidedown：enter .2s / leave .12s linear（Vue Transition name="slidedown"） */}
                  <AnimatePresence initial={false}>
                    {updateInstalled ? (
                      <motion.div
                        key="installed"
                        className="uc-panel"
                        initial={{ opacity: 0, y: -6, transition: SLIDE_DOWN_IN }}
                        animate={{ opacity: 1, y: 0, transition: SLIDE_DOWN_IN }}
                        exit={{ opacity: 0, transition: T_MENU }}
                      >
                        <div className="ucp-head">更新已安装</div>
                        <div className="ucp-notes">需要重启 早睡 (EarlyZ) 才能使用新版本。</div>
                        <div className="ucp-actions">
                          <button
                            className="btn primary sm"
                            onClick={() => void retryUpdateRelaunch()}
                            disabled={updateRelaunching}
                          >
                            {updateRelaunching ? "正在重启…" : "重试重启"}
                          </button>
                        </div>
                      </motion.div>
                    ) : updateAvailable ? (
                      <motion.div
                        key="available"
                        className="uc-panel"
                        initial={{ opacity: 0, y: -6, transition: SLIDE_DOWN_IN }}
                        animate={{ opacity: 1, y: 0, transition: SLIDE_DOWN_IN }}
                        exit={{ opacity: 0, transition: T_MENU }}
                      >
                        <div className="ucp-head">
                          发现新版本 <b>v{updateVersion}</b>
                        </div>
                        {updateNotes && <div className="ucp-notes">{updateNotes}</div>}
                        {updateDeltaBytes != null && (
                          <div className="ucp-notes">
                            本次只需下载 {(updateDeltaBytes / 1048576).toFixed(1)} MB（仅更新变化的文件）
                          </div>
                        )}
                        <div className="ucp-actions">
                          <button
                            className="btn primary sm"
                            onClick={() => void startUpdate()}
                            disabled={updateDownloading}
                          >
                            {updateDownloading ? "下载中…" : updatePaused ? "继续更新" : "立即更新"}
                          </button>
                          <button
                            className="btn ghost sm"
                            onClick={() => void (updateDownloading ? pauseUpdate() : dismissUpdate())}
                          >
                            {updateDownloading ? "暂停更新" : "稍后"}
                          </button>
                        </div>
                      </motion.div>
                    ) : null}
                  </AnimatePresence>

                  {updateMsg && <p className={"inline-msg " + updateMsgType}>{updateMsg}</p>}
                </section>

                
                {/* 系统日志 */}
                <section className="card logs-card">
                  <div className="lc-head">
                    <div className="lc-title">
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="4 17 10 11 4 5" />
                        <line x1="12" y1="19" x2="20" y2="19" />
                      </svg>
                      系统日志
                    </div>
                    <button className="icon-btn" title="清空日志" onClick={() => setLogs([])}>
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                        <polyline points="3 6 5 6 21 6" />
                        <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                      </svg>
                    </button>
                  </div>
                  <div className="logs-body">
                    {logs.map((l, i) => (
                      <div key={i} className="log-line">
                        <span className="log-time">{l.time}</span>
                        <span className={"log-level " + l.level.toLowerCase()}>[{l.level}]</span>
                        <span className="log-msg">{l.msg}</span>
                      </div>
                    ))}
                    {!logs.length && (
                      <div className="log-empty">
                        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="4 17 10 11 4 5" />
                          <line x1="12" y1="19" x2="20" y2="19" />
                        </svg>
                        <span>暂无日志</span>
                      </div>
                    )}
                  </div>
                </section>

                {/* 关于 */}
                <footer className="about-row">
                  <span>早睡 (EarlyZ)</span>
                  <i>·</i>
                  <a
                    href="#"
                    onClick={(e) => {
                      e.preventDefault();
                      void openUrl(TERMS_URL);
                    }}
                  >
                    服务条款
                  </a>
                  <i>·</i>
                  <a
                    href="#"
                    onClick={(e) => {
                      e.preventDefault();
                      void openUrl(PRIVACY_URL);
                    }}
                  >
                    隐私政策
                  </a>
                </footer>
              </>
            )}

            {/* ══ Tab: 服务状态 ══ */}
            {activeTab === "services" && (
              <>
                <section className="card">
                  <div className="svc-row">
                    <span className={"dot " + pythonStatus} />
                    <div className="svc-info">
                      <div className="svc-name">排版引擎 (Python)</div>
                      <div className="svc-desc">Word 文档解析与排版处理</div>
                    </div>
                    <span className={"svc-state " + pythonStatus}>{pythonStatusText}</span>
                    <button
                      className="btn ghost sm"
                      onClick={() => void restartService("python")}
                      disabled={restartingService === "python"}
                    >
                      {restartingService === "python" ? "重启中…" : "重启"}
                    </button>
                  </div>
                </section>

                {/* 运行环境（§20/B2：/api/components 统一探测）——默认折叠成一行摘要 */}
                <section className="card env-card">
                  <button type="button" className="env-toggle" onClick={() => setEnvOpen((v) => !v)} aria-expanded={envOpen}>
                    <svg
                      className={"env-chevron" + (envOpen ? " open" : "")}
                      viewBox="0 0 16 16" width="14" height="14" fill="none"
                      stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
                    >
                      <path d="M4 6l4 4 4-4" />
                    </svg>
                    <h3>运行环境</h3>
                    <span className="env-summary">
                      <span className={"dot " + envSummaryDot} />
                      {envSummary}
                    </span>
                    <span
                      className="btn ghost sm env-refresh"
                      role="button"
                      tabIndex={0}
                      onClick={(e) => {
                        e.stopPropagation();
                        void refreshComponents();
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          e.stopPropagation();
                          void refreshComponents();
                        }
                      }}
                    >
                      {componentsLoading ? "检测中…" : "重新检测"}
                    </span>
                  </button>
                  {envOpen && (
                    <>
                      {components.length ? (
                        <div className="env-list">
                          {components.map((c) => (
                            <div key={c.name} className="env-row">
                              <span className={"dot " + componentStatusDot(c.status)} />
                              <span className="env-name">{c.label}</span>
                              <span className="env-version">{c.version || ""}</span>
                              <span className="env-detail" title={c.detail}>
                                {c.detail}
                              </span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="empty-line">运行环境信息不可用（本地服务未启动）</div>
                      )}
                    </>
                  )}
                </section>

                {/* 通用 */}
                <section className="card">
                  <div className="card-head">
                    <h3>通用</h3>
                  </div>
                  <div className="set-row">
                    <div className="set-info">
                      <span className="set-label">主题</span>
                      <span className="set-desc">选择深色或浅色外观</span>
                    </div>
                    <div className="seg">
                      <button className={theme === "light" ? "active" : ""} onClick={() => onSetTheme("light")}>
                        浅色
                      </button>
                      <button className={theme === "dark" ? "active" : ""} onClick={() => onSetTheme("dark")}>
                        深色
                      </button>
                    </div>
                  </div>
                  <div className="set-row">
                    <div className="set-info">
                      <span className="set-label">语言</span>
                      <span className="set-desc">{locale === "zh" ? "简体中文" : "English"}</span>
                    </div>
                    <div className="seg">
                      <button className={locale === "zh" ? "active" : ""} onClick={toggleLocale}>
                        中文
                      </button>
                      <button className={locale === "en" ? "active" : ""} onClick={toggleLocale}>
                        EN
                      </button>
                    </div>
                  </div>
                  <div className="set-row last" onClick={toggleAutoStart}>
                    <div className="set-info">
                      <span className="set-label">开机自启动</span>
                      <span className="set-desc">系统启动时自动运行 早睡 (EarlyZ)</span>
                    </div>
                    <span className={"switch" + (autoStart ? " on" : "")}>
                      <i />
                    </span>
                  </div>
                </section>
              </>
            )}

            {/* ══ Tab: 模型设置 ══ */}
            {activeTab === "model" && (
              <>
                {/* 引擎模式 */}
                <section className="card">
                  <div className="card-head">
                    <h3>引擎模式</h3>
                  </div>
                  <p className="card-sub">{engineLockReason}</p>
                  <div className="engine-tiles">
                    <button
                      className={"engine-tile" + (engineMode === "local" ? " active" : "") + (engineLocked ? " locked" : "")}
                      onClick={() => {
                        if (!engineLocked) void pickEngine("local");
                      }}
                    >
                      <span className="et-ico">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                          <rect x="2" y="3" width="20" height="14" rx="2" />
                          <line x1="8" y1="21" x2="16" y2="21" />
                          <line x1="12" y1="17" x2="12" y2="21" />
                        </svg>
                      </span>
                      <span className="et-title">本地引擎</span>
                      <span className="et-desc">数据不出电脑，使用自己的 API Key</span>
                    </button>
                    <button
                      className={"engine-tile" + (engineMode === "cloud" ? " active" : "") + (engineLocked ? " locked" : "")}
                      onClick={() => {
                        if (!engineLocked) void pickEngine("cloud");
                      }}
                    >
                      <span className="et-ico">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z" />
                        </svg>
                      </span>
                      <span className="et-title">云端引擎</span>
                      <span className="et-desc">通过 早睡 云端服务处理，无需配置 Key</span>
                    </button>
                  </div>
                  {engineLocked ? (
                    <p className="lock-note">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                        <rect x="3" y="11" width="18" height="11" rx="2" />
                        <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                      </svg>
                      已锁定，根据账号类型自动匹配
                    </p>
                  ) : (
                    <p className="lock-note">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M12 16v-4" />
                        <path d="M12 8h.01" />
                      </svg>
                      云端与本地引擎都会消耗免费排版次数（3 次）；本地引擎需在下方配置 API Key
                      {engineMsg?.text ? " · " + engineMsg.text : ""}
                    </p>
                  )}
                </section>

                {/* 模型配置：供应商管理（模型配置重构 M3，2026-10-11） */}
                <div data-guide="set-model-cfg">
                  <ProviderManager locked={modelLocked} />
                </div>
              </>
            )}

            {/* ══ Tab: 问题反馈（诊断包迁入，2026-09-26；2026-09-25 重构并入统一卡片语言） ══ */}
                {String(activeTab) === "feedback" && (
                  <>
                    <section className="card">
                      <div className="card-head">
                        <h3>问题反馈</h3>
                      </div>
                      <p className="card-sub">把最近一次排版的诊断指纹上传给我们，会得到一个短码（如 FB-7K3Q），把短码发给我们即可。同一份诊断指纹重复上传会继续用同一个短码。诊断指纹含文档标识（<b>文件名已脱敏</b>）/ 结构 / 篇幅统计，<b>不含正文内容</b>。</p>
                      <div className="f-row">
                        <label className="f-label">截图（可选，最多 5 张）</label>
                        <div
                          className="fb-drop"
                          onDragOver={(e) => e.preventDefault()}
                          onDrop={(e) => { e.preventDefault(); fbPickImages(e.dataTransfer.files); }}
                          onPaste={(e) => { fbPickImages(e.clipboardData.files); }}
                          onClick={() => document.getElementById("fb-images")?.click()}
                          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); document.getElementById("fb-images")?.click(); } }}
                          tabIndex={0}
                          role="button"
                        >
                          <span className="fb-drop-icon">
                            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="3" /><circle cx="8.5" cy="8.5" r="1.5" /><path d="m21 15-4.5-4.5L5 21" /></svg>
                          </span>
                          <span className="fb-drop-text">
                            <b className="fb-drop-title">拖拽图片到此处，或点击选择</b>
                            <span className="fb-drop-sub">支持 Ctrl+V 粘贴 · 单张不超过 10MB</span>
                          </span>
                        </div>
                        {fbImages.length > 0 && (
                          <div className="fb-shots">
                            {fbImages.map((f, i) => (
                              <div key={i} className="fb-shot" title={f.name}>
                                <img src={fbPreviews[i]} alt={f.name} onClick={() => setFbPreview(fbPreviews[i])} />
                                <div className="fb-shot-bar">
                                  <span className="fb-shot-name">{f.name}</span>
                                  <button className="fb-shot-x" title="移除" onClick={() => { setFbPreview(null); setFbImages(fbImages.filter((_, j) => j !== i)); }}>
                                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                        <span className="f-hint">截图可能包含你的文档正文，请自行遮挡敏感信息。</span>
                      </div>
                      <input type="file" accept="image/*" multiple style={{ display: "none" }} id="fb-images" onChange={(e) => { fbPickImages(e.target.files); e.target.value = ""; }} />
                      <div className="f-row" style={{ marginTop: 12 }}>
                        <label className="f-label">问题描述（可选）</label>
                        <textarea
                          className="f-input fb-note"
                          value={fbNote}
                          onChange={(e) => setFbNote(e.target.value)}
                          placeholder="这一步你期望是什么、实际看到什么"
                          rows={3}
                        />
                      </div>
                      <div className="fb-actions">
                        <button className="btn primary" disabled={fbUploading} onClick={() => void uploadDiagnose()}>
                          {fbUploading ? "上传中…" : fbCode ? "再次上传" : "上传诊断包"}
                        </button>
                        <button className="btn outline" disabled={diagnoseDownloading} onClick={() => void downloadDiagnose()}>
                          {diagnoseDownloading ? "导出中…" : "导出到本地（兜底）"}
                        </button>
                      </div>
                      {fbPreview && (
                        <div className="fb-preview" onClick={() => setFbPreview(null)}>
                          <img src={fbPreview} alt="截图预览" />
                          <button className="fb-preview-x" title="关闭" onClick={() => setFbPreview(null)}>
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                          </button>
                        </div>
                      )}
                      {fbCode && (
                        <div className="fb-code-row">
                          <span className="fb-code-label">短码</span>
                          <b className="fb-code">{fbCode}</b>
                          <span className="f-hint">内容没变时再次上传会继续用这个短码</span>
                          <button className="btn outline" onClick={() => void copyFeedbackCode(fbCode)}>复制</button>
                        </div>
                      )}
                      <div className="fb-code-row">
                        <span className="fb-code-label">查短码</span>
                        <input
                          className="f-input"
                          style={{ maxWidth: 140 }}
                          value={fbQuery}
                          onChange={(e) => setFbQuery(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key !== "Enter") return;
                            e.preventDefault();
                            if (isImeComposing(e.nativeEvent)) return;
                            void queryFeedbackCode();
                          }}
                          placeholder="FB-XXXX"
                          spellCheck={false}
                        />
                        <button className="btn outline" disabled={fbQueryBusy || !fbQuery.trim()} onClick={() => void queryFeedbackCode()}>
                          {fbQueryBusy ? "查询中…" : "查询"}
                        </button>
                        {fbQueryInfo && <span className="f-hint">{fbQueryInfo}</span>}
                      </div>
                    </section>
                  </>
                )}

                        {/* ══ Tab: 鸣谢（2026-10-05 定稿：感谢信 + 流水线 + 支柱 + 清单 + 设计参考 + 品牌收尾） ══ */}
            {activeTab === "credits" && (
              <section className="card credits-card">
                <div className="credits-hero">
                  <span className="credits-hero-icon" aria-hidden="true">
                    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M12 21s-7-4.35-9.5-8.5C.5 8.5 3 5 6.5 5c2.5 0 4 1.5 5.5 3 1.5-1.5 3-3 5.5-3 3.5 0 6 3.5 4.5 7.5C19 16.65 12 21 12 21z" />
                    </svg>
                  </span>
                  <div className="credits-hero-text">
                    <h3>鸣谢</h3>
                    <p className="credits-letter">
                      早睡的每一项能力，都站在一群把工具做出来、又慷慨分享的人肩上。从解析 .docx 到逐页校验 PDF，从识别扫描件里的表格到桌面里的每一次点击——这条排版流水线上，<b>我们亲手写的只是「排版操作」那一环</b>，其余每一环都由开源托底。这份清单记下他们的名字，也记下我们的敬意。
                      <span className="credits-sign">—— 早睡团队</span>
                    </p>
                  </div>
                  <span className="credits-count">{TOTAL_CREDITS} 个开源项目 · 5 大支柱 · 3 份灵感</span>
                </div>

                {/* 流水线能力带（点段跳区块） */}
                <div className="credits-pipe">
                  <button type="button" className="pipe-stage" onClick={() => jumpTo("sec-base")}>
                    <div className="pipe-step">01 · 解析</div>
                    <div className="pipe-name">解析文档</div>
                    <div className="pipe-tags">Python · python-docx · lxml</div>
                  </button>
                  <button type="button" className="pipe-stage ours" onClick={() => jumpTo("sec-pillars")}>
                    <div className="pipe-step">02 · 排版</div>
                    <div className="pipe-name">排版操作（自研）</div>
                    <div className="pipe-tags"><em>早睡 57 项排版操作</em> —— 流水线里我们自己的一环</div>
                  </button>
                  <button type="button" className="pipe-stage" onClick={() => jumpTo("sec-pillars")}>
                    <div className="pipe-step">03 · 渲染校验</div>
                    <div className="pipe-name">渲染与校验</div>
                    <div className="pipe-tags">LibreOffice · pypdfium2</div>
                  </button>
                  <button type="button" className="pipe-stage" onClick={() => jumpTo("sec-ocr")}>
                    <div className="pipe-step">04 · 识别</div>
                    <div className="pipe-name">文字识别</div>
                    <div className="pipe-tags">PaddleOCR · ONNX Runtime</div>
                  </button>
                </div>

                {/* 五大支柱 */}
                <div className="credits-sec" id="sec-pillars">
                  <h4>五大支柱</h4>
                  <span className="credits-n">{CREDIT_PILLARS.length}</span>
                  <span className="credits-blurb">没有它们，早睡不成立</span>
                </div>
                <div className="pillar-grid">
                  {CREDIT_PILLARS.map((p) => (
                    <a key={p.name} className={"pillar" + (p.wide ? " wide" : "")} href={p.url} target="_blank" rel="noopener">
                      <div className="p-head">
                        <span className="tile" style={{ background: tileColor(p.name) }}>{tileText(p.name)}</span>
                        <span className="p-name">{p.name}</span>
                        <span className={"lic " + licKind(p.license)}>{p.license}</span>
                        <svg className="go" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8" /></svg>
                      </div>
                      <div className="quote">{p.quote}</div>
                    </a>
                  ))}
                </div>

                {/* 伙伴清单 */}
                {CREDIT_GROUPS.map((g) => (
                  <div key={g.group}>
                    <div className="credits-sec" id={g.id}>
                      <h4>{g.group}</h4>
                      <span className="credits-n">{g.items.length}</span>
                      <span className="credits-blurb">{g.blurb}</span>
                    </div>
                    <div className="credit-rows">
                      {g.items.map((it) => (
                        <a key={it.name} className="credit-row" href={it.url} target="_blank" rel="noopener">
                          <span className="tile sm" style={{ background: tileColor(it.name) }}>{tileText(it.name)}</span>
                          <span className="r-name">{it.name}</span>
                          <span className="r-desc">{it.desc}</span>
                          <span className={"lic " + licKind(it.license)}>{it.license}</span>
                          <svg className="go" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8" /></svg>
                        </a>
                      ))}
                    </div>
                  </div>
                ))}

                {/* 设计参考（引用语气） */}
                <div className="credits-sec" id="sec-refs">
                  <h4>设计参考</h4>
                  <span className="credits-n">{CREDIT_REFS.length}</span>
                  <span className="credits-blurb">不是代码依赖，是产品语言的来处</span>
                </div>
                <div className="credit-rows">
                  {CREDIT_REFS.map((it) => (
                    <a key={it.name} className="credit-row" href={it.url} target="_blank" rel="noopener">
                      <span className="tile sm" style={{ background: tileColor(it.name) }}>{tileText(it.name)}</span>
                      <span className="r-name">{it.name}</span>
                      <span className="r-quote">{it.quote}</span>
                      <span className={"lic " + licKind(it.license)}>{it.license}</span>
                      <svg className="go" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8" /></svg>
                    </a>
                  ))}
                </div>

                {/* 品牌收尾 */}
                <div className="credits-fin">
                  <img className="credits-wordmark" src={elaryzLogo} alt="早睡 (EarlyZ)" />
                  <div className="fin-line">排版完，今晚早睡。<em>也感谢让这句话成真的你们。</em></div>
                  <div className="fin-sign">早睡团队 · 2026</div>
                  <div className="fin-legal">许可证标识用于说明各项目的授权方式，版权归原作者所有；MPL-2.0 / Apache-2.0 等条款的完整文本以各项目主页为准。</div>
                </div>
              </section>
            )}
          </motion.div>
        </AnimatePresence>
          </div>
        </div>
      </div>
      {/* ═══ scoped CSS（class 名保留；.settings 前缀避免污染全局） ═══ */}
      <style>{SETTINGS_CSS}</style>
    </dialog>
  );
}

/* ══════════════════════════════════════════════════════════════════════
   样式：SettingsView.vue <style scoped> 全量平移 + 全局 .btn 体系 + 设计 token
   （token 与 .btn 自 earlyz-theme.css；react-app 全局 index.css 尚未平移
   dm-surface 层级 token，先于 .settings 作用域局部兜底，值与源一致）
   ══════════════════════════════════════════════════════════════════════ */
const SETTINGS_CSS = `
/* ═══ 页面骨架 ═══ */
.settings {
  height: 100%; overflow-y: auto;
  padding: 32px 44px 56px;
  display: flex; flex-direction: column; gap: 20px;
  font-family: var(--font-sans);
}
.settings .page-header h1 {
  font-size: 26px; font-weight: 800; color: var(--text);
  letter-spacing: -0.02em; line-height: 1.2; margin: 0 0 4px;
}
.settings .page-desc { font-size: 13px; color: var(--text-muted); margin: 0; }

/* ═══ 分段胶囊页签 ═══ */
.settings .tab-bar {
  display: flex; gap: 4px; width: max-content; max-width: 100%;
  padding: 4px; border-radius: 999px;
  background: var(--surface-container);
  border: 1px solid var(--border-subtle);
  position: relative; /* P2 滑动指示器定位基准 */
}
.settings .tab-btn {
  display: flex; align-items: center; gap: 7px;
  padding: 8px 18px; border-radius: 999px; border: none;
  background: transparent; color: color-mix(in srgb, var(--text) 58%, transparent);
  font-size: 13px; font-weight: 500; font-family: inherit;
  cursor: pointer; white-space: nowrap;
  transition: color var(--transition-fast), background var(--transition-fast), box-shadow var(--transition-fast);
  position: relative; z-index: 1;
}
.settings .tab-btn:hover { color: var(--text); }
.settings .tab-btn:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
/* tab 红点已统一为 <IndicatorDot>（红点系统 v1，2026-10-13；原 .tab-badge 下线） */
.settings .tab-btn.active {
  /* P2 滑动药丸：active 背景/阴影由 .tab-indicator 承载（left/width .13s linear 滑动），
     此处仅保留文字强调（源 Vue 版为原地药丸 background/shadow） */
  color: var(--text); font-weight: 600;
  background: transparent; box-shadow: none;
}
.settings .tab-indicator {
  position: absolute; top: 4px; bottom: 4px; left: 0; width: 0;
  border-radius: 999px; background: var(--surface-lowest);
  box-shadow: var(--shadow); z-index: 0; pointer-events: none;
  transition: left 0.13s linear, width 0.13s linear;
}
.settings .tab-ico { display: flex; align-items: center; }
.settings .tab-ico svg { display: block; }

/* ═══ 内容面板 + 切换过渡 ═══ */
.settings .tab-pane {
  flex: 1; min-width: 0; min-height: 0;
  display: flex; flex-direction: column; gap: 14px;
}

/* ═══ 卡片体系 ═══ */
.settings .card {
  background: var(--surface-low);
  border: 1px solid var(--border-subtle);
  border-radius: 14px;
  padding: 18px 20px;
  transition: border-color var(--transition-fast);
}
.settings .card:hover { border-color: var(--outline-variant); }
.settings .card-head {
  display: flex; align-items: center; justify-content: space-between;
  margin-bottom: 10px;
}
.settings .card-head h3 {
  font-size: 14px; font-weight: 700; color: var(--text);
  letter-spacing: -0.01em; margin: 0;
}
.settings .card-sub { font-size: 12.5px; color: var(--text-muted); margin: 0 0 12px; line-height: 1.6; }

/* ═══ 更新卡片 ═══ */
.settings .uc-top { display: flex; align-items: center; gap: 14px; }
.settings .uc-logo {
  width: 46px; height: 46px; border-radius: 12px; flex-shrink: 0;
  background: var(--primary-container); color: var(--primary);
  display: flex; align-items: center; justify-content: center;
}
.settings .uc-titles { flex: 1; min-width: 0; }
.settings .uc-titles h3 { font-size: 15px; font-weight: 700; color: var(--text); margin: 0; }
.settings .uc-titles p { font-size: 12.5px; color: var(--text-muted); margin: 2px 0 0; }
.settings .uc-titles b { color: var(--text); font-weight: 600; }

.settings .uc-panel {
  margin-top: 14px; padding: 14px 16px; border-radius: 12px;
  background: var(--surface-container);
  border: 1px solid color-mix(in srgb, var(--primary) 35%, transparent);
}
.settings .ucp-head { font-size: 13.5px; font-weight: 700; color: var(--text); }
.settings .ucp-head b { color: var(--primary); }
.settings .ucp-notes { font-size: 12px; color: var(--text-muted); margin: 4px 0 10px; line-height: 1.55; }
.settings .ucp-actions { display: flex; gap: 8px; }

.settings .inline-msg { font-size: 12px; margin: 10px 0 0; line-height: 1.5; }
.settings .inline-msg.ok { color: var(--success); }
.settings .inline-msg.err { color: var(--danger); }

/* ═══ 横排卡片（诊断包） ═══ */
.settings .row-card {
  display: flex; align-items: center; justify-content: space-between;
  gap: 16px; flex-wrap: wrap;
}
.settings .rc-info { flex: 1; min-width: 260px; }
.settings .rc-info h3 { font-size: 14px; font-weight: 700; color: var(--text); margin: 0 0 3px; }
.settings .rc-info p { font-size: 12px; color: var(--text-muted); margin: 0; line-height: 1.55; }

/* 局部描边按钮：次级操作可供性（不依赖全局 ghost 的纯文字形态） */
.settings .btn.outline {
  background: transparent;
  box-shadow: inset 0 0 0 1px var(--outline-variant);
  color: var(--text);
}
.settings .btn.outline:hover:not(:disabled) {
  background: var(--surface-hover);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--primary) 45%, transparent);
  color: var(--primary);
}

/* ═══ 日志卡片 ═══ */
.settings .logs-card {
  flex: 1; min-height: 260px;
  display: flex; flex-direction: column;
  padding: 0; overflow: hidden;
}
.settings .logs-card:hover { border-color: var(--outline-variant); }
.settings .lc-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border-subtle);
}
.settings .lc-title {
  display: flex; align-items: center; gap: 8px;
  font-size: 13px; font-weight: 700; color: var(--text);
}
.settings .logs-body {
  flex: 1; overflow-y: auto; padding: 12px 16px;
  font-family: var(--font-mono); font-size: 12px; line-height: 1.75;
  color: var(--text-muted); background: var(--surface-lowest);
  border-radius: 0 0 13px 13px;
}
.settings .log-line { display: flex; gap: 10px; }
.settings .log-time { flex-shrink: 0; width: 150px; opacity: 0.6; }
.settings .log-level { flex-shrink: 0; width: 65px; font-weight: 600; }
.settings .log-level.info { color: var(--secondary); }
.settings .log-level.verify { color: var(--primary); }
.settings .log-level.warn { color: var(--warning); }
.settings .log-level.error { color: var(--danger); }
.settings .log-msg { flex: 1; }
.settings .log-empty {
  height: 100%; min-height: 120px;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 8px; color: var(--text-muted); opacity: 0.5; font-size: 12.5px;
  font-family: var(--font-sans);
}
.settings .icon-btn {
  display: flex; align-items: center; justify-content: center;
  padding: 6px; border: none; border-radius: 7px;
  background: transparent; color: var(--text-muted); cursor: pointer;
  transition: background var(--transition-fast), color var(--transition-fast);
}
.settings .icon-btn:hover { background: var(--surface-hover); color: var(--text); }

/* ═══ 关于行 ═══ */
.settings .about-row {
  display: flex; align-items: center; justify-content: center; gap: 10px;
  font-size: 12.5px; color: var(--text-muted); padding: 4px 0 0;
}
.settings .about-row i { font-style: normal; opacity: 0.5; }
.settings .about-row a { color: var(--primary); text-decoration: none; }
.settings .about-row a:hover { text-decoration: underline; }

/* ═══ 服务状态 ═══ */
.settings .svc-row { display: flex; align-items: center; gap: 12px; }
.settings .dot { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; }
.settings .dot.online { background: var(--success); box-shadow: 0 0 0 3px color-mix(in srgb, var(--success) 18%, transparent); }
.settings .dot.offline { background: var(--danger); box-shadow: 0 0 0 3px color-mix(in srgb, var(--danger) 18%, transparent); }
.settings .dot.checking { background: var(--warning); box-shadow: 0 0 0 3px color-mix(in srgb, var(--warning) 18%, transparent); }
.settings .svc-info { flex: 1; min-width: 0; }
.settings .svc-name { font-size: 14px; font-weight: 600; color: var(--text); }
.settings .svc-desc { font-size: 12px; color: var(--text-muted); margin-top: 1px; }
.settings .svc-state { font-size: 12.5px; font-weight: 600; }
.settings .svc-state.online { color: var(--success); }
.settings .svc-state.offline { color: var(--danger); }
.settings .svc-state.checking { color: var(--warning); }

.settings .env-list { display: flex; flex-direction: column; }
.settings .env-row {
  display: grid; grid-template-columns: 9px auto auto 1fr;
  align-items: center; gap: 10px;
  padding: 9px 0; border-bottom: 1px solid var(--border-subtle);
  font-size: 13px;
}
.settings .env-row:last-child { border-bottom: none; padding-bottom: 2px; }
.settings .env-row:first-child { padding-top: 2px; }
.settings .env-name { font-weight: 500; color: var(--text); }
.settings .env-version { color: var(--text-muted); font-size: 12px; font-family: var(--font-mono); }
.settings .env-detail {
  color: var(--text-muted); font-size: 12px; text-align: right;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.settings .empty-line { padding: 6px 0 2px; font-size: 12.5px; color: var(--text-muted); }

/* ═══ 运行环境折叠（默认收成一行） ═══ */
.settings .env-toggle {
  display: flex; align-items: center; gap: 8px;
  width: 100%; padding: 0; margin: 0;
  background: none; border: none; text-align: left;
  font: inherit; color: inherit; cursor: pointer;
}
.settings .env-toggle:hover h3 { color: var(--brand-accent); }
.settings .env-chevron {
  flex-shrink: 0; color: var(--text-muted);
  transition: transform var(--transition-fast);
}
.settings .env-chevron.open { transform: rotate(180deg); }
.settings .env-summary {
  display: flex; align-items: center; gap: 7px;
  font-size: 12.5px; color: var(--text-muted);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.settings .env-summary .dot { width: 7px; height: 7px; }
.settings .env-refresh {
  margin-left: auto; flex-shrink: 0; cursor: pointer; user-select: none;
}
.settings .env-card .env-list { margin-top: 12px; }

/* ═══ 通用设置行 ═══ */
.settings .set-row {
  display: flex; align-items: center; justify-content: space-between;
  gap: 16px; padding: 12px 2px;
  border-bottom: 1px solid var(--border-subtle);
  cursor: default;
}
.settings .set-row.last { border-bottom: none; padding-bottom: 4px; }
.settings .set-row[style] , .settings .set-row:not(.last):hover { background: transparent; }
.settings .set-row.clickable, .settings .set-row.last { cursor: pointer; }
.settings .set-info { display: flex; flex-direction: column; }
.settings .set-label { font-size: 14px; font-weight: 500; color: var(--text); }
.settings .set-desc { font-size: 12px; color: var(--text-muted); margin-top: 1px; }

.settings .seg {
  display: flex; gap: 2px; padding: 3px;
  background: var(--surface-high); border-radius: 9px;
}
.settings .seg button {
  padding: 5px 16px; border: none; border-radius: 6px;
  background: transparent; color: var(--text-muted);
  font-size: 12.5px; font-family: inherit; cursor: pointer;
  transition: background var(--transition-fast), color var(--transition-fast), box-shadow var(--transition-fast);
}
.settings .seg button:hover { color: var(--text); }
.settings .seg button.active {
  background: var(--surface-lowest); color: var(--text); font-weight: 600;
  box-shadow: var(--shadow);
}

.settings .switch {
  width: 42px; height: 24px; border-radius: 12px; flex-shrink: 0;
  background: var(--surface-highest); position: relative;
  transition: background var(--transition-fast);
}
.settings .switch.on { background: var(--primary); }
.settings .switch i {
  position: absolute; top: 2px; left: 2px;
  width: 20px; height: 20px; border-radius: 50%;
  background: var(--surface-lowest);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
  transition: left var(--transition-fast);
}
.settings .switch.on i { left: 20px; }

/* ═══ 引擎模式瓦片 ═══ */
.settings .engine-tiles {
  display: grid; grid-template-columns: 1fr 1fr; gap: 10px;
  margin-bottom: 12px;
}
.settings .engine-tile {
  display: flex; flex-direction: column; align-items: flex-start;
  padding: 14px 16px; border-radius: 12px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-container);
  cursor: pointer; text-align: left; font-family: inherit;
  transition: border-color var(--transition-fast), background var(--transition-fast), box-shadow var(--transition-fast);
}
.settings .engine-tile:hover { border-color: color-mix(in srgb, var(--primary) 45%, transparent); }
.settings .engine-tile:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.settings .engine-tile.active {
  border-color: var(--primary);
  background: var(--brand-accent-soft);
  box-shadow: 0 0 0 1px var(--primary) inset;
}
.settings .engine-tile.locked { cursor: default; opacity: 0.75; }
.settings .et-ico {
  width: 36px; height: 36px; border-radius: 10px;
  background: var(--primary-container); color: var(--primary);
  display: flex; align-items: center; justify-content: center;
  margin-bottom: 10px;
}
.settings .et-title { font-size: 14px; font-weight: 700; color: var(--text); margin-bottom: 3px; }
.settings .et-desc { font-size: 12px; color: var(--text-muted); line-height: 1.5; }
.settings .lock-note {
  display: flex; align-items: center; gap: 6px;
  font-size: 12px; color: var(--text-muted); margin: 0; line-height: 1.5;
}
.settings .lock-note svg { flex-shrink: 0; }

/* ═══ 模型配置表单 ═══ */
.settings .form-grid {
  display: grid; grid-template-columns: 1fr 1fr; gap: 12px 14px;
  margin-bottom: 14px;
}
.settings .f-row { display: flex; flex-direction: column; gap: 5px; }
.settings .f-row.span2 { grid-column: span 2; }
.settings .f-label { font-size: 12px; font-weight: 600; color: var(--text-muted); letter-spacing: 0.02em; }
.settings .f-input {
  padding: 9px 12px; border-radius: 9px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-container); color: var(--text);
  font-size: 13px; font-family: inherit; outline: none;
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}
.settings .f-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 15%, transparent);
}
.settings .f-hint { font-size: 11px; color: var(--text-muted); margin-top: 1px; }

/* 问题反馈（2026-09-25 重构：拖拽区/表单/短码结果行并入统一卡片语言；09-26 截图入口单源化+缩略图展示） */
.settings .fb-drop { display: flex; align-items: center; justify-content: center; gap: 12px; min-height: 112px; padding: 18px; border: 1px solid var(--border-subtle); border-radius: 12px; background: var(--surface-container); transition: border-color .15s linear, background-color .15s linear; cursor: pointer; }
.settings .fb-drop:hover { border-color: var(--primary); background: color-mix(in srgb, var(--primary) 4%, var(--surface-container)); }
.settings .fb-drop:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.settings .fb-drop-icon { display: inline-flex; align-items: center; justify-content: center; width: 44px; height: 44px; flex: none; border-radius: 12px; border: 1px solid var(--border-subtle); background: var(--surface); color: var(--primary); }
.settings .fb-drop-text { display: flex; flex-direction: column; gap: 3px; }
.settings .fb-drop-title { font-size: 13px; font-weight: 600; color: var(--text); }
.settings .fb-drop-sub { font-size: 11.5px; color: var(--text-muted); }
.settings .fb-shots { display: flex; flex-wrap: wrap; gap: 12px; width: 100%; }
.settings .fb-shot { width: 148px; border: 1px solid var(--border-subtle); border-radius: 12px; overflow: hidden; background: var(--surface); box-shadow: 0 1px 3px rgba(16,24,40,.07); transition: border-color .15s linear, box-shadow .15s linear; }
.settings .fb-shot:hover { border-color: var(--outline-variant); box-shadow: 0 2px 8px rgba(16,24,40,.1); }
.settings .fb-shot img { display: block; width: 100%; height: 96px; object-fit: cover; cursor: zoom-in; background: var(--surface-container); transition: filter .15s linear; }
.settings .fb-shot img:hover { filter: brightness(.95); }
.settings .fb-shot-bar { display: flex; align-items: center; gap: 6px; padding: 6px 6px 6px 10px; }
.settings .fb-shot-name { flex: 1; min-width: 0; font-size: 11px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.settings .fb-shot-x { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; flex: none; padding: 0; border: none; border-radius: 7px; background: none; color: var(--text-muted); cursor: pointer; transition: background .15s linear, color .15s linear; }
.settings .fb-shot-x:hover { background: rgba(211,47,47,.12); color: #d32f2f; }
.settings .fb-preview { position: fixed; inset: 0; z-index: 9000; display: flex; align-items: center; justify-content: center; background: rgba(15,17,20,.42); backdrop-filter: blur(6px); }
.settings .fb-preview img { max-width: min(86vw, 1120px); max-height: 82vh; border-radius: 14px; border: 1px solid rgba(255,255,255,.14); box-shadow: 0 24px 64px rgba(15,17,20,.35); }
.settings .fb-preview-x { position: absolute; top: 18px; right: 20px; display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px; border: none; border-radius: 8px; background: rgba(255,255,255,.14); color: #fff; cursor: pointer; }
.settings .fb-note { width: 100%; box-sizing: border-box; resize: vertical; min-height: 72px; }
.settings .fb-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.settings .fb-code-row { display: flex; align-items: center; gap: 12px; margin-top: 18px; padding: 12px 14px; border: 1px solid var(--border-subtle); border-radius: 10px; background: var(--surface-container); }
.settings .fb-code-label { font-size: 12px; color: var(--text-muted); }
.settings .fb-code { font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 20px; font-weight: 700; letter-spacing: .08em; color: var(--text); }
.settings .fb-code-row .btn { margin-left: auto; }
.settings .f-hint.warn { color: var(--warning); }
.settings .f-input:disabled { opacity: .6; cursor: not-allowed; }
.settings .f-inline { display: flex; gap: 8px; align-items: center; }
.settings .f-select-wrap { position: relative; flex: 1; min-width: 0; }
.settings .f-select-wrap .f-input { width: 100%; box-sizing: border-box; padding-right: 34px; }
.settings .f-select-toggle {
  position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
  display: inline-flex; align-items: center; justify-content: center;
  width: 22px; height: 22px; padding: 0; border: none; border-radius: 6px;
  background: none; color: var(--text-muted); cursor: pointer;
  transition: background 120ms linear, transform 180ms linear;
}
.settings .f-select-toggle:hover { background: var(--surface-hover); }
.settings .f-select-toggle.open { transform: translateY(-50%) rotate(180deg); }
.settings .model-options {
  position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: 60;
  display: flex; flex-direction: column; gap: 2px;
  max-height: 176px; overflow-y: auto;
  border: 1px solid var(--border-subtle); border-radius: 9px;
  padding: 4px;
  background: var(--surface-container);
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.16);
}
.settings .model-option {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  background: none; border: none; cursor: pointer; text-align: left;
  font-size: 13px; color: var(--text); font-family: inherit;
  padding: 7px 10px; border-radius: 7px;
  transition: background 120ms linear;
}
.settings .model-option:hover { background: var(--surface-hover); }
.settings .model-option.on { background: var(--brand-accent-soft); color: var(--brand-accent); font-weight: 600; }
.settings .model-option-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.settings .form-foot { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.settings .form-foot .inline-msg { margin: 0; }

/* ═══ 鸣谢（2026-10-05 定稿：感谢信 + 流水线 + 支柱 + 清单 + 设计参考 + 品牌收尾） ═══ */
.settings .credits-card { max-width: 880px; }
.settings .credits-hero { display: flex; align-items: flex-start; gap: 14px; }
.settings .credits-hero-icon {
  width: 40px; height: 40px; flex-shrink: 0; border-radius: 12px;
  display: flex; align-items: center; justify-content: center;
  background: var(--brand-accent-soft); color: var(--primary);
}
.settings .credits-hero-text { min-width: 0; }
.settings .credits-hero h3 { margin-bottom: 8px; font-size: 19px; font-weight: 750; letter-spacing: -.01em; color: var(--text); }
.settings .credits-letter { font-size: 13px; line-height: 1.95; color: var(--text-muted); max-width: 620px; text-indent: 2em; }
.settings .credits-letter b { color: var(--text); font-weight: 650; }
.settings .credits-sign { display: block; margin-top: 10px; font-size: 12px; color: var(--primary); font-weight: 650; text-indent: 0; max-width: 640px; text-align: right; padding-right: 2em; }
.settings .credits-count {
  margin-left: auto; flex-shrink: 0; align-self: flex-start;
  font-size: 11px; color: var(--text-muted); white-space: nowrap;
  background: var(--surface-container); border: 1px solid var(--border-subtle);
  padding: 4px 11px; border-radius: 999px;
}
.settings .credits-pipe {
  display: flex; align-items: stretch; margin: 26px 0 4px;
  border: 1px solid var(--border-subtle); border-radius: 14px; overflow: hidden;
  background: var(--surface-container);
}
.settings .pipe-stage {
  flex: 1; min-width: 0; padding: 14px 14px 13px; cursor: pointer;
  border: 0; border-right: 1px solid var(--border-subtle); text-align: left;
  background: transparent; font: inherit; color: inherit;
  transition: background .15s linear;
}
.settings .pipe-stage:last-child { border-right: 0; }
.settings .pipe-stage:hover { background: var(--brand-accent-soft); }
.settings .pipe-stage.ours { background: var(--brand-accent-soft); }
.settings .pipe-step { font-size: 10px; letter-spacing: .12em; color: var(--text-muted); margin-bottom: 6px; }
.settings .pipe-name { font-size: 13.5px; font-weight: 700; margin-bottom: 7px; color: var(--text); }
.settings .pipe-tags { font-size: 10.5px; line-height: 1.7; color: var(--text-muted); }
.settings .pipe-tags em { font-style: normal; color: var(--primary); }
.settings .pipe-stage.ours .pipe-name, .settings .pipe-stage.ours .pipe-step { color: var(--primary); }
.settings .credits-sec {
  margin: 30px 0 14px; display: flex; align-items: baseline; gap: 10px;
  scroll-margin-top: 16px;
}
.settings .credits-sec h4 { font-size: 14px; font-weight: 750; letter-spacing: .01em; color: var(--text); }
.settings .credits-sec::after { content: ""; flex: 1; height: 1px; background: var(--border-subtle); }
.settings .credits-n {
  font-size: 10px; font-weight: 650; color: var(--primary);
  background: var(--brand-accent-soft); padding: 1.5px 8px; border-radius: 999px;
}
.settings .credits-blurb { font-size: 11.5px; color: var(--text-muted); margin-left: 2px; }
.settings .flash { animation: credits-flash 1.2s linear; }
@keyframes credits-flash { 0%, 40% { background: var(--brand-accent-soft); border-radius: 8px; } 100% { background: transparent; } }
.settings .pillar-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.settings .pillar {
  position: relative; display: block; text-decoration: none; color: inherit;
  border: 1px solid var(--border-subtle); border-radius: 13px; padding: 15px 16px 14px;
  background: var(--surface-container);
  transition: border-color .15s linear, box-shadow .15s linear, transform .15s linear;
}
.settings .pillar:hover {
  border-color: color-mix(in srgb, var(--primary) 45%, transparent);
  box-shadow: var(--shadow); transform: translateY(-1px);
}
.settings .pillar.wide { grid-column: 1 / -1; }
.settings .p-head { display: flex; align-items: center; gap: 10px; margin-bottom: 9px; }
.settings .tile {
  width: 30px; height: 30px; border-radius: 9px; flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-size: 11.5px; font-weight: 750; letter-spacing: .02em;
}
.settings .tile.sm { width: 22px; height: 22px; border-radius: 7px; font-size: 9.5px; }
.settings .p-name { font-size: 13.5px; font-weight: 750; color: var(--text); }
.settings .lic {
  font-size: 9.5px; padding: 1.5px 7px; border-radius: 999px; white-space: nowrap;
  color: var(--text-muted); background: var(--surface-high); border: 1px solid var(--border-subtle);
}
.settings .lic.hint { color: var(--warning); background: transparent; border-color: transparent; }
.settings .lic.prop { color: var(--text-muted); background: transparent; border-style: dashed; }
.settings .go {
  margin-left: auto; flex-shrink: 0; color: var(--primary);
  opacity: 0; transition: opacity .15s linear;
}
.settings .pillar:hover .go, .settings .credit-row:hover .go { opacity: 1; }
.settings .quote { font-size: 12px; line-height: 1.85; color: var(--text-muted); }
.settings .quote b { color: var(--text); font-weight: 650; }
.settings .credit-rows {
  border: 1px solid var(--border-subtle); border-radius: 13px; overflow: hidden;
  background: var(--surface-container);
}
.settings .credit-row {
  display: flex; align-items: center; gap: 10px; padding: 9px 14px;
  text-decoration: none; color: inherit;
  border-bottom: 1px solid var(--border-subtle);
  transition: background .13s linear;
}
.settings .credit-row:last-child { border-bottom: 0; }
.settings .credit-row:hover { background: var(--brand-accent-soft); }
.settings .r-name { font-size: 12.5px; font-weight: 700; width: 172px; flex-shrink: 0; color: var(--text); }
.settings .r-desc { font-size: 11.5px; color: var(--text-muted); flex: 1; min-width: 0; line-height: 1.7; }
.settings .r-quote {
  flex: 1; min-width: 0; font-size: 11.5px; line-height: 1.7; color: var(--text-muted);
}
.settings .r-quote::before { content: "「"; color: var(--primary); font-weight: 700; }
.settings .r-quote::after { content: "」"; color: var(--primary); font-weight: 700; }
.settings .credits-fin { margin: 36px 0 6px; text-align: center; }
.settings .credits-wordmark { height: 34px; width: auto; display: block; margin: 0 auto 16px; }
.settings .fin-line { font-size: 13.5px; font-weight: 650; color: var(--text); }
.settings .fin-line em { font-style: normal; color: var(--primary); }
.settings .fin-sign { margin-top: 8px; font-size: 11.5px; color: var(--text-muted); }
.settings .fin-legal {
  margin: 18px auto 0; max-width: 720px; font-size: 10.5px; line-height: 1.8;
  color: var(--text-muted); text-align: center; text-wrap: pretty;
  border-top: 1px solid var(--border-subtle); padding-top: 12px;
}

/* ═══ Account tab 嵌入 ═══ */


/* ═══ 全局 .btn 按钮体系（自 earlyz-theme.css 平移；react-app 全局 CSS 尚未落地，局部定义） ═══ */
.settings .btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 39px; padding: 0 15px; border: 0; border-radius: 10px;
  background: var(--dm-surface-2); box-shadow: var(--dm-ring);
  color: var(--dm-tx-2); font: inherit; font-weight: 550; cursor: pointer;
  transition: transform .16s linear, background .16s linear, box-shadow .16s linear, filter .16s linear;
}
.settings .btn:hover:not(:disabled) { background: var(--dm-surface-3); transform: translateY(-1px); }
.settings .btn:active:not(:disabled) { transform: translateY(0); }
.settings .btn.primary { background: var(--primary-container); color: var(--on-primary-container); box-shadow: 0 10px 24px var(--brand-accent-line); }
.settings .btn.primary:hover:not(:disabled) { filter: brightness(1.04); }
.settings .btn.secondary { background: var(--surface-hover); box-shadow: var(--dm-ring); }
.settings .btn.ghost { background: transparent; box-shadow: none; }
.settings .btn.ghost:hover:not(:disabled) { background: var(--surface-hover); }
.settings .btn.danger { background: var(--danger-soft); color: var(--dm-danger); box-shadow: none; }
.settings .btn.block { width: 100%; }
.settings .btn.sm { min-height: 31px; padding: 0 13px; border-radius: 8px; font-size: 12.5px; }
.settings .btn.lg { min-height: 47px; padding: 0 22px; border-radius: 12px; font-size: 15px; }
.settings .btn:disabled { opacity: .55; cursor: default; transform: none; }

/* ═══ 设计 token（自 earlyz-theme.css light/dark 平移；React 全局 index.css 未定义，
   先于 .settings 作用域局部兜底——仅影响设置页子树，全局 token 落地后可删除本段） ═══ */
.settings {
  --surface-lowest: #fff;
  --surface-low: #fff;
  --surface-container: #f0f0eb;
  --surface-high: #ebebe6;
  --surface-highest: #e3e3de;
  --text: #121411;
  --text-muted: #464554;
  --outline-variant: #d2d2c8;
  --border-subtle: #0000000a;
  --success: #2e7d32;
  --danger: #93000a;
  --warning: #e65100;
  --secondary: #334282;
  --shadow: 0 1px 3px #00000014;
  --transition-fast: .15s linear;
  --font-sans: "Public Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  --font-mono: "JetBrains Mono", "Consolas", "Monaco", "Courier New", monospace;
  --brand-accent-soft: #494bd61f;
}
.dark .settings {
  --surface-lowest: #0d0f0c;
  --surface-low: #1a1c19;
  --surface-container: #1e201d;
  --surface-high: #292a27;
  --surface-highest: #333532;
  --text: #e3e3de;
  --text-muted: #c7c4d7;
  --outline-variant: #464554;
  --border-subtle: #ffffff0a;
  --success: #81c784;
  --danger: #ffb4ab;
  --warning: #ffb74d;
  --secondary: #b8c4ff;
  --shadow: 0 1px 3px #0006;
  --brand-accent-soft: #c0c1ff1f;
}
`;
