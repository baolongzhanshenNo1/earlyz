// SplashView：启动页（自 Vue 版 SplashView.vue 1:1 平移 → React）
// 游戏式启动流程四段状态机：
//   cinematic(0-1.4s 品牌动画) → loading(真实环境检查/下载) → leaving(柔化淡出 450ms) → props.onReady()（软门槛：未登录不挡启动）
import { useEffect, useRef, useState } from "react";
import { getVersion } from "@tauri-apps/api/app";
import { check as checkAppUpdate } from "@tauri-apps/plugin-updater";
import { invoke, isTauri, listen } from "@/lib/tauri";
import { useAuthStore } from "@/stores/auth";
import { useIndicatorsStore } from "@/stores/indicators";
import {
  mapDownloadProgress,
  phaseProgress,
  type FailureKind,
  type SetupPhase,
  type SetupStep,
} from "@/lib/startup-state";
import { BrandMarkZ, BrandWordmarkCN, BrandWordmarkEN } from "@/components/BrandLogo";

interface SplashViewProps {
  /** 转场动画结束后回调（对应 Vue 版 emit('ready')） */
  onReady: () => void;
}

type Phase = "cinematic" | "transition" | "loading" | "gate" | "leaving";
const CINEMATIC_MS = 3000;   // 入场 0.8s + 字母装配 1.23s + 定格 ~1s 后转场

type StepStatus = "pending" | "active" | "done" | "error" | "skipped";
interface Step {
  id: SetupStep | "service";
  label: string;
  status: StepStatus;
}
interface DonePayload {
  success?: boolean;
  error?: string;
  path?: string;
}
interface DownloadPayload {
  step?: SetupStep;
  bytes?: number;
  total?: number;
  pct?: number;
  elapsed_secs?: number;
  speed_kbps?: number;
  done?: boolean;
}

interface LogEntry {
  time: string;
  step: string;
  text: string;
  kind: "info" | "progress" | "error" | "done";
  id?: number;
}

const INITIAL_STEPS: Step[] = [
  { id: "python", label: "检查环境", status: "pending" },
  { id: "venv", label: "加载引擎", status: "pending" },
  { id: "libreoffice", label: "LibreOffice", status: "pending" },
  { id: "service", label: "启动服务", status: "pending" },
];

/** 启动 splash 整个运行期只播一次：AppShell 从 /welcome 等外路由返回会重挂载 SplashView，重播启动动画 = 「重新打开 app」感（2026-09-22 反馈） */
let splashDoneOnce = false;

