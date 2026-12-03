const AUTH_BASE = (import.meta as any).env?.VITE_AUTH_BASE || 'https://baolongzhanshen.cn'
const ANNOUNCEMENT_URL = `${AUTH_BASE}/api/announcements/latest`
const CACHE_KEY = 'earlyz-announcement-cache-v1'
const READ_KEY = 'earlyz-announcement-read-token'

export interface Announcement {
  id: string
  title: string
  body: string
  published_at: string
  level: 'info' | 'success' | 'warning'
  /** 可选：这条公告要亮红点的菜单（subscription=会员订阅 / templates=模板与工具）；省略则只亮铃铛 */
  highlight?: 'subscription' | 'templates'
}

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export interface AnnouncementResult {
  announcement: Announcement | null
  source: 'network' | 'cache' | 'none'
  error?: string
}

interface FetchOptions {
  storage?: StorageLike
  fetchImpl?: typeof fetch
  timeoutMs?: number
}

function defaultStorage(): StorageLike {
  return localStorage
}

function isAnnouncement(value: unknown): value is Announcement {
  if (!value || typeof value !== 'object') return false
  const item = value as Record<string, unknown>
  return typeof item.id === 'string'
    && /^[A-Za-z0-9._-]{1,96}$/.test(item.id)
    && typeof item.title === 'string'
    && item.title.length > 0
    && item.title.length <= 120
    && typeof item.body === 'string'
    && item.body.length > 0
    && item.body.length <= 4000
    && typeof item.published_at === 'string'
    && !Number.isNaN(Date.parse(item.published_at))
    && (item.level === 'info' || item.level === 'success' || item.level === 'warning')
    // 服务端曾把「未设置」序列化成 null（2026-10-25 实测：导致整条公告判为无效、
    // 静默退回本地缓存旧公告）。字段可缺省、可为 null，只有明确给了非空值才校验。
    && (item.highlight === undefined || item.highlight === null
        || item.highlight === 'subscription' || item.highlight === 'templates')
}

function readCachedAnnouncement(storage: StorageLike): Announcement | null {
  try {
    const raw = storage.getItem(CACHE_KEY)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    return isAnnouncement(parsed) ? parsed : null
  } catch {
    return null
  }
}

export function announcementToken(announcement: Announcement): string {
  return `${announcement.id}:${announcement.published_at}`
}

export function isAnnouncementUnread(announcement: Announcement, storage: StorageLike = defaultStorage()): boolean {
  try {
    return storage.getItem(READ_KEY) !== announcementToken(announcement)
  } catch {
    return true
  }
}

export function markAnnouncementRead(announcement: Announcement, storage: StorageLike = defaultStorage()): void {
  try {
    storage.setItem(READ_KEY, announcementToken(announcement))
  } catch {
    // Storage may be disabled; acknowledgement still closes the current UI instance.
  }
}

export async function fetchLatestAnnouncement(options: FetchOptions = {}): Promise<AnnouncementResult> {
  const storage = options.storage || defaultStorage()
  const fetchImpl = options.fetchImpl || fetch
  const signal = AbortSignal.timeout(options.timeoutMs ?? 9000)

  try {
    const response = await fetchImpl(ANNOUNCEMENT_URL, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    })
    if (response.status === 204) {
      storage.removeItem(CACHE_KEY)
      return { announcement: null, source: 'network' }
    }
    if (!response.ok) throw new Error(`公告服务 HTTP ${response.status}`)

    const payload: unknown = await response.json()
    if (!isAnnouncement(payload)) throw new Error('公告服务返回了无效数据')
    storage.setItem(CACHE_KEY, JSON.stringify(payload))
    return { announcement: payload, source: 'network' }
  } catch (error) {
    const cached = readCachedAnnouncement(storage)
    const message = error instanceof Error ? error.message : String(error)
    if (cached) return { announcement: cached, source: 'cache', error: message }
    return { announcement: null, source: 'none', error: message }
  }
}
