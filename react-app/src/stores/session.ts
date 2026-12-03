// 会话 store：自 Vue 版 composables/session.ts 1:1 平移 → zustand
// 注意：activeConversationId 同步到 session-bus（api.ts 取 X-Conv-ID 用，单向注入）
// nextTick 替换为 requestAnimationFrame（React 渲染等待）
import { create } from "zustand";
import { invoke } from "@/lib/tauri";
import { setActiveConversationId } from "@/lib/session-bus";
import { useIndicatorsStore } from "@/stores/indicators";

/* ═══ 类型 ═══ */

export interface ConversationItem {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ChatMessageItem {
  id: string;
  role: "user" | "agent";
  content: string;
  timestamp: number;
  file?: { name: string; size: number };
  /** 服务端已上传文档路径（2026-08-26 持久化——重启后恢复文档指针，免重复上传） */
  filePath?: string | null;
  spec?: { name: string; size: number };
  result?: {
    success: boolean;
    filename?: string;
    /** 产物服务端路径（2026-09-23 持久化补全——预览「改后」基准） */
    file_path?: string;
    stats?: Record<string, unknown>;
    planDetails?: Array<{ action: string; source: string; risk: string }>;
    /** 本次处理逐项明细（fix_details 结构化下发 → dsh 式行列表渲染） */
    fixDetails?: Array<{ label: string; count?: number }>;
    /** 本次改动日志 */
    changes?: string[];
    /** 失败文案 */
    error?: string;
    [k: string]: unknown;
  };
  errors?: Array<{ message: string; suggestion: string }>;
  diagnostics?: Array<{
    code: string;
    action_index: number;
    severity: string;
    detail: string;
    expected?: unknown;
    actual?: unknown;
    suggestion?: string;
  }>;
  saved?: boolean;
}

export interface TraceEvent {
  id: number;
  type: "status" | "error" | "done" | "stage" | "action";
  text: string;
  ts: number;
  phase: string;
  detail?: Record<string, unknown>;
}

export interface TraceStats {
  elapsed_s?: number;
  actions?: number;
  success?: boolean;
  llm?: {
    requests?: number;
    prompt_tokens?: number;
    completion_tokens?: number;
    cache_hit_tokens?: number;
    actual_tokens?: number;
    duration_ms?: number;
    first_token_avg_ms?: number;
  };
}

export interface TraceProgress {
  actions: number;
  elapsed: number;
  /** 最近一次进度事件到达时刻（客户端毫秒）——统计条本地推进基准（2026-10-08） */
  at?: number;
}

/* ═══ Store ═══ */

interface SessionState {
  /** 当前活跃会话（null = 尚未创建） */
  activeConversationId: number | null;
  /** 会话切换加载中 */
  conversationLoading: boolean;
  conversations: ConversationItem[];
  /** 「新建排版」通知 ChatView 重置对话 */
  newSessionTick: number;
  /** 排版历史变更信号 */
  recordsTick: number;
  /** 待选模板（模板市场点击后预选） */
  pendingTemplate: string | null;

  chatMessages: ChatMessageItem[];
  chatFilePath: string | null;
  chatTemplate: string;

  chatIsSending: boolean;
  chatStreamingText: string;
  chatStreamingStatus: string;
  chatStreamError: string;
  chatAbortStream: (() => void) | null;
  /** 每次开始/停止/重置任务都递增；旧异步回调不得覆盖新任务状态。
   *  2026-10-08：切会话【不再】递增——任务跨会话存活（切走再切回不吞回复）。 */
  chatTaskGeneration: number;
  /** 运行中任务归属的会话 id（气泡/轨迹/完成行按归属渲染；完成按归属落库） */
  chatTaskConvId: number | null;

  traceEvents: TraceEvent[];
  traceStats: TraceStats;
  traceProgress: TraceProgress | null;

