/**
 * ProviderManager — 模型供应商管理（模型配置重构 P1/M3，2026-10-11）
 *
 * 1:1 对齐 dsh 的模型设置范式（CustomProviderCard / ModelListEditor）：
 *  · 供应商列表：名称 / 来源徽标 / 当前模型 / Key 状态 / 上次测试结果；使用中项高亮
 *  · 添加入口三类：① 预置厂商 ② 本机服务（Ollama / LM Studio / vLLM / llama.cpp / cc-switch 路由）③ 自定义接入
 *  · 表单逐字段就地报错（地址 http/https 规则、必填、模型非空），失败点名字段而不是提交后才知道
 *  · 「获取模型」把服务端返回当候选集，用户勾选「采用」，不覆盖已有行（dsh 同款：已配置的默认不勾选）
 *  · 编辑时 Key 留空 = 保持不变；本机 / 路由端点无 Key 直连（占位满足 SDK）
 *
 * 数据面（contract = 后端 v2，提交 7efc141 + 9b1e539）：
 *  GET  /api/llm-config               → public_config（providers[] 公开形状，无明文 Key）
 *  POST /api/llm-config {action:...}  → upsert / activate / delete
 *  POST /api/llm-test   {profile_id}  → 测已存供应商（Key 归属校验 + 无 Key 端点占位）
 *  POST /api/llm-models {profile_id}  → 按已存供应商拉模型
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  activateLlmProvider,
  applyLlmImports,
  deleteLlmProvider,
  exportLlmConfig,
  fetchLlmModels,
  getLlmConfig,
  getLlmProviders,
  scanLlmImports,
  testLlmConnection,
  upsertLlmProvider,
  type LlmConfig,
  type LlmFollowPreview,
  type LlmImportCandidate,
  type LlmImportSource,
  type LlmModelItem,
  type LlmProfile,
  type LlmProvider,
} from "@/lib/api";
import { PasswordInput } from "@/components/PasswordInput";
import { notify } from "@/lib/notify";

// ── 工具 ──────────────────────────────────────────────────────────
function errText(e: unknown): string {
  return e && typeof e === "object"
    ? String((e as { message?: unknown })?.message || (e as { error?: unknown })?.error || JSON.stringify(e))
    : String(e || "?");
}
function normUrl(u: string): string {
  return (u || "").trim().replace(/\/+$/, "").toLowerCase();
}
/** 长路径折叠为 ~/…（导入来源路径展示用） */
function shortenPath(p: string): string {
  const m = /^[A-Za-z]:[\\/]Users[\\/][^\\/]+/.exec(p || "");
  return m ? "~" + p.slice(m[0].length) : String(p || "");
}
/** 本机 / 局域网主机（与后端 validate_base_url 同一规则） */
function isLocalHost(host: string): boolean {
  const h = host.toLowerCase();
  return (
    h === "localhost" || h === "127.0.0.1" || h === "::1" ||
    h.startsWith("192.168.") || h.startsWith("10.") ||
    /^172\.(1[6-9]|2\d|3[01])\./.test(h)
  );
}
/** 地址是否指向本机/局域网（Key 可空：本机端点自行鉴权） */
function isLocalUrl(url: string): boolean {
  try {
    return isLocalHost(new URL(url.trim()).hostname);
  } catch {
    return false;
  }
}

const SRC_LABEL: Record<LlmProfile["source"], string> = {
  builtin: "内置", preset: "预置", custom: "自定义", local: "本机", route: "本机路由",
  follow: "跟随 cc-switch",
};
const REGION_LABEL: Record<string, string> = { cn: "国内", global: "海外", aggregator: "聚合", custom: "自定义" };

const WIN_OPTIONS: { v: number | null; label: string }[] = [
  { v: null, label: "默认窗口" },
  { v: 64000, label: "64K" },
  { v: 128000, label: "128K" },
  { v: 256000, label: "256K" },
  { v: 512000, label: "512K" },
  { v: 1000000, label: "1M" },
];

/** 窗口值 → 界面标签（`1000000` → `1M`）；未设置 → 空串 */
const winLabel = (v?: number | null): string =>
  v ? WIN_OPTIONS.find((o) => o.v === v)?.label ?? `${Math.round(v / 1000)}K` : "";

/** 导入清单里的模型显示：`deepseek-flash` + 1M 上下文 → `deepseek-flash · 1M` */
const modelLabel = (id: string, wins?: Record<string, number>): string => {
  const w = winLabel(wins?.[id]);
  return w ? `${id} · ${w}` : id;
};

/** 本机服务预设（M4 四预设卡） */
interface LocalSource {
  key: string; name: string; note: string;
  source: LlmProfile["source"]; base_url: string; protocol: LlmProfile["protocol"];
  autoFetch: boolean;
  followSlot?: "claude" | "codex";   // M7：跟随 cc-switch 的槽位
}
const LOCAL_SOURCES: LocalSource[] = [
  { key: "ollama", name: "Ollama", note: "本机 11434 · 先运行 ollama serve", source: "local", base_url: "http://127.0.0.1:11434/v1", protocol: "chat_completions", autoFetch: true },
  { key: "lmstudio", name: "LM Studio", note: "本机 1234 · 需开启本地服务", source: "local", base_url: "http://127.0.0.1:1234/v1", protocol: "chat_completions", autoFetch: true },
  { key: "vllm", name: "vLLM", note: "本机 8000 · vllm serve 启动", source: "local", base_url: "http://127.0.0.1:8000/v1", protocol: "chat_completions", autoFetch: true },
  { key: "llamacpp", name: "llama.cpp", note: "本机 8080 · llama-server 启动", source: "local", base_url: "http://127.0.0.1:8080/v1", protocol: "chat_completions", autoFetch: true },
];

/** M7：与 cc-switch 协作的接入方式（跟随 = 不用它常驻；路由 = 需要它常驻） */
const CCS_SOURCES: LocalSource[] = [
  { key: "follow-claude", name: "跟随 cc-switch · Claude 槽", note: "在它里面切谁，早睡就用谁", source: "follow", base_url: "", protocol: "anthropic_messages", autoFetch: false, followSlot: "claude" },
  { key: "follow-codex", name: "跟随 cc-switch · Codex 槽", note: "适合 OpenAI 兼容供应商", source: "follow", base_url: "", protocol: "chat_completions", autoFetch: false, followSlot: "codex" },
  { key: "route-claude", name: "经 cc-switch 路由 · Claude 槽", note: "需要 cc-switch 保持运行", source: "route", base_url: "http://127.0.0.1:15721", protocol: "anthropic_messages", autoFetch: false },
  { key: "route-codex", name: "经 cc-switch 路由 · Codex 槽", note: "需要 cc-switch 保持运行", source: "route", base_url: "http://127.0.0.1:15721/v1", protocol: "chat_completions", autoFetch: true },
];

/** 跟随槽位的展示名 */
const FOLLOW_SLOT_LABEL: Record<string, string> = { claude: "Claude 槽", codex: "Codex 槽" };

/** 错误分诊：把底层错误归到可执行的用户话术（M4：服务未启动 / 鉴权 / 地址路径 / 网络 分开） */
function triageError(raw: string, fallbackPrefix = ""): string {
  const t = String(raw || "");
  const s = t.toLowerCase();
  if (/connection refused|connecterror|econnrefused|10061|actively refused|拒绝/.test(s))
    return "连不上这个地址：请确认本地服务已启动（如 ollama serve / LM Studio 的本地服务器），或检查地址与端口";
  if (/timed? ?out|timeout|10060|超时/.test(s))
    return "请求超时：服务可能正在加载模型，稍后再点「获取模型」重试";
  if (/401|403|unauthorized|forbidden|invalid[_ ]?api[_ ]?key|authentication|鉴权/.test(s))
    return "鉴权失败：请检查 API Key 是否正确、是否有该服务的使用权限";
  if (/404|not found/.test(s))
    return "接口地址可能不完整：多数服务需要以 /v1 结尾的地址";
  if (/getaddrinfo|name or service not known|11001|dns|resolve/.test(s))
    return "域名解析失败：请检查地址拼写与网络连接";
  if (/ssl|certificate|证书/.test(s))
    return "安全连接失败：请确认 https 地址与证书配置";
  return fallbackPrefix + t;
}

