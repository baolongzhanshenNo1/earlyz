// 会话关联（tool_calls 审计用）：随每次 Agent 请求带上当前会话 id
import { getActiveConversationId } from './session-bus'
// Tauri 环境判断 + 原生命令调用（安全存储走这里的收口封装）
import { invoke as tauriCommand, isTauri } from './tauri'

const PYTHON_BASE = 'http://127.0.0.1:8765'
// 远程授权后端：本地开发默认 localhost:8000，打包用 VITE_AUTH_BASE 注入正式域名
// 2026-09-16 定案：域名只有 baolongzhanshen.cn（历史遗留域名从未注册，禁止引用）
// 默认打现役域名 baolongzhanshen.cn
const AUTH_BASE = (import.meta as any).env?.VITE_AUTH_BASE || 'https://baolongzhanshen.cn'

// 条款与隐私（官网静态页，2026-08-12 弃用语雀）
export const TERMS_URL = 'https://baolongzhanshen.cn/terms'
export const PRIVACY_URL = 'https://baolongzhanshen.cn/privacy'

export class AuthNetworkError extends Error {
  readonly cause: unknown

  constructor(cause: unknown) {
    const host = new URL(AUTH_BASE).hostname
    super(`授权服务暂时不可达（${host}）。请检查网络或稍后重试；若持续失败，请联系支持。`)
    this.name = 'AuthNetworkError'
    this.cause = cause
  }
}

/** HTTP 层错误（带状态码）——调用方据此区分「令牌失效」(401/403) 与「服务故障」(5xx/429)：
 * 2026-09-27 事故：auth 服务连接池耗尽返回 500，前端把它当作登录失效清掉 token，
 * 导致「每次重启都掉登录」。服务故障绝不能清登录态。 */
export class AuthHttpError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'AuthHttpError'
    this.status = status
  }
}

/** 规范化后端错误信息：detail 可能是字符串/对象/数组（FastAPI 校验错误），统一转用户可读文本，避免 [object Object] */
function errMsg(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const m = detail.map((x: any) => x?.msg || String(x)).filter(Boolean).join('；')
    if (m) return m
  }
  if (detail && typeof detail === 'object') {
    const d = detail as any
    const m = d?.message || d?.msg || d?.error || (Array.isArray(d?.detail) ? d.detail.map((x: any) => x?.msg).filter(Boolean).join('；') : '')
    if (m) return String(m)
  }
  return fallback
}

/** 统一处理 Auth 网络边界；HTTP 错误仍由各业务函数解析具体响应。 */
async function authRequest(input: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init)
  } catch (error) {
    throw new AuthNetworkError(error)
  }
}

// ═══════════════════════════════════════════════════════
// Auth headers helper — 为受保护的排版端点注入 token + 设备指纹
// ═══════════════════════════════════════════════════════

/** header 值 ASCII 清洗：HTTP header 仅允许 ISO-8859-1，非 ASCII（如中文
 * 模板名）会让 fetch 在构造请求时直接抛异常（2026-08-15 真实崩溃根因）。 */
function sanitizeHeaderValue(v: string): string {
  // eslint-disable-next-line no-control-regex
  return v.replace(/[^\x20-\x7E\xA0-\xFF]/g, '').replace(/[\r\n]+/g, ' ').trim()
}

/** 为受保护端点构建 auth 请求头：Authorization (Bearer token) + X-Device-FP + X-Engine-Mode */
async function authHeaders(extra?: Record<string, string>): Promise<Record<string, string>> {
  const headers: Record<string, string> = {}
  for (const [k, v] of Object.entries(extra ?? {})) headers[k] = sanitizeHeaderValue(v)
  const token = await getAuthToken()
  if (token) headers['Authorization'] = `Bearer ${token}`
  headers['X-Device-FP'] = await getDeviceFp()
  const mode = getEngineMode()
  headers['X-Engine-Mode'] = mode
  return headers
}

/** 当前引擎模式（`engine_mode`）：云端引擎用早睡提供的云端模型，本地引擎用自己配的供应商 */
export function getEngineMode(): 'cloud' | 'local' {
  return localStorage.getItem('engine_mode') === 'cloud' ? 'cloud' : 'local'
}

// ═══════════════════════════════════════════════════════
// Python backend (8765) — formatting
// ═══════════════════════════════════════════════════════

export async function healthCheck() {
  const res = await fetch(`${PYTHON_BASE}/api/health`)
  return res.json()
}