  refreshRecords: () => void;
  setPendingTemplate: (tpl: string | null) => void;
  pushTraceEvent: (
    type: TraceEvent["type"],
    text: string,
    detail?: Record<string, unknown>,
  ) => void;
  resetTrace: () => void;
  updateTraceProgress: (ev: Record<string, unknown>) => void;
  finishTraceStats: (stats: Record<string, unknown> | undefined) => void;
  resetChatTaskState: () => void;
}

/** 模块级计数器（非响应式） */
let traceSeq = 0;

export const useSessionStore = create<SessionState>()((set, get) => ({
  activeConversationId: null,
  conversationLoading: false,
  conversations: [],
  newSessionTick: 0,
  recordsTick: 0,
  pendingTemplate: null,

  chatMessages: [],
  chatFilePath: null,
  chatTemplate: "论文",

  chatIsSending: false,
  chatStreamingText: "",
  chatStreamingStatus: "",
  chatStreamError: "",
  chatAbortStream: null,
  chatTaskGeneration: 0,
  chatTaskConvId: null,

  traceEvents: [],
  traceStats: {},
  traceProgress: null,

  refreshRecords: () => set((s) => ({ recordsTick: s.recordsTick + 1 })),
  setPendingTemplate: (tpl) => set({ pendingTemplate: tpl }),

  pushTraceEvent: (type, text, detail) => {
    let phase = classifyPhase(text);
    if (type === "stage" && detail?.phase) phase = String(detail.phase);
    if (type === "action") phase = "compile";
    set((s) => ({
      traceEvents: [
        ...s.traceEvents,
        { id: ++traceSeq, type, text, ts: Date.now(), phase, detail },
      ],
    }));
  },

  resetTrace: () => {
    traceSeq = 0;
    set({ traceEvents: [], traceStats: {}, traceProgress: null });
  },

  updateTraceProgress: (ev) =>
    set({
      traceProgress: {
        actions: Number(ev.actions ?? 0),
        elapsed: Number(ev.elapsed ?? 0),
        at: Date.now(),
      },
    }),

  finishTraceStats: (stats) => {
    const llm = (stats?.llm ?? {}) as Record<string, unknown>;
    set({
      traceStats: {
        elapsed_s: Number(stats?.elapsed_s ?? 0) || undefined,
        actions: Number(stats?.actions ?? 0) || undefined,
        success: Boolean(stats?.success) || undefined,
        llm: {
          requests: Number(llm.requests ?? 0) || undefined,
          prompt_tokens: Number(llm.prompt_tokens ?? 0) || undefined,
          completion_tokens: Number(llm.completion_tokens ?? 0) || undefined,
          cache_hit_tokens: Number(llm.cache_hit_tokens ?? 0) || undefined,
          actual_tokens: Number(llm.actual_tokens ?? 0) || undefined,
          duration_ms: Number(llm.duration_ms ?? 0) || undefined,
          first_token_avg_ms: Number(llm.first_token_avg_ms ?? 0) || undefined,
        },
      },
      traceProgress: null,
    });
  },

  resetChatTaskState: () => {
    const aborter = get().chatAbortStream;
    aborter?.();
    set((s) => ({
      chatTaskGeneration: s.chatTaskGeneration + 1,
      chatAbortStream: null,
      chatTaskConvId: null,
      chatIsSending: false,
      chatStreamingText: "",
      chatStreamingStatus: "",
      chatStreamError: "",
      traceEvents: [],
      traceStats: {},
      traceProgress: null,
    }));
  },
}));

/** 模块级便捷函数（供组件直接 import；store 内同名方法亦可调用） */
export const pushTraceEvent = (
  type: TraceEvent["type"],
  text: string,
  detail?: Record<string, unknown>,
) => useSessionStore.getState().pushTraceEvent(type, text, detail);

export const updateTraceProgress = (ev: Record<string, unknown>) =>
  useSessionStore.getState().updateTraceProgress(ev);

export const finishTraceStats = (stats: Record<string, unknown> | undefined) =>
  useSessionStore.getState().finishTraceStats(stats);

/* ═══ 纯函数（阶段判定） ═══ */

/** 阶段判定：status 文本 → 任务阶段（轨迹卡的图标/着色依据） */
export function classifyPhase(text: string): string {
  if (/模板|拆解|分析|识别|解析/.test(text)) return "analyze";
  if (/排|编译|转换|生成|config|apply|规则/.test(text)) return "compile";
  if (/验证|校验|lint|verif|检查/.test(text)) return "verify";
  if (/渲染|导出|PDF/.test(text)) return "render";
  if (/诊断|诊断包/.test(text)) return "diagnose";
  if (/图|表|图片|公式/.test(text)) return "format";
  return "agent";
}

/* ═══ 会话持久化（SQLite → Rust invoke，逻辑与 Vue 版逐行一致） ═══ */

/* 探针/支持调试钩子（CDP 探针读取会话清单/任务态用；客户端本身不受信，无风控影响） */
if (typeof window !== "undefined") {
  (window as unknown as Record<string, unknown>).__ezSession = useSessionStore;
}

/** 设置活跃会话并同步 session-bus */
function setActiveConv(convId: number | null) {
  useSessionStore.setState({ activeConversationId: convId });
  setActiveConversationId(convId);
}

/** 保存一条消息到 SQLite */
async function persistMessage(
  msg: ChatMessageItem,
  touch: boolean = true,
  convIdOverride: number | null = null,
): Promise<number | null> {
  const convId = convIdOverride ?? useSessionStore.getState().activeConversationId;
  if (convId === null) return null;
  try {
    await invoke("add_message", {
      convId,
      role: msg.role,
      content: msg.content,
      fileName: msg.file?.name ?? null,
      fileSize: msg.file?.size ?? null,
      filePath: msg.filePath ?? null,
      resultSuccess: msg.result?.success ?? null,
      resultFilename: msg.result?.filename ?? null,
      resultStatsJson: msg.result?.stats ? JSON.stringify(msg.result.stats) : null,
      // 2026-09-23 持久化补全：预览/改动清单/排版依据重启、切会话不丢
      planDetailsJson: msg.result?.planDetails ? JSON.stringify(msg.result.planDetails) : null,
      changesJson: msg.result?.changes ? JSON.stringify(msg.result.changes) : null,
      resultFilePath: msg.result?.file_path ?? null,
      resultError:
        typeof msg.result?.error === "string"
          ? msg.result.error
          : typeof msg.result?.message === "string"
            ? msg.result.message
            : null,
      errorsJson: msg.errors ? JSON.stringify(msg.errors) : null,
      // 发新消息 touch=true（置顶列表）；切换会话/新建前的批量历史保存 touch=false
      touch,
    });
    msg.saved = true;
    return convId;
  } catch (e) {
    console.warn("保存消息失败:", e);
    return null;
  }
}

/**
 * 保存当前内存中【未落盘】的消息到 SQLite（切换会话/新建会话前调用）。
 * 已加载/已保存的消息（saved=true）跳过——避免每次切换全量重插
 * （曾出现单会话 4.5 万条重复）。
 */
async function persistAllMessages(): Promise<void> {
  const convId = useSessionStore.getState().activeConversationId;
  if (convId === null) return;
  for (const msg of useSessionStore.getState().chatMessages) {
    if (msg.saved) continue;
    await persistMessage(msg, false);
    msg.saved = true;
  }
}

/** 从 SQLite 加载会话的消息到内存 */
async function loadMessages(convId: number): Promise<ChatMessageItem[]> {
  try {
    const raw = await invoke<unknown[]>("get_messages", { convId });
    if (!Array.isArray(raw)) return [];
    return raw.map((item: unknown): ChatMessageItem => {
      const r = item as Record<string, unknown>;
      return {
        id: String(r.id),
        role: r.role as "user" | "agent",
        content: (r.content as string) || "",
        timestamp: (r.timestamp as number) || Date.now(),
        file: r.file_name
          ? { name: r.file_name as string, size: (r.file_size as number) ?? 0 }
          : undefined,
        filePath: (r.file_path as string) ?? undefined,
        result: r.result_filename || r.result_file_path
          ? {
              success: !!r.result_success,
              filename: (r.result_filename as string) ?? undefined,
              file_path: (r.result_file_path as string) ?? undefined,
              stats: r.result_stats_json
                ? JSON.parse(r.result_stats_json as string)
                : undefined,
              planDetails: r.plan_details_json
                ? JSON.parse(r.plan_details_json as string)
                : undefined,
              changes: r.changes_json
                ? JSON.parse(r.changes_json as string)
                : undefined,
              error: (r.result_error as string) ?? undefined,
            }
          : undefined,
        errors: r.errors_json
          ? JSON.parse(r.errors_json as string)
          : undefined,
        // DB 已有的消息标记已保存——切换会话时只保存新增的，绝不重复插入
        saved: true,
      };
    });
  } catch (e) {
    console.warn("加载消息失败:", e);
    return [];
  }
}

/** 加载侧边栏会话列表 */
export async function loadConversationList(): Promise<void> {
  try {
    const raw = await invoke<unknown[]>("list_conversations", { limit: 50 });
    useSessionStore.setState({
      conversations: Array.isArray(raw) ? (raw as ConversationItem[]) : [],
    });
  } catch (e) {
    console.warn("加载会话列表失败:", e);
    useSessionStore.setState({ conversations: [] });
  }
}

/** React 渲染等待：等价 Vue nextTick */
function nextFrame(): Promise<void> {
  return new Promise((r) => requestAnimationFrame(() => r()));
}

/* ═══ 会话操作（逐行平移 Vue 版） ═══ */

/**
 * 新建会话：先保存当前会话消息 → 创建新 DB 记录 → 清空内存。
 */
/**
 * 静默挂接新会话：只建 DB 记录 + 绑定 activeConv + 插列表，**不动聊天内存状态**。
 * 自动建会话（首条消息落库）用它；整套清场语义只属于「新建排版」按钮（createSession）。
 */
async function attachNewConversation(): Promise<ConversationItem | null> {
  bumpUserSessionEpoch();
  try {
    const conv = await invoke<ConversationItem>("create_conversation", {
      title: null,
    });
    setActiveConv(conv.id);
    // 立即插到列表最前面（不等 DB 重查，避免同一秒内顺序不确定）
    useSessionStore.setState((s) => ({
      conversations: [conv, ...s.conversations],
    }));
    try {
      localStorage.setItem("earlyz-active-conv", String(conv.id));
    } catch {
      /* ignore */
    }
    return conv;
  } catch (e) {
    console.warn("创建会话失败:", e);
    return null;
  }
}

export async function createSession(): Promise<void> {
  bumpUserSessionEpoch();
  const state = useSessionStore.getState();

  // 1. 如果已有活跃会话，保存当前消息
  if (state.activeConversationId !== null) {
    await persistAllMessages();
  }

  // 2. 创建新会话
  const conv = await attachNewConversation();
  if (!conv) return;

  // 3. 清空内存状态。
  //    ⚠️ 运行中任务跨会话存活（2026-10-10 修复「新建会话吞内容」）：任务在跑时
  //    只清「视图层」（新会话本来就空白），【不】动任务态——旧实现代际+1 + 清空
  //    streaming/trace + 丢弃 abort 句柄（还不调用）：回调全被 isCurrentTask() 丢弃、
  //    done 永不落库、已流出内容永久被吞，且服务端任务白白空转。与切会话同语义：
  //    回调按 chatTaskConvId 归属渲染/落库，切回原会话即可见完整内容。
  if (useSessionStore.getState().chatIsSending) {
    useSessionStore.setState({ chatMessages: [], chatFilePath: null });
  } else {
    useSessionStore.setState((s) => ({
      chatMessages: [],
      chatFilePath: null,
      chatTaskGeneration: s.chatTaskGeneration + 1,
      chatAbortStream: null,
      chatTaskConvId: null,
      chatIsSending: false,
      chatStreamingText: "",
      chatStreamingStatus: "",
      chatStreamError: "",
      traceEvents: [],
      traceStats: {},
      traceProgress: null,
    }));
  }

  // 4. 刷新侧边栏
  await loadConversationList();
}

/**
 * 切换到已有会话：保存当前消息 → 加载目标会话消息 → 恢复状态。
 */
export async function switchConversation(convId: number): Promise<void> {
  if (convId === useSessionStore.getState().activeConversationId) return;
  bumpUserSessionEpoch();

  // 1. 保存当前会话消息
  if (useSessionStore.getState().activeConversationId !== null) {
    await persistAllMessages();
  }

  // 2. 记录最后活跃会话
  try {
    localStorage.setItem("earlyz-active-conv", String(convId));
  } catch {
    /* ignore */
  }

  // 3. 任务跨会话存活（2026-10-08「切换吞回复」修复）：切换【不】重置、不中断运行中
  //    的任务——回调继续写入 store，气泡/轨迹按 chatTaskConvId 归属渲染，完成时按
  //    owner 会话落库；切回即可看到完整回复。（旧代码在此把任务代际 +1：全部回调被
  //    isCurrentTask() 丢弃——界面无气泡、done 被吞、回复不落库。）

  // 4. 加载目标会话消息
  //    先立即切状态（列表高亮马上响应点击），再异步加载内容：
  //    加载期间 conversationLoading=true → ChatView 显示 SVG 动画，
  //    下一帧等新消息渲染完成后再关动画（内容多时动画覆盖卡顿）
  setActiveConv(convId);
  // 红点系统 v1：进入会话即视为已看（清「已有新结果」点与「需要你处理」红点）
  useIndicatorsStore.getState().clearConvUnseen(convId);
  useIndicatorsStore.getState().clearConvAttention(convId);
  const t0 = Date.now();
  useSessionStore.setState({ conversationLoading: true });
  try {
    const msgs = await loadMessages(convId);
    useSessionStore.setState({ chatMessages: msgs });
    await nextFrame();
    const elapsed = Date.now() - t0;
    if (elapsed < 200) await new Promise((r) => setTimeout(r, 200 - elapsed));
  } finally {
    useSessionStore.setState({ conversationLoading: false });
  }
  // 2026-08-26 文档指针持久化：重启后从最近消息恢复已上传文档（免重复上传）
  let filePath: string | null = null;
  const msgs = useSessionStore.getState().chatMessages;
  for (let i = msgs.length - 1; i >= 0; i--) {
    if (msgs[i]?.filePath) {
      filePath = msgs[i]!.filePath!;
      break;
    }
  }
  useSessionStore.setState({ chatFilePath: filePath });
}

/** 「新建排版」按钮触发器：创建新会话 + 通知 ChatView 重置 */
export async function triggerNewSession() {
  await createSession();
  useSessionStore.setState((s) => ({ newSessionTick: s.newSessionTick + 1 }));
}

/** 删除会话 */
export async function deleteConversation(convId: number): Promise<void> {
  try {
    await invoke("delete_conversation", { convId });
    useIndicatorsStore.getState().clearConvUnseen(convId);
    useIndicatorsStore.getState().clearConvAttention(convId);
    const st = useSessionStore.getState();
    // 运行中任务的归属会话被删除：内容归宿已不存在 → 唯一该硬停的场景。
    //（2026-10-10：改为引用 resetChatTaskState——它才真正调用 chatAbortStream；
    // 旧实现只丢弃句柄不叫停：客户端空读、服务端任务白转。）
    if (st.chatTaskConvId === convId && st.chatIsSending) {
      st.resetChatTaskState();
    } else if (st.chatTaskConvId === convId) {
      useSessionStore.setState({ chatTaskConvId: null });
    }
    // 查看中的会话被删除：只清视图。任务不属于它时【绝不】碰任务态——
    // 旧实现在此无脑清任务，导致「删别的会话、跑着的任务被连坐」。
    if (st.activeConversationId === convId) {
      setActiveConv(null);
      useSessionStore.setState({ chatMessages: [], chatFilePath: null });
    }
    await loadConversationList();
  } catch (e) {
    console.warn("删除会话失败:", e);
  }
}

/**
 * 应用启动时调用：加载上次活跃会话（如有）。
 *
 * 2026-10-17（冷启动竞态修复）：启动恢复是「读库 → 读 localStorage → 切会话」三段异步，
 * 用户在这期间点品牌/新建排版会先建出一个空会话、随后恢复逻辑又把它切走——表现为
 * 「多一个空会话、首条消息落到另一个会话」。修法：记录用户主动操作的代际，恢复流程
 * 在 await 之后发现代际变了就不再覆盖；已有活跃会话时同样不覆盖。
 */
let userSessionEpoch = 0;

function bumpUserSessionEpoch(): void {
  userSessionEpoch += 1;
}

export async function initSessionPersistence(): Promise<void> {
  const epochAtStart = userSessionEpoch;
  await loadConversationList();
  if (userSessionEpoch !== epochAtStart) return;
  if (useSessionStore.getState().activeConversationId !== null) return;

  const lastConvId = (() => {
    try {
      const v = localStorage.getItem("earlyz-active-conv");
      return v ? Number(v) : null;
    } catch {
      return null;
    }
  })();

  const { conversations } = useSessionStore.getState();
  if (lastConvId && conversations.some((c) => c.id === lastConvId)) {
    await switchConversation(lastConvId);
  } else if (conversations.length > 0) {
    // 有旧会话但 localStorage 没记录 → 恢复最新的
    await switchConversation(conversations[0]!.id);
  }
}

/**
 * 消息持久化钩子：ChatView 在用户消息和 Agent 回复后调用，保存到 SQLite。
 * 调用时机：handleSend 中 push 两条消息后、onDone 中 push 最终回复后。
 */
export async function onMessageAdded(
  msg: ChatMessageItem,
  convId?: number | null,
): Promise<number | null> {
  // 显式 convId（任务归属会话）：直接落库到该会话，与当前视图无关
  //（2026-10-08「切会话吞回复」修复——完成时用户在看别的会话也要存对地方）。
  if (convId != null) return persistMessage(msg, true, convId);
  // 首次发送消息时自动创建会话——必须走静默挂接：此前误走 createSession 的整套清场，
  // 会当场抹掉刚发的用户消息与发送态（表现为「发送后页面空白、只有统计条在动、
  // 结束只蹦出最后一条回复」，2026-09-27 实锤）。串行锁防两条消息并发各建一个会话。
  if (useSessionStore.getState().activeConversationId === null) {
    pendingAttach ??= attachNewConversation().finally(() => {
      pendingAttach = null;
    });
    const conv = await pendingAttach;
    // 落库目标 = 新建出的会话本身（2026-10-08：不能读「此刻的 active」——用户在
    // 挂接完成前后切了会话时，用户消息会被写进错误会话）
    if (conv) return persistMessage(msg, true, conv.id);
  }
  return persistMessage(msg);
}
let pendingAttach: Promise<ConversationItem | null> | null = null;

/** 重命名会话（Rust update_conversation_title 已有；Vue 侧漏接，React 补齐：双击侧栏会话项触发） */
export async function renameConversation(convId: number, title: string): Promise<void> {
  const t = title.trim();
  if (!t) return;
  try {
    await invoke("update_conversation_title", { convId, title: t });
    useSessionStore.setState((s) => ({
      conversations: s.conversations.map((c) => (c.id === convId ? { ...c, title: t } : c)),
    }));
  } catch (e) {
    console.warn("重命名会话失败:", e);
  }
}

/** 首条用户消息自动生成会话标题（取消息前 24 字；对标主流 AI 助手，Rust create_conversation title 传参实现） */
export async function ensureConversationTitle(
  firstMessage: string,
  convIdOverride?: number | null,
): Promise<void> {
  const state = useSessionStore.getState();
  // 归属会话显式传入（2026-10-08）：自动建会话的标题绝不落到切换后的新会话上
  const convId = convIdOverride ?? state.activeConversationId;
  if (!convId) return;
  const conv = state.conversations.find((c) => c.id === convId);
  if (!conv || (conv.title !== "新对话" && conv.title !== "New Chat")) return;
  const t = firstMessage.replace(/\s+/g, " ").trim().slice(0, 24) || conv.title;
  if (t === conv.title) return;
  await renameConversation(convId, t);
}
