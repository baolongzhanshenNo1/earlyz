// Chat 主视图（React 版）：1:1 平移 ChatView.vue 的完整业务逻辑
// 装配 5 个 UI 子组件（chat-contracts.ts 契约）：ChatMessage/ChatInput/ModelPicker/PreviewView/DragDropUpload
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@/lib/tauri";
import { useT } from "@/lib/i18n";
import { notify } from "@/lib/notify";
import { useIsMember, useIsLoggedIn, useIsByok, useDaysRemaining, useAuthStore } from "@/stores/auth";
import { useEnvStore, selectEnvHealthy } from "@/stores/env";
import {
  useSessionStore,
  onMessageAdded,
  updateTraceProgress,
  pushTraceEvent,
  finishTraceStats,
  type ChatMessageItem,
  ensureConversationTitle,
} from "@/stores/session";
import { useIndicatorsStore } from "@/stores/indicators";
import { IndicatorDot } from "@/components/ui/indicator-dot";
import {
  getFreeUsage,
  getAuthToken,
  listPacks,
  getLlmConfig,
  checkScanModels,
  saveUserPack,
  deleteUserPack,
  detectReport,
  probeRole,
  listTemplates,
  runAgentStream,
  fetchTaskState,
  fetchLlmStats,
  getEngineMode,
  type PackInfo,
  type TemplateInfo,
  type RoleProbeResult,
} from "@/lib/api";
import ChatMessage from "@/components/ChatMessage";
import TextShimmer from "@/components/TextShimmer";
import ChatInput from "@/components/ChatInput";
import { MascotFace } from "@/components/MascotFace";
import { MASCOT_LABELS, MASCOT_DONE_LABEL } from "@/lib/mascot";
import TaskStatsBar from "@/components/TaskStatsBar";
import { buildTaskStats, pickRestoredStats } from "@/lib/task-stats";
import { deferredStatsRefresh } from "@/lib/task-stats-refresh";
import {
  clearPendingTask,
  isReviewReady,
  rememberPendingTask,
  takePendingTask,
  wakeMessage,
} from "@/lib/task-state";
import { displayProductName } from "@/lib/display-name";
import ModelPicker, { normalizeEffort } from "@/components/ModelPicker";
import PreviewView, { type PreviewDocState } from "@/components/PreviewView";
import DragDropUpload from "@/components/DragDropUpload";
import PromptRail, { type RailItem } from "@/components/PromptRail";
import AskQuestionCard, { parseRecommendedLabel, type AskAnswer } from "@/components/AskQuestionCard";
import type { AgentQuestion } from "@/lib/api";
import { useShallow } from "zustand/react/shallow";

const GENERIC_TEMPLATE = "通用模板";
const MSG_PAGE = 30;
const TEMPLATE_TOOLS: Record<string, string> = {
  // 模板 → 工具名映射（add_format_record 用）；与 Vue 版一致
  "论文": "thesis",
  "公文": "gov_doc",
  "合同": "contract",
};



/** LaTeX 工程入口判定（前端只影响门禁与文案；真正分流以服务端 is_latex_source 为准） */
function isLatexName(name: string): boolean {
  return /\.(zip|tex)$/i.test(name);
}
function isLatexPath(p: string): boolean {
  if (isLatexName(p)) return true;
  const base = p.split(/[\\/]/).filter(Boolean).pop() || "";
  return !/\.[A-Za-z0-9]{2,5}$/.test(base); // 无扩展名 = 工程文件夹指针
}



/** 文件名「模板」语义（2026-10-10 上传重设计）：自动识别模板文件的名称特征。
    词表扩充（发送时判定方案）：覆盖「xx格式要求 / 样式要求 / 样张」等常见命名；
    文件名仅作支持信号——判不准的场景由发送时综合判定（探测+话语）兜底。 */
function looksLikeTemplateName(name: string): boolean {
  // 「样例」单独出现太宽（"P3验收样例_原始论文.docx" 是正文文档，不是模板，
  // 2026-10-22 实测：它被误判成模板并占掉模板位，同拖的模板反被丢弃只剩一个文件）。
  // 只在「论文/排版/格式/样式/字体/封面 + 样例」这种明确的模板语义下才算命中。
  return /模板|template|templet|规范|格式要求|排版要求|样式要求|格式说明|格式规范|样张|(?:论文|排版|格式|样式|字体|封面)样例|撰写要求|书写要求|论文格式/i.test(
    name.replace(/\.[A-Za-z0-9]+$/, ""),
  );
}

/** 角色确认条样式（上传重设计） */
const roleConfirmCss = `
.role-confirm-bar {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin: 0 16px 8px; padding: 8px 12px;
  background: var(--surface-low); border: 1px solid var(--brand-accent-line);
  border-radius: 10px; font-size: 12.5px; color: var(--text);
}
.rcb-text { flex: 1; min-width: 200px; line-height: 1.5; }
.rcb-btn {
  border: 1px solid var(--brand-accent-line); background: var(--brand-accent-soft);
  color: var(--brand-accent); border-radius: 6px; padding: 4px 10px;
  font-size: 12px; cursor: pointer; font-family: inherit; white-space: nowrap;
  transition: all var(--transition-fast);
}
.rcb-btn:hover { background: var(--brand-accent); color: var(--text-on-brand); }
.rcb-cancel { background: none; border-color: transparent; color: var(--text-muted); }
.rcb-btn.rcb-quiet { background: none; border-color: var(--border-subtle, var(--border)); color: var(--text-muted); }
.rcb-btn.rcb-quiet:hover { background: var(--surface-hover); color: var(--text); }
`;