export async function chat(messages: { role: string; content: string }[]) {
  const res = await fetch(`${PYTHON_BASE}/api/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify({ messages }),
  })
  return res.json()
}

export async function formatDocument(
  file: File,
  tool: string,
  spec?: File
) {
  const form = new FormData()
  form.append('file', file)
  form.append('tool', tool)
  if (spec) form.append('spec', spec)

  const res = await fetch(`${PYTHON_BASE}/api/format`, {
    method: 'POST',
    headers: await authHeaders(),
    body: form,
  })
  return res.json()
}

export interface TemplateInfo {
  name: string
  file: string
  description: string
}

export interface PackInfo {
  id: string
  name: string
  description: string
  domain: string
  rule_count: number
  trust: 'system' | 'user'
  order?: number
  broken?: string
}

/** 内置模板包同步（0.1.75+）：模板资产在服务端，登录态拉取到本地缓存目录，引擎从那儿读。
 *
 *  无离线宽限——拉不到就没有内置模板（自己上传的模板不受影响，引擎读本地目录）。
 *  会话内 10 分钟节流；失败返回 null（不抛），调用方按"没有内置模板"处理。 */
let _tplSyncAt = 0
let _tplSyncVersion = ''
export async function syncTemplates(
  force = false,
): Promise<{ version: string; changed: boolean; files: string[] } | null> {
  if (!force && _tplSyncVersion && Date.now() - _tplSyncAt < 10 * 60 * 1000) {
    return { version: _tplSyncVersion, changed: false, files: [] }
  }
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    const token = await getAuthToken()
    const res = await invoke<{ version: string; changed: boolean; files: string[] }>(
      'sync_templates',
      { token },
    )
    _tplSyncAt = Date.now()
    _tplSyncVersion = res?.version || ''
    if (res?.changed) console.info('[templates] 内置模板包已同步', res.version, res.files)
    return res
  } catch (e) {
    // 无离线宽限：失败即视为没有内置模板（Rust 侧已清缓存目录）
    _tplSyncVersion = ''
    console.warn('[templates] 内置模板同步失败：', e)
    return null
  }
}

/** 内置模板同步是否可用（UI 提示用）：失败过一次且未成功过 → 提示需联网获取 */
export function templatesSyncFailed(): boolean {
  return !_tplSyncVersion
}

export async function listTemplates(): Promise<TemplateInfo[]> {
  await syncTemplates()   // 内置模板来自服务端：先对齐版本再列清单
  const res = await fetch(`${PYTHON_BASE}/api/templates`)
  const data = await res.json()
  return data.templates || []
}

/** 模板清单（内置 system + 用户 user，C3）：/api/templates 的 packs + user_packs 段 */
export async function listPacks(): Promise<PackInfo[]> {
  await syncTemplates()   // 同上：内置包需先同步（用户包不受影响）
  const res = await fetch(`${PYTHON_BASE}/api/templates`)
  const data = await res.json()
  return [...(data.packs || []), ...(data.user_packs || [])]
}

/** 删除用户模板（C3）：system 模板后端拒绝（ADR-017） */
export async function deleteUserPack(packId: string): Promise<boolean> {
    try {
      const res = await fetch(`${PYTHON_BASE}/api/templates/delete/${encodeURIComponent(packId)}`, { method: 'POST', headers: await authHeaders() })
      const data = await res.json()
      return !!data.success
    } catch { return false }
}

export interface SaveUserPackResult {
  success: boolean
  created: boolean
  pack?: PackInfo
  error?: string
}

/** 保存用户模板；created=false 表示相同内容的模板已经存在。 */
export async function saveUserPack(file: File): Promise<SaveUserPackResult> {
  const form = new FormData()
  form.append('spec', file)
  const res = await fetch(`${PYTHON_BASE}/api/templates/save`, { method: 'POST', body: form, headers: await authHeaders() })
  const data = await res.json().catch(() => ({ success: false, error: `HTTP ${res.status}` }))
  return {
    success: !!data.success,
    created: !!data.created,
    pack: data.pack,
    error: typeof data.error === 'string' ? data.error : undefined,
  }
}

export interface ReportDetectResult {
  ok: boolean
  is_report: boolean
  platform?: string | null
  platform_label?: string | null
  issue_count?: number
}

/**
 * 识别文件是否为平台格式检测报告（维普批注版 docx）。
 * 服务不可达/异常时返回 { is_report: false }（fail-open：不阻断其他上传路径）。
 */
export async function detectReport(file: File): Promise<ReportDetectResult> {
  try {
    const form = new FormData()
    form.append('file', file)
    const res = await fetch(`${PYTHON_BASE}/api/reports/detect`, { method: 'POST', body: form })
    if (!res.ok) return { ok: false, is_report: false }
    const data = (await res.json()) as ReportDetectResult
    return { ...data, is_report: !!data?.is_report }
  } catch {
    return { ok: false, is_report: false }
  }
}

export interface RoleProbeResult {
  ok: boolean
  role_hint: 'template' | 'document' | 'unknown'
  strength: 'strong' | 'weak' | 'none'
  evidence?: Record<string, number | string>
}

/**
 * 角色探测（2026-10-10 发送时判定方案）：判断 docx 内容更像「排版规范(模板)」还是「待排版文档」。
 * 服务不可达/异常时返回 { ok: false, role_hint: 'unknown', strength: 'none' }（fail-open：回退既有判定）。
 */
export async function probeRole(file: File): Promise<RoleProbeResult> {
  try {
    const form = new FormData()
    form.append('file', file)
    const res = await fetch(`${PYTHON_BASE}/api/roles/probe`, { method: 'POST', body: form })
    if (!res.ok) return { ok: false, role_hint: 'unknown', strength: 'none' }
    const data = (await res.json()) as RoleProbeResult
    const hint = data?.role_hint
    const st = data?.strength
    return {
      ok: !!data?.ok,
      role_hint: hint === 'template' || hint === 'document' ? hint : 'unknown',
      strength: st === 'strong' || st === 'weak' ? st : 'none',
      evidence: data?.evidence,
    }
  } catch {
    return { ok: false, role_hint: 'unknown', strength: 'none' }
  }
}

export interface ComponentInfo {
  name: string
  label: string
  status: 'ok' | 'missing' | 'broken' | 'unchecked'
  version: string | null
  detail: string
}

/** 组件运行形态统一清单（§20/B2）：/api/components */
export async function fetchComponents(): Promise<ComponentInfo[]> {
  const res = await fetch(`${PYTHON_BASE}/api/components`)
  const data = await res.json()
  return data.components || []
}

export function downloadUrl(filename: string) {
  return `${PYTHON_BASE}/api/download/${encodeURIComponent(filename)}`
}

/** 产物格式探测（产物页格式选择）：返回同主名可用的 Word/PDF 文件名。

 * probed=false 表示探测端点不可用（旧后端/网络异常）——调用方应回退直接下载。
 */
export async function fetchProductVariants(filename: string): Promise<{ word: string | null; pdf: string | null; probed: boolean }> {
  try {
    const res = await fetch(`${PYTHON_BASE}/api/product-variants/${encodeURIComponent(filename)}`)
    if (!res.ok) return { word: null, pdf: null, probed: false }
    const data = await res.json()
    if (!data || typeof data !== "object") return { word: null, pdf: null, probed: false }
    return { word: data.word ?? null, pdf: data.pdf ?? null, probed: true }
  } catch {
    return { word: null, pdf: null, probed: false }
  }
}

/** downloadPackage — 同一产物 Word+PDF 打包下载（zip）。 */
export async function downloadPackage(filename: string): Promise<void> {
  const url = `${PYTHON_BASE}/api/download-package/${encodeURIComponent(filename)}`
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('plugin:shell|open', { path: url })
    return
  } catch {
    // 不在 Tauri 环境 → 浏览器回退
  }
  window.open(url, '_blank')
}

/** 页面预览渲染结果（GET /api/render-pages） */
export interface RenderPagesResult {
  success: boolean
  page_count: number
  renderer?: string
  /** 页图相对 URL（配合 renderPageUrl 使用） */
  pages: string[]
  error?: string
}

/** GET /api/render-pages?doc=<服务端路径> — 渲染（或复用缓存）全部页面 */
export async function fetchRenderPages(docPath: string): Promise<RenderPagesResult> {
  // 渲染兜底超时（2026-10-08）：Word 链路异常会回退逐页兼容渲染（可达小时级），
  // 没有超时用户只能对着「正在生成页面预览…」无限等——超时后给出明确错误可重试。
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), 330_000)
  try {
    const res = await fetch(
      `${PYTHON_BASE}/api/render-pages?doc=${encodeURIComponent(docPath)}`,
      { signal: ctrl.signal },
    )
    return await res.json()
  } catch (e) {
    if ((e as Error).name === "AbortError") {
      return {
        success: false,
        page_count: 0,
        pages: [],
        error: "页面渲染超时（文档较大或渲染组件繁忙）——请稍后重试",
      }
    }
    throw e
  } finally {
    window.clearTimeout(timer)
  }
}

/** 页图相对 URL → 绝对 URL */
export function renderPageUrl(rel: string): string {
  return rel.startsWith("http") ? rel : `${PYTHON_BASE}${rel}`
}

// ═══════════════════════════════════════════════════════
// 排版预览 & 撤销
// ═══════════════════════════════════════════════════════

export interface PreviewItem {
  index: number
  action: string
  summary: string
  params: Record<string, string>
}

export interface PreviewResult {
  success: boolean
  file_path?: string
  plan_count?: number
  preview_items?: PreviewItem[]
  note?: string
  error?: string
}

/** POST /api/preview — dry-run 排版预览，返回改动摘要列表 */
export async function previewFormat(
  opts: { file?: File; filePath?: string; spec?: File; template?: string } = {},
): Promise<PreviewResult> {
  // 有文件 → multipart 上传
  if (opts.file) {
    const form = new FormData()
    form.append('file', opts.file)
    if (opts.spec) form.append('spec', opts.spec)
    if (opts.template) form.append('template', opts.template)
    const res = await fetch(`${PYTHON_BASE}/api/preview`, { method: 'POST', headers: await authHeaders(), body: form })
    return res.json()
  }
  // 已有文件路径 → JSON
  const res = await fetch(`${PYTHON_BASE}/api/preview`, {
    method: 'POST',
    headers: await authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      file_path: opts.filePath,
      template: opts.template,
    }),
  })
  return res.json()
}

// ═══════════════════════════════════════════════════════
// Chat-style Agent API
// ═══════════════════════════════════════════════════════

export interface FormatResult {
  success: boolean
  message?: string
  filename?: string      // 排版后可下载的文件名
  download_url?: string  // 完整下载地址（若后端提供）
  [key: string]: unknown
}

export interface AgentResponse {
  content: string
  result?: FormatResult
}

/**
 * uploadFile — 上传文档并按模板排版。
 * 调用 POST /api/format（multipart: file + tool[+spec]）。
 * @param file  用户上传的 .docx 文件
 * @param tool  模板类型（论文/公文/技术文档/合同/翻译 → 后端 tool 标识）
 * @param spec  可选的自定义规格文件
 */
export async function uploadFile(
  file: File,
  tool: string,
  spec?: File,
): Promise<FormatResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('tool', tool)
  if (spec) form.append('spec', spec)

  const res = await fetch(`${PYTHON_BASE}/api/format`, {
    method: 'POST',
    headers: await authHeaders(),
    body: form,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ message: '排版失败' }))
    throw new Error((err as { message?: string }).message || `HTTP ${res.status}`)
  }
  return res.json()
}

/** 批量排版单条结果 */
export interface BatchItem {
  input: string
  status: 'applied' | 'failed'
  output: string | null
  lint_total: number
  plan_actions: number
  validation_level: string | null
  error?: string | null
}

/** 批量排版汇总结果 */
export interface BatchFormatResult {
  success: boolean
  total: number
  applied: number
  failed: number
  report_path?: string | null
  items: BatchItem[]
  error?: string
  need_spec?: boolean
}

/**
 * batchFormat — 企业批量排版：多文档 + 同一规范模板（multipart）。
 */
export async function batchFormat(
  files: File[],
  spec?: File,
): Promise<BatchFormatResult> {
  const form = new FormData()
  for (const f of files) form.append('files', f)
  if (spec) form.append('spec', spec)

  const res = await fetch(`${PYTHON_BASE}/api/batch-format`, {
    method: 'POST',
    headers: await authHeaders(),
    body: form,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ message: '批量排版失败' }))
    throw new Error((err as { message?: string }).message || `HTTP ${res.status}`)
  }
  return res.json()
}

/** 批量排版产物下载地址 */
export function batchDownloadUrl(filename: string): string {
  return downloadUrl(filename)
}

/**
 * formatLocalFile — 对本地路径文件排版（Tauri 场景）。
 * 调用 POST /api/word-format（JSON: path + tool）。
 */
export async function formatLocalFile(
  path: string,
  tool: string,
): Promise<FormatResult> {
  const res = await fetch(`${PYTHON_BASE}/api/word-format`, {
    method: 'POST',
    headers: await authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ path, tool }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ message: '排版失败' }))
    throw new Error((err as { message?: string }).message || `HTTP ${res.status}`)
  }
  return res.json()
}

/**
 * sendMessage — 自然语言消息 → Agent。
 * 若附带文件则先上传排版，否则走 /api/chat 对话。
 * 返回统一的 AgentResponse，供 ChatView 渲染。
 */
export async function sendMessage(
  text: string,
  opts: { file?: File; tool?: string } = {},
): Promise<AgentResponse> {
  // 有文件 → 执行排版流程
  if (opts.file) {
    const result = await uploadFile(opts.file, opts.tool || 'thesis')
    const ok = result.success !== false
    const name = result.filename || opts.file.name
    return {
      content: ok
        ? `已完成《${opts.file.name}》的排版处理${result.message ? '：' + result.message : '。'}你可以下载排版后的文档。`
        : `排版未成功${result.message ? '：' + result.message : '，请重试或更换模板。'}`,
      result: ok ? { ...result, filename: name } : result,
    }
  }

  // 纯文本 → 对话接口（后端若无 /api/chat 会抛错，由调用方兜底）
  try {
    const data = await chat([{ role: 'user', content: text }])
    const content =
      (data && (data.content || data.message || data.reply)) ||
      '我可以帮你排版文档，请上传 .docx 文件并选择模板。'
    return { content: String(content) }
  } catch {
    return {
      content: '我是 早睡 (EarlyZ)，你的 AI 文档排版 Agent。请上传 .docx 文档并选择模板，我来完成排版。',
    }
  }
}

/**
 * downloadResult — 下载排版结果文件。
 * Tauri 环境：通过原生保存对话框（plugin-dialog save()）+ Rust 命令写入磁盘。
 * 浏览器环境回退：Blob + <a download>。
 */
export async function downloadResult(filename: string): Promise<void> {
  const url = downloadUrl(filename)

  // ── Tauri 路径：直接调 shell:open 在系统浏览器打开下载 ──
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('plugin:shell|open', { path: url })
    return
  } catch {
    // 不在 Tauri 环境 → 浏览器回退
  }

  // ── 浏览器回退 ──
  window.open(url, '_blank')
}

export interface ScanField {
  key: string
  value: string
}

/** checkScanModels — OCR 模型就绪状态（上传图片时检查，未就绪触发按需下载）。 */
export async function checkScanModels(): Promise<{ ready: boolean; missing: string[] }> {
  const res = await fetch(`${PYTHON_BASE}/api/scan-form/models`)
  if (!res.ok) return { ready: false, missing: [] }
  return res.json()
}

export interface ScanFormResult {
  success: boolean
  title?: string
  fields?: ScanField[]
  raw_lines?: { text: string; box: number[][] }[]
  ocr_time_s?: number
  error?: string
  need_models?: string[]
}

/** scanForm — 扫描表单提取：上传图片 → OCR + 智能字段重组。 */
export async function scanForm(file: File): Promise<ScanFormResult> {
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${PYTHON_BASE}/api/scan-form`, {
    method: 'POST',
    headers: await authHeaders(),
    body: form,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }))
    throw new Error(errMsg((err as { error?: unknown }).error, `HTTP ${res.status}`))
  }
  return res.json()
}