// ── 表单草稿 ──────────────────────────────────────────────────────
interface ModelRow { id: string; window: number | null }
interface Draft {
  mode: "add" | "edit";
  id: string;                    // edit 目标；add 为空
  name: string;
  source: LlmProfile["source"];
  providerPreset: string;        // 旧厂商注册表 id（deepseek 等）
  base_url: string;
  protocol: LlmProfile["protocol"];
  apiKey: string;
  hasKey: boolean;               // 编辑时：已存 Key（占位提示用）
  keyHint: string;
  models: ModelRow[];
  contextWindow: number;
  autoFetch: boolean;            // 本机卡进入后自动拉取
  followSlot: "claude" | "codex"; // M7：跟随 cc-switch 的槽位
  // 交互态
  busy: boolean;
  testing: boolean;
  fetching: boolean;
  testMsg: { ok: boolean; text: string } | null;
  msg: { ok: boolean; text: string } | null;
  candidates: LlmModelItem[] | null;
  candChecked: Record<string, boolean>;
  candQuery: string;
}

function emptyDraft(patch: Partial<Draft>): Draft {
  return {
    mode: "add", id: "", name: "", source: "custom", providerPreset: "",
    base_url: "", protocol: "chat_completions", apiKey: "", hasKey: false, keyHint: "",
    models: [], contextWindow: 128000, autoFetch: false, followSlot: "claude",
    busy: false, testing: false, fetching: false,
    testMsg: null, msg: null, candidates: null, candChecked: {}, candQuery: "",
    ...patch,
  };
}

// ── 校验（与后端 validate_base_url / 模型非空 同一口径） ──────────────
function urlError(url: string): string | null {
  const u = url.trim();
  if (!u) return null; // 空值草稿放行，提交时统一拦
  let parsed: URL;
  try {
    parsed = new URL(u);
  } catch {
    return "接口地址格式不正确（示例：https://api.deepseek.com/v1）";
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "接口地址必须以 http:// 或 https:// 开头";
  }
  if (parsed.protocol === "http:" && !isLocalHost(parsed.hostname)) {
    return "公网地址请使用 https://；http:// 仅支持本机或局域网地址";
  }
  return null;
}
function draftError(d: Draft): string | null {
  if (!d.name.trim()) return "请填写名称";
  if (d.source === "follow") {
    // 跟随 cc-switch：地址与 Key 都由 cc-switch 提供，只需名称 + 至少一个模型
    const ids0 = d.models.map((m) => m.id.trim()).filter(Boolean);
    if (!ids0.length) return "请填写模型名称（可从 cc-switch 里读到的模型直接采用）";
    if (new Set(ids0).size !== ids0.length) return "模型名称有重复";
    return null;
  }
  const u = d.base_url.trim();
  if (!u) return "请填写接口地址";
  const ue = urlError(u);
  if (ue) return ue;
  const ids = d.models.map((m) => m.id.trim()).filter(Boolean);
  if (!ids.length) return "至少填写一个模型名称";
  if (new Set(ids).size !== ids.length) return "模型名称有重复";
  return null;
}