export default function SplashView({ onReady }: SplashViewProps) {
  // ══ 四段状态机 ══
  const [phase, setPhase] = useState<Phase>(splashDoneOnce ? "leaving" : "cinematic"); // 重挂载（/welcome 返回）首帧即跳过启动画面
  const [appVersion, setAppVersion] = useState("");


  // 加载流程状态
  // 注意：steps/statusMsg 在 Vue 版中只写不读（模板不渲染），React 里用 ref 承载同等语义
  const stepsRef = useRef<Step[]>(INITIAL_STEPS.map((s) => ({ ...s })));
  const statusMsgRef = useRef("");
  const [progressPct, setProgressPct] = useState(0);
  const [errorMsg, setErrorMsg] = useState("");
  const [failedStep, setFailedStep] = useState<FailureKind | null>(null);
  const [setupRunning, setSetupRunning] = useState(false);
  const [logEntries, setLogEntries] = useState<LogEntry[]>([]);
  const [downloadLine, setDownloadLine] = useState<{ step: string; text: string } | null>(null);
  const logContainerRef = useRef<HTMLDivElement | null>(null);

  // 流程内部可变状态（跨闭包共享，必须 ref）
  const unlistensRef = useRef<Array<() => void>>([]);
  const globalTimeoutRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const flowRunIdRef = useRef(0);
  const readyEmittedRef = useRef(false);
  const lastActivityAtRef = useRef(Date.now());
  const startTimeRef = useRef(Date.now());
  const setupRunningRef = useRef(false);
  const pythonDoneRef = useRef(false);
  const pythonSuccessRef = useRef(false);
  const venvDoneRef = useRef(false);
  const venvSuccessRef = useRef(false);
  const loDoneRef = useRef(false);
  const loSuccessRef = useRef(false);
  const logSeqRef = useRef(0);
  const authReadyRef = useRef<Promise<void>>(Promise.resolve());


  function sleep(ms: number) {
    return new Promise<void>((resolve) => setTimeout(resolve, ms));
  }

  function addLog(
    step: string,
    text: string,
    kind: LogEntry["kind"] = "info",
  ) {
    // 连续去重：setup:stage 与 setup:*-done 双路监听会对同一事件各记一条（如 VENV 依赖就绪）
    setLogEntries((prev) => {
      const last = prev[prev.length - 1];
      if (last && last.step === step && last.text === text) return prev;
      const entry: LogEntry = {
        time: new Date().toTimeString().slice(0, 8),
        step,
        text,
        kind,
        id: ++logSeqRef.current,
      };
      const next = [...prev, entry];
      return next.length > 200 ? next.slice(next.length - 200) : next;
    });
  }

  function formatBytes(bytes: number): string {
    if (bytes >= 1_048_576) return (bytes / 1_048_576).toFixed(1) + " MB";
    if (bytes >= 1024) return (bytes / 1024).toFixed(0) + " KB";
    return bytes + " B";
  }

  function formatSpeed(kbps: number): string {
    return kbps >= 1024 ? (kbps / 1024).toFixed(1) + " MB/s" : kbps.toFixed(0) + " KB/s";
  }

  function isSetupStep(value: unknown): value is SetupStep {
    return value === "python" || value === "venv" || value === "libreoffice";
  }

  function isSetupPhase(value: unknown): value is SetupPhase {
    return (
      value === "downloading" ||
      value === "writing" ||
      value === "installing" ||
      value === "verifying" ||
      value === "done"
    );
  }

  function setStep(id: Step["id"], status: StepStatus) {
    stepsRef.current = stepsRef.current.map((s) =>
      s.id === id ? { ...s, status } : s,
    );
  }

  function advanceStep(id: Step["id"], pct: number, message: string) {
    setStep(id, "done");
    setProgressPct((prev) => Math.max(prev, pct));
    statusMsgRef.current = message;
  }

  function fail(step: FailureKind, message: string) {
    setFailedStep(step);
    setErrorMsg(message);
    setupRunningRef.current = false;
    setSetupRunning(false);
    if (step !== "timeout") setStep(step, "error");
    if (globalTimeoutRef.current) clearInterval(globalTimeoutRef.current);
    addLog(step, message, "error");
  }

  async function waitUntil(predicate: () => boolean, runId: number): Promise<boolean> {
    while (!predicate()) {
      if (runId !== flowRunIdRef.current) return false;
      await sleep(200);
    }
    return runId === flowRunIdRef.current;
  }

  function markActivity() {
    lastActivityAtRef.current = Date.now();
  }

  function armTimeout(runId: number) {
    if (globalTimeoutRef.current) clearInterval(globalTimeoutRef.current);
    markActivity();
    globalTimeoutRef.current = setInterval(() => {
      const inactiveMs = Date.now() - lastActivityAtRef.current;
      if (
        runId === flowRunIdRef.current &&
        setupRunningRef.current &&
        inactiveMs >= 12 * 60 * 1000
      ) {
        fail("timeout", "初始化超时，你可以重试、跳过进入受限模式或退出应用。");
      }
    }, 30 * 1000);
  }

  async function finishStartup() {
    if (readyEmittedRef.current) return;
    if (globalTimeoutRef.current) clearInterval(globalTimeoutRef.current);
    // 品牌动画保底 2.0s + loading 最少 0.6s（真实数据再快也不跳走）
    const remaining = CINEMATIC_MS + 600 - (Date.now() - startTimeRef.current);
    if (remaining > 0) await sleep(remaining);
    if (readyEmittedRef.current) return;
    setupRunningRef.current = false;
    setSetupRunning(false);
    setProgressPct(100);
    // 等待静默鉴权收尾（最长 3s，防网络卡死堵住启动）
    await Promise.race([authReadyRef.current, sleep(3000)]);
    // 软门槛（2026-09-22 拍板）：未登录不挡启动，直接进主界面；登录/注册单源收敛到 /welcome 欢迎页
    void beginTransition();
  }

  /** 转场动画：整屏放大淡出 480ms → 通知主界面挂载（无需按钮的自动路径也走这里） */
  async function beginTransition() {
    if (readyEmittedRef.current) return;
    readyEmittedRef.current = true;
    splashDoneOnce = true; // 完成过一次即永不再播
    setPhase("leaving");
    await sleep(480);
    onReady();
  }


  async function startService(runId: number): Promise<boolean> {
    setStep("service", "active");
    setProgressPct((prev) => Math.max(prev, 90));
    statusMsgRef.current = "正在启动排版服务...";
    addLog("service", "正在启动 Python 排版服务...", "progress");
    try {
      await invoke("restart_service", { name: "python" });
      if (runId !== flowRunIdRef.current) return false;
      advanceStep("service", 100, "服务已就绪");
      addLog("service", "Python 服务已启动", "done");
      await finishStartup();
      return true;
    } catch (error) {
      if (runId === flowRunIdRef.current) fail("service", String(error || "服务启动失败"));
      return false;
    }
  }

  async function runSetupFlow(startAt: "all" | "libreoffice" | "service" = "all") {
    const runId = ++flowRunIdRef.current;
    setupRunningRef.current = true;
    setSetupRunning(true);
    setFailedStep(null);
    setErrorMsg("");
    armTimeout(runId);

    if (startAt === "all") {
      setProgressPct(0);
      stepsRef.current = stepsRef.current.map((s) => ({
        ...s,
        status: "pending" as StepStatus,
      }));
      pythonDoneRef.current = pythonSuccessRef.current = false;
      venvDoneRef.current = venvSuccessRef.current = false;
      loDoneRef.current = loSuccessRef.current = false;
      setStep("python", "active");
      statusMsgRef.current = "正在检查 Python 运行环境...";
      addLog("system", "开始检查运行环境", "info");

      invoke("ensure_python", { jobId: runId }).catch((error) => {
        pythonDoneRef.current = venvDoneRef.current = true;
        pythonSuccessRef.current = venvSuccessRef.current = false;
        if (runId === flowRunIdRef.current) fail("python", String(error || "无法启动环境安装任务"));
      });

      if (!(await waitUntil(() => pythonDoneRef.current, runId)) || !pythonSuccessRef.current) return;
      if (!(await waitUntil(() => venvDoneRef.current, runId)) || !venvSuccessRef.current) return;
    } else {
      setStep("python", "done");
      setStep("venv", "done");
    }

    if (startAt !== "service") {
      loDoneRef.current = loSuccessRef.current = false;
      setStep("libreoffice", "active");
      setStep("service", "pending");
      setProgressPct((prev) => Math.max(prev, 60));
      statusMsgRef.current = "正在初始化 LibreOffice...";

      invoke("ensure_libreoffice", { jobId: runId }).catch((error) => {
        loDoneRef.current = true;
        loSuccessRef.current = false;
        if (runId === flowRunIdRef.current) fail("libreoffice", String(error || "无法启动组件安装任务"));
      });

      if (!(await waitUntil(() => loDoneRef.current, runId)) || !loSuccessRef.current) return;
    }

    await startService(runId);
  }

  function retryFailedStep() {
    const failed = failedStep;
    if (!failed || setupRunning) return;
    if (failed === "libreoffice") void runSetupFlow("libreoffice");
    else if (failed === "service") void runSetupFlow("service");
    else void runSetupFlow("all");
  }

  async function skipAndEnter() {
    flowRunIdRef.current++;
    try {
      await invoke("cancel_setup");
    } catch (error) {
      addLog("system", String(error), "error");
    }
    if (failedStep && failedStep !== "timeout") setStep(failedStep, "skipped");
    addLog("system", "用户选择跳过，以受限模式进入", "error");
    setFailedStep(null);
    setErrorMsg("");
    await beginTransition();
  }

  async function exitApp() {
    try {
      await invoke("cancel_setup");
    } catch {
      /* ignore */
    }
    try {
      await invoke("exit_app");
    } catch (error) {
      addLog("system", String(error), "error");
    }
  }

  // 日志流自动滚底
  useEffect(() => {
    const el = logContainerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logEntries]);

  // ══ 挂载：监听 + 版本检查 + 启动流程 ══
  useEffect(() => {
    void (async () => {
      // 整个运行期只播一次：从 /welcome 返回 AppShell 重挂载时直接进主界面（不重播、不闪提示帧）
      if (splashDoneOnce) {
        readyEmittedRef.current = true;
        onReady();
        return;
      }
      addLog("system", "早睡 启动中...", "info");

      // 游戏式启动：动画期间并行静默鉴权（读令牌→getMe→refresh→membership）
      authReadyRef.current = useAuthStore.getState().init().catch(() => {});

      // cinematic(2s) 自动推进：先 transition（logo 放大失焦 0.65s）→ loading
            window.setTimeout(() => {
              setPhase((p) => (p === "cinematic" ? "transition" : p));
            }, CINEMATIC_MS);
            window.setTimeout(() => {
              setPhase((p) => (p === "transition" ? "loading" : p));
            }, CINEMATIC_MS + 700);

      try {
        const uProgress = await listen<Record<string, unknown>>("setup:progress", (payload) => {
          markActivity();
          const step = payload?.step;
          const phase = payload?.status;
          if (isSetupStep(step)) {
            setStep(step, phase === "done" ? "done" : "active");
            if (isSetupPhase(phase))
              setProgressPct((prev) => Math.max(prev, phaseProgress(step, phase)));
          }
          if (typeof payload?.message === "string") {
            statusMsgRef.current = payload.message;
            addLog(
              String(step || "system"),
              payload.message,
              phase === "done" ? "done" : "progress",
            );
          }
        });

        const uDownload = await listen<DownloadPayload>("setup:download-progress", (payload) => {
                  markActivity();
                  if (!payload?.step || payload.pct === undefined) return;
                  setProgressPct((prev) =>
                    Math.max(prev, mapDownloadProgress(payload.step!, payload.pct!)),
                  );
                  // 2026-09-19：进度改为单行（同 DOM 节点更新文本），不再逐条插入日志流——
                  // 旧实现每次进度事件 append 一行 + slice(-3) 滚动，视觉上一闪一闪。
                  const downloaded = formatBytes(payload.bytes || 0);
                  const total = formatBytes(payload.total || 0);
                  const speed = formatSpeed(payload.speed_kbps || 0);
                  if (payload.done) {
                    setDownloadLine(null);
                  } else {
                    setDownloadLine({
                      step: payload.step,
                      text: downloaded + " / " + total + " (" + payload.pct + "%, " + speed + ")",
                    });
                  }
                });

        const uPython = await listen<DonePayload>("setup:python-done", (payload) => {
          markActivity();
          pythonDoneRef.current = true;
          pythonSuccessRef.current = Boolean(payload?.success);
          if (pythonSuccessRef.current) {
            advanceStep("python", 30, "Python 运行时就绪");
            setStep("venv", "active");
            addLog("python", "Python 运行时就绪", "done");
          } else fail("python", payload?.error || "环境检查失败");
        });

        const uVenv = await listen<DonePayload>("setup:venv-done", (payload) => {
          markActivity();
          venvDoneRef.current = true;
          venvSuccessRef.current = Boolean(payload?.success);
          if (venvSuccessRef.current) {
            advanceStep("venv", 60, "排版引擎就绪");
            addLog("venv", "排版引擎依赖就绪", "done");
          } else fail("venv", payload?.error || "引擎加载失败");
        });

        const uLibreOffice = await listen<DonePayload>("setup:libreoffice-done", (payload) => {
          markActivity();
          loDoneRef.current = true;
          loSuccessRef.current = Boolean(payload?.success);
          if (loSuccessRef.current) {
            advanceStep("libreoffice", 85, "LibreOffice 已就绪");
            addLog(
              "libreoffice",
              payload?.path ? "已就绪: " + payload.path : "LibreOffice 已就绪",
              "done",
            );
          } else fail("libreoffice", payload?.error || "组件初始化失败");
        });

        unlistensRef.current = [uProgress, uDownload, uPython, uVenv, uLibreOffice];
      } catch (e) {
        console.warn("[Splash] Tauri event listeners unavailable (dev mode):", e);
      }

      try {
        setAppVersion(await getVersion().catch(() => "0.1.3-dev"));
        if (isTauri) {
          // 2026-11-09 用户实锤：网络异常时启动页卡在 0% 进不去。
          // 根因：这里 await 更新检查，而 Tauri updater 在「TCP 连得上但收不到响应」
          // 的链路上既不 resolve 也不 reject（Rust 侧已打 error 日志，JS Promise 仍挂着），
          // 启动流程被一个与启动无关的网络调用永久阻塞。
          // 修法：启动不依赖更新检查 —— 最多等 4 秒，超时继续（离线也能正常排版）。
          const updateProbe = checkAppUpdate()
            .then((update) => {
              if (update) {
                addLog("update", `发现新版本 ${update.version}`, "info");
                // 红点系统 v1：更新可用写入全局信号（设置齿轮 / 更新与日志 tab 亮点）
                useIndicatorsStore.getState().setUpdateVersion(update.version);
              } else {
                useIndicatorsStore.getState().setUpdateVersion(null);
              }
            })
            .catch((error) => addLog("update", `更新检查跳过: ${String(error)}`, "info"));
          await Promise.race([
            updateProbe,
            new Promise((resolve) => setTimeout(resolve, 4000)),
          ]);
        }
      } catch (e) {
        setAppVersion("0.1.3-dev");
        console.warn("[Splash] Version/update check unavailable:", e);
      }

      // ── Dev 模拟：无 Tauri 后端时模拟加载过程，方便 UI 调试 ──
      console.log("[Splash] isTauri:", isTauri);
      if (!isTauri) {
        console.log("[Splash] DEV mode — simulating startup");
        const simSteps: { step: SetupStep | "service"; text: string; pct: number; delay: number }[] = [
          { step: "python", text: "正在检查 Python 运行环境...", pct: 15, delay: 600 },
          { step: "python", text: "Python 3.11 已检测", pct: 30, delay: 500 },
          { step: "venv", text: "正在同步排版引擎依赖...", pct: 45, delay: 700 },
          { step: "venv", text: "排版引擎依赖就绪", pct: 60, delay: 400 },
          { step: "libreoffice", text: "正在初始化 LibreOffice...", pct: 75, delay: 800 },
          { step: "libreoffice", text: "LibreOffice 已就绪", pct: 85, delay: 400 },
          { step: "service", text: "正在启动 Python 排版服务...", pct: 95, delay: 600 },
          { step: "service", text: "Python 服务已启动", pct: 100, delay: 300 },
        ];
        for (const s of simSteps) {
          await sleep(s.delay);
          addLog(s.step, s.text, s.step === "service" ? "done" : "progress");
          setProgressPct((prev) => Math.max(prev, s.pct));
          statusMsgRef.current = s.text;
          // 源文件三元退化（pct>=60 与 else 同为 active），等价简写
          setStep(s.step, s.pct >= 100 ? "done" : "active");
        }
        await sleep(600);
        await finishStartup();
        return;
      }

      void runSetupFlow("all");
    })();

    return () => {
      flowRunIdRef.current++;
      if (isTauri) {
        invoke("cancel_setup").catch(() => {
          /* 浏览器 dev：无 Tauri 后端 */
        });
      }
      if (globalTimeoutRef.current) clearInterval(globalTimeoutRef.current);
      unlistensRef.current.forEach((unlisten) => unlisten());
    };
  }, []);

  return (
    <div className={`splash ${phase} hero-in`}>
      <style dangerouslySetInnerHTML={{ __html: SPLASH_CSS }} />
      {/* 夜色背景 + Z 位柔光（2026-09-17 重设计：删星群/流星/辉光） */}
      <div className="backdrop" aria-hidden="true"></div>

      {/* 品牌：cinematic = 纯 logo 大字标（装配+流光+脉冲）；gate = 组合小标；loading = 不显示 */}
            <div className="brand">
                          <div className="hero-wrap" style={{
                                                      opacity: phase === "transition" || phase === "loading" ? 0 : 1,
                                                      transition: "opacity 0.45s ease",
                                                    }}>
                                    <BrandWordmarkEN width={300} className="wordmark-hero" />
                                  </div>
              <div className="mascot">
                <BrandMarkZ size={128} className="mascot-img" />
              </div>
              <div className="wordmark">
                <BrandWordmarkCN height={53} className="wordmark-title" />
                <BrandWordmarkEN width={121} className="wordmark-sub" />
              </div>
            </div>


      {/* Loading 阶段日志流 + 进度条（真实事件驱动）；gate/leaving 不渲染——
                否则点「进入主页」转场时“LIBREOFFICE 已就绪 / 100%”的加载内容裸露在屏上 */}
            {(phase === "transition" || phase === "loading") && (
              <div className="ui-overlay">
                <div className="log-stream" ref={logContainerRef}>
                  {downloadLine && (
                    <div className="stream-line download">
                      <span className="stream-module">{downloadLine.step}</span>
                      <span className="stream-text">{downloadLine.text}</span>
                    </div>
                  )}
                  {logEntries.slice(-3).map((entry) => (
                    <div
                      key={entry.id ?? `${entry.time}-${entry.step}-${entry.text}`}
                      className={`stream-line ${entry.kind}`}
                    >
                      <span className="stream-module">{entry.step}</span>
                      <span className="stream-text">{entry.text}</span>
                    </div>
                  ))}
                </div>

                <div className="fluid-progress-container">
                  <div className="fluid-bar" style={{ width: progressPct + "%" }}>
                    <div className="glow-dot"></div>
                  </div>
                </div>

                <div className="progress-label">{progressPct}%</div>

                {/* Error card */}
                {failedStep && (
                  <div className="failure-card">
                    <div className="failure-text">{errorMsg}</div>
                    <div className="failure-buttons">
                      <button className="btn sm primary" disabled={setupRunning} onClick={retryFailedStep}>
                        重试
                      </button>
                      <button className="btn sm secondary" onClick={() => void skipAndEnter()}>
                        跳过并进入
                      </button>
                      <button className="btn sm danger" onClick={() => void exitApp()}>
                        退出应用
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

      <div className="version">早睡 (EarlyZ) v{appVersion || "—"}</div>
    </div>
  );
}

// ════ 样式（2026-09-17 重设计：删星群/流星/辉光/月光金 → 固定品牌夜色 #0E1421 + 品牌红 #FB0F43）════
const SPLASH_CSS = `
/* 早睡 (EarlyZ) 启动画面 — 固定品牌夜色（不随主主题切换） */

.splash {
  position: fixed; inset: 0; z-index: 10000;
  display: flex; align-items: center; justify-content: center;
  background: #0E1421;
  font-family: 'Public Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
  -webkit-font-smoothing: antialiased;
  user-select: none;
  overflow: hidden;
}

/* ── 背景：夜色 + Z 位后的柔和红光 ── */
.backdrop {
  position: absolute; inset: 0;
  background: #0E1421;
}
.backdrop::after {
  content: ''; position: absolute; left: 50%; top: 42%;
  width: min(620px, 82vw); height: min(470px, 62vh);
  transform: translate(-50%, -50%);
  background: radial-gradient(ellipse at center, rgba(251, 15, 67, 0.20) 0%, transparent 65%);
  filter: blur(34px);
  opacity: 0;
  animation: glowIn 0.9s cubic-bezier(0.22, 1, 0.36, 1) 0.18s forwards;
}
@keyframes glowIn { to { opacity: 1; } }

/* ── 品牌区：cinematic=纯 logo 大字标；gate=Z+早睡+EARLYZ 组合；loading=无品牌 ── */
.brand {
  position: absolute; left: 50%; top: 44%;
  transform: translate(-50%, -50%);
  display: flex; flex-direction: row; align-items: center;
  transition: opacity 0.4s ease,
    top 0.7s cubic-bezier(0.22, 1, 0.36, 1),
    transform 0.7s cubic-bezier(0.22, 1, 0.36, 1);
}

/* ── 开场：大字标 EARLYZ 字母动画（登录卡同款 enIn 逐字装配，无扫光）
   2026-09-19 用户拍板：字母 logo 动画放到启动页——不带 Z/早睡组合、不带扫光 */
.hero-wrap { display: none; }
.wordmark-hero { display: block; width: 300px; height: auto; color: #FB0F43; }
.splash.cinematic .hero-wrap { display: block; }
.splash.transition .hero-wrap,
.splash.loading .hero-wrap { display: block; }   /* 转场期间保持可见（淡出由 inline opacity 驱动） */
.hero-in .hero-wrap {
  animation: heroIn 0.8s cubic-bezier(0.22, 1.8, 0.36, 1) 0.1s both;
}
@keyframes heroIn {
  0% { opacity: 0; transform: scale(0.55) translateY(60px) rotate(-3deg); }
  100% { opacity: 1; transform: scale(1) translateY(0) rotate(0deg); }
}
.splash.cinematic .mascot,
.splash.cinematic .wordmark,
.splash.transition .mascot,
.splash.transition .wordmark { display: none; }
.splash.leaving .mascot,
.splash.leaving .wordmark { display: none; }   /* leaving 仅淡出 hero（避免小标闪现） */
.wordmark-hero .en-char {
  transform-box: fill-box; transform-origin: center;
  opacity: 0;
  animation-duration: 0.32s;
  animation-timing-function: cubic-bezier(0.22, 1, 0.36, 1);
  animation-fill-mode: forwards;
}
.wordmark-hero .en-char:nth-child(1) { animation-name: enInA; animation-delay: 0.42s; }
.wordmark-hero .en-char:nth-child(2) { animation-name: enInB; animation-delay: 0.49s; }
.wordmark-hero .en-char:nth-child(3) { animation-name: enInC; animation-delay: 0.56s; }
.wordmark-hero .en-char:nth-child(4) { animation-name: enInD; animation-delay: 0.63s; }
.wordmark-hero .en-char:nth-child(5) { animation-name: enInE; animation-delay: 0.70s; }
.wordmark-hero .en-char:nth-child(6) { animation-name: enInF; animation-delay: 0.77s; }
.wordmark-hero .en-char:nth-child(7) { animation-name: enInG; animation-delay: 0.84s; }
.wordmark-hero .en-char:nth-child(8) { animation-name: enInH; animation-delay: 0.91s; }
/* 转场由 JS inline style + transition 驱动（见 hero-wrap style prop）——
   animation 方案在 WebView2 类切换时不可靠（2026-09-19 实测用户环境不触发） */
.splash.loading .mascot,
.splash.loading .wordmark { display: none; }
/* brand 不整体隐藏——hero-wrap 的 heroOut 动画负责淡出 */

.mascot {
  position: relative; width: 112px; height: 112px; flex-shrink: 0;
  color: #FB0F43;               /* Z 标记：logo 主红 */
  opacity: 0;
  transform-box: fill-box; transform-origin: center;
  animation: mascotIn 0.45s cubic-bezier(0.22, 1, 0.36, 1) 0.16s forwards;
}
.mascot-img { width: 100%; height: 100%; display: block; }
@keyframes mascotIn {
  0% { opacity: 0; transform: translateY(38px) scale(0.9) rotate(-7deg); }
  100% { opacity: 1; transform: translateY(0) scale(1) rotate(0deg); }
}

.wordmark {
  display: flex; flex-direction: column; justify-content: center;
  margin-left: 22px; white-space: nowrap;
}
.wordmark-title {
  display: block; height: 46px; width: auto; color: #FB0F43;
  opacity: 0;
  animation: titleIn 0.4s cubic-bezier(0.22, 1, 0.36, 1) 0.3s forwards;
}
@keyframes titleIn {
  0% { opacity: 0; transform: translateX(-26px); }
  100% { opacity: 1; transform: translateX(0); }
}
/* EARLYZ 官方字标：断笔装配式入场（8 块各带方向/微旋转，交错拼合） */
.wordmark-sub {
  display: block; margin-top: 6px; width: 118px; height: auto; color: #FB0F43;
}
.wordmark-sub .en-char {
  transform-box: fill-box; transform-origin: center;
  opacity: 0;
  animation-duration: 0.32s;
  animation-timing-function: cubic-bezier(0.22, 1, 0.36, 1);
  animation-fill-mode: forwards;
}
.wordmark-sub .en-char:nth-child(1) { animation-name: enInA; animation-delay: 0.42s; }
.wordmark-sub .en-char:nth-child(2) { animation-name: enInB; animation-delay: 0.49s; }
.wordmark-sub .en-char:nth-child(3) { animation-name: enInC; animation-delay: 0.56s; }
.wordmark-sub .en-char:nth-child(4) { animation-name: enInD; animation-delay: 0.63s; }
.wordmark-sub .en-char:nth-child(5) { animation-name: enInE; animation-delay: 0.70s; }
.wordmark-sub .en-char:nth-child(6) { animation-name: enInF; animation-delay: 0.77s; }
.wordmark-sub .en-char:nth-child(7) { animation-name: enInG; animation-delay: 0.84s; }
.wordmark-sub .en-char:nth-child(8) { animation-name: enInH; animation-delay: 0.91s; }
@keyframes enInA {   /* E 顶横：左上滑入 */
  0% { opacity: 0; transform: translate(-26px, -10px) rotate(-4deg); }
  100% { opacity: 1; transform: translate(0, 0) rotate(0deg); }
}
@keyframes enInB {   /* E 主体：左下滑入 */
  0% { opacity: 0; transform: translate(-20px, 14px); }
  100% { opacity: 1; transform: translate(0, 0); }
}
@keyframes enInC {   /* A：右下升入 */
  0% { opacity: 0; transform: translate(22px, 18px) rotate(5deg); }
  100% { opacity: 1; transform: translate(0, 0) rotate(0deg); }
}
@keyframes enInD {   /* R：左上斜入 */
  0% { opacity: 0; transform: translate(-18px, -8px) rotate(-3deg); }
  100% { opacity: 1; transform: translate(0, 0) rotate(0deg); }
}
@keyframes enInE {   /* L：自下沉入 */
  0% { opacity: 0; transform: translate(0, 24px); }
  100% { opacity: 1; transform: translate(0, 0); }
}
@keyframes enInF {   /* Y：右上斜落 */
  0% { opacity: 0; transform: translate(20px, -10px) rotate(3deg); }
  100% { opacity: 1; transform: translate(0, 0) rotate(0deg); }
}
@keyframes enInG {   /* Z 大块：自下沉入 */
  0% { opacity: 0; transform: translate(0, 22px) rotate(-2deg); }
  100% { opacity: 1; transform: translate(0, 0) rotate(0deg); }
}
@keyframes enInH {   /* Z 底横：右侧合拢（点睛） */
  0% { opacity: 0; transform: translate(28px, 0); }
  100% { opacity: 1; transform: translate(0, 0); }
}

/* loading：brand 让位已废除（2026-09-19 v2 拍板禁止上推）——
   转场由 heroOut 放大淡出 + ui-overlay 交叉淡入完成 */
.splash.gate .brand {
  top: min(22%, calc(50% - 228px));
  transform: translate(-50%, -50%) scale(0.5);
}

/* ── 资源加载区：与品牌让位动作叠加，交叉淡入不生硬 ── */
.ui-overlay {
  position: absolute; bottom: 20%; left: 50%;
  transform: translateX(-50%);
  width: 380px; text-align: center;
  transition: opacity 0.55s cubic-bezier(0.22, 1, 0.36, 1),
    transform 0.55s cubic-bezier(0.22, 1, 0.36, 1);
}
.splash.cinematic .ui-overlay {
  opacity: 0; transform: translateX(-50%) translateY(22px);
  pointer-events: none;
}
/* 转场：JS 驱动 hero-wrap inline style（opacity/scale/blur + transition 0.65s），
   loading 界面交叉淡入 */
.splash.transition .ui-overlay,
.splash.loading .ui-overlay {
  opacity: 1; transform: translateX(-50%) translateY(0);
  transition-delay: 0.12s;
}
.splash.gate .ui-overlay {
  opacity: 0; transform: translateX(-50%) translateY(-16px);
  pointer-events: none; transition-delay: 0s;
}

/* 日志流 */
.log-stream {
  height: 56px; margin-bottom: 12px;
  display: flex; flex-direction: column; justify-content: flex-end;
  gap: 4px; overflow: hidden;
}
.stream-line {
  font-size: 11px; color: #8B93A7;
  display: flex; gap: 8px; padding: 1px 0;
  animation: slideInUp 0.45s cubic-bezier(0.22, 1, 0.36, 1) forwards;
}
.stream-line.done { color: #4FE0A0; }
.stream-line.error { color: #FF7A85; }
.stream-line.progress { color: #C3CAD9; }
.stream-module {
  font-weight: 600; min-width: 65px; text-align: right;
  opacity: 0.75; font-size: 10px; text-transform: uppercase; letter-spacing: 0.05em;
}
.stream-text { flex: 1; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@keyframes slideInUp {
  0% { opacity: 0; transform: translateY(8px); }
  100% { opacity: 1; transform: translateY(0); }
}

/* 进度条：品牌红 */
.fluid-progress-container {
  width: 100%; height: 6px;
  background: rgba(255, 255, 255, 0.09);
  border: 1px solid rgba(255, 255, 255, 0.05);
  border-radius: 999px; overflow: hidden; position: relative;
}
.fluid-bar {
  height: 100%;
  background: linear-gradient(90deg, #FB0F43, #FF5C7A);
  border-radius: 999px;
  transition: width 0.6s linear;
  position: relative;
  box-shadow: 0 0 10px rgba(251, 15, 67, 0.55);
}
.glow-dot {
  position: absolute; right: 0; top: 50%; transform: translateY(-50%);
  width: 16px; height: 16px; background: #FF5C7A; filter: blur(6px);
  border-radius: 50%;
}
.progress-label {
  margin-top: 6px;
  font-size: 10px; color: #C3CAD9;
  font-weight: 600; letter-spacing: 0.1em;
}

/* ── 失败卡 ── */
.failure-card {
  margin-top: 16px; padding: 12px 16px;
  border: 1px solid rgba(255, 122, 133, 0.35);
  border-radius: 8px;
  background: rgba(147, 0, 10, 0.28);
  text-align: left;
}
.failure-text {
  color: #FF7A85; font-size: 12px; line-height: 1.5;
  margin-bottom: 10px; word-break: break-word;
}
.failure-buttons { display: flex; gap: 8px; }
.failure-buttons .btn { flex: 1; }

/* 全局按钮体系（自 earlyz-theme.css .btn 体系平移，供 failure-card 使用） */
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 39px; padding: 0 15px; border: 0; border-radius: 10px;
  background: var(--dm-surface-2); box-shadow: var(--dm-ring);
  color: var(--dm-tx-2); font: inherit; font-weight: 550; cursor: pointer;
  transition: transform .16s linear, background .16s linear, box-shadow .16s linear, filter .16s linear;
}
.btn:hover:not(:disabled) { background: var(--dm-surface-3); transform: translateY(-1px); }
.btn:active:not(:disabled) { transform: translateY(0); }
.btn.primary { background: var(--primary-container); color: var(--on-primary-container); box-shadow: 0 10px 24px var(--brand-accent-line); }
.btn.primary:hover:not(:disabled) { filter: brightness(1.04); }
.btn.secondary { background: var(--surface-hover); box-shadow: var(--dm-ring); }
.btn.ghost { background: transparent; box-shadow: none; }
.btn.ghost:hover:not(:disabled) { background: var(--surface-hover); }
.btn.danger { background: var(--danger-soft); color: var(--dm-danger); box-shadow: none; }
.btn.block { width: 100%; }
.btn.sm { min-height: 31px; padding: 0 13px; border-radius: 8px; font-size: 12.5px; }
.btn.lg { min-height: 47px; padding: 0 22px; border-radius: 12px; font-size: 15px; }
.btn:disabled { opacity: .55; cursor: default; transform: none; }

/* ── 版本 ── */
.version {
  position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
  font-size: 11px; color: #8B93A7; opacity: 0.75;
  letter-spacing: 0.05em;
}

@media (prefers-reduced-motion: reduce) {
  .backdrop::after, .brand, .mascot, .wordmark, .stream-line {
    animation-duration: 0.001s !important;
    animation-delay: 0s !important;
    animation-iteration-count: 1 !important;
  }
}

/* ── leaving：柔化淡出（原整屏放大转场已删） ── */
.splash.leaving {
  animation: splashLeave 0.45s ease-in-out forwards;
  pointer-events: none;
}
@keyframes splashLeave {
  0% { opacity: 1; transform: scale(1); }
  100% { opacity: 0; transform: scale(1.02); }
}
.splash.leaving .brand { animation: brandFade 0.45s ease-in-out forwards; }
@keyframes brandFade {
  0% { opacity: 1; }
  100% { opacity: 0; transform: translate(-50%, -50%) scale(1.06); }
}

/* ════ 确认进入（gate）：登录 / 注册 ──── */
`;