/** scanFormGenerate — 校对后的字段生成填好的 .docx。 */
export async function scanFormGenerate(
  fields: ScanField[],
  title: string,
): Promise<{ success: boolean; download?: string; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/scan-form/generate`, {
    method: 'POST',
    headers: { ...(await authHeaders()), 'Content-Type': 'application/json' },
    body: JSON.stringify({ fields, title }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: `HTTP ${res.status}` }))
    throw new Error(errMsg((err as { error?: unknown }).error, `HTTP ${res.status}`))
  }
  return res.json()
}

/** 模板类型（中文 label）→ 后端工具 id 映射（必须与 earlyz/tools 注册的 tool_name 一致） */
export const TEMPLATE_TOOLS: Record<string, string> = {
  论文: 'thesis',
  公文: 'gov_doc',
  技术文档: 'tech_doc',
  合同: 'contract',
  翻译: 'translate',
}

// ═══════════════════════════════════════════════════════
// 对话式 Agent（Python 8765 /api/agent）—— 多轮 function-calling
// ═══════════════════════════════════════════════════════

export interface AgentResult {
  reply: string
  success?: boolean        // 服务端任务是否成功；失败时前端必须优先展示 reply/error
  filename?: string        // 生成的可下载文件名
  changes?: string[]       // 本次改动日志
  need_upload?: boolean    // Agent 请求补传文件
  file_path?: string       // 服务端已保存的文件路径（下一轮回传，免重复上传）
  errors?: Array<{ message: string; suggestion: string }>
  diagnostics?: Array<Record<string, unknown>>
  spec_version?: number    // 规范源版本戳（mtimeMs，ADR-018）
  spec_hash?: string       // 规范源内容 sha1（产物可追溯）
  plan_details?: Array<{ action: string; source: string; risk: string }>  // 决策依据链（C1）
  stats?: Record<string, unknown>   // 运行统计（耗时/动作数）——轨迹统计条
  awaiting_answer?: boolean         // 本轮以问答卡收尾（question 事件已发，等用户回传 answers）
}

/** Agent 反问（SSE question 事件；结构同 dsh AskUserQuestion） */
export interface AgentQuestion {
  key: string
  questions: Array<{
    id: string
    question: string
    header?: string
    options?: Array<{ label: string; description?: string }>
    multi_select?: boolean
  }>
}

export interface AgentHistoryMsg {
  role: string
  content: string
}

/**
 * runAgent — 把自然语言 + 文档发给对话式 Agent。
 * 首轮上传 file；后续轮用 filePath 引用已上传文件（不重复上传）。
 */
export async function runAgent(
  message: string,
  opts: { file?: File; filePath?: string; spec?: File; report?: File; history?: AgentHistoryMsg[] } = {},
): Promise<AgentResult> {
  const taskId = crypto.randomUUID()
  const form = new FormData()
  form.append('message', message)
  if (opts.history?.length) form.append('history', JSON.stringify(opts.history))
  if (opts.filePath) form.append('file_path', opts.filePath)
  if (opts.file) form.append('file', opts.file)
  if (opts.spec) form.append('spec', opts.spec)
  if (opts.report) form.append('report', opts.report)

  const res = await fetch(`${PYTHON_BASE}/api/agent`, {
    method: 'POST',
    headers: await authHeaders({ 'X-Task-ID': taskId }),
    body: form,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ reply: `请求失败 HTTP ${res.status}` }))
    return { reply: (err as AgentResult).reply || `请求失败 HTTP ${res.status}`, changes: [] }
  }
  return res.json()
}

// ═══════════════════════════════════════════════════════
// 对话式 Agent —— SSE 流式（打字机 + 工具状态）
// ═══════════════════════════════════════════════════════

export interface AgentStreamCallbacks {
  onStatus?: (text: string, ev?: Record<string, unknown>) => void  // 状态文本（ev.progress=心跳）
  onTrace?: (ev: Record<string, unknown>) => void                  // stage/action 轨迹事件
  onProgress?: (ev: Record<string, unknown>) => void               // 心跳进度（动作数/耗时）
  onDelta?: (text: string) => void          // 回复增量（打字机追加）
  onFile?: (filePath: string) => void       // 文件路径就绪（不等 done，停止后也能引用）
  onQuestion?: (q: AgentQuestion) => void   // Agent 反问（问答卡；答案随下一轮 answers 回传）
  onDone?: (result: AgentResult) => void    // 收尾（带 filename/changes/file_path）
  onError?: (message: string) => void       // 错误
}

/**
 * runAgentStream — 流式版 runAgent。走 POST /api/agent（SSE, text/event-stream）。
 * 用 fetch + ReadableStream 消费；服务器流完 done 后关连接。
 * 首轮上传 file；后续轮用 filePath 引用已上传文件（不重复上传）。
 * 返回 { abort, done }，调用方可随时调用 abort() 中止流。
 */
export function runAgentStream(
  message: string,
  opts: {
    file?: File; filePath?: string; spec?: File; history?: AgentHistoryMsg[]; template?: string
    specPack?: string; model?: string; reasoningEffort?: string
    /** 任务归属会话 id（首条消息显式传入；不传时回退读 activeConversationId） */
    convId?: number | null
    report?: File                                          // 检测报告（维普批注版 docx；独立第三槽）
    folderPath?: string                                   // 本机 LaTeX 工程文件夹（原生对话框选的绝对路径）
    answers?: { key: string; answers: Array<{ id: string; selected: string[]; custom?: string }> }
  } = {},
  cb: AgentStreamCallbacks = {},
): { abort: () => void; done: Promise<void>; taskId: string } {
  const controller = new AbortController()
  const taskId = crypto.randomUUID()

  const done = (async () => {
    let terminalSent = false
    let lastStreamError = ''
    let errorNotified = false
    const notifyErrorOnce = (message: string) => {
      if (!lastStreamError) lastStreamError = message
      if (errorNotified) return
      errorNotified = true
      cb.onError?.(lastStreamError)
    }
    const finishTerminal = (result: AgentResult) => {
      if (terminalSent) return
      terminalSent = true
      cb.onDone?.(result)
    }
    const failTerminal = (message: string) => {
      if (terminalSent || controller.signal.aborted) return
      notifyErrorOnce(message)
      finishTerminal({ reply: lastStreamError || message, changes: [], success: false })
    }

    const form = new FormData()
    form.append('message', message)
    if (opts.history?.length) form.append('history', JSON.stringify(opts.history))
    if (opts.filePath) form.append('file_path', opts.filePath)
    if (opts.file) form.append('file', opts.file)
    if (opts.spec) form.append('spec', opts.spec)
    if (opts.report) form.append('report', opts.report)
    if (opts.template) form.append('template', opts.template)
    if (opts.model) form.append('model', opts.model)
    if (opts.reasoningEffort) form.append('reasoning_effort', opts.reasoningEffort)
    if (opts.folderPath) form.append('folder_path', opts.folderPath)
    if (opts.answers) form.append('answers', JSON.stringify(opts.answers))

    let res: Response
    try {
      res = await fetch(`${PYTHON_BASE}/api/agent`, {
        method: 'POST',
        headers: await authHeaders({
          'X-Task-ID': taskId,
          'X-Conv-ID': String(opts.convId ?? getActiveConversationId() ?? ''),
          'X-Spec-Pack': opts.specPack ?? '',
        }),
        body: form,
        signal: controller.signal,
      })
    } catch (e: any) {
      if ((e as DOMException)?.name === 'AbortError') return
      const detail = e?.message ? `（${e.message}）` : ''
      // 请求构造异常（如 header 非 ASCII）≠ 服务不可达——不应误导用户重启
      const isConnFail = e instanceof TypeError && /fetch|network/i.test(e?.message ?? '')
      const msg = isConnFail
        ? `本地排版服务连接失败，请稍后重试或重启 早睡 (EarlyZ)${detail}`
        : `排版请求发送失败${detail}`
      failTerminal(msg)
      return
    }
    if (!res.ok || !res.body) {
      const txt = await res.text().catch(() => '')
      failTerminal(txt || `请求失败 HTTP ${res.status}`)
      return
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    let finished = false

    const handleEvent = (data: string) => {
      if (!data) return
      let ev: any
      try {
        ev = JSON.parse(data)
      } catch {
        return
      }
      switch (ev.type) {
        case 'file':
          cb.onFile?.(ev.file_path || '')
          break
        case 'status':
          cb.onStatus?.(ev.text || '', ev)
          break
        case 'stage':
          cb.onTrace?.(ev)
          break
        case 'action':
          cb.onTrace?.(ev)
          break
        case 'progress':
          cb.onProgress?.(ev)
          break
        case 'delta':
          cb.onDelta?.(ev.text || '')
          break
        case 'question':
          if (Array.isArray(ev.questions) && ev.questions.length) {
            cb.onQuestion?.({ key: String(ev.key || ''), questions: ev.questions })
          }
          break
        case 'error':
          notifyErrorOnce(ev.message || '未知错误')
          break
        case 'done':
          finished = true
          finishTerminal({
            reply: ev.reply || '',
            success: typeof ev.success === 'boolean' ? ev.success : !lastStreamError,
            filename: ev.filename || undefined,
            changes: ev.changes || [],
            need_upload: ev.need_upload || false,
            file_path: ev.file_path || undefined,
            errors: ev.errors || undefined,
            diagnostics: ev.diagnostics || undefined,
            stats: ev.stats || undefined,
            // 2026-09-23 补漏：done 事件映射曾丢弃这三项（前端读到恒 undefined，
            // 排版依据/规范版本记录失效）——与 AgentResult 契约对齐
            plan_details: ev.plan_details || undefined,
            spec_version: ev.spec_version || undefined,
            spec_hash: ev.spec_hash || undefined,
            awaiting_answer: ev.awaiting_answer === true || undefined,
          })
          break
      }
    }

    // 解析 SSE：以空行分隔的 event，每行 `data: ...`
    let lastActivity = Date.now()
    // 长静默安抚：LLM 生成排版方案/工具执行期间可能几十秒无事件，
    // 前端静默等待会被误认为"卡住"——定时提示仍在处理
    const keepaliveTimer = setInterval(() => {
      if (finished || controller.signal.aborted) return
      if (Date.now() - lastActivity > 15000) {
        cb.onStatus?.('仍在处理中（排版方案较长，请耐心等待）…')
        lastActivity = Date.now()
      }
    }, 15000)
    try {
    while (true) {
      let chunk: ReadableStreamReadResult<Uint8Array>
      try {
        chunk = await reader.read()
      } catch (e: any) {
        if ((e as DOMException)?.name === 'AbortError') return
        failTerminal(`Agent 连接中断：${e?.message || '读取流失败'}`)
        return
      }
      lastActivity = Date.now()
      const { done: streamDone, value } = chunk
      if (streamDone) break
      buffer += decoder.decode(value, { stream: true })
      let idx: number
      while ((idx = buffer.indexOf('\n\n')) !== -1) {
        const eventChunk = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        for (const line of eventChunk.split('\n')) {
          const trimmed = line.startsWith('data:') ? line.slice(5).trim() : ''
          if (trimmed) handleEvent(trimmed)
        }
      }
      if (finished) {
        // 收到 done，主动结束读取（服务器也会关连接）
        try { await reader.cancel() } catch { /* ignore */ }
        break
      }
    }
    } finally {
      clearInterval(keepaliveTimer)
    }
    // ── flush decoder + 处理残留 buffer（防止末事件截断）──
    buffer += decoder.decode()  // flush 末尾字节
    if (buffer.trim()) {
      for (const line of buffer.split('\n')) {
        const trimmed = line.startsWith('data:') ? line.slice(5).trim() : ''
        if (trimmed) handleEvent(trimmed)
      }
    }
    if (!terminalSent && !controller.signal.aborted) {
      failTerminal(lastStreamError || 'Agent 连接提前结束，未收到最终结果。请重试。')
    }
  })()

  return {
    abort: () => {
      controller.abort()
      // 用户主动中断：立即通知本地服务 finish 任务——服务器端锁即刻释放，
      // 可立刻开始新排版（不等后端 compile 收尾/10 分钟 TTL）。
      void authHeaders({ 'X-Task-ID': taskId }).then((h) =>
        fetch(`${PYTHON_BASE}/api/tasks/cancel`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...h },
          body: JSON.stringify({ task_id: taskId }),
          signal: AbortSignal.timeout(4000),
        }),
      ).catch(() => { /* 中断路径不阻塞用户 */ })
    },
    done,
    // 2026-11-06（P1）：暴露 taskId，供断线后按任务回放状态（GET /api/tasks/state）
    taskId,
  }
}

/** 任务状态回放（2026-11-06 P1）：后端 tasks 表是唯一权威，前端不再按文案推断。 */
export interface RemoteTaskResult {
  output?: string
  success?: boolean
  transaction_status?: string
  error?: string
  actions?: number
}

export interface RemoteTaskState {
  task_id: string
  conv_id?: number | null
  state: 'working' | 'waiting_person' | 'blocked' | 'failed' | 'done' | 'cancelled'
  substate?: string
  reason?: string
  result?: RemoteTaskResult | null
}

export async function fetchTaskState(taskId: string): Promise<RemoteTaskState | null> {
  if (!taskId) return null
  try {
    const res = await fetch(
      `${PYTHON_BASE}/api/tasks/state?task_id=${encodeURIComponent(taskId)}`,
      { headers: await authHeaders({}) },
    )
    if (!res.ok) return null
    const data = (await res.json()) as RemoteTaskState & { success?: boolean }
    if (!data?.success || !data.state) return null
    return data as RemoteTaskState
  } catch {
    return null
  }
}

// ═══════════════════════════════════════════════════════
// LLM 配置（Python 8765）—— 多厂商 + key 管理，Python 侧单一数据源
// ═══════════════════════════════════════════════════════

export interface LlmProvider {
  id: string
  name: string
  base_url: string
  default_model: string
  api_mode: 'chat_completions' | 'anthropic_messages'
  openai_compatible: boolean
  region: string
  recommended_overseas: boolean
  note: string
}

export interface LlmConfig {
  provider: string
  base_url: string
  model: string
  api_mode: 'chat_completions' | 'anthropic_messages'
  has_key: boolean
  key_hint: string
  key_source: 'config' | 'none'
  configured: boolean
  context_window?: number | null // 声明模型上下文窗口（tokens）；null/缺省 = 默认 128K
  active_id?: string             // v2：生效供应商 id（"" = 无供应商）
  providers?: LlmProfile[]       // v2：多供应商列表（公开形状，无明文 Key）
}

/** v2 供应商（公开形状：无明文 Key，只有 has_key / key_hint） */
export interface LlmProfile {
  id: string
  name: string
  source: 'builtin' | 'preset' | 'custom' | 'local' | 'route' | 'follow'
  protocol: 'chat_completions' | 'anthropic_messages'
  provider: string               // 旧厂商注册表 id（deepseek 等）；自定义/本机为空
  base_url: string
  model: string                  // 当前选用模型
  models: string[]               // 可选模型列表
  context_window: number | null  // 默认上下文窗口（tokens）；null = 默认 128K
  model_windows: Record<string, number> // 按模型覆盖的窗口
  has_key: boolean
  key_hint: string
  is_active: boolean
  follow_slot?: 'claude' | 'codex'       // M7：跟随 cc-switch 的槽位
  follow?: LlmFollowPreview              // M7：当前跟随目标预览（不含 Key）
}

/** M7：跟随 cc-switch 的实时预览（来自本机 cc-switch 库；不含 Key） */
export interface LlmFollowPreview {
  ok: boolean
  slot?: string
  slot_label?: string
  name?: string
  base_url?: string
  protocol?: string
  model?: string
  models?: string[]
  model_window?: number | null
  has_key?: boolean
  via?: 'db' | 'config-file'
  error?: string
  hint?: string
}

export interface LlmModelItem {
  id: string
  name: string
}

/** GET /api/llm-providers — 预置厂商列表（下拉自动填 base_url/model；follow_cc = 跟随槽位可用状态） */
export async function getLlmProviders(): Promise<{ providers: LlmProvider[]; default: string; follow_cc?: { installed: boolean; path: string; slots: Record<string, LlmFollowPreview> } }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-providers`)
  if (!res.ok) return { providers: [], default: 'deepseek' }
  return res.json()
}