export default function ChatView() {
  const { t } = useT();
  const isMember = useIsMember();
  const isLoggedIn = useIsLoggedIn();
  const isByok = useIsByok();
  // 本地引擎免费不计次：顶栏不再显示云端「免费额度 / 开通会员」胶囊（EZI-0081）
  const engineModeUi = localStorage.getItem("engine_mode") || "local";
  const daysRemaining = useDaysRemaining();
  const st = useSessionStore(
    useShallow((s) => ({
      chatMessages: s.chatMessages,
      chatFilePath: s.chatFilePath,
      chatTemplate: s.chatTemplate,
      chatIsSending: s.chatIsSending,
      chatStreamingText: s.chatStreamingText,
      chatStreamingStatus: s.chatStreamingStatus,
      chatStreamError: s.chatStreamError,
      chatAbortStream: s.chatAbortStream,
      chatTaskGeneration: s.chatTaskGeneration,
      chatTaskConvId: s.chatTaskConvId,
      activeConversationId: s.activeConversationId,
      conversationLoading: s.conversationLoading,
      traceEvents: s.traceEvents,
      traceStats: s.traceStats,
      traceProgress: s.traceProgress,
    })),
  );
  void st;

  // ── 本地 UI 瞬态 state ──
  const [inputText, setInputText] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  // 文字识别组件状态（图片附件上显示；显式触发、非阻塞）
  const [ocrState, setOcrState] = useState<
    { status: "idle" | "preparing" | "ready" | "failed"; pct?: number }
  >({ status: "idle" });
  const [selectedSpecFile, setSelectedSpecFile] = useState<File | null>(null);
  // 检测报告（2026-10-07）：独立第三槽——报告永不占模板位（事故：报告被当模板整篇改乱）
  const [selectedReportFile, setSelectedReportFile] = useState<File | null>(null);
  const [selectedSpecPack, setSelectedSpecPack] = useState("");
  const [availablePacks, setAvailablePacks] = useState<PackInfo[]>([]);
  const [yamlTemplates, setYamlTemplates] = useState<TemplateInfo[]>([]);
  const [selectedYamlTemplate, setSelectedYamlTemplate] = useState(GENERIC_TEMPLATE);
  const [showPlusMenu, setShowPlusMenu] = useState(false);
  const [previewView, setPreviewView] = useState(false);
  const [previewDirty, setPreviewDirty] = useState(false);
  const [freeRemaining, setFreeRemaining] = useState<number | null>(null);
  const [convModel, setConvModel] = useState("");
  const [convEffort, setConvEffort] = useState("");
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [dragDepth, setDragDepth] = useState(0);
  // LaTeX 工程入口（2026-10-01）：本机文件夹（原生对话框）+ Agent 反问卡（dsh QuestionComposer 移植）
  const [selectedFolder, setSelectedFolder] = useState<string | null>(null);
  const [pendingQuestion, setPendingQuestion] = useState<(AgentQuestion & { seq: number }) | null>(null);
  const questionSeqRef = useRef(0);
  // 上传重设计（2026-10-10）：角色弱判定 + 发送前角色确认（歧义必问，绝不静默猜角色）
  const [specRoleWeak, setSpecRoleWeak] = useState(false);
  const [roleConfirm, setRoleConfirm] = useState(false);
  // 发送时综合判定（2026-10-10 方案）：确认条三态——weak 弱判定 / conflict 冲突 / single 单模板拦一次
  const [roleConfirmKind, setRoleConfirmKind] = useState<"weak" | "conflict" | "single">("weak");
  const roleConfirmedRef = useRef(false);
  // 角色探测缓存：docx 入槽即探（引擎 /api/roles/probe），发送时零延迟读取；fail-open=无信号
  const roleProbesRef = useRef(new Map<File, RoleProbeResult>());

  // ── refs ──
  const messagesContainerRef = useRef<HTMLDivElement | null>(null);
  const dragDepthRef = useRef(0);

  const messages = st.chatMessages;
  const currentFilePath = st.chatFilePath;
  const isSending = st.chatIsSending;
  const streamingText = st.chatStreamingText;
  const streamError = st.chatStreamError;
  const abortStreamRef = useRef<(() => void) | null>(null);
  // 2026-11-06（P1）：当前任务 id + 断线唤醒轮询（状态一律读后端 tasks 表）
  const currentTaskIdRef = useRef<string | null>(null);
  const wakePollRef = useRef<number | null>(null);
  // 同一条唤醒只处理一次（挂载检查与轮询可能并发命中同一 taskId）
  const wakeHandledRef = useRef<Set<string>>(new Set());
  const taskGenRef = useRef(0);

  // 任务归属视图（2026-10-08「切会话吞回复」修复）：运行中任务的流式气泡/状态行/
  // 完成行只在其所属会话渲染——切走不显示（任务照常运行），切回原样恢复。
  const taskOwnerView = isSending && st.chatTaskConvId === st.activeConversationId;
  const traceView =
    st.chatTaskConvId === null
      ? st.activeConversationId === null
      : st.chatTaskConvId === st.activeConversationId;

  // ══ 派生状态 ══
  const isEmpty = messages.length === 0 && !taskOwnerView;
  // 预览状态从消息历史派生（2026-09-23 持久化补全）：重启/切会话后仍显示
  // 当前排版结果——取最近一次排版结果。
  // 「改前」取本轮输入（2026-09-23 跨轮串档修复——老数据曾把上一轮产物当输入）：
  //   · 上传轮 = 文档链边界：指针须与附件名对得上才可信；对不上退回附件名，
  //     服务端按 <uid>_<文件名> 后缀匹配最新副本；
  //   · 续排轮（无附件）：取本条指针，缺失则沿同一文档链上溯最近产物。
  const previewDoc: PreviewDocState = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i]!;
      const r = m.result;
      if (m.role === "agent" && r && (r.file_path || r.filename)) {
        let before: string | null = null;
        for (let j = i - 1; j >= 0; j--) {
          const p = messages[j]!;
          if (p.role === "user") {
            const name = p.file?.name;
            const fp = p.filePath ?? null;
            if (name) {
              before = fp && fp.endsWith(name) ? fp : name;
            } else if (fp) {
              before = fp;
            }
            if (before) break;
            continue;
          }
          if (p.result?.file_path) {
            before = p.result.file_path;
            break;
          }
        }
        return {
          before,
          after: (r.file_path ?? r.filename ?? null) as string | null,
          planDetails: r.planDetails ?? [],
          changes: r.changes ?? [],
        };
      }
    }
    return { before: null, after: null, planDetails: [], changes: [] };
  }, [messages]);
  const lastResultMsgId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m?.role === "agent" && m.result?.success && m.result.filename) return m.id;
    }
    return null as string | null;
  }, [messages]);

  const displayMessages = useMemo(
    () => messages.slice(-MSG_PAGE),
    [messages],
  );

  /** 活动 Agent 任务状态（Claude Code 式单行状态） */
  const flowCurrent = useMemo(() => {
    const evs = st.traceEvents;
    if (!evs.length || !isSending) return null;
    const last = evs[evs.length - 1]!;
    const kind = (last.detail as { kind?: string } | undefined)?.kind === "think" ? "think" : "work";
    return { kind, text: last.text };
  }, [st.traceEvents, isSending]);

  const flowDone = useMemo(
    () => st.traceEvents.some((e) => e.type === "done"),
    [st.traceEvents],
  );

  // ══ 初始化 ══
  useEffect(() => {
    refreshFreeUsage();
    refreshPacks();
    loadYamlTemplates();
    // 恢复会话模型/推理档
    const convId = st.activeConversationId;
    if (convId) {
      setConvModel(localStorage.getItem(`earlyz-conv-${convId}-model`) ?? "");
      // 旧版存过 medium（服务端已不支持）→ 归位 high，避免滑块停在空档位
      setConvEffort(normalizeEffort(localStorage.getItem(`earlyz-conv-${convId}-effort`)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 挂载/切会话：有断线未取回的任务就同步一次（状态一律读后端 tasks 表，不猜文案）
  useEffect(() => {
    const convId = st.activeConversationId;
    const tid = takePendingTask(convId);
    if (!tid) return;
    void syncTaskState(convId, tid).then((state) => {
      if (state === "pending") startWakePoll(convId, tid);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [st.activeConversationId]);

  useEffect(() => () => stopWakePoll(), []);

  async function refreshFreeUsage() {
    const s = useSessionStore.getState();
    if (s.chatIsSending) return;
    if (isMember) {
      setFreeRemaining(null);
      return;
    }
    try {
      const fu = await getFreeUsage();
      setFreeRemaining(fu.remaining);
    } catch {
      setFreeRemaining(null);
    }
  }

  /** 内置模板（Template Pack）列表 */
  async function refreshPacks() {
    try {
      const packs = await listPacks();
      setAvailablePacks(packs.filter((p) => !p.broken));
    } catch {
      setAvailablePacks([]);
    }
  }

  async function loadYamlTemplates() {
    try {
      const tpls = await listTemplates();
      setYamlTemplates(Array.isArray(tpls) ? tpls : []);
    } catch {
      setYamlTemplates([]);
    }
  }

  const effectiveTemplate = useCallback(
    () =>
      selectedYamlTemplate === GENERIC_TEMPLATE
        ? ""
        : selectedYamlTemplate,
    [selectedYamlTemplate],
  );

  function selectTemplate(file: string) {
    setSelectedYamlTemplate(file);
    setShowPlusMenu(false);
  }

  const systemPacks = useMemo(
    () => availablePacks.filter((p) => p.trust === "system"),
    [availablePacks],
  );
  const userPacks = useMemo(
    () => availablePacks.filter((p) => p.trust === "user"),
    [availablePacks],
  );
  void systemPacks;
  void userPacks; // 子任务接入后由 ChatInput 消费

  function pickPack(id: string) {
    setSelectedSpecPack(id);
    if (id) setSelectedSpecFile(null);
  }

  async function removeUserPack(packId: string) {
    try {
      await deleteUserPack(packId);
      await refreshPacks();
      if (selectedSpecPack === packId) setSelectedSpecPack("");
    } catch (e) {
      notify("error", String((e as Error)?.message ?? "删除模板失败"));
    }
  }

  function generateId(): string {
    return Math.random().toString(36).slice(2) + Date.now().toString(36);
  }

  function formatFileSize(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} K`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  }

  // ══ 发送主流程（1:1 平移 handleSend） ══
  async function handleSend() {
    // 角色判定门（2026-10-10 发送时综合判定）：合并 内容探测 / 消息话语 / 弱判定 信号，
    // 拿不准先问一次，绝不静默按猜的角色排版；已确认或判定 ok → 直接发。
    if (!roleConfirmedRef.current && !isSending) {
      const verdict = resolveRoleVerdict();
      if (verdict !== "ok") {
        setRoleConfirmKind(verdict);
        setRoleConfirm(true);
        return;
      }
    }
    void runSend();
  }

  /** 问答卡提交：答案随下一轮 answers 回传，指针沿用本会话工程（不重新上传） */
  function sendAnswer(key: string, answer: AskAnswer) {
    const qs = pendingQuestion?.questions ?? [];
    const display = answer.answers
      .map((a) => {
        const q = qs.find((x) => x.id === a.id);
        const head = q?.header || q?.question || a.id;
        const picked = a.custom || a.selected.map((l) => parseRecommendedLabel(l).label).join("、");
        return `${head}：${picked || "跳过"}`;
      })
      .join("\n");
    void runSend({ answers: { key, answers: answer.answers }, display });
  }

  async function runSend(
    override?: { answers: NonNullable<Parameters<typeof runAgentStream>[1]>["answers"]; display: string },
    attachOverride?: { file: File | null; spec: File | null; report: File | null },
  ) {
    const text = override ? override.display : inputText.trim();
    const folder = override ? null : selectedFolder;
    if ((!text && !selectedFile && !folder) || isSending) return;
    if (!selectedFile && !folder && !currentFilePath && selectedSpecPack) {
      appendAgentMessage("已选中「我的模板」。请先用左侧 + 上传要排版的文档，再发送。");
      return;
    }

    // 任务代际：以 store 为唯一权威——开始新任务/停止/新建重置时代数前进。
    // 切会话【不再】递增（2026-10-08「吞回复」修复）：运行中的任务跨会话存活，回调
    // 继续写入并按 chatTaskConvId 归属渲染/落库；旧回调在停止、新任务后不得写回。
    const taskGeneration = useSessionStore.getState().chatTaskGeneration + 1;
    useSessionStore.setState({ chatTaskGeneration: taskGeneration });
    taskGenRef.current = taskGeneration;
    // 任务归属会话：完成时按它落库、按它渲染。首条消息尚无会话时先记 null，
    // 落库链完成后补写真实 convId。
    let ownerConvId: number | null = useSessionStore.getState().activeConversationId;
    useSessionStore.setState({ chatTaskConvId: ownerConvId });
    const isCurrentTask = () => taskGenRef.current === taskGeneration && useSessionStore.getState().chatTaskGeneration === taskGeneration;
    const finishCurrentTask = () => {
      if (!isCurrentTask()) return;
      abortStreamRef.current = null;
      useSessionStore.setState({ chatAbortStream: null });
      setChatSending(false);
      setChatStreaming("", "");
    };

    // 新任务开始：清空上一任务的轨迹与统计（否则运行中的统计条会显示上一任务的完成数值）。
    useSessionStore.getState().resetTrace();
    setChatSending(true);
    setChatStreaming("", t("chat.thinking"));

    const file = attachOverride ? attachOverride.file : override ? null : selectedFile;
    const spec = attachOverride ? attachOverride.spec : override ? null : selectedSpecFile;
    const reportFile = attachOverride ? attachOverride.report : override ? null : selectedReportFile;
    if (!override) {
      setSelectedFile(null);
      setSelectedSpecFile(null);
      setSelectedReportFile(null);
      setSelectedFolder(null);
    }
    // 上传重设计（2026-10-10）：本轮已带明确角色 / 已发送 → 确认态归零
    roleConfirmedRef.current = false;
    setSpecRoleWeak(false);
    setRoleConfirm(false);
    setPendingQuestion(null);
    const template = st.chatTemplate;
    // LaTeX 工程轮：识别是确定性收件（不调模型、不占额度）→ 跳过额度与 Key 门禁，保留环境/登录门禁
    const latexRound = !!folder || (file ? isLatexName(file.name) : !!currentFilePath && isLatexPath(currentFilePath));
    const isImageAttachment = !!file
      && typeof (file as File).type === "string"
      && (file as File).type.startsWith("image/");
    const msgText = text
      || (latexRound
        ? t("chat.userLatexDefault")
        : isImageAttachment
          ? "请看这张图片"
          : `请对上传的文档进行${template}排版`);

    // ── 排版 gating ──
    // 图片附件不是「要排版的文档」：它是随消息一起发给模型的截图（提问/反馈）。
    // 按排版意图走会去调 compile_format，把 PNG 当 docx 解压 → 「File is not a zip file」
    // （2026-11-08 线上实测）。这里只影响前端门禁与默认话术，图片本身照常上传注入视觉。
    const isFormatIntent = !isImageAttachment && (!!file || !!currentFilePath || !!folder);
    if (isFormatIntent) {
      // 环境门禁（2026-09-20 用户拍板：环境坏了先报环境，不误导成登录问题）：
      // 组件损坏/服务不可达 → 直接引导去「设置 → 服务状态」，绝不先说「请先登录」
      const envHealthyBool = useEnvStore.getState().failed
        ? false
        : selectEnvHealthy(useEnvStore.getState());
      if (envHealthyBool === false) {
        const bad = useEnvStore.getState().failed
          ? "本地服务不可达"
          : useEnvStore
              .getState()
              .components.filter((c) => c.status !== "ok")
              .map((c) => c.label)
              .join("、");
        appendAgentMessage(
          `**排版环境异常**（${bad || "组件未就绪"}）：本地排版引擎组件未就绪（可尝试重启应用恢复）。\n\n请点击左下角「设置 → 服务状态」查看具体组件状态并重新检测。`,
        );
        finishCurrentTask();
        return;
      }
      // 引擎模式先定：本地引擎免登录、不计次；云端引擎才看登录与试用次数（EZI-0081）
      const em = localStorage.getItem("engine_mode") || "local";
      if (em === "cloud" && !isLoggedIn) {
        // 2026-10-09 用户报「明明登录着却提示请先登录」：应用重载/刚启动的瞬间，
        // 令牌已落盘但用户信息未就绪（init 在途）→ 误判未登录（12:36 真机）。
        // 有已存令牌时先尝试恢复一次登录态，仍失败才提示登录。
        const tok = await getAuthToken().catch(() => null);
        if (tok) {
          await useAuthStore.getState().init().catch(() => {});
        }
        const a = useAuthStore.getState();
        if (!a.token || !a.user) {
          appendAgentMessage("云端引擎需要先登录早睡账号。\n\n本地引擎用自己的 API Key，不需要登录也不计次——可在「设置 → 模型设置」切到本地引擎。\n\n新账号注册即送 3 次云端排版试用。");
          finishCurrentTask();
          return;
        }
      }
      if (em === "cloud" && !isMember && !latexRound) {
        try {
          const fu = await getFreeUsage();
          if (!isCurrentTask()) return;
          if (fu.remaining <= 0) {
            appendAgentMessage("云端排版试用次数（3 次）已用完。\n\n可前往「会员订阅」购买云端套餐；或改用本地引擎（用自己的 API Key，免费、不计次）。");
            finishCurrentTask();
            return;
          }
        } catch (e) {
          console.warn("免费额度检查失败，放行:", e);
        }
      }
      const needsLocalLlm = !latexRound && (isByok || (!isMember && em !== "cloud"));
      if (needsLocalLlm) {
        try {
          const cfg = await getLlmConfig();
          if (!isCurrentTask()) return;
          // 2026-11-09 用户实锤：明明已配好 Key（settings.json 里有 active provider），
          // 却弹出「尚未配置 LLM API Key」并中断任务。根因是这里把**任何**非正常
          // 响应（401/403/500 的错误 JSON）都当成 configured=false。
          // 判据收紧：只有服务端明确给出 configured===false 且 has_key===false、
          // 且不是错误响应时才拦；读不到配置就放行，让引擎自己报真实错误。
          const cfgError = (cfg as { error?: string } | null)?.error;
          const explicitlyMissing =
            !!cfg && !cfgError && cfg.configured === false && cfg.has_key === false;
          if (explicitlyMissing) {
            appendAgentMessage(
              "您当前使用本地引擎，但尚未配置 LLM API Key。\n\n请前往「设置 → 模型设置」填写您的 DeepSeek / OpenAI API Key，否则排版任务将无法执行。\n\n如果您不想自己配置 Key，也可以购买云端会员，直接用早睡提供的在线排版服务。",
            );
            finishCurrentTask();
            return;
          }
        } catch {
          /* 读不到配置不阻断：引擎会用当前已存的 Key 直接跑，失败会如实报错 */
        }
      }
    }

    if (!isCurrentTask()) return;

    const history = messages
      .filter((m) => m.content)
      .map((m) => ({ role: m.role, content: m.content }));

    let filePathForMsg: string | null = currentFilePath ?? null;
    if (!filePathForMsg) {
      for (let i = messages.length - 1; i >= 0; i--) {
        if (messages[i]!.filePath) {
          filePathForMsg = messages[i]!.filePath!;
          break;
        }
      }
    }
    const userMsg: ChatMessageItem = {
      id: generateId(),
      role: "user",
      content:
        text ||
        (folder
          ? `${t("chat.userLatexDefault")}：${folder.split(/[\\/]/).filter(Boolean).pop() || folder}`
          : latexRound
            ? t("chat.userLatexDefault")
            : t("chat.userUploadDefault")),
      timestamp: Date.now(),
      file: file ? { name: file.name, size: file.size } : undefined,
      // 上传轮绝不继承旧指针（跨轮串档根因，2026-09-23）：本地路径兜底，
      // onFile 回填服务端副本；两者皆无则预览按附件名修复
      filePath: file ? ((file as File & { path?: string }).path ?? null) : folder,
      spec: spec ? { name: spec.name, size: spec.size } : undefined,
    };
    appendUserMessage(userMsg);
    setInputText("");
    // 首条消息必须先建会话再发请求（2026-10-17 实锤）：attachNewConversation 是异步
    // fire-and-forget，流式请求紧随其后发出时 getActiveConversationId() 仍是 null →
    // X-Conv-ID 为空 → 服务端 conv_id=None → 所有以会话为键的副作用（模板/报告记忆）
    // 静默跳过，症状要等下一轮「重建封面」才爆「缺少模板文件路径」。
    // 修法：await 建会话，把真实 id 显式传进请求；标题生成仍后台跑（不阻塞发送）。
    let liveConvId: number | null = ownerConvId;
    if (liveConvId === null) {
      let cid: number | null = null;
      try {
        cid = await onMessageAdded(userMsg, null);
      } catch (e) {
        // 建会话失败不阻断发送（退化为无会话请求：模板/报告记忆不落，但本轮能跑）
        console.warn("自动建会话失败，本轮请求将不带会话 id:", e);
      }
      if (cid !== null) {
        liveConvId = cid;
        ownerConvId = cid;
        if (useSessionStore.getState().chatTaskGeneration === taskGeneration) {
          useSessionStore.setState({ chatTaskConvId: cid });
        }
        void ensureConversationTitle(userMsg.content, cid);
      }
    } else {
      // 已有会话：落库/标题都不阻塞本次请求
      void onMessageAdded(userMsg, ownerConvId);
      void ensureConversationTitle(userMsg.content, ownerConvId);
    }
    // await 期间可能被停止/新任务顶掉（代际前进）→ 不再发请求
    if (!isCurrentTask()) return;

    // ══ 流式任务 ══
    if (isCurrentTask()) {
      try {
        let acc = "";
        const { abort, done, taskId } = runAgentStream(
          msgText,
          {
            file: file || undefined,
            // 选了文件夹 = 新工程：不带旧指针（服务端 folder_path 优先，这里也不给串档机会）
            filePath: folder ? undefined : filePathForMsg || undefined,
            folderPath: folder || undefined,
            answers: override?.answers,
            spec: spec || undefined,
            report: reportFile || undefined,
            history,
            convId: liveConvId,
            template: effectiveTemplate(),
            specPack: selectedSpecPack || undefined,
            model: convModel || undefined,
            reasoningEffort: convEffort || undefined,
          },
          {
            onFile: (fp) => {
              if (!isCurrentTask()) return;
              if (fp) {
                // 本轮真实输入 = 上传副本（预览「改前」基准随消息持久化，重启不丢）
                userMsg.filePath = fp;
                // 归属视图门（2026-10-08）：不在任务所属会话时只回填消息字段（随消息落库），
                // 不污染当前视图的文档指针。
                if (
                  ownerConvId === null ||
                  useSessionStore.getState().activeConversationId === ownerConvId
                ) {
                  useSessionStore.setState({ chatFilePath: fp });
                }
              }
            },
            onStatus: (txt, ev) => {
              if (!isCurrentTask()) return;
              setChatStreaming("", txt);
              if (ev && (ev as { progress?: unknown }).progress) {
                updateTraceProgress(ev as Record<string, unknown>);
              } else {
                pushTraceEvent("status", txt, (ev as { kind?: string })?.kind ? { kind: (ev as { kind?: string })!.kind } : undefined);
              }
            },
            onTrace: (ev) => {
              if (!isCurrentTask()) return;
              if (ev.type === "stage") pushTraceEvent("stage", String(ev.summary || ev.phase || ""), ev);
              else if (ev.type === "action")
                pushTraceEvent(
                  "action",
                  String(ev.action) + (ev.total ? `（${Number(ev.index) + 1}/${Number(ev.total)}）` : ""),
                  ev,
                );
            },
            onProgress: (ev) => {
              if (!isCurrentTask()) return;
              updateTraceProgress(ev);
            },
            onQuestion: (q) => {
              if (!isCurrentTask()) return;
              questionSeqRef.current += 1;
              setPendingQuestion({ ...q, seq: questionSeqRef.current });
            },
            onDelta: (txt) => {
              if (!isCurrentTask()) return;
              acc += txt;
              setChatStreaming(acc, "");
            },
            onError: (msg) => {
              if (!isCurrentTask()) return;
              setChatStreamError(msg || t("chat.errorUnknown"));
            },
            onDone: async (res) => {
              if (!isCurrentTask()) return;
              // 归属视图判定（2026-10-08「切会话吞回复」修复）：完成时用户可能正在看
              // 别的会话——消息一律落库到 owner 会话，但只在 owner 视图就地追加/亮角标。
              const viewingOwner =
                ownerConvId === null ||
                useSessionStore.getState().activeConversationId === ownerConvId;
              // 红点系统 v1（2026-10-13）：任务完成时不在 owner 会话 → 会话项亮「已有新结果」（切回即清）
              if (!viewingOwner && ownerConvId != null) {
                useIndicatorsStore.getState().markConvUnseen(ownerConvId);
              }
              finishTraceStats(res.stats);
              // 以问答卡收尾：答案未回之前不落「无回复」气泡，也不亮「查看预览」
              if (res.awaiting_answer) {
                setChatStreaming("", "");
                return;
              }
              const tid = (res as { task_id?: string }).task_id;
              if (tid) {
                // done 后 2s 补拉（服务端结算可能晚于 done）：代际双检——发起前与网络返回后
                // 各验一次归属；停止/新任务后一律拒绝写回（切会话不失效：2026-10-08 起
                // 任务跨会话存活，数值按 chatTaskConvId 归属展示）。
                void deferredStatsRefresh({
                  delayMs: 2000,
                  isCurrentTask,
                  fetchStats: () => fetchLlmStats(tid),
                  hasLlmStats: () => {
                    const cur = useSessionStore.getState().traceStats as { llm?: { requests?: number } } | undefined;
                    return Boolean(cur?.llm?.requests);
                  },
                  applyStats: (remote) =>
                    finishTraceStats({ ...((res as { stats?: unknown }).stats ?? {}), llm: remote }),
                });
              }
              if (res.file_path && viewingOwner)
                useSessionStore.setState({ chatFilePath: res.file_path });
              // 预览角标：完成后亮起，不自动弹窗（既定规则）；
              // 预览内容由消息历史派生（2026-09-23 持久化补全），此处不再写状态
              if ((res.filename || res.file_path) && viewingOwner) setPreviewDirty(true);
              // 2026-10-11 修（静默失败）：streamError 是渲染期快照，异步回调里恒为发送前的旧值
              // → 必须现读 store。否则引擎明确报错（如「免费次数已用完」）时，界面只显示
              // 「本步骤没有收到回复，请再发送一次。」，用户看到的是假象。
              const liveError = (useSessionStore.getState() as { chatStreamError?: string }).chatStreamError || streamError;
              // 额度类错误：直说原因 + 给去处（原样加「处理请求时出错」前缀反而像未知故障）
              const errorText = (msg: string) =>
                /免费次数|免费额度|次数已用完|额度不足|额度已用完/.test(msg)
                  ? `${msg}\n\n前往左侧「会员订阅」购买云端套餐可继续云端排版；或改用本地引擎（用自己的 API Key，免费、不计次）。`
                  : t("chat.error", { msg });
              if (res.success === false && !res.reply && liveError) {
                deliverTaskMessage(ownerConvId, {
                  id: generateId(),
                  role: "agent",
                  content: errorText(liveError),
                  timestamp: Date.now(),
                });
                setChatStreaming("", "");
                return;
              }
              if (!acc && !res.reply && !res.filename) {
                let content: string;
                if (liveError) {
                  content = errorText(liveError);
                } else {
                  const last = messages[messages.length - 1];
                  const alreadyError =
                    last?.role === "agent" && last.content.includes("处理请求时出错");
                  if (alreadyError) {
                    setChatStreaming("", "");
                    return;
                  }
                  content = "本步骤没有收到回复，请再发送一次。";
                }
                deliverTaskMessage(ownerConvId, {
                  id: generateId(),
                  role: "agent",
                  content,
                  timestamp: Date.now(),
                });
                setChatStreaming("", "");
                return;
              }
              const finalText =
                res.success === false && res.reply ? res.reply : acc || res.reply || "（无回复）";
              const agentMsg: ChatMessageItem = {
                id: generateId(),
                role: "agent",
                content: finalText,
                timestamp: Date.now(),
                result: res.filename
                  ? {
                      success: true,
                      filename: res.filename,
                      planDetails: (res as { plan_details?: Array<{ action: string; source: string; risk: string }> }).plan_details ?? [],
                      fixDetails: (res as { fix_details?: Array<{ label: string; count?: number }> }).fix_details ?? [],
                      stats: (res as { stats?: Record<string, unknown> }).stats,
                    }
                  : undefined,
              };
              deliverTaskMessage(ownerConvId, agentMsg);
              clearPendingTask(ownerConvId, taskId);
              setChatStreaming("", "");
              // 2026-09-27 修复：done 事件此前从未推送 → flowDone 恒 false，「处理完成 · N 个阶段」行从未渲染
              // LaTeX 工程识别没有排版产物 → 不推 done（否则出现空的「查看预览」行）
              if (!latexRound) pushTraceEvent("done", "处理完成");
              if (res.filename) {
                if (!isMember) {
                  try {
                    await refreshFreeUsage();
                  } catch (e) {
                    console.warn("刷新免费额度失败:", e);
                  }
                }
                try {
                  await invoke("add_format_record", {
                    // 命名 v3（2026-10-08）：标题 = 产物显示名（旧码存输入名，
                    // 报告修复/继续轮没有重新上传 → 全落成「文档」）
                    filename: displayProductName(res.filename || file?.name || ""),
                    tool: TEMPLATE_TOOLS[template] || "agent",
                    templateId: template,
                    fixedCount: (res as { changes?: unknown[] }).changes?.length ?? 0,
                    status: "done",
                    filePath: res.filename,
                    specVersion: (res as { spec_version?: unknown }).spec_version ?? null,
                    specHash: (res as { spec_hash?: unknown }).spec_hash ?? null,
                  });
                  useSessionStore.getState().refreshRecords();
                } catch (e) {
                  console.warn("记录排版历史失败:", e);
                }
              }
            },
          },
        );
        currentTaskIdRef.current = taskId;
        rememberPendingTask(ownerConvId, taskId);
        if (isCurrentTask()) {
          abortStreamRef.current = abort;
          // 2026-10-08：abort 真正接线（此前 store.chatAbortStream 从未被赋值，
          // resetChatTaskState 的 aborter 是死代码）——新建/删除会话时硬停流。
          useSessionStore.setState({ chatAbortStream: abort });
        }
        await done;
      } catch (err) {
        if (!isCurrentTask()) return;
        if ((err as DOMException)?.name === "AbortError") {
          /* 由 handleStop 处理 */
        } else {
          deliverTaskMessage(ownerConvId, {
            id: generateId(),
            role: "agent",
            content: t("chat.error", { msg: (err as Error)?.message || t("chat.errorUnknown") }),
            timestamp: Date.now(),
          });
          // 连接断了但后端任务可能还在跑：按 taskId 轮询，跑完就把结果领回来
          if (currentTaskIdRef.current) startWakePoll(ownerConvId, currentTaskIdRef.current);
        }
      } finally {
        finishCurrentTask();
      }
    }
  }

  // ── 消息追加 helpers（统一走 store）──
  function appendAgentMessage(content: string) {
    const msg: ChatMessageItem = { id: generateId(), role: "agent", content, timestamp: Date.now() };
    useSessionStore.setState((s) => ({ chatMessages: [...s.chatMessages, msg] }));
  }
  function appendAgentMessage2(msg: ChatMessageItem) {
    useSessionStore.setState((s) => ({ chatMessages: [...s.chatMessages, msg] }));
  }
  function appendUserMessage(msg: ChatMessageItem) {
    useSessionStore.setState((s) => ({ chatMessages: [...s.chatMessages, msg] }));
  }
  /** 任务回调消息的归属投递（2026-10-08「切会话吞回复」修复）：完成/报错时用户可能
   *  正在看别的会话——只有正查看任务所属会话时才就地插入；无论如何都落库到 owner
   *  会话（重开该会话即可见），不再静默丢失。 */
  /** 断线/重连后按 taskId 同步一次任务状态；结果就绪则领回会话（状态以 tasks 表为准）。 */
  async function syncTaskState(
    convId: number | null,
    taskId: string,
  ): Promise<"pending" | "done"> {
    if (wakeHandledRef.current.has(taskId)) return "done";
    const remote = await fetchTaskState(taskId);
    if (!remote) return "pending";
    if (remote.state === "working") return "pending";
    if (isReviewReady(remote)) {
      const out = remote.result?.output || "";
      const name = out.split(/[\/]/).pop() || "";
      deliverTaskMessage(convId, {
        id: generateId(),
        role: "agent",
        content: wakeMessage(remote),
        timestamp: Date.now(),
        filePath: out || undefined,
        result: name ? { success: true, filename: name, file_path: out } : undefined,
      });
      if (convId !== null && useSessionStore.getState().activeConversationId !== convId) {
        useIndicatorsStore.getState().markConvUnseen(convId);
      }
    } else if (
      (remote.state === "blocked" || remote.state === "failed") &&
      convId !== null &&
      useSessionStore.getState().activeConversationId !== convId
    ) {
      // 需要人处理（缺模板/失败）：亮红点，进会话即清；不弹窗（沿用既有交互）
      useIndicatorsStore.getState().markConvAttention(convId, remote.state);
    }
    wakeHandledRef.current.add(taskId);
    clearPendingTask(convId, taskId);
    return "done";
  }

  function stopWakePoll() {
    if (wakePollRef.current !== null) {
      window.clearInterval(wakePollRef.current);
      wakePollRef.current = null;
    }
  }

  /** 20s 一次，最多 90 次（≈30 分钟，与后端 job 上限一致）。 */
  function startWakePoll(convId: number | null, taskId: string) {
    stopWakePoll();
    let tries = 0;
    wakePollRef.current = window.setInterval(() => {
      tries += 1;
      if (tries > 90) {
        stopWakePoll();
        return;
      }
      void syncTaskState(convId, taskId).then((state) => {
        if (state === "done") stopWakePoll();
      });
    }, 20000);
  }

  function deliverTaskMessage(ownerConv: number | null, msg: ChatMessageItem) {
    if (ownerConv === null || useSessionStore.getState().activeConversationId === ownerConv) {
      appendAgentMessage2(msg);
    }
    void onMessageAdded(msg, ownerConv);
  }

  function setChatSending(v: boolean) {
    useSessionStore.setState({ chatIsSending: v });
  }
  function setChatStreaming(text: string, status: string) {
    useSessionStore.setState({
      chatStreamingText: text,
      chatStreamingStatus: status,
      chatStreamError: "",
    });
  }
  function setChatStreamError(msg: string) {
    useSessionStore.setState({ chatStreamError: msg });
  }

  // ══ 停止 ══
  function handleStop() {
    const savedFilePath = useSessionStore.getState().chatFilePath;
    // 2026-10-08 修复：局部流文本必须在清空前读取（旧码先清后读 → acc 恒空，
    // 停止时已流出的回复被吞——与「切会话吞回复」同类问题）。
    const acc = useSessionStore.getState().chatStreamingText;
    useSessionStore.setState((s) => ({
      chatTaskGeneration: s.chatTaskGeneration + 1,
      chatIsSending: false,
      chatStreamingText: "",
      chatStreamingStatus: "",
      chatStreamError: "",
      chatAbortStream: null,
    }));
    if (abortStreamRef.current) {
      abortStreamRef.current();
      abortStreamRef.current = null;
    }
    if (acc) {
      const msg: ChatMessageItem = {
        id: generateId(),
        role: "agent",
        content: acc,
        timestamp: Date.now(),
        result: savedFilePath
          ? { success: true, filename: savedFilePath.split("/").pop() || savedFilePath.split("\\").pop() || "" }
          : undefined,
      };
      // 归属投递：停止时用户可能在别的会话查看——落库到任务所属会话
      deliverTaskMessage(useSessionStore.getState().chatTaskConvId, msg);
    }
  }

  // ══ 文件选择/模板处理（2026-10-10 上传重设计：拖入/点选/粘贴统一自动识别角色）══
  function onFileSelected(file: File) {
    if (file.name.toLowerCase().endsWith(".docx")) {
      void classifyAndPlaceDocx(file);
      return;
    }
    setSelectedFile(file);
    setSelectedFolder(null);
    setShowPlusMenu(false);
  }

  /** docx 自动归位：检测报告 → 报告位；模板特征（文件名 /「我的模板」指纹）→ 模板位；其余 → 文档位。

      只落强信号；无信号的双 docx 场景由发送前的角色确认兜底（见 handleSend）。 */
  async function classifyAndPlaceDocx(file: File) {
    probeAttachedFile(file);
    if (await fileIsReport(file)) {
      setSelectedReportFile(file);
      notify("success", `已识别为检测报告（${file.name}），发送后即可按报告修复`);
      return;
    }
    if (looksLikeTemplateName(file.name) || (await isMyTemplateFile(file))) {
      await applySpecFile(file, { silent: true });
      notify("success", `已识别为模板：「${file.name}」将作为本次排版的模板`);
      return;
    }
    setSelectedFile(file);
    setSelectedFolder(null);
    setShowPlusMenu(false);
  }

  function onFileRemove() {
    setSelectedFile(null);
    roleConfirmedRef.current = false;
    setSpecRoleWeak(false);
    setRoleConfirm(false);
  }

  /** 是否平台格式检测报告（服务端识别；异常 fail-open = 按普通文件处理） */
  async function fileIsReport(f: File): Promise<boolean> {
    if (!f.name.toLowerCase().endsWith(".docx")) return false;
    const r = await detectReport(f);
    return !!r.is_report;
  }

  /** 角色探测（2026-10-10 发送时判定方案）：docx 入槽即探测内容结构，结果缓存供发送时综合判定。
      只做缓存（不改变任何槽位/UI）；异常静默 fail-open——探测不可用时回退既有行为，不阻塞、不误拦。 */
  function probeAttachedFile(f: File) {
    if (!f.name.toLowerCase().endsWith(".docx")) return;
    if (roleProbesRef.current.has(f)) return;
    void probeRole(f)
      .then((r) => {
        if (r.ok) roleProbesRef.current.set(f, r);
      })
      .catch(() => {});
  }

  /** 检测报告落「检测报告」槽：永不进模板位（2026-10-07 事故修复） */
  async function applyReportFile(f: File) {
    const r = await detectReport(f);
    if (!r.ok || !r.is_report) {
      notify("error", "没有识别出检测报告特征：请选择平台导出的「格式批注」docx 文件");
      return;
    }
    setSelectedReportFile(f);
    setShowPlusMenu(false);
    notify("success", `已识别为检测报告${r.platform_label ? `：${r.platform_label}` : ""}。发送「按检测报告修复」即可`);
  }

  async function applySpecFile(f: File, opts?: { silent?: boolean; weak?: boolean }) {
    // 模板位只收 Word 文档（.doc 由服务端自动转 .docx；其他格式直接拒，别让
    // 坏文件进到发送链路后变成「编译异常[BadZipFile]」，2026-10-17）
    if (!/\.(docx|doc)$/i.test(f.name)) {
      notify("error", "模板仅支持 Word 文档（.docx；旧版 .doc 会自动转换）");
      return;
    }
    probeAttachedFile(f);
    // 模板位守卫：检测报告不得占模板位（旧行为：静默入「我的模板」→ 编译拿报告当模板改乱整篇）
    if (await fileIsReport(f)) {
      notify("error", "这是格式检测报告，不是排版模板：请把它拖入聊天框（自动进「检测报告」槽），再发送「按检测报告修复」");
      return;
    }
    setSelectedSpecFile(f);
    setSelectedSpecPack("");
    setShowPlusMenu(false);
    setSpecRoleWeak(!!opts?.weak);
    roleConfirmedRef.current = false;
    setRoleConfirm(false);
    try {
      const saved = await saveUserPack(f);
      if (saved.success) {
        await refreshPacks();
        if (saved.created && !opts?.silent) {
          notify("success", "模板已保存到「我的模板」，下次可直接选择");
        }
      } else if (saved.error) {
        notify("error", saved.error);
      }
      return saved;
    } catch (err) {
      notify("error", (err as Error)?.message || "模板保存失败");
      return null;
    }
  }

  /** 文件内容 sha1 前 12 位 —— 与后端 save_user_pack 的 pack id 规则一致（user:<sha12>） */
  async function filePackId(f: File): Promise<string> {
    try {
      const digest = await crypto.subtle.digest("SHA-1", await f.arrayBuffer());
      const hex = Array.from(new Uint8Array(digest))
        .map((b) => b.toString(16).padStart(2, "0"))
        .join("");
      return `user:${hex.slice(0, 12)}`;
    } catch {
      return "";
    }
  }

  /** 让某文件退出「我的模板」：交换后旧模板不应继续留在清单里（自动切换，不留旧条目）。

    excludeId = 交换进来的新模板 id（同文件互换时保护刚入库的包不被误删）。
    */
  async function dropUserPackOfFile(f: File, excludeId = ""): Promise<boolean> {
    const packs = await listPacks().catch(() => [] as PackInfo[]);
    const id = await filePackId(f);
    const target =
      (id && id !== excludeId
        ? packs.find((p) => p.trust === "user" && p.id === id)
        : undefined) ||
      packs.find(
        (p) =>
          p.trust === "user" &&
          p.id !== excludeId &&
          p.name === f.name.replace(/\.docx$/i, ""),
      );
    if (!target) return false;
    const ok = await deleteUserPack(target.id);
    if (ok && selectedSpecPack === target.id) setSelectedSpecPack("");
    return ok;
  }

  /** 文件是否已是「我的模板」（内容指纹命中——模板强信号） */
  async function isMyTemplateFile(f: File): Promise<boolean> {
    try {
      const id = await filePackId(f);
      if (!id) return false;
      const packs = await listPacks().catch(() => [] as PackInfo[]);
      return packs.some((p) => p.trust === "user" && p.id === id);
    } catch {
      return false;
    }
  }

  /** 卡片角色切换（上传重设计）：单卡 → 转换角色；文档/模板两卡皆在 → 交换 */
  function toggleRole(target: "doc" | "spec") {
    if (target === "doc") {
      if (selectedSpecFile) void swapDocSpec();
      else void useSelectedAsTemplate();
    } else {
      // 对称修复（2026-10-10 丢文件事故）：两卡皆在时点「交换」必须真交换——
      // 旧实现无条件走 specToDoc()，其 setSelectedFile(f) 会静默覆盖并丢掉原文档。
      if (selectedFile) void swapDocSpec();
      else void specToDoc();
    }
  }

  /** 模板位 → 文档位（反向切换；该文件同时移出「我的模板」——与交换的旧模板出库同规则） */
  async function specToDoc() {
    const f = selectedSpecFile;
    if (!f) return;
    // 防御一层（2026-10-10）：文档位已有文件时语义是「交换」而非「转换」，绝不覆盖丢文件
    if (selectedFile) {
      void swapDocSpec();
      return;
    }
    setSelectedSpecFile(null);
    setSelectedFile(f);
    setSelectedFolder(null);
    setSpecRoleWeak(false);
    roleConfirmedRef.current = false;
    setRoleConfirm(false);
    notify("success", "已转为排版文档");
    void dropUserPackOfFile(f).then((removed) => {
      if (removed) void refreshPacks();
    });
  }

  /** 发送时角色判定（2026-10-10 方案）：把「上传时按文件名猜」升级为「发送时综合判定」。
      信号 = 内容探测（引擎缓存）× 消息话语（轻量正则）× 槽位弱判定；原则：真歧义才问、只问一次、答案一键。
      探测不可用（fail-open 无信号）→ 回退既有行为。方案文档：<workdir>/EarlyZ-发送时角色判定方案-2026-10-10.md */
  function resolveRoleVerdict(): "ok" | "weak" | "conflict" | "single" {
    const doc = selectedFile;
    const spec = selectedSpecFile;
    const pd = doc ? roleProbesRef.current.get(doc) : undefined;
    const ps = spec ? roleProbesRef.current.get(spec) : undefined;
    const docIsTplStrong = pd?.role_hint === "template" && pd.strength === "strong";
    const specIsDocStrong = ps?.role_hint === "document" && ps.strength === "strong";
    const specIsTplStrong = ps?.role_hint === "template" && ps.strength === "strong";

    // 单文件（仅文档位、无模板/工程/报告）：内容强特征=模板 → 拦一次，引导补正文
    if (doc && !spec && !selectedFolder && !selectedReportFile) {
      return docIsTplStrong ? "single" : "ok";
    }
    if (doc && spec) {
      // 冲突：文档位像模板 + 模板位像正文（双强）→ 问（推荐交换）
      if (docIsTplStrong && specIsDocStrong) return "conflict";
      // 消息话语说「这份是模板/用模板排」但文档位文件探测像模板 → 问
      if (parseTemplateIntent(inputText) && docIsTplStrong) return "conflict";
      // 弱判定：模板位探测证实是模板（强）→ 升级为可信、不再打扰；否则确认一次
      if (specRoleWeak) return specIsTplStrong ? "ok" : "weak";
      return "ok";
    }
    return "ok";
  }

  /** 消息话语解析（轻量保守；仅作支持信号，不做 LLM 级意图识别） */
  function parseTemplateIntent(text: string): boolean {
    const s = (text || "").trim();
    if (!s) return false;
    return (
      /(这份|这个|该|此|附件|文件)[^。；\n]{0,12}(是|作为|当作|用作|转为|算)[^。；\n]{0,6}(模板|规范)/.test(s) ||
      /(用|以|按|按照|参照|照着)[^。；\n]{0,16}(模板|规范)[^。；\n]{0,12}(排|改|套|处理)/.test(s)
    );
  }

  /** 角色确认（发送前询问）：确认 / 交换后发送——此时角色由用户拍板，不再判弱 */
  async function resolveRoleConfirm(mode: "ok" | "swap") {
    const doc = selectedFile;
    const spec = selectedSpecFile;
    const report = selectedReportFile;
    setRoleConfirm(false);
    roleConfirmedRef.current = true;
    if (mode === "swap" && doc && spec) {
      await swapDocSpec();
      void runSend(undefined, { file: spec, spec: doc, report });
    } else {
      void runSend(undefined, { file: doc, spec, report });
    }
  }

  /** 模板（spec）文件选择（input 点击路径） */
  async function onSpecFileInput(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) await applySpecFile(f);
    e.target.value = "";
  }

  void onSpecFileInput; // 子任务接入后由 ChatInput 消费

  function onSpecRemove() {
    setSelectedSpecFile(null);
    setSpecRoleWeak(false);
    roleConfirmedRef.current = false;
    setRoleConfirm(false);
  }

  // ══ 拖拽（方案 E）══
  function isFileDrag(e: DragEvent | React.DragEvent): boolean {
    const t = e.dataTransfer?.types;
    if (!t) return false;
    return t.length === 0 || Array.from(t).includes("Files");
  }
  function onDragEnter(e: DragEvent | React.DragEvent) {
    if (!isFileDrag(e)) return;
    dragDepthRef.current += 1;
    setDragDepth(dragDepthRef.current);
  }
  function onDragLeave() {
    if (dragDepthRef.current > 0) dragDepthRef.current -= 1;
    setDragDepth(dragDepthRef.current);
  }
  function onDragOver(e: DragEvent | React.DragEvent) {
    e.preventDefault();
    if (dragDepthRef.current === 0 && e.dataTransfer?.types.length) {
      dragDepthRef.current = 1;
      setDragDepth(1);
    }
  }
  function handleDrop(e: DragEvent | React.DragEvent) {
    e.preventDefault();
    e.stopPropagation();
    dragDepthRef.current = 0;
    setDragDepth(0);
    const files = Array.from(e.dataTransfer?.files ?? []);
    void intakeFiles(files);
  }

  /** 拖入/粘贴统一入口（2026-10-10 上传重设计）：自动识别归类——检测报告 / 模板特征 / 文档位。

      无模板信号的第二份 docx 暂作模板并标记「弱判定」→ 发送前会出现一次角色确认（绝不静默）。 */
  async function intakeFiles(files: File[]) {
    if (!files.length) return;
    const docx: File[] = [];
    const others: File[] = [];
    // .doc 也按「Word 文档」归类（服务端会转 .docx）：这样模板名特征/报告识别
    // 才作用在它身上，而不是一律被当成正文文档（2026-10-17 期刊 .doc 模板实测）
    for (const f of files) (/\.(docx|doc)$/i.test(f.name) ? docx : others).push(f);
    const docSlotFree = !selectedFile;
    const tplSlotFree = !selectedSpecFile;
    const got: string[] = [];
    let usedDoc = false;
    let usedTpl = false;
    let usedReport = false;

    for (const f of docx) {
      probeAttachedFile(f);
      if (!usedReport && (await fileIsReport(f))) {
        // 检测报告（2026-10-07）：拖入自动识别 → 独立「检测报告」位，永不占模板位
        usedReport = true;
        setSelectedReportFile(f);
        got.push(`${f.name}（检测报告）`);
        continue;
      }
      if (looksLikeTemplateName(f.name) || (await isMyTemplateFile(f))) {
        // 模板强信号：文件名特征 /「我的模板」内容指纹
        if (tplSlotFree && !usedTpl) {
          usedTpl = true;
          got.push(`${f.name}（模板）`);
          await applySpecFile(f, { silent: true });
        } else {
          got.push(`${f.name}（未添加：模板位已有文件，可先移除）`);
        }
        continue;
      }
      if (docSlotFree && !usedDoc) {
        usedDoc = true;
        setSelectedFile(f);
        setSelectedFolder(null);
        got.push(f.name);
        continue;
      }
      if (tplSlotFree && !usedTpl) {
        // 无信号 → 暂作模板（弱判定：发送前确认一次，可一键交换）
        usedTpl = true;
        got.push(`${f.name}（暂作模板，可切换）`);
        await applySpecFile(f, { silent: true, weak: true });
        continue;
      }
      got.push(`${f.name}（未添加：已有文件占位，可先移除）`);
    }
    for (const f of others) {
      if (docSlotFree && !usedDoc) {
        usedDoc = true;
        setSelectedFile(f);
        setSelectedFolder(null);
        got.push(f.name);
      } else {
        got.push(`${f.name}（未添加：已有文件占位，可先移除）`);
      }
    }
    if (got.length > 0 && (files.length > 1 || usedReport || usedTpl)) {
      notify("success", `已接收：${got.join("、")}`);
    }
  }

  async function useSelectedAsTemplate() {
    const f = selectedFile;
    if (!f) return;
    setSpecRoleWeak(false);
    roleConfirmedRef.current = false;
    setRoleConfirm(false);
    if (!/\.(docx|doc)$/i.test(f.name)) {
      notify("error", "模板仅支持 Word 文档（.docx；旧版 .doc 会自动转换）");
      return;
    }
    if (await fileIsReport(f)) {
      notify("error", "这是格式检测报告，不能作为模板使用（已保留在文档位）");
      return;
    }
    setSelectedFile(null);
    await applySpecFile(f);
  }

  async function swapDocSpec() {
    const doc = selectedFile;
    const spec = selectedSpecFile;
    if (!doc || !spec) return;
    setSpecRoleWeak(false);
    roleConfirmedRef.current = false;
    setRoleConfirm(false);
    // 报告不参与槽位交换（2026-10-07）：文档位是报告 → 拒绝，避免报告换进模板位
    if (await fileIsReport(doc)) {
      notify("error", "文档位是格式检测报告，不能换成模板。请把报告拖入聊天框识别后重试");
      return;
    }
    // 「我的模板」随交换自动切换：新模板入库、旧模板出库（此前只入库不出库 →
    // 旧模板条目一直留在清单里，用户以为没切换）。先取内容指纹再动槽位。
    const [leavingId, enteringId] = [await filePackId(spec), await filePackId(doc)];
    // 同一份文件互换 → 无「切换」语义：否则会把刚入库的新包当成旧包删掉
    // （内容指纹相同 → 同 id；指纹取不到时退化为 同名+同大小+同修改时间）
    const sameFile =
      Boolean(leavingId && enteringId && leavingId === enteringId) ||
      (spec.name === doc.name &&
        spec.size === doc.size &&
        spec.lastModified === doc.lastModified);
    setSelectedFile(spec);
    await applySpecFile(doc, { silent: true });
    let droppedOld = false;
    let dropFailed = false;
    if (!sameFile) {
      const hadPack = await listPacks()
        .then((ps) =>
          ps.some(
            (p) =>
              p.trust === "user" &&
              (p.id === leavingId || p.name === spec.name.replace(/\.docx$/i, "")),
          ),
        )
        .catch(() => false);
      droppedOld = await dropUserPackOfFile(spec, enteringId);
      await refreshPacks();
      dropFailed = hadPack && !droppedOld;
    }
    if (dropFailed) {
      notify("warning", "已交换，但旧模板未能移出「我的模板」，可在列表里手动删除");
    } else {
      notify(
        "success",
        droppedOld ? "已交换：文档 ↔ 模板（旧模板已移出「我的模板」）" : "已交换：文档 ↔ 模板",
      );
    }
  }

  /** OCR 组件准备（用户显式触发，非阻塞）。
   *
   * 2026-11-08 用户反馈重做：旧实现在图片一落槽就自动 `await invoke("download_ocr_models")`，
   * 那是同步命令 → 138 MB 下载期间整个 WebView 冻住（输入框打不了字、点侧栏没反应），
   * 而顶部只有一条几秒就消失的提示，恢复后才弹「文字识别已就绪」——用户完全不知道发生了什么。
   * 现在：图片就是普通视觉附件（随消息发给模型），识别组件只在用户点「识别文字」时后台准备，
   * 进度显示在附件卡片上，输入框与页面始终可用。
   */
  /** 预留：扫描填表在 React 版尚无提取界面，暂不在 UI 暴露入口（避免点了没反应）。 */
  void prepareOcrModels;
  async function prepareOcrModels() {
    if (ocrState.status === "preparing") return;
    setOcrState({ status: "preparing" });
    try {
      const st = await checkScanModels().catch(() => null);
      if (st?.ready) {
        setOcrState({ status: "ready" });
        return;
      }
      const { listen } = await import("@tauri-apps/api/event");
      const un = await listen<{ pct?: number }>("ocr-download:progress", (e) => {
        const pct = typeof e.payload?.pct === "number" ? Math.round(e.payload.pct) : undefined;
        setOcrState({ status: "preparing", pct });
      });
      try {
        await invoke("download_ocr_models");
      } finally {
        un();
      }
      const after = await checkScanModels().catch(() => null);
      setOcrState({ status: after?.ready ? "ready" : "failed" });
    } catch (err) {
      console.warn("准备文字识别组件失败:", err);
      setOcrState({ status: "failed" });
    }
  }

  // OCR 组件状态：只在图片附件上呈现进度；不参与发送流程
  // ══ OCR 渲染 + 滚动 ══

  function scrollToBottom(force = false) {
    const el = messagesContainerRef.current;
    if (!el) return;
    if (force) el.scrollTop = el.scrollHeight;
    else if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) el.scrollTop = el.scrollHeight;
  }

  function onMessagesScroll() {
    const el = messagesContainerRef.current;
    if (!el) return;
    setShowScrollBottom(el.scrollHeight - el.scrollTop - el.clientHeight > 300);
  }

  // 消息变化/sending 变化自动滚底（归属视图门：别的会话的任务流不许拽动当前视图）
  useEffect(() => {
    if (taskOwnerView) scrollToBottom(true);
    else if (!isSending) scrollToBottom();
  }, [messages.length, isSending, streamingText]);

  // 会话切换/加载完成 → 强制回到底部（2026-10-08 用户报「切换对话后停在第一
  // 次对话位置」：conversationLoading 翻 false 后从未纠正滚动位）。160ms 再补
  // 一次，覆盖图片/字体迟到撑高；加载中不动，等消息就位后按最终高度定位。
  // 2026-10-08 二轮（用户报「切换到预览再切回对话在顶部」）：预览页是条件渲染，
  // 对话容器切回时重挂载（scrollTop 归零）——previewView 翻回 false 同样强制回底。
  useEffect(() => {
    if (st.conversationLoading) return;
    scrollToBottom(true);
    const t = window.setTimeout(() => scrollToBottom(true), 160);
    return () => window.clearTimeout(t);
  }, [st.activeConversationId, st.conversationLoading, previewView]);

  // 会话切换/新建 → 预览状态重置（预览证据属于单会话）；角色确认条一并收起
  useEffect(() => {
    setPreviewDirty(false);
    setPreviewView(false);
    setPendingQuestion(null);
    setRoleConfirm(false);
  }, [st.activeConversationId]);

  // 正在预览时新结果到达 → 角标视为已读（页面内容实时更新）
  useEffect(() => {
    if (previewView) setPreviewDirty(false);
  }, [previewView, previewDoc]);

  function openPreview() {
    setPreviewView(true);
    setPreviewDirty(false);
  }

  // ══ 渲染 ══
  // 每项独立图标与数值，仍实时融合进度/完成统计，并保留 done 后补拉机制。
  // ── 统计条回填（Vue 原版 restoreStatsFromMessages 1:1 平移，2026-10-08）──
  // 切换/恢复会话时从最后一条携带 stats 的 agent 回复取统计（历史会话也有数据）；
  // 任务运行中不覆盖（live 统计优先）；无记录 → -- 占位。
  useEffect(() => {
    if (isSending) return;
    const restored = pickRestoredStats(messages);
    finishTraceStats(restored ?? undefined);
    // 防跨会话串号：进度对象属于上一个任务，回填时一并清空（展示优先取 stats.elapsed_s）。
    useSessionStore.setState({ traceProgress: null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [st.activeConversationId, messages.length]);

  // 统计条「任务用时」秒级推进（2026-10-08）：任务运行中每秒触发一次重算，
  // 长编译/长思考期间无新事件时计时也持续走动（取值逻辑见 buildTaskStats）。
  const [statsTick, setStatsTick] = useState(0);
  useEffect(() => {
    if (!taskOwnerView) return;
    const id = window.setInterval(() => setStatsTick((v) => v + 1), 1000);
    return () => window.clearInterval(id);
  }, [taskOwnerView]);

  const statItems = useMemo(
    () => buildTaskStats(
      traceView ? st.traceStats : {},
      traceView ? st.traceProgress : null,
      taskOwnerView,
    ),
    // statsTick 仅用于运行中每秒重算（本地推进 elapsed），不参与取值——
    // 故意保留为依赖项。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [st.traceStats, st.traceProgress, taskOwnerView, traceView, statsTick],
  );
  // 提示词快速跳转条（Vue railItems 1:1：用户消息 → rail 项）
  const railItems = useMemo<RailItem[]>(
    () =>
      displayMessages
        .filter((m) => m.role === "user")
        .map((m) => ({ id: String(m.id), summary: String(m.content ?? "").replace(/\s+/g, " ").trim().slice(0, 120) })),
    [displayMessages],
  );
  /** 点击 rail → 平滑滚动到对应消息锚点（Vue jumpToPrompt 1:1） */
  function jumpToPrompt(id: string) {
    const el = messagesContainerRef.current;
    if (!el) return;
    const anchor = el.querySelector<HTMLElement>(`[data-msg-id="${CSS.escape(id)}"]`);
    if (anchor) anchor.scrollIntoView({ behavior: "smooth", block: "start" });
  }


  return (
    <div
      className="chat-view relative flex h-full flex-col"
      onDragEnter={onDragEnter}
      onDragLeave={onDragLeave}
      onDragOver={onDragOver}
      onDrop={handleDrop}
    >
      {/* 顶栏：对话/轨迹 tab + 会员/额度胶囊 */}
      <div className="chat-status-bar flex-shrink-0 border-b border-[var(--border-subtle)]">
        <div className="flex items-center justify-between px-4 pt-2 pb-2">
          <div className="flex items-center gap-1">
          <button
            className={`trace-tab rounded-md px-3 py-1 text-[12.5px] transition-colors duration-150 ${
              !previewView ? "bg-[var(--surface-hover)] text-[var(--text)] font-medium" : "text-muted-foreground hover:text-[var(--text)]"
            }`}
            onClick={() => setPreviewView(false)}
          >
            对话
          </button>
          <button
            className={`trace-tab relative rounded-md px-3 py-1 text-[12.5px] transition-colors duration-150 ${
              previewView ? "bg-[var(--surface-hover)] text-[var(--text)] font-medium" : "text-muted-foreground hover:text-[var(--text)]"
            }`}
            onClick={openPreview}
          >
            预览
            {previewDirty && !previewView && (
              <IndicatorDot kind="brand" size={6} className="absolute right-1 top-1" title="预览有更新" testId="preview-dirty-dot" />
            )}
          </button>
          </div>
          <div className="flex items-center gap-2">
            {engineModeUi === "local" ? (
              <div className="status-pill flex items-center gap-1.5 rounded-full bg-[var(--surface-hover)] px-3 py-1 text-[11.5px] text-[var(--text)]">
                <span className="text-muted-foreground">本地引擎</span>
                <b className="text-[var(--brand-accent)]">免费 · 不计次</b>
              </div>
            ) : isMember ? (
              <div className="status-pill flex items-center gap-1.5 rounded-full bg-[var(--primary-container)] px-3 py-1 text-[11.5px] text-[var(--on-primary-container)]">
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--success)]"></span>
                <b>会员</b>
                <span className="opacity-80">剩 {daysRemaining} 天</span>
              </div>
            ) : freeRemaining !== null ? (
              <div className="status-pill flex items-center gap-1.5 rounded-full bg-[var(--surface-hover)] px-3 py-1 text-[11.5px] text-[var(--text)]">
                <span className="text-muted-foreground">免费额度</span>
                <b className="text-[var(--brand-accent)]">{freeRemaining}/3 次</b>
              </div>
            ) : (
              <div className="status-pill flex items-center gap-1.5 rounded-full bg-[var(--surface-hover)] px-3 py-1 text-[11.5px] text-[var(--text)]">
                <span className="text-muted-foreground">开通会员</span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 主区 */}
      {previewView ? (
        <PreviewView
          before={previewDoc.before}
          after={previewDoc.after}
          planDetails={previewDoc.planDetails}
          changes={previewDoc.changes}
          onClose={() => setPreviewView(false)}
        />
      ) : st.conversationLoading ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-4">
          <svg className="conv-spinner h-11 w-11 animate-spin" viewBox="0 0 50 50" fill="none">
            <circle cx="25" cy="25" r="20" stroke="var(--surface-hover)" strokeWidth="4" />
            <circle
              className="conv-spinner-arc"
              cx="25"
              cy="25"
              r="20"
              stroke="var(--brand-accent)"
              strokeWidth="4"
              strokeLinecap="round"
              strokeDasharray="94 126"
            />
          </svg>
          <span className="text-[12.5px] text-muted-foreground">{t("chat.loadingConversation")}</span>
        </div>
      ) : isEmpty ? (
        <div className="flex flex-1 flex-col items-center justify-center">
          <h1 className="text-2xl font-semibold text-[var(--text)]">{t("chat.emptyTitle")}</h1>
          <p className="mt-1 text-[13px] font-medium text-[var(--accent)]">{t("brand.tagline")}</p>
          <p className="mt-2 text-sm text-muted-foreground">{t("chat.emptyDesc")}</p>
        </div>
      ) : (
        <div
          className="chat-messages relative flex min-h-0 flex-1 flex-col overflow-y-auto py-5 pl-5 pr-4"
          ref={messagesContainerRef}
          onScroll={onMessagesScroll}
        >
          {displayMessages.map((msg) => (
            <div
              key={msg.id}
              className={`chat-msg-anchor ${msg.role}`}
              data-msg-id={msg.id}
            >
              {/* 2026-10-07 真机修复：二次排版时旧消息尾部残留闪烁蓝块——
                  streaming={msg.id === lastResultMsgId && isSending} 会命中
                  上一条带结果的旧消息（lastResultMsgId 恒指最近一条带结果的
                  消息）。历史消息一律不显示流式光标，光标只属于下方
                  「流式气泡」分支（isSending && streamingText）。 */}
              <ChatMessage
                msg={msg}
                isLastResult={msg.id === lastResultMsgId}
                streaming={false}
              />
              {/* 动作区（撤销/规范纠正）已移除（2026-09-21 用户拍板下线） */}
              {/* 排版依据已收敛到结果卡内（2026-09-23 单源，重复入口下线） */}
            </div>
          ))}

          {/* 过程状态行（2026-09-27 dsh ReasoningRow 口径 + 颜文字吉祥物：单行 + running 扫光；
              2026-11-21 用户拍板 bloub 下线 → A 元气 + D 摆烂两套人格，同情绪内 2.5s 换脸） */}
          {taskOwnerView && flowCurrent && (
            <div className={`cc-status ${flowCurrent.kind}`} data-state="running">
              <MascotFace mood={flowCurrent.kind === "think" ? "think" : "work"} />
              {flowCurrent.kind === "think" ? (
                /* 思考态文案走「文字扫光」（移植 Text Shimmer）；行扫光由 CSS 在 think 态关掉 */
                <TextShimmer className="cc-label">{MASCOT_LABELS.think}</TextShimmer>
              ) : (
                <span className="cc-label">{MASCOT_LABELS.work}</span>
              )}
              <span className="cc-sep" aria-hidden="true" />
              {flowCurrent.kind === "think" ? (
                /* 详情行一起扫：长句子才有面积，单扫标签（4 个字）用户看不出动静 */
                <TextShimmer className="cc-detail">{flowCurrent.text}</TextShimmer>
              ) : (
                <span className="cc-detail">{flowCurrent.text}</span>
              )}
            </div>
          )}

          {/* 流式气泡 */}
          {taskOwnerView && streamingText && (
            <ChatMessage
              msg={{ id: "streaming", role: "agent", content: streamingText, timestamp: Date.now() }}
              isLastResult={false}
              streaming={true}
              /* 还没吐出第一个字时的占位「思考中…」→ 文字扫光（真内容一到就退回普通 markdown） */
              shimmer={streamingText.trim() === t("chat.thinking")}
            />
          )}

          {/* 完成后折叠行（点击→预览视图——证据优先，轨迹入口下线） */}
          {!isSending && traceView && flowDone && !previewView && (
            <button className="flow-done-row" onClick={openPreview}>
              <MascotFace mood="done" className="fc-face" />
              <span className="fd-label">{MASCOT_DONE_LABEL} · {st.traceEvents.length} 个阶段</span>
              <span className="fd-arrow">
                查看预览
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="9 18 15 12 9 6" />
                </svg>
              </span>
            </button>
          )}

          {/* 思考转圈（仅当无事件且无文本时） */}
          {taskOwnerView && !streamingText && !flowCurrent && (
            <div className="typing-indicator">
              <MascotFace mood="think" />
              <div className="typing-bubble">
                <span className="typing-dot" /><span className="typing-dot" /><span className="typing-dot" />
              </div>
            </div>
          )}
        </div>
      )}
      {/* 提示词快速跳转条：滚动容器外（chat-view 层）absolute 悬浮——Vue PromptRail 1:1 */}
      {!previewView && !isEmpty && <PromptRail items={railItems} onJump={jumpToPrompt} />}

      {/* 回到底部按钮：滚动容器外（chat-view 层）absolute——Vue 1:1（right 24 / bottom 220，避开输入区）。
          2026-10-07 真机修复：①此前误放在 chat-messages 内 → 随消息滚动、只在会话开头可见、
          滚动中滑过跳转条叠压；②bottom 220 为真机校准值（118 压输入框 → 170 贴沿（统计条有
          数值时底部栈 +15px）→ 220 两种状态下均与输入区保持间距）。 */}
      {showScrollBottom && !previewView && (
        <button className="scroll-bottom-btn" title="回到底部" onClick={() => scrollToBottom(true)}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="6 9 12 15 18 9" />
          </svg>
        </button>
      )}

      {/* Agent 反问卡：占输入区位置（dsh conversation.composer 槽位 1:1） */}
      {!previewView && taskOwnerView && pendingQuestion && (
        <AskQuestionCard
          key={pendingQuestion.seq}
          pending={{ key: `${pendingQuestion.key}-${pendingQuestion.seq}`, questions: pendingQuestion.questions }}
          onAnswer={(answer) => sendAnswer(pendingQuestion.key, answer)}
          onCancel={() => {
            setPendingQuestion(null);
            appendAgentMessage("已取消本次选择。可以重新上传工程，或直接告诉我要处理哪一篇。");
          }}
        />
      )}

      {/* 底部输入区（别的会话的问答案不挡当前输入区） */}
      {!previewView && (!pendingQuestion || !taskOwnerView) && (
        <>
          {/* 角色确认条（2026-10-10 发送时判定）：weak 弱判定 / conflict 冲突（推荐交换）/ single 单模板拦一次 */}
          {roleConfirm && (roleConfirmKind === "single" ? !!selectedFile : !!(selectedFile && selectedSpecFile)) && (
            <div className="role-confirm-bar">
              <span className="rcb-text">
                {roleConfirmKind === "conflict"
                  ? t("chat.roleConflictLead", { doc: selectedFile?.name ?? "", spec: selectedSpecFile?.name ?? "" })
                  : roleConfirmKind === "single"
                    ? t("chat.singleTemplateLead", { doc: selectedFile?.name ?? "" })
                    : t("chat.roleConfirmLead", { doc: selectedFile?.name ?? "", spec: selectedSpecFile?.name ?? "" })}
              </span>
              {roleConfirmKind === "conflict" ? (
                <>
                  <button className="rcb-btn" onClick={() => void resolveRoleConfirm("swap")}>
                    {t("chat.roleConfirmSwap")}
                  </button>
                  <button className="rcb-btn rcb-quiet" onClick={() => void resolveRoleConfirm("ok")}>
                    {t("chat.roleConfirmOk")}
                  </button>
                </>
              ) : roleConfirmKind === "single" ? (
                <>
                  <button className="rcb-btn" onClick={() => setRoleConfirm(false)}>
                    {t("chat.singleTemplateGoUpload")}
                  </button>
                  <button
                    className="rcb-btn rcb-quiet"
                    onClick={() => {
                      setRoleConfirm(false);
                      roleConfirmedRef.current = true;
                      void runSend();
                    }}
                  >
                    {t("chat.singleTemplateAsDoc")}
                  </button>
                </>
              ) : (
                <>
                  <button className="rcb-btn" onClick={() => void resolveRoleConfirm("ok")}>
                    {t("chat.roleConfirmOk")}
                  </button>
                  <button className="rcb-btn" onClick={() => void resolveRoleConfirm("swap")}>
                    {t("chat.roleConfirmSwap")}
                  </button>
                </>
              )}
              {roleConfirmKind !== "single" && (
                <button className="rcb-btn rcb-cancel" onClick={() => setRoleConfirm(false)}>
                  {t("chat.roleConfirmCancel")}
                </button>
              )}
            </div>
          )}
          <style>{roleConfirmCss}</style>
          <ChatInput
          value={inputText}
          onChange={setInputText}
          onSend={handleSend}
          onStop={handleStop}
          isSending={isSending}
          selectedTemplate={selectedYamlTemplate}
          yamlTemplates={yamlTemplates}
          onSelectTemplate={selectTemplate}
          selectedFile={selectedFile}
          selectedSpecFile={selectedSpecFile}
          onFilePicked={(f) => onFileSelected(f)}
          onFileRemove={onFileRemove}
          onSpecPicked={(f) => void applySpecFile(f)}
          onSpecRemove={onSpecRemove}
          selectedReportFile={selectedReportFile}
          onReportPicked={(f) => void applyReportFile(f)}
          onReportRemove={() => setSelectedReportFile(null)}
          availablePacks={availablePacks}
          selectedPack={selectedSpecPack}
          onPackSelect={pickPack}
          onOpenPlus={() => setShowPlusMenu(!showPlusMenu)}
          onToggleRole={toggleRole}
          onPasteFiles={(files) => void intakeFiles(files)}
          onRemovePack={(packId) => void removeUserPack(packId)}
          formatFileSize={formatFileSize}
          onSpecFileInput={onSpecFileInput}
          onImagePicked={(f) => onFileSelected(f)}
          onLatexPicked={(f) => onFileSelected(f)}
          onLatexFolderPicked={(path) => {
            setSelectedFolder(path);
            setSelectedFile(null);
            setShowPlusMenu(false);
          }}
          selectedFolder={selectedFolder}
          onFolderRemove={() => setSelectedFolder(null)}
          freeRemaining={freeRemaining}
          isMember={isMember}
        >
          {/* 模型选择器：Vue 1:1 位置=输入行内右侧（.input-trailing），非顶栏 */}
          <div className="input-trailing-slot">
            <ModelPicker
              convId={st.activeConversationId}
              model={convModel}
              effort={convEffort}
              cloudMember={(isMember && !isByok) || getEngineMode() === "cloud"}
              onChangeModel={(id) => {
                setConvModel(id);
                if (st.activeConversationId) localStorage.setItem(`earlyz-conv-${st.activeConversationId}-model`, id);
              }}
              onChangeEffort={(level) => {
                setConvEffort(level);
                if (st.activeConversationId) localStorage.setItem(`earlyz-conv-${st.activeConversationId}-effort`, level);
              }}
            />
          </div>
        </ChatInput>
        </>
      )}

      {/* 输入框下方常驻统计：三个语义组，未知占位；仅真实发送态提示统计中。 */}
      {!previewView && <TaskStatsBar items={statItems} running={taskOwnerView} />}

      {/* 拖拽上传遮罩 */}
      {dragDepth > 0 && (
        <DragDropUpload
          active={dragDepth > 0}
          depth={dragDepth}
          onDropFiles={intakeFiles}
          onDragEnter={onDragEnter}
          onDragLeave={onDragLeave}
          onDragOver={onDragOver}
        />
      )}
    </div>
  );
}