// ── 组件 ─────────────────────────────────────────────────────────
export function ProviderManager({ locked = false }: { locked?: boolean }) {
  const [loading, setLoading] = useState(true);
  const [providers, setProviders] = useState<LlmProfile[]>([]);
  const [activeId, setActiveId] = useState("");
  const [presets, setPresets] = useState<LlmProvider[]>([]);
  const [step, setStep] = useState<"closed" | "pick" | "form" | "import">("closed");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, { ok: boolean; text: string }>>({});
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [imports, setImports] = useState<LlmImportCandidate[] | null>(null);
  const [importSources, setImportSources] = useState<LlmImportSource[]>([]);
  const [importChecked, setImportChecked] = useState<Record<string, boolean>>({});
  const [importBusy, setImportBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [followState, setFollowState] = useState<{ installed: boolean; path: string; slots: Record<string, LlmFollowPreview> } | null>(null);
  const autoFetchFired = useRef(false);

  const refresh = useCallback(async (): Promise<LlmConfig> => {
    const c = await getLlmConfig();
    setProviders(c.providers ?? []);
    setActiveId(c.active_id ?? "");
    return c;
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        await refresh();
      } catch {
        notify("error", "读取模型配置失败");
      } finally {
        setLoading(false);
      }
    })();
    // 预置厂商列表 + 跟随 cc-switch 槽位状态预取（弹层打开即完整，不等异步往返）
    void (async () => {
      try {
        const r = await getLlmProviders();
        setPresets((r.providers ?? []).filter((p) => p.id !== "custom"));
        if (r.follow_cc) setFollowState(r.follow_cc);
      } catch {
        /* 预置列表拉不到不挡自定义入口 */
      }
    })();
  }, [refresh]);

  // ── 打开添加入口 ──
  const openPick = useCallback(async () => {
    setStep("pick");
    try {
      // 预置列表 + 跟随 cc-switch 槽位状态一起刷新（弹层打开即完整）
      const r = await getLlmProviders();
      setPresets((r.providers ?? []).filter((p) => p.id !== "custom"));
      if (r.follow_cc) setFollowState(r.follow_cc);
    } catch {
      /* 预置列表拉不到不挡自定义入口 */
    }
  }, []);

  // ── M5b：从本机既有配置导入（只读扫描；不勾默认项，用户自己选） ──
  const openImport = useCallback(async () => {
    setStep("import");
    setImports(null);
    setImportChecked({});
    try {
      const r = await scanLlmImports();
      if (!r.ok) {
        notify("error", r.error || "扫描失败");
        setImports([]);
        return;
      }
      setImportSources(r.sources ?? []);
      setImports(r.candidates ?? []);
      const preset: Record<string, boolean> = {};
      for (const c of r.candidates ?? []) preset[c.id] = !c.dup && !c.conflict;
      setImportChecked(preset);
    } catch (e) {
      notify("error", "扫描失败：" + errText(e));
      setImports([]);
    }
  }, []);

  const applyImport = async () => {
    const ids = Object.entries(importChecked).filter(([, v]) => v).map(([k]) => k);
    if (!ids.length) {
      notify("error", "请先勾选要导入的条目");
      return;
    }
    setImportBusy(true);
    try {
      const r = await applyLlmImports(ids);
      if (!r.ok || !r.success) {
        notify("error", r.error || "导入失败");
        return;
      }
      const added = r.added?.length ?? 0;
      const skipped = r.skipped ?? [];
      notify("success", skipped.length
        ? `已导入 ${added} 条，跳过 ${skipped.length} 条（${skipped[0].reason}）`
        : `已导入 ${added} 条供应商`);
      await refresh();
      setStep("closed");
    } catch (e) {
      notify("error", "导入失败：" + errText(e));
    } finally {
      setImportBusy(false);
    }
  };

  // ── M6：导出不含 Key 的配置（自查/备份） ──
  const onExport = async () => {
    setExporting(true);
    try {
      const r = await exportLlmConfig();
      if (r.ok && r.path) {
        notify("success", `已导出到 ${r.path}（不含任何 Key）`);
      } else {
        notify("error", r.error || "导出失败");
      }
    } catch (e) {
      notify("error", "导出失败：" + errText(e));
    } finally {
      setExporting(false);
    }
  };

  const startPreset = (p: LlmProvider) => {
    setDraft(emptyDraft({
      mode: "add", name: p.name, source: "preset", providerPreset: p.id,
      base_url: p.base_url, protocol: p.api_mode === "anthropic_messages" ? "anthropic_messages" : "chat_completions",
      models: p.default_model ? [{ id: p.default_model, window: null }] : [],
    }));
    autoFetchFired.current = false;
    setStep("form");
  };
  const startLocal = (s: LocalSource) => {
    const isFollow = s.source === "follow";
    const pre = isFollow ? followState?.slots?.[s.followSlot ?? "claude"] : null;
    // 跟随时把 cc-switch 里读到的模型名直接填上（读不到就让用户手填，不留空烦恼）
    // `deepseek-flash[1M]` 这类标记 = 同一模型的 1M 上下文 → 名字填基础名、窗口跟着填
    const preModels = isFollow && pre?.ok && pre.model
      ? [{ id: pre.model, window: (pre.model_window ?? null) as number | null }] : [];
    setDraft(emptyDraft({
      mode: "add", name: s.name, source: s.source, base_url: s.base_url,
      protocol: s.protocol, autoFetch: s.autoFetch, followSlot: s.followSlot ?? "claude",
      models: preModels,
    }));
    autoFetchFired.current = false;
    setStep("form");
  };
  const startCustom = () => {
    setDraft(emptyDraft({ mode: "add", source: "custom" }));
    autoFetchFired.current = false;
    setStep("form");
  };
  const startEdit = (p: LlmProfile) => {
    if (p.source === "follow") {
      // 打开编辑前刷新一次槽位状态（cc-switch 里可能刚换过供应商）
      void (async () => {
        try {
          const r = await getLlmProviders();
          if (r.follow_cc) setFollowState(r.follow_cc);
        } catch {
          /* 拉不到就沿用旧状态；表单里的说明仍会提示 */
        }
      })();
    }
    setDraft(emptyDraft({
      mode: "edit", id: p.id, name: p.name, source: p.source, providerPreset: p.provider,
      base_url: p.base_url, protocol: p.protocol, hasKey: p.has_key, keyHint: p.key_hint,
      followSlot: p.follow_slot ?? "claude",
      models: (p.models.length ? p.models : p.model ? [p.model] : []).map((id) => ({
        id, window: p.model_windows?.[id] ?? null,
      })),
      contextWindow: p.context_window ?? 128000,
    }));
    autoFetchFired.current = false;
    setStep("form");
  };
  /** 复制为新供应商（配置复制；Key 按供应商分槽，不随复制携带，需在新条目另填） */
  const startDuplicate = (p: LlmProfile) => {
    setDraft(emptyDraft({
      mode: "add", name: `${p.name} 副本`, source: p.source, providerPreset: p.provider,
      base_url: p.base_url, protocol: p.protocol,
      models: (p.models.length ? p.models : p.model ? [p.model] : []).map((id) => ({
        id, window: p.model_windows?.[id] ?? null,
      })),
      contextWindow: p.context_window ?? 128000,
    }));
    autoFetchFired.current = false;
    setStep("form");
  };
  const closeModal = () => {
    setStep("closed");
    setDraft(null);
  };

  const patchDraft = (patch: Partial<Draft>) => {
    setDraft((d) => (d ? { ...d, ...patch } : d));
  };

  // ── 拉取模型（候选集） ──
  const doFetchModels = useCallback(async () => {
    const d = draft;
    if (!d || d.fetching) return;
    let cfg: { provider?: string; base_url?: string; api_key?: string; api_mode?: string; profile_id?: string; follow_slot?: string };
    if (d.source === "follow") {
      // 跟随 cc-switch：地址与 Key 现场从它库里取（Anthropic 槽没有模型列表接口，服务端会给提示）
      cfg = { follow_slot: d.followSlot, api_mode: d.protocol };
    } else {
      const url = d.base_url.trim();
      if (!url) {
        patchDraft({ msg: { ok: false, text: "请先填写接口地址" } });
        return;
      }
      const key = d.apiKey.trim();
      const local = d.source === "local" || d.source === "route" || isLocalUrl(url);
      if (key === "" && !local && !d.hasKey) {
        patchDraft({ msg: { ok: false, text: "请先填写 API Key 再获取模型；也可以直接手动填写模型名" } });
        return;
      }
      const stored = providers.find((p) => p.id === d.id);
      const reuseStored = d.mode === "edit" && !!stored && normUrl(url) === normUrl(stored.base_url) && key === "";
      cfg = reuseStored
        ? { profile_id: d.id, api_mode: d.protocol }
        : {
            provider: d.providerPreset || d.id || "",
            base_url: url,
            api_mode: d.protocol,
            ...(key !== "" ? { api_key: key }
              : local ? { api_key: "test-local-no-key" }
              : {}),
          };
    }
    patchDraft({ fetching: true, msg: null });
    try {
      const r = await fetchLlmModels(cfg);
      if (r.ok && r.models) {
        const known = new Set(d.models.map((m) => m.id.trim()).filter(Boolean));
        const checked: Record<string, boolean> = {};
        for (const m of r.models) checked[m.id] = !known.has(m.id);
        const tail = r.note ? `（${r.note}）` : "";
        setDraft((cur) => (cur ? {
          ...cur, fetching: false, candidates: r.models!, candChecked: checked, candQuery: "",
          msg: { ok: true, text: `已获取 ${r.count || r.models!.length} 个模型${tail}，勾选后点「采用所选」` },
        } : cur));
      } else if (r.manual) {
        patchDraft({ fetching: false, candidates: null, msg: { ok: true, text: r.error || "该服务不提供模型列表，请手动填写模型名" } });
      } else {
        patchDraft({ fetching: false, candidates: null, msg: { ok: false, text: triageError(r.error || "", "获取模型列表失败：") } });
      }
    } catch (e) {
      patchDraft({ fetching: false, msg: { ok: false, text: triageError(errText(e), "获取模型列表失败：") } });
    }
  }, [draft, patchDraft, providers]);

  // 本机卡自动拉取（进表单即试探，失败也给出可执行的提示）
  useEffect(() => {
    if (step !== "form" || !draft || !draft.autoFetch || autoFetchFired.current) return;
    autoFetchFired.current = true;
    void doFetchModels();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, draft?.autoFetch]);

  // 删除确认弹窗：Esc 关闭（与其它弹层同一手感）
  useEffect(() => {
    if (!confirmId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setConfirmId(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirmId]);

  const adoptPicked = () => {
    const d = draft;
    if (!d || !d.candidates) return;
    const rows = [...d.models];
    const known = new Set(rows.map((m) => m.id.trim()).filter(Boolean));
    for (const c of d.candidates) {
      if (d.candChecked[c.id] && !known.has(c.id)) {
        rows.push({ id: c.id, window: null });
        known.add(c.id);
      }
    }
    patchDraft({ models: rows, candidates: null, candChecked: {}, candQuery: "", msg: null });
  };

  // ── 测试连接（草稿直测；跟随 cc-switch 现场解析；本机/路由无 Key 走占位） ──
  const doTest = async () => {
    const d = draft;
    if (!d || d.testing) return;
    const firstModel = d.models.map((m) => m.id.trim()).find(Boolean) || "";
    if (d.source === "follow") {
      if (!firstModel) {
        patchDraft({ msg: { ok: false, text: "测试连接需要一个模型名；若 cc-switch 里没读到，请手动填写" }, testMsg: null });
        return;
      }
      patchDraft({ testing: true, msg: null, testMsg: null });
      try {
        const r = await testLlmConnection({ follow_slot: d.followSlot, model: firstModel, api_mode: d.protocol });
        patchDraft({
          testing: false,
          testMsg: r.ok
            ? { ok: true, text: `连接成功（${r.api_mode_name || "OpenAI 兼容"}）· ${r.model || firstModel}${r.sample ? " · 回复: " + r.sample : ""}` }
            : { ok: false, text: triageError(errText(r.error), "连接失败: ") },
        });
      } catch (e) {
        patchDraft({ testing: false, testMsg: { ok: false, text: triageError(errText(e), "连接失败: ") } });
      }
      return;
    }
    const ue = urlError(d.base_url);
    if (ue) { patchDraft({ msg: { ok: false, text: ue }, testMsg: null }); return; }
    if (!d.base_url.trim() || !firstModel) {
      patchDraft({ msg: { ok: false, text: "测试连接需要接口地址和至少一个模型名" }, testMsg: null });
      return;
    }
    const key = d.apiKey.trim();
    const localTest = d.source === "local" || d.source === "route" || isLocalUrl(d.base_url);
    if (key === "" && !d.hasKey && !localTest) {
      patchDraft({ msg: { ok: false, text: "请先填写 API Key（本机 / 路由端点可留空）" }, testMsg: null });
      return;
    }
    patchDraft({ testing: true, msg: null, testMsg: null });
    try {
      const r = await testLlmConnection({
        provider: d.providerPreset || d.id || "",
        base_url: d.base_url.trim(),
        model: firstModel,
        api_mode: d.protocol,
        ...(key !== "" ? { api_key: key }
          : localTest ? { api_key: "test-local-no-key" }
          : {}),
      });
      patchDraft({
        testing: false,
        testMsg: r.ok
          ? { ok: true, text: `连接成功（${r.api_mode_name || "OpenAI 兼容"}）· ${r.model || firstModel}${r.sample ? " · 回复: " + r.sample : ""}` }
          : { ok: false, text: triageError(errText(r.error), "连接失败: ") },
      });
    } catch (e) {
      patchDraft({ testing: false, testMsg: { ok: false, text: triageError(errText(e), "连接失败: ") } });
    }
  };

  // ── 保存（upsert） ──
  const doSave = async () => {
    const d = draft;
    if (!d || d.busy) return;
    const err = draftError(d);
    if (err) { patchDraft({ msg: { ok: false, text: err } }); return; }
    patchDraft({ busy: true, msg: null });
    try {
      const ids = d.models.map((m) => m.id.trim()).filter(Boolean);
      const windows: Record<string, number> = {};
      for (const m of d.models) {
        const id = m.id.trim();
        if (id && m.window) windows[id] = m.window;
      }
      const profile: Partial<LlmProfile> = {
        ...(d.mode === "edit" ? { id: d.id } : {}),
        name: d.name.trim(),
        source: d.source,
        protocol: d.protocol,
        provider: d.providerPreset,
        base_url: d.source === "follow" ? "" : d.base_url.trim().replace(/\/+$/, ""),
        model: ids[0] || "",
        models: ids,
        context_window: d.contextWindow,
        model_windows: windows,
        ...(d.source === "follow" ? { follow_slot: d.followSlot } : {}),
      };
      const key = d.apiKey.trim();
      // 跟随模式不传 Key（Key 留在 cc-switch 里，早睡不保存）
      const r = await upsertLlmProvider(profile, d.source === "follow" ? undefined : (key !== "" ? key : undefined));
      if (r.success && r.config) {
        setProviders(r.config.providers ?? []);
        setActiveId(r.config.active_id ?? "");
        notify("success", d.mode === "add" ? `已添加「${profile.name}」` : `已保存「${profile.name}」`);
        closeModal();
      } else {
        patchDraft({ busy: false, msg: { ok: false, text: r.error || "保存失败" } });
      }
    } catch (e) {
      patchDraft({ busy: false, msg: { ok: false, text: "保存失败: " + errText(e) } });
    }
  };

  // ── 列表行操作 ──
  const activate = async (p: LlmProfile) => {
    const prev = activeId;
    setActiveId(p.id); // 点击先切状态，反馈即时
    setBusyId(p.id);
    try {
      const r = await activateLlmProvider(p.id);
      if (r.success && r.config) {
        setProviders(r.config.providers ?? []);
        setActiveId(r.config.active_id ?? p.id);
        notify("success", `已切换到「${p.name}」`);
      } else {
        setActiveId(prev);
        notify("error", r.error || "切换失败");
      }
    } catch (e) {
      setActiveId(prev);
      notify("error", "切换失败: " + errText(e));
    } finally {
      setBusyId(null);
    }
  };

  const testRow = async (p: LlmProfile) => {
    setBusyId(p.id);
    try {
      const r = await testLlmConnection({ profile_id: p.id });
      setTestResults((m) => ({
        ...m,
        [p.id]: r.ok
          ? { ok: true, text: `连接正常 · ${r.model || ""}` }
          : { ok: false, text: triageError(errText(r.error), "连接失败: ") },
      }));
    } catch (e) {
      setTestResults((m) => ({ ...m, [p.id]: { ok: false, text: triageError(errText(e), "连接失败: ") } }));
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (p: LlmProfile) => {
    setBusyId(p.id);
    try {
      const r = await deleteLlmProvider(p.id);
      if (r.success && r.config) {
        setProviders(r.config.providers ?? []);
        setActiveId(r.config.active_id ?? "");
        notify("success", `已删除「${p.name}」`);
      } else {
        notify("error", r.error || "删除失败");
      }
    } catch (e) {
      notify("error", "删除失败: " + errText(e));
    } finally {
      setBusyId(null);
      setConfirmId(null);
    }
  };

  // ── 渲染辅助 ──
  // 云端引擎：模型由早睡统一提供 → 这里只说明情况，不渲染任何供应商配置
  const cloudNote = (
    <div className="pv-cloud-note">
      <p className="lock-note">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
          <rect x="3" y="11" width="18" height="11" rx="2" />
          <path d="M7 11V7a5 5 0 0 1 10 0v4" />
        </svg>
        云端引擎使用早睡提供的云端模型，无需配置
      </p>
      <p className="card-sub">
        想用自己的 API Key 或电脑上运行的模型时，在上方「引擎模式」切到「本地引擎」，这里就会显示供应商配置。
      </p>
    </div>
  );

  const modelSummary = (p: LlmProfile): { text: string; warn: boolean } => {
    const cur = p.model || p.models[0] || "";
    if (!cur) return { text: "还没有模型", warn: true };
    const w = winLabel(p.model_windows?.[cur]);
    const tail = (w ? ` · ${w}` : "") + (p.models.length > 1 ? ` · 共 ${p.models.length} 个模型` : "");
    return { text: cur + tail, warn: false };
  };
  const keySummary = (p: LlmProfile): { text: string; warn: boolean } => {
    if (p.source === "follow") {
      if (p.follow && !p.follow.ok) return { text: "cc-switch 未就绪", warn: true };
      return { text: "Key 由 cc-switch 保管", warn: false };
    }
    if (p.source === "local" || p.source === "route" || isLocalUrl(p.base_url)) return { text: "无需 Key", warn: false };
    if (p.has_key) return { text: `Key ${p.key_hint}`, warn: false };
    return { text: "未配置 Key", warn: true };
  };

  const d = draft;
  const candQueryNorm = (d?.candQuery || "").trim().toLowerCase();
  const candidatesVisible = (d?.candidates ?? []).filter((c) =>
    !candQueryNorm || c.id.toLowerCase().includes(candQueryNorm) || (c.name || "").toLowerCase().includes(candQueryNorm),
  );
  const pickedCount = d?.candidates ? d.candidates.filter((c) => d.candChecked[c.id]).length : 0;
  const allPicked = candidatesVisible.length > 0 && candidatesVisible.every((c) => d?.candChecked[c.id]);
  const ue = d ? urlError(d.base_url) : null;
  // M7：跟随 cc-switch 的当前槽位状态（本地状态，打开弹层时已拉取）
  const fv: LlmFollowPreview | null = d && d.source === "follow"
    ? (followState?.slots?.[d.followSlot] ?? null) : null;

  return (
    <section className="card">
      <div className="card-head">
        <h3>模型配置</h3>
        {!locked && (
          <div className="pv-head-actions">
            <button className="btn ghost sm" onClick={() => void openImport()}>导入既有配置</button>
            <button
              className="btn ghost sm"
              onClick={() => void onExport()}
              disabled={exporting}
              title="导出一份不含 Key 的配置，便于自查与备份"
            >
              {exporting ? "导出中…" : "导出配置"}
            </button>
            <button className="btn primary sm" onClick={() => void openPick()} data-guide="set-add-provider">添加供应商</button>
          </div>
        )}
      </div>
      {locked ? (
        cloudNote
      ) : (
        <>
          <p className="card-sub">
            添加多家模型供应商，随时切换使用。API Key 只保存在这台电脑上（系统加密），不会上传；
            本机运行的模型（Ollama / LM Studio 等）连 Key 都不用填；也可以在 cc-switch 里配好 Key，让早睡跟随使用。
          </p>

          {loading ? (
            <div className="empty-line">读取中…</div>
          ) : providers.length === 0 ? (
            <div className="pv-empty">
              还没有供应商。点右上角「添加供应商」：用自己的 API Key 接入云端厂商，或连接本机运行的模型（Ollama / LM Studio 等）。
            </div>
          ) : (
        <div className="pv-list">
          {providers.map((p) => {
            const isActive = p.id === activeId;
            const ms = modelSummary(p);
            const ks = keySummary(p);
            const tr = testResults[p.id];
            return (
              <div key={p.id} className={"pv-card" + (isActive ? " on" : "")}>
                <span className="pv-dot" aria-hidden="true" />
                <div className="pv-info">
                  <div className="pv-name-line">
                    <span className="pv-name">{p.name}</span>
                    <span className={"pv-badge src-" + p.source}>{SRC_LABEL[p.source] || p.source}</span>
                    {isActive && <span className="pv-badge active">使用中</span>}
                  </div>
                  <div className="pv-meta">
                    {p.source === "follow" ? (
                      <span className={"pv-url" + (p.follow && !p.follow.ok ? " warn" : "")}
                        title={p.follow?.ok ? `${p.follow.base_url || ""}` : (p.follow?.error || "")}>
                        {p.follow?.ok
                          ? `跟随 ${FOLLOW_SLOT_LABEL[p.follow_slot || "claude"] || ""} → ${p.follow.name || "cc-switch"}`
                          : `跟随 ${FOLLOW_SLOT_LABEL[p.follow_slot || "claude"] || ""}（${p.follow?.error || "读取失败"}）`}
                      </span>
                    ) : (
                      p.base_url && <span className="pv-url" title={p.base_url}>{p.base_url}</span>
                    )}
                    {p.base_url || p.source === "follow" ? <i>·</i> : null}
                    <span className={ms.warn ? "warn" : ""}>{ms.text}</span>
                    <i>·</i>
                    <span className={ks.warn ? "warn" : ""}>{ks.text}</span>
                    {tr && (
                      <>
                        <i>·</i>
                        <span className={"pv-test " + (tr.ok ? "ok" : "err")} title={tr.text}>{tr.text}</span>
                      </>
                    )}
                  </div>
                </div>
                {!locked && (
                  <div className="pv-actions">
                    {!isActive && (
                      <button className="btn ghost sm" onClick={() => void activate(p)} disabled={busyId === p.id}>使用</button>
                    )}
                    <button className="btn ghost sm" onClick={() => void testRow(p)} disabled={busyId === p.id}>
                      {busyId === p.id ? "处理中…" : "测试"}
                    </button>
                    <button className="btn ghost sm" onClick={() => startEdit(p)}>编辑</button>
                    <button className="btn ghost sm" onClick={() => startDuplicate(p)}>复制</button>
                    <button className="btn ghost sm danger-text" onClick={() => setConfirmId(p.id)}>删除</button>
                  </div>
                )}
              </div>
            );
          })}
            </div>
          )}
        </>
      )}

      {/* ── 弹层 ── */}
      {step !== "closed" && (
        <div className="pv-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) closeModal(); }}>
          {/* ① 选来源 */}
          {step === "pick" && (
            <div className="pv-modal">
              <div className="pv-modal-head">
                <h3>添加供应商</h3>
                <button className="pv-x" title="关闭" onClick={closeModal}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                </button>
              </div>
              <p className="pv-sub">选择接入方式，下一步可调整地址与模型。</p>

              <div className="pv-group-label">云端厂商</div>
              <div className="pv-src-grid">
                {presets.map((p) => (
                  <button key={p.id} className="pv-src" onClick={() => startPreset(p)}>
                    <span className="pv-src-name">{p.name}</span>
                    <span className="pv-src-note">{REGION_LABEL[p.region] || p.region} · {p.base_url.replace(/^https?:\/\//, "")}</span>
                  </button>
                ))}
                {!presets.length && <div className="pv-src-note">预置列表暂不可用，请用「自定义接入」</div>}
              </div>

              <div className="pv-group-label">本机运行 · 无需 API Key</div>
              <div className="pv-src-grid">
                {LOCAL_SOURCES.map((s) => (
                  <button key={s.key} className="pv-src" onClick={() => startLocal(s)}>
                    <span className="pv-src-name">{s.name}</span>
                    <span className="pv-src-note">{s.note}</span>
                  </button>
                ))}
              </div>

              <div className="pv-group-label">配合 cc-switch · Key 留在它那里，早睡不保存</div>
              {followState && (
                <div className="pv-src-status">
                  <div className={"pv-src-line" + (followState.installed ? " on" : "")}>
                    <span className="pv-src-line-name">cc-switch</span>
                    <span className="pv-src-line-path" title={followState.path}>
                      {followState.installed
                        ? `已检测到 · ${
                            Object.values(followState.slots || {})
                              .filter((v) => v.ok).length
                          } 个槽位可用 · ${shortenPath(followState.path)}`
                        : `未检测到（还没用它配过供应商）`}
                    </span>
                  </div>
                </div>
              )}
              <div className="pv-src-grid">
                {CCS_SOURCES.map((s) => {
                  const slot = s.followSlot ? followState?.slots?.[s.followSlot] : null;
                  const status = s.source !== "follow" ? ""
                    : slot?.ok ? " · 已就绪" : slot ? " · 未就绪" : "";
                  return (
                    <button key={s.key} className="pv-src" onClick={() => startLocal(s)}>
                      <span className="pv-src-name">{s.name}</span>
                      <span className="pv-src-note">{s.note}{status}</span>
                    </button>
                  );
                })}
              </div>

              <div className="pv-group-label">其他</div>
              <button className="pv-src wide" onClick={startCustom}>
                <span className="pv-src-name">自定义接入</span>
                <span className="pv-src-note">任意 OpenAI 兼容 / Anthropic 兼容端点（中转站、自建服务）</span>
              </button>
            </div>
          )}

          {step === "import" && (
            <div className="pv-modal">
              <div className="pv-modal-head">
                <h3>导入既有配置</h3>
                <button className="pv-x" title="关闭" onClick={closeModal}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                </button>
              </div>
              <p className="pv-sub">
                从这台电脑上已配置好的工具读取供应商（只读，不会修改原文件）。Key 会一并加密存入本机。
              </p>
              <div className="pv-src-status">
                {importSources.map((s) => (
                  <div key={s.id} className={"pv-src-line" + (s.found ? " on" : "")}>
                    <span className="pv-src-line-name">{s.label}</span>
                    <span className="pv-src-line-path" title={s.path || s.error || ""}>
                      {s.found ? (s.error || shortenPath(s.path)) : "未找到"}
                    </span>
                  </div>
                ))}
              </div>
              {imports === null ? (
                <div className="empty-line">扫描中…</div>
              ) : imports.length === 0 ? (
                <div className="pv-empty">
                  没有找到可导入的供应商。先在 cc-switch / Claude Code / Codex 里配好，再回来点「导入既有配置」。
                </div>
              ) : (
                <div className="pv-imp-list">
                  {imports.map((c) => {
                    const disabled = c.dup || c.conflict;
                    return (
                      <label key={c.id} className={"pv-imp-row" + (disabled ? " off" : "")}>
                        <input
                          type="checkbox"
                          checked={!!importChecked[c.id]}
                          disabled={disabled}
                          onChange={(e) => setImportChecked((m) => ({ ...m, [c.id]: e.target.checked }))}
                        />
                        <div className="pv-imp-info">
                          <div className="pv-imp-name-line">
                            <span className="pv-name">{c.name}</span>
                            <span className="pv-badge">{c.src_label}</span>
                            {c.protocol === "anthropic_messages" && <span className="pv-badge">Claude 协议</span>}
                            {c.has_key && <span className="pv-badge has-key">带 Key {c.key_hint}</span>}
                          </div>
                          <div className="pv-meta">
                            <span className="pv-url" title={c.base_url}>{c.base_url}</span>
                            {c.models.length > 0 && (
                              <>
                                <i>·</i>
                                <span>{c.models.slice(0, 2).map((m) => modelLabel(m, c.model_windows)).join(" / ")}{c.models.length > 2 ? ` 等 ${c.models.length} 个模型` : ""}</span>
                              </>
                            )}
                          </div>
                          {c.note && <div className="pv-imp-note">{c.note}</div>}
                        </div>
                      </label>
                    );
                  })}
                </div>
              )}
              <div className="pv-modal-foot">
                <span className="pv-foot-hint">导入后可在列表里编辑、测试</span>
                <span className="spacer" />
                <button className="btn ghost" onClick={closeModal}>取消</button>
                <button
                  className="btn primary"
                  onClick={() => void applyImport()}
                  disabled={importBusy || !imports || imports.length === 0}
                >
                  {importBusy ? "导入中…" : `导入所选（${Object.values(importChecked).filter(Boolean).length}）`}
                </button>
              </div>
            </div>
          )}

          {/* ② 表单 */}
          {step === "form" && d && (
            <div className="pv-modal">
              <div className="pv-modal-head">
                <h3>{d.mode === "add" ? "添加供应商" : `编辑「${d.name || d.id}」`}</h3>
                <button className="pv-x" title="关闭" onClick={closeModal}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                </button>
              </div>

              <div className="pv-form">
                <div className="f-row">
                  <label className="f-label">名称</label>
                  <input
                    className="f-input"
                    value={d.name}
                    onChange={(e) => patchDraft({ name: e.target.value })}
                    placeholder="例如 DeepSeek / Ollama / 公司中转站"
                    spellCheck={false}
                  />
                </div>
                {d.source === "follow" ? (
                  <>
                    <div className="f-row">
                      <label className="f-label">跟随槽位</label>
                      <select
                        className="f-input"
                        value={d.followSlot}
                        onChange={(e) => {
                          const slot = e.target.value as "claude" | "codex";
                          const pre2 = followState?.slots?.[slot];
                          const hasIds = d.models.map((m) => m.id.trim()).filter(Boolean).length > 0;
                          const rows = hasIds ? d.models
                            : (pre2?.ok && pre2.model ? [{ id: pre2.model, window: null as number | null }] : []);
                          patchDraft({
                            followSlot: slot,
                            protocol: slot === "claude" ? "anthropic_messages" : "chat_completions",
                            models: rows, testMsg: null, msg: null,
                          });
                        }}
                      >
                        <option value="claude">Claude 槽 · Anthropic 协议</option>
                        <option value="codex">Codex 槽 · OpenAI 兼容</option>
                      </select>
                      <span className="f-hint">在 cc-switch 里给这个槽位配好供应商；你在它里面切换，早睡下一次请求就跟着换</span>
                    </div>
                    {fv && fv.ok ? (
                      <div className="pv-fs">
                        <div className="pv-fs-head">
                          <span className="pv-fs-dot on" aria-hidden="true" />
                          <span>
                            已跟随 <b>{fv.name}</b>
                            {fv.via === "config-file" ? "（来自工具配置文件）" : ""}
                          </span>
                        </div>
                        <div className="pv-fs-line" title={fv.base_url}>{fv.base_url}</div>
                        <div className="pv-fs-line">模型：{fv.model || "未读到，可在下面手动填写"}</div>
                        <div className="pv-fs-note">
                          Key 由 cc-switch 保管：早睡每次请求时现读、只放内存，不保存、不上传、不进日志。
                        </div>
                      </div>
                    ) : (
                      <div className="pv-fs bad">
                        <div className="pv-fs-head">
                          <span className="pv-fs-dot off" aria-hidden="true" />
                          <span>{fv ? fv.error : "正在读取 cc-switch…"}</span>
                        </div>
                        {fv?.hint ? <div className="pv-fs-note">{fv.hint}</div> : null}
                      </div>
                    )}
                  </>
                ) : (
                  <>
                <div className="f-row">
                  <label className="f-label">接口地址</label>
                  <input
                    className="f-input"
                    value={d.base_url}
                    onChange={(e) => patchDraft({ base_url: e.target.value })}
                    placeholder={d.protocol === "anthropic_messages" ? "https://api.anthropic.com" : "https://api.example.com/v1"}
                    spellCheck={false}
                  />
                  {ue ? (
                    <span className="f-hint err">{ue}</span>
                  ) : (
                    d.source === "local" || d.source === "route" ? (
                      <span className="f-hint">本机地址用 http:// 即可；请求只发往这个地址</span>
                    ) : (
                      <span className="f-hint">公网地址需 https://；http:// 仅本机或局域网</span>
                    )
                  )}
                </div>
                <div className="f-row">
                  <label className="f-label">协议</label>
                  <select
                    className="f-input"
                    value={d.protocol}
                    onChange={(e) => patchDraft({ protocol: e.target.value as LlmProfile["protocol"] })}
                  >
                    <option value="chat_completions">OpenAI 兼容（chat/completions）</option>
                    <option value="anthropic_messages">Anthropic Messages（Claude 协议）</option>
                  </select>
                </div>
                <div className="f-row">
                  <label className="f-label">API Key</label>
                  <PasswordInput
                    className="f-input"
                    value={d.apiKey}
                    onChange={(e) => patchDraft({ apiKey: e.target.value })}
                    placeholder={
                      d.source === "local" || d.source === "route"
                        ? "本机服务通常无需填写"
                        : d.hasKey ? "留空则保持已保存的 Key" : "请输入你的 API Key"
                    }
                    autoComplete="off"
                  />
                  <span className="f-hint">
                    {d.hasKey
                      ? `已保存 · ${d.keyHint}（留空保持不变）`
                      : d.source === "local" || d.source === "route"
                        ? "Key 保存在本机服务 / cc-switch 里，早睡不保存你的 Key"
                        : "Key 加密保存在这台电脑上，不会上传"}
                  </span>
                </div>
                  </>
                )}
              </div>

              {/* 模型列表 */}
              <div className="pv-models-head">
                <span className="pv-models-title">模型</span>
                <div className="pv-models-actions">
                  <span className="f-hint">默认窗口</span>
                  <select
                    className="f-input pv-win"
                    value={d.contextWindow}
                    onChange={(e) => patchDraft({ contextWindow: Number(e.target.value) })}
                    title="上下文窗口（tokens）——决定对话历史的携带长度"
                  >
                    <option value={64000}>64K</option>
                    <option value={128000}>128K</option>
                    <option value={256000}>256K</option>
                    <option value={512000}>512K</option>
                    <option value={1000000}>1M</option>
                  </select>
                  {d.source === "follow" && (
                    <button
                      className="btn ghost sm"
                      onClick={() => {
                        const cur = followState?.slots?.[d.followSlot];
                        if (!cur?.ok) {
                          patchDraft({ msg: { ok: false, text: cur?.error || "暂时读不到 cc-switch 的配置" } });
                          return;
                        }
                        const known = new Set(d.models.map((m) => m.id.trim()).filter(Boolean));
                        const rows = [...d.models];
                        for (const id of (cur.models?.length ? cur.models : cur.model ? [cur.model] : [])) {
                          if (id && !known.has(id)) { rows.push({ id, window: null }); known.add(id); }
                        }
                        if (rows.length === d.models.length) {
                          patchDraft({ msg: { ok: true, text: "当前模型已在列表里" } });
                        } else {
                          patchDraft({ models: rows, msg: { ok: true, text: `已从 cc-switch 读取 ${rows.length - d.models.length} 个模型` } });
                        }
                      }}
                      disabled={d.busy}
                      title="从 cc-switch 当前供应商读取模型名（本地读取，不发请求）"
                    >
                      读取当前模型
                    </button>
                  )}
                  <button
                    className="btn ghost sm"
                    onClick={() => void doFetchModels()}
                    disabled={d.fetching || d.busy}
                    title={d.source === "follow"
                      ? "用该供应商的 Key 列出全部可用模型（Anthropic 端点没有列表接口时，自动改用同一 Key 的 OpenAI 兼容端点）"
                      : "从该服务拉取可用模型列表"}
                  >
                    {d.fetching ? "获取中…" : "获取模型"}
                  </button>
                </div>
              </div>
              {d.models.length === 0 && (
                <div className="pv-empty-rows">还没有模型。点「获取模型」从服务端拉取，或手动添加。</div>
              )}
              {d.models.map((m, i) => (
                <div className="pv-model-row" key={i}>
                  <input
                    className="f-input"
                    value={m.id}
                    placeholder="模型名，如 qwen2.5:14b"
                    spellCheck={false}
                    onChange={(e) => {
                      const rows = d.models.slice();
                      rows[i] = { ...rows[i]!, id: e.target.value };
                      patchDraft({ models: rows });
                    }}
                  />
                  <select
                    className="f-input pv-win"
                    value={m.window == null ? "" : String(m.window)}
                    title="该模型的上下文窗口（默认窗口 = 使用上面的默认值）"
                    onChange={(e) => {
                      const rows = d.models.slice();
                      rows[i] = { ...rows[i]!, window: e.target.value === "" ? null : Number(e.target.value) };
                      patchDraft({ models: rows });
                    }}
                  >
                    {WIN_OPTIONS.map((w) => (
                      <option key={w.label} value={w.v == null ? "" : String(w.v)}>{w.label}</option>
                    ))}
                  </select>
                  <button
                    className="pv-row-x"
                    title="移除该模型"
                    onClick={() => {
                      const rows = d.models.filter((_, j) => j !== i);
                      patchDraft({ models: rows });
                    }}
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                  </button>
                </div>
              ))}
              <button
                className="btn ghost sm"
                onClick={() => patchDraft({ models: [...d.models, { id: "", window: null }] })}
              >
                + 手动添加模型
              </button>

              {/* 拉取候选集 */}
              {d.candidates && (
                <div className="pv-cands">
                  <div className="pv-cands-head">
                    <input
                      className="f-input"
                      value={d.candQuery}
                      placeholder="搜索模型…"
                      spellCheck={false}
                      onChange={(e) => patchDraft({ candQuery: e.target.value })}
                    />
                    <button
                      className="btn ghost sm"
                      disabled={!candidatesVisible.length}
                      onClick={() => {
                        const checked = { ...d.candChecked };
                        const target = !allPicked;
                        for (const c of candidatesVisible) checked[c.id] = target;
                        patchDraft({ candChecked: checked });
                      }}
                    >
                      {allPicked ? "取消全选" : "全选"}
                    </button>
                  </div>
                  <div className="pv-cands-list">
                    {candidatesVisible.map((c) => (
                      <label key={c.id} className="pv-cand">
                        <input
                          type="checkbox"
                          checked={!!d.candChecked[c.id]}
                          onChange={() => patchDraft({ candChecked: { ...d.candChecked, [c.id]: !d.candChecked[c.id] } })}
                        />
                        <span title={c.id}>{c.id}</span>
                      </label>
                    ))}
                    {!candidatesVisible.length && <div className="pv-cand-empty">没有匹配的模型</div>}
                  </div>
                  <div className="pv-cands-foot">
                    <button className="btn primary sm" onClick={adoptPicked} disabled={!pickedCount}>
                      采用所选（{pickedCount}）
                    </button>
                    <button className="btn ghost sm" onClick={() => patchDraft({ candidates: null })}>收起</button>
                  </div>
                </div>
              )}

              {d.msg && <p className={"inline-msg " + (d.msg.ok ? "ok" : "err")}>{d.msg.text}</p>}
              {d.testMsg && <p className={"inline-msg " + (d.testMsg.ok ? "ok" : "err")}>{d.testMsg.text}</p>}

              <div className="pv-modal-foot">
                <button className="btn ghost" onClick={() => void doTest()} disabled={d.testing || d.busy}>
                  {d.testing ? "测试中…" : "测试连接"}
                </button>
                <span className="pv-spacer" />
                <button className="btn ghost" onClick={closeModal} disabled={d.busy}>取消</button>
                <button className="btn primary" onClick={() => void doSave()} disabled={d.busy || d.testing || d.fetching}>
                  {d.busy ? "保存中…" : "保存"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* ── 删除确认（弹窗；不用卡片内联条） ── */}
      {confirmId && (() => {
        const p = providers.find((x) => x.id === confirmId);
        if (!p) return null;
        return (
          <div className="pv-overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) setConfirmId(null); }}>
            <div className="pv-modal pv-modal-narrow" role="dialog" aria-modal="true" aria-labelledby="pv-del-title">
              <div className="pv-del-body">
                <span className="pv-del-ico" aria-hidden="true">
                  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 9v4" /><path d="M12 16.5h.01" />
                    <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z" />
                  </svg>
                </span>
                <div className="pv-del-text">
                  <h3 id="pv-del-title">删除「{p.name}」？</h3>
                  <p>该供应商连同已保存的 Key 会一并删除，无法恢复。</p>
                </div>
              </div>
              <div className="pv-modal-foot">
                <span className="spacer" />
                <button className="btn ghost" autoFocus onClick={() => setConfirmId(null)} disabled={busyId === p.id}>取消</button>
                <button className="btn danger" onClick={() => void remove(p)} disabled={busyId === p.id}>
                  {busyId === p.id ? "删除中…" : "删除"}
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      <style>{PROVIDER_CSS}</style>
    </section>
  );
}

/* ── 样式（.settings 作用域内的供应商管理；token 沿用设置页局部兜底） ── */
const PROVIDER_CSS = `
.pv-list { display: flex; flex-direction: column; gap: 8px; }
.pv-card {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 12px 14px; border-radius: 12px;
  border: 1px solid var(--border-subtle); background: var(--surface-container);
  transition: border-color .15s linear, box-shadow .15s linear;
}
.pv-card:hover { border-color: var(--outline-variant); }
.pv-card.on {
  border-color: color-mix(in srgb, var(--primary) 45%, transparent);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--primary) 30%, transparent) inset;
}
.pv-dot { width: 9px; height: 9px; border-radius: 50%; flex: none; background: var(--surface-highest); }
.pv-card.on .pv-dot { background: var(--primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--primary) 18%, transparent); }
.pv-info { flex: 1; min-width: 0; }
.pv-name-line { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.pv-name { font-size: 14px; font-weight: 650; color: var(--text); }
.pv-badge {
  font-size: 10px; padding: 1.5px 7px; border-radius: 999px; white-space: nowrap;
  border: 1px solid var(--border-subtle); background: var(--surface-high); color: var(--text-muted);
}
.pv-badge.active { color: var(--primary); border-color: transparent; background: var(--brand-accent-soft); font-weight: 600; }
.pv-badge.src-local, .pv-badge.src-route { color: var(--secondary); }
.pv-badge.src-follow { color: var(--brand-accent, var(--primary)); }
.pv-meta { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin-top: 3px; font-size: 12px; color: var(--text-muted); }
.pv-meta i { font-style: normal; opacity: .45; }
.pv-url { font-family: var(--font-mono); font-size: 11.5px; max-width: 330px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-meta .warn { color: var(--warning); }
.pv-test.ok { color: var(--success); }
.pv-test.err { color: var(--danger); max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-actions { display: flex; gap: 6px; flex: none; }
.pv-actions .danger-text:hover:not(:disabled) { color: var(--danger); }

/* 删除确认弹窗（窄版；与其它弹层同源样式） */
.pv-modal-narrow { width: min(420px, 92vw); padding: 22px 22px 18px; }
.pv-del-body { display: flex; gap: 13px; align-items: flex-start; }
.pv-del-ico {
  display: inline-flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; flex: none; border-radius: 10px;
  color: var(--danger); background: color-mix(in srgb, var(--danger) 11%, transparent);
}
.pv-del-text h3 { font-size: 15px; font-weight: 650; color: var(--text); line-height: 1.55; }
.pv-del-text p { margin: 8px 0 0; font-size: 12.5px; color: var(--text-muted); line-height: 1.7; }
.pv-modal-narrow .pv-modal-foot { margin-top: 22px; }
.pv-cloud-note {
  display: flex; flex-direction: column; gap: 8px;
  padding: 14px 16px; border: 1px dashed var(--outline-variant); border-radius: 12px;
}
.pv-cloud-note .lock-note {
  display: flex; align-items: center; gap: 6px; margin: 0;
  font-size: 12.5px; color: var(--text-muted);
}
.pv-cloud-note .card-sub { margin: 0; }

.pv-empty {
  padding: 18px 16px; border: 1px dashed var(--outline-variant); border-radius: 12px;
  font-size: 12.5px; color: var(--text-muted); line-height: 1.7;
}

/* 弹层 */
.pv-overlay {
  position: fixed; inset: 0; z-index: 9200;
  display: flex; align-items: center; justify-content: center;
  background: rgba(15,17,20,.42); backdrop-filter: blur(6px);
}
.pv-modal {
  width: min(600px, 92vw); max-height: 86vh; overflow-y: auto;
  background: var(--surface-low); border: 1px solid var(--border-subtle);
  border-radius: 16px; padding: 20px 22px;
  box-shadow: 0 24px 64px rgba(15,17,20,.35);
}
.pv-modal-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.pv-modal-head h3 { font-size: 15px; font-weight: 700; color: var(--text); }
.pv-x {
  display: inline-flex; align-items: center; justify-content: center;
  width: 28px; height: 28px; border: none; border-radius: 8px;
  background: transparent; color: var(--text-muted); cursor: pointer;
  transition: background .13s linear, color .13s linear;
}
.pv-x:hover { background: var(--surface-hover); color: var(--text); }
.pv-sub { font-size: 12px; color: var(--text-muted); margin: 0 0 4px; line-height: 1.6; }

.pv-group-label { font-size: 11.5px; font-weight: 650; color: var(--text-muted); letter-spacing: .02em; margin: 14px 0 8px; }
.pv-src-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.pv-src {
  display: flex; flex-direction: column; align-items: flex-start; gap: 3px;
  padding: 11px 13px; border-radius: 11px; text-align: left; cursor: pointer;
  border: 1px solid var(--border-subtle); background: var(--surface-container);
  font-family: inherit;
  transition: border-color .15s linear, background .15s linear;
}
.pv-src:hover { border-color: color-mix(in srgb, var(--primary) 45%, transparent); background: var(--brand-accent-soft); }
.pv-src:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.pv-src-name { font-size: 13px; font-weight: 600; color: var(--text); }
.pv-src-note { font-size: 11px; color: var(--text-muted); line-height: 1.5; }
.pv-src.wide { grid-column: 1 / -1; }

.pv-form { margin-top: 10px; }
.pv-form .f-row { margin-bottom: 12px; }
.f-hint.err { color: var(--danger); }
.pv-models-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin: 8px 0; }
.pv-models-title { font-size: 12px; font-weight: 600; color: var(--text-muted); letter-spacing: .02em; }
.pv-models-actions { display: flex; align-items: center; gap: 8px; }
.pv-win { width: 108px; flex: none; padding: 6px 8px; font-size: 12px; }
.pv-model-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.pv-model-row .f-input { flex: 1; min-width: 0; }
.pv-row-x {
  display: inline-flex; align-items: center; justify-content: center;
  width: 28px; height: 28px; flex: none; padding: 0;
  border: none; border-radius: 8px; background: transparent;
  color: var(--text-muted); cursor: pointer;
  transition: background .13s linear, color .13s linear;
}
.pv-row-x:hover { background: rgba(211,47,47,.12); color: #d32f2f; }
.pv-empty-rows { font-size: 12px; color: var(--text-muted); padding: 2px 0 10px; }

/* 跟随 cc-switch 的状态块（表单内） */
.pv-fs {
  border: 1px solid var(--border-subtle); background: var(--surface-container);
  border-radius: 11px; padding: 11px 13px; margin-bottom: 12px;
  display: flex; flex-direction: column; gap: 4px;
}
.pv-fs.bad { border-color: color-mix(in srgb, var(--warning) 45%, transparent); background: color-mix(in srgb, var(--warning) 8%, var(--surface-container)); }
.pv-fs-head { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--text); }
.pv-fs-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--surface-highest); }
.pv-fs-dot.on { background: var(--success, #22a06b); box-shadow: 0 0 0 3px color-mix(in srgb, var(--success, #22a06b) 16%, transparent); }
.pv-fs-dot.off { background: var(--warning); }
.pv-fs-line { font-family: var(--font-mono); font-size: 11.5px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-fs-note { font-size: 11.5px; color: var(--text-muted); line-height: 1.6; }

.pv-cands { margin-top: 10px; border: 1px solid var(--border-subtle); border-radius: 11px; background: var(--surface-container); padding: 10px; }
.pv-cands-head { display: flex; gap: 8px; margin-bottom: 8px; }
.pv-cands-head .f-input { flex: 1; min-width: 0; }
.pv-cands-list { max-height: 200px; overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
.pv-cand {
  display: flex; align-items: center; gap: 8px; padding: 6px 8px;
  border-radius: 7px; font-size: 12.5px; color: var(--text); cursor: pointer;
  font-family: var(--font-mono);
}
.pv-cand:hover { background: var(--surface-hover); }
.pv-cand span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-cand-empty { font-size: 12px; color: var(--text-muted); padding: 8px; }
.pv-cands-foot { display: flex; gap: 8px; margin-top: 8px; }
.pv-modal-foot { display: flex; align-items: center; gap: 8px; margin-top: 16px; }
.pv-modal-foot .spacer { flex: 1; }
.pv-head-actions { display: flex; align-items: center; gap: 8px; }
.pv-foot-hint { font-size: 12px; color: var(--text-muted); }
.pv-src-status { display: flex; flex-direction: column; gap: 3px; margin: 8px 0 10px; }
.pv-src-line { display: flex; gap: 8px; font-size: 12px; color: var(--text-muted); }
.pv-src-line.on .pv-src-line-name { color: var(--text); }
.pv-src-line-name { flex: 0 0 auto; font-weight: 500; }
.pv-src-line-path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pv-imp-list { display: flex; flex-direction: column; gap: 6px; max-height: 340px; overflow-y: auto; margin-top: 8px; }
.pv-imp-row { display: flex; gap: 10px; align-items: flex-start; padding: 9px 11px; border: 1px solid var(--border-subtle); border-radius: 10px; cursor: pointer; }
.pv-imp-row:hover { border-color: var(--outline-variant); }
.pv-imp-row.off { opacity: 0.55; cursor: not-allowed; }
.pv-imp-row input { margin-top: 3px; }
.pv-imp-info { flex: 1; min-width: 0; }
.pv-imp-name-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pv-badge.has-key { color: var(--primary); border-color: color-mix(in srgb, var(--primary) 40%, transparent); }
.pv-imp-note { margin-top: 3px; font-size: 12px; color: var(--text-muted); }
.pv-spacer { flex: 1; }
.pv-modal .inline-msg { margin: 10px 0 0; }
`;