/** GET /api/llm-config — 当前生效配置（api_key 脱敏） */
export async function getLlmConfig(): Promise<LlmConfig> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-config`, { headers: await authHeaders() })
  return res.json()
}

/** POST /api/llm-config — 保存配置（写 config/llm_config.json，key 不回传明文） */
export async function saveLlmConfig(
  cfg: { provider: string; base_url?: string; model?: string; api_key?: string; api_mode?: string; context_window?: number },
): Promise<{ success: boolean; config?: LlmConfig; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-config`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify(cfg),
  })
  return res.json()
}

/** POST /api/llm-test — 测试连接（不落盘，验证 key/base_url/model)；传 profile_id 可测已存供应商 */
export async function testLlmConnection(
  cfg: { provider?: string; base_url?: string; model?: string; api_key?: string; api_mode?: string; profile_id?: string; follow_slot?: string },
): Promise<{ ok: boolean; model?: string; sample?: string; api_mode?: string; api_mode_name?: string; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify(cfg),
  })
  return res.json()
}

/** POST /api/llm-models — 拉取厂商/中转站的模型列表；传 profile_id 按已存供应商拉取；传 follow_slot 按 cc-switch 当前供应商拉取 */
export async function fetchLlmModels(
  cfg: { provider?: string; base_url?: string; api_key?: string; api_mode?: string; profile_id?: string; follow_slot?: string },
): Promise<{ ok: boolean; models?: LlmModelItem[]; count?: number; manual?: boolean; note?: string; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-models`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders({})) },
    body: JSON.stringify(cfg),
  })
  return res.json()
}

/** M5b：本机既有配置导入——只读扫描（候选不含明文 Key） */
export interface LlmImportCandidate {
  id: string
  name: string
  source: string
  src_label: string
  origin: string
  base_url: string
  protocol: 'chat_completions' | 'anthropic_messages'
  models: string[]
  model_windows?: Record<string, number>
  has_key: boolean
  key_hint: string
  note: string | null
  current: boolean
  dup: boolean
  conflict: boolean
}
export interface LlmImportSource {
  id: string
  label: string
  found: boolean
  path: string
  error: string | null
}
export async function scanLlmImports(): Promise<{ ok: boolean; sources: LlmImportSource[]; candidates: LlmImportCandidate[]; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-import-scan`, { headers: await authHeaders() })
  if (!res.ok) return { ok: false, sources: [], candidates: [], error: `扫描失败（${res.status}）` }
  return res.json()
}

/** 导入所选候选（Key 由引擎写入本机加密存储） */
export async function applyLlmImports(ids: string[]): Promise<{
  success: boolean; ok: boolean; added?: string[]
  skipped?: { id: string; name: string; reason: string }[]
  error?: string; config?: LlmConfig
}> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-import-apply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify({ ids }),
  })
  return res.json()
}

/** M6：导出「不含 Key」的模型配置（用户自查/备份用） */
export async function exportLlmConfig(): Promise<{ ok: boolean; path?: string; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-config-export`, { headers: await authHeaders() })
  return res.json()
}

/** v2 动作式配置接口：upsert / activate / delete（POST /api/llm-config） */
async function llmConfigAction(body: Record<string, unknown>): Promise<{ success: boolean; provider?: LlmProfile; config?: LlmConfig; error?: string }> {
  const res = await fetch(`${PYTHON_BASE}/api/llm-config`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify(body),
  })
  return res.json()
}

/** 新增/更新一条供应商。apiKey：undefined=不动已存 Key；''=清除；非空=写入该供应商 Key 槽 */
export async function upsertLlmProvider(
  profile: Partial<LlmProfile>,
  apiKey?: string,
): Promise<{ success: boolean; provider?: LlmProfile; config?: LlmConfig; error?: string }> {
  const body: Record<string, unknown> = { action: 'upsert', provider: profile }
  if (apiKey !== undefined) body.api_key = apiKey
  return llmConfigAction(body)
}

/** 切换生效供应商 */
export async function activateLlmProvider(id: string): Promise<{ success: boolean; config?: LlmConfig; error?: string }> {
  return llmConfigAction({ action: 'activate', id })
}

/** 删除一条供应商（含 Key 槽清理） */
export async function deleteLlmProvider(id: string): Promise<{ success: boolean; config?: LlmConfig; error?: string }> {
  return llmConfigAction({ action: 'delete', id })
}

// ═══════════════════════════════════════════════════════
// 远程授权后端 (AUTH_BASE) — 账号 / 激活 / 会员
// ═══════════════════════════════════════════════════════

export interface AuthUser {
  id: number
  email: string
  membership_expires_at: string | null
  status: string
  created_at?: string
  uid?: string              // 对外用户编号（界面「UID」只认它，与数据库 users.uid 一致）
  email_verified?: boolean
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  user: AuthUser
}

const ACCESS_KEY = 'auth_token'
const REFRESH_KEY = 'refresh_token'

/** 稳定设备指纹：优先 Tauri 本地 state 的 device_id，回退浏览器指纹 */
export async function getDeviceFp(): Promise<string> {
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    const state = await invoke<Record<string, string> | null>('get_local_state').catch(() => null)
    if (state && typeof state === 'object' && state.device_id) return state.device_id
  } catch { /* not in Tauri */ }
  // 浏览器回退：localStorage 持久化一个随机指纹
  let fp = localStorage.getItem('device_fp')
  if (!fp) {
    fp = 'WEB-' + Math.random().toString(36).slice(2) + Date.now().toString(36)
    localStorage.setItem('device_fp', fp)
  }
  return fp
}

/** ── 敏感凭据存储（2026-10-09 安全审计重做）─────────────────────────────
 * 旧实现：localStorage 明文优先 + SQLite 兜底双写——WebView2 localStorage 是
 * leveldb 明文，同机任意进程可读、删除后仍可从写前日志恢复（审计实证：24 条
 * 令牌写入记录 + 14 个 JWT 原值）；SQLite 里那份 DPAPI 加密形同虚设。
 * 现策略：
 *  - Tauri 环境：唯一持久化 = Rust DPAPI 安全存储（set_local_setting 对
 *    auth_token/refresh_token 走 secure_storage，库内只存密文）；内存缓存一份
 *    供同会话读取；加密写入失败时宁丢不留，绝不回退明文。
 *  - 纯浏览器（无 Tauri，仅 dev 预览）：localStorage 兜底（无加密环境可用）。
 *  - 迁移：Tauri 首次读取时若 localStorage 存在旧版明文 → 迁入安全存储并擦除。 */
const _tokenMem: Record<string, string | null> = { [ACCESS_KEY]: null, [REFRESH_KEY]: null }

async function _readToken(key: string): Promise<string | null> {
  if (_tokenMem[key]) return _tokenMem[key]
  if (isTauri) {
    try {
      const secure = await tauriCommand<string | null>('get_local_setting', { key })
      if (secure) {
        localStorage.removeItem(key)   // 顺手清掉旧版明文遗留
        _tokenMem[key] = secure
        return secure
      }
    } catch { /* 安全存储暂不可用 */ }
    // 旧版明文迁移：仅当成功写入安全存储后才擦除明文（写入失败保留明文兜底）
    const legacy = localStorage.getItem(key)
    if (legacy) {
      try {
        await tauriCommand('set_local_setting', { key, value: legacy })
        localStorage.removeItem(key)
      } catch { /* 保留明文，下次读取重试迁移 */ }
      _tokenMem[key] = legacy
      return legacy
    }
    return null
  }
  return localStorage.getItem(key)
}

async function _writeToken(key: string, value: string): Promise<void> {
  _tokenMem[key] = value
  if (isTauri) {
    try {
      await tauriCommand('set_local_setting', { key, value })
    } catch { /* DPAPI 写入失败：宁丢不留，绝不回退明文 */ }
    localStorage.removeItem(key)   // 旧版明文遗留一并清
    return
  }
  localStorage.setItem(key, value)
}

/** 读 access token — Tauri 内走 DPAPI 安全存储；纯浏览器 dev 走 localStorage */
export async function getAuthToken(): Promise<string | null> {
  return _readToken(ACCESS_KEY)
}

export async function setAuthToken(token: string): Promise<void> {
  await _writeToken(ACCESS_KEY, token)
}

export async function getRefreshToken(): Promise<string | null> {
  return _readToken(REFRESH_KEY)
}

export async function setRefreshToken(token: string): Promise<void> {
  await _writeToken(REFRESH_KEY, token)
}

export async function clearAuthToken(): Promise<void> {
  _tokenMem[ACCESS_KEY] = null
  _tokenMem[REFRESH_KEY] = null
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
  if (isTauri) {
    try {
      await tauriCommand('set_local_setting', { key: ACCESS_KEY, value: '' })
      await tauriCommand('set_local_setting', { key: REFRESH_KEY, value: '' })
    } catch { /* 安全存储清空失败不阻塞登出 */ }
  }
  // 登出即视为没有内置模板：触发一次同步（必然失败）→ Rust 侧清空模板缓存
  syncTemplates(true).catch(() => {})
}

async function authFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const token = await getAuthToken()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> || {}),
  }
  if (token) headers['Authorization'] = `Bearer ${token}`
  return authRequest(`${AUTH_BASE}${path}`, { ...options, headers })
}

/** POST /api/auth/register（先验后建号：收注册票据；consent=已同意条款/隐私政策，必为 true） */
export async function register(ticket: string, password: string, consent = true): Promise<TokenResponse> {
  const device_fp = await getDeviceFp()
  const res = await authRequest(`${AUTH_BASE}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticket, password, device_fp, consent }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '注册失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  return res.json()
}

/** POST /api/auth/register/verify — 注册前置验证（先验后建号）：验码换 10 分钟注册票据 */
export async function verifyRegisterCode(email: string, code: string): Promise<string> {
  const res = await authRequest(`${AUTH_BASE}/api/auth/register/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '验证失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  const data = (await res.json()) as { ticket: string }
  return data.ticket
}

/** POST /api/auth/login */
export async function login(email: string, password: string): Promise<TokenResponse> {
  const device_fp = await getDeviceFp()
  const res = await authRequest(`${AUTH_BASE}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, device_fp }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '登录失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  return res.json()
}

/** 刷新单飞（2026-10-09）：并发调用共享同一次刷新请求——Refresh Token 轮换制，
 *  并发刷新时后发者会拿到 401（旧令牌已被先到者吊销）→ 调用方误清登录态、被踢
 *  下线（真机 12:18:37 一次启动并发 4 发：两个 500 一个 200 一个 401）。 */
let _refreshInflight: Promise<TokenResponse | null> | null = null

/** POST /api/auth/refresh — 用 refresh token 换新 access */
export async function refreshToken(): Promise<TokenResponse | null> {
  if (_refreshInflight) return _refreshInflight
  _refreshInflight = _refreshTokenOnce().finally(() => { _refreshInflight = null })
  return _refreshInflight
}

async function _refreshTokenOnce(): Promise<TokenResponse | null> {
  const rt = await getRefreshToken()
  if (!rt) return null
  const res = await authRequest(`${AUTH_BASE}/api/auth/refresh`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh_token: rt }),
  })
  if (!res.ok) {
    // 2026-09-27：只有 401/403（refresh 确实失效）才返回 null 让调用方清登录态；
    // 5xx/429 属于服务故障——抛错保留登录态，服务恢复后自动可用
    if (res.status === 401 || res.status === 403) return null
    throw new AuthHttpError(res.status, `授权服务暂时不可用（HTTP ${res.status}），已保留登录状态`)
  }
  return res.json()
}

/** POST /api/auth/logout */
export async function logout(): Promise<void> {
  const rt = await getRefreshToken()
  if (rt) {
    await authRequest(`${AUTH_BASE}/api/auth/logout`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: rt }),
    }).catch(() => {})
  }
  await clearAuthToken()
}

/** GET /api/auth/me */
export async function getMe(): Promise<AuthUser> {
  const res = await authFetch('/api/auth/me')
  if (!res.ok) throw new AuthHttpError(res.status, `获取用户信息失败: HTTP ${res.status}`)
  return res.json()
}

// ── 邮箱验证码 / 账号管理（2026-09-23 账号体系批）──

/** POST /api/auth/email/send-code — 发 6 位验证码（register=注册前置 / verify=补验证 / login=验证码登录） */
export async function sendEmailCode(email: string, purpose: 'register' | 'verify' | 'login'): Promise<void> {
  const res = await authRequest(`${AUTH_BASE}/api/auth/email/send-code`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, purpose }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '发送失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
}

/** POST /api/auth/email/verify — 验证邮箱 */
export async function verifyEmailCode(email: string, code: string): Promise<AuthUser> {
  const res = await authRequest(`${AUTH_BASE}/api/auth/email/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '验证失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  return res.json()
}

/** POST /api/auth/login/code — 验证码登录（兼找回密码通道） */
export async function loginByEmailCode(email: string, code: string): Promise<TokenResponse> {
  const device_fp = await getDeviceFp()
  const res = await authRequest(`${AUTH_BASE}/api/auth/login/code`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code, device_fp }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '登录失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  return res.json()
}

/** POST /api/auth/password/change — 改密码（旧密码或邮箱验证码二选一，改后需重新登录） */
export async function changePassword(
  newPassword: string,
  opts: { oldPassword?: string; code?: string },
): Promise<void> {
  const res = await authFetch('/api/auth/password/change', {
    method: 'POST',
    body: JSON.stringify({
      new_password: newPassword,
      old_password: opts.oldPassword || '',
      code: opts.code || '',
    }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '修改失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
}

/** GET /api/auth/account/export — 导出账号数据（JSON 下载） */
export async function exportAccount(): Promise<Blob> {
  const res = await authFetch('/api/auth/account/export')
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '导出失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
  return res.blob()
}

/** POST /api/auth/account/delete — 注销账号（立即匿名化，不可恢复） */
export async function deleteAccount(opts: { password?: string; code?: string }): Promise<void> {
  const res = await authFetch('/api/auth/account/delete', {
    method: 'POST',
    body: JSON.stringify({ password: opts.password || '', code: opts.code || '' }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: '注销失败' }))
    throw new Error(errMsg(err.detail, `HTTP ${res.status}`))
  }
}

// ── 会员状态 ──
export interface MembershipInfo {
  active: boolean
  membership_expires_at: string | null
  days_remaining: number
  plan: string
  tier: string
  token_balance: number
  token_total: number
  task_token_limit: number
  max_task_rounds: number
  created_at?: string
  // 展示口径（2026-11-21）：服务端算好下发，前端只读，不允许自己算
  used_pct?: number
  remain_pct?: number
  papers_remaining?: number
  books_remaining?: number
  unit_paper_tokens?: number
  unit_book_tokens?: number
  unit_paper_pages?: number
  unit_book_pages?: number
}

/** GET /api/membership */
export async function getMembership(): Promise<MembershipInfo> {
  const res = await authFetch('/api/membership')
  if (!res.ok) throw new Error(`获取会员状态失败: HTTP ${res.status}`)
  return res.json()
}

// ── 免费额度 ──
export interface FreeUsage {
  used_count: number
  quota: number
  remaining: number
}

/** GET /api/free-usage */
export async function getFreeUsage(): Promise<FreeUsage> {
  const fp = await getDeviceFp()
  let url = `${AUTH_BASE}/api/free-usage?device_fp=${encodeURIComponent(fp)}`
  const uid = await getUserId()  // 已登录则附上，后端打标签
  if (uid) url += `&user_id=${uid}`
  // 2026-10-12（配合服务端 A1/#14）：免费额度自 09-26 起以账号为权威计数，
  // 带 JWT 才能让服务端走「账号」路径而不是「请求体自报 user_id」的弱路径。
  const res = await authRequest(url, { headers: await authHeaders() })
  if (!res.ok) throw new Error(`获取免费额度失败: HTTP ${res.status}`)
  return res.json()
}

/** POST /api/free-usage/consume — 消耗1次免费额度，用尽抛错 */
export async function consumeFreeUsage(): Promise<FreeUsage> {
  const fp = await getDeviceFp()
  const body: any = { device_fp: fp }
  const uid = await getUserId()
  if (uid) body.user_id = uid
  const res = await authRequest(`${AUTH_BASE}/api/free-usage/consume`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
    body: JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(errMsg(data.detail, '免费次数已用完'))
  return data
}

/** 从当前 access token 的 JWT payload 解析 user id（sub 声明 = 数字内部 id）。
 *  旧实现读 localStorage 的 'dm_auth' 键——Vue 时代遗留、全仓无写入点，
 *  恒 undefined（2026-10-09 安全审计顺带修复；免费额度打标签一直失效）。 */
async function getUserId(): Promise<number | undefined> {
  try {
    const t = await getAuthToken()
    if (!t) return undefined
    const parts = t.split('.')
    if (parts.length < 3) return undefined
    let b64 = parts[1]!.replace(/-/g, '+').replace(/_/g, '/')
    while (b64.length % 4) b64 += '='
    const payload = JSON.parse(atob(b64))
    const uid = Number(payload?.sub)
    return Number.isFinite(uid) ? uid : undefined
  } catch { return undefined }
}

// ═══════════════════════════════════════════════════════
// 工具清单（Python 8765）—— 模板市场用真实数据
// ═══════════════════════════════════════════════════════

export interface ToolInfo {
  name: string
  desc: string
}

/** 从 /api/health 读取后端真实可用的工具列表 */
export async function getTools(): Promise<ToolInfo[]> {
  try {
    const res = await fetch(`${PYTHON_BASE}/api/health`)
    if (!res.ok) return []
    const data = await res.json()
    const list = data?.available
    return Array.isArray(list) ? (list as ToolInfo[]) : []
  } catch {
    return []
  }
}

// ═══════════════════════════════════════════════════════
// 卡密激活（AUTH_BASE，需登录态）
// ═══════════════════════════════════════════════════════

export interface ActivateResponse {
  ok?: boolean
  membership_expires_at?: string
  days_remaining?: number
  plan?: string
  added_days?: number
  added_tokens?: number
  token_remaining?: number
  token_total?: number
  access_token?: string
  error?: string
}

/** POST /api/activate — 用激活码激活/续期会员（需已登录） */
export async function activateCard(code: string): Promise<ActivateResponse> {
  const device_fp = await getDeviceFp()
  const res = await authFetch('/api/activate', {
    method: 'POST',
    body: JSON.stringify({ code, device_fp }),
  })
  const data = await res.json().catch(() => ({} as any))
  if (!res.ok) {
    return { error: errMsg(data.detail, `HTTP ${res.status}`) }
  }
  // 激活后后端下发新 access（含更新的会员到期），立即写入
  if (data.access_token) await setAuthToken(data.access_token)
  return data as ActivateResponse
}

/** P1 底部统计条：任务级 LLM 统计（auth-server 结算后拉取）。
 *  后端 done 时可能早于 llm_tasks 结算（settled）→ 前端延迟补偿拉取。 */
export async function fetchLlmStats(taskId: string): Promise<Record<string, any> | null> {
  try {
    const headers = await authHeaders()
    const res = await fetch(`${AUTH_BASE}/api/llm-tasks/${encodeURIComponent(taskId)}/stats`, {
      headers,
      signal: AbortSignal.timeout(8000),
    })
    if (res.ok) {
      const j = await res.json().catch(() => null)
      return j && (j as any).requests ? (j as any) : null
    }
    return null
  } catch {
    return null
  }
}

// ── 问题反馈：上传诊断包 + 截图（2026-09-26 定案）─────────────────────
// 闭环：用户一键上传 → 拿短码给客服；服务端保留 30 天（/api/feedback）。
export type FeedbackResult = { code: string; reused?: boolean; files: number; images: number; keep_days: number }

/** 取最近一次排版的诊断包字节（同一数据源，与「导出诊断包」一致）。 */
export async function fetchDiagnoseBlob(): Promise<Blob> {
  const res = await fetch(downloadUrl('diagnose-latest.json'))
  if (!res.ok) throw new Error(`诊断包获取失败（${res.status}）`)
  return await res.blob()
}

/** 上传诊断包 + 截图（可选）+ 问题描述 → 返回短码。 */
export async function uploadFeedback(
  files: File[],
  note = '',
  meta: { app_version?: string; device_id?: string } = {},
): Promise<FeedbackResult> {
  const fd = new FormData()
  for (const f of files) fd.append('files', f, f.name)
  fd.append('note', note)
  fd.append('app_version', meta.app_version || '')
  // 设备指纹必须走 getDeviceFp()：真机取 Tauri local state 的 device_id；
  // 直接读 localStorage['device_fp'] 在本机恒为空 → 服务端拿不到身份，判重只能退到 IP
  fd.append('device_id', meta.device_id || (await getDeviceFp().catch(() => '')) || '')
  // 带上登录态：服务端据此把「同一账号 + 同一内容」的上传归并到同一个短码（缺省退到设备/IP）
  const token = await getAuthToken().catch(() => null)
  const res = await fetch(`${AUTH_BASE}/api/feedback`, {
    method: 'POST',
    body: fd,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!res.ok) {
    let detail = ''
    try {
      const j = await res.json()
      detail = typeof j?.detail === 'string' ? j.detail : JSON.stringify(j?.detail ?? '')
    } catch {
      /* 忽略解析失败，用状态码兜底 */
    }
    throw new Error(detail || `上传失败（${res.status}）`)
  }
  return (await res.json()) as FeedbackResult
}

/** SHA-256 → 十六进制（WebCrypto；Tauri WebView 里可用）。 */
async function sha256Hex(src: ArrayBuffer | Uint8Array): Promise<string> {
  // 复制进独立 ArrayBuffer：TS 的 Uint8Array<ArrayBufferLike> 不接受 SharedArrayBuffer 变体
  const bytes = src instanceof Uint8Array ? src : new Uint8Array(src)
  const buf = new ArrayBuffer(bytes.byteLength)
  new Uint8Array(buf).set(bytes)
  const d = await crypto.subtle.digest('SHA-256', buf)
  return Array.from(new Uint8Array(d)).map((b) => b.toString(16).padStart(2, '0')).join('')
}

/** 本地内容指纹：与后端 `_content_key` 同算法（各文件 sha256 排序 → 拼接 → 再哈希）。
 *  用来挡住「内容没变还一直点」：同一份诊断包不会再生出第二个短码（连请求都不发）。 */
export async function feedbackContentKey(files: File[]): Promise<string> {
  if (typeof crypto === 'undefined' || !crypto.subtle) return ''  // 非安全上下文：交给服务端判重
  const digs: string[] = []
  for (const f of files) digs.push(await sha256Hex(await f.arrayBuffer()))
  digs.sort()
  return await sha256Hex(new TextEncoder().encode(digs.join('\n')))
}

const FB_LAST_KEY = 'fb_last_upload'
export type FbLastUpload = { key: string; code: string; at: string }

/** 上次成功上传记录：重开设置页/重启应用后仍显示同一个短码，不会以为要重传。 */
export function getLastFeedbackUpload(): FbLastUpload | null {
  try {
    const raw = localStorage.getItem(FB_LAST_KEY)
    if (!raw) return null
    const v = JSON.parse(raw) as FbLastUpload
    return v && v.code ? v : null
  } catch {
    return null
  }
}

export function setLastFeedbackUpload(v: FbLastUpload): void {
  try {
    localStorage.setItem(FB_LAST_KEY, JSON.stringify(v))
  } catch {
    /* 存储不可用（隐私模式）时忽略：服务端仍会判重 */
  }
}

/** 按短码查反馈状态（桌面端自查，不需要管理密钥）。
 *  2026-10-12（配合服务端 B2/#2）：短码是可分享句柄，服务端对**匿名**读取只回
 *  脱敏信息（附件名/体积不外泄）；带上登录态与设备指纹才按「本人」返回完整字段。 */
export async function getFeedbackStatus(code: string): Promise<{
  code: string; created_at: string | null; app_version: string; status: string
  attachments: { kind: string; filename: string; size: number }[]
}> {
  const res = await fetch(`${AUTH_BASE}/api/feedback/${encodeURIComponent(code)}`, {
    headers: await authHeaders().catch(() => ({})),
  })
  if (!res.ok) throw new Error(`短码不存在或已清理（${res.status}）`)
  return await res.json()
}
