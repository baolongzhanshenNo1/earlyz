// ProductsView（React 版）：1:1 平移 earlyz-app/src/views/ProductsView.vue（421 行）
// 产物页：搜索 + 工具筛选 + 时间分组（今天/昨天/更早）记录卡片 + 下载/单删/批量删除
// 平移差异：
//  - toolIcons / toolLabel / formatDate 为源文件死代码（模板未引用）→ 省略（TS noUnusedLocals 会报错）
//  - Vue <style scoped> 全量平移 → 组件内 <style>；选择器加 .products 前缀防冲突；@keyframes spin → products-spin
//  - --secondary-container 在源主题（earlyz-theme.css）中未定义（Vue 端实际渲染为透明背景）
//    → 组件内兜底为 --secondary 的 14% 淡色（对齐 success-soft 等 soft token 口径）
//  - 记录删除/下载/批量删除均走 invoke / downloadResult / notify（React 端同名单签）
import { useEffect, useMemo, useState } from "react";
import { invoke } from "@/lib/tauri";
import { downloadPackage, downloadResult, fetchProductVariants } from "@/lib/api";
import { notify } from "@/lib/notify";
import { recordDisplayName } from "@/lib/display-name";

interface FormatRecord {
  id: number
  filename: string
  file_path?: string
  tool: string
  template_id?: string
  fixed_count?: number
  status: string
  created_at: string
}

interface TimeGroup {
  label: string
  items: FormatRecord[]
}

const toolFilters = [
  { key: "all", label: "全部" },
  { key: "thesis", label: "毕业论文" },
  { key: "tech_doc", label: "技术文档" },
  { key: "contract", label: "合同审查" },
  { key: "gov_doc", label: "政府公文" },
]

function toolTag(tool: string): string {
  const map: Record<string, string> = {
    thesis: "THESIS", gov_doc: "OFFICIAL", tech_doc: "TECH", contract: "LEGAL",
  }
  return map[tool] || tool.toUpperCase()
}

function formatTime(iso: string): string {
  if (!iso) return ""
  const d = iso.slice(0, 10)
  const now = new Date()
  const today = now.toISOString().slice(0, 10)
  const yesterday = new Date(now.getTime() - 86400000).toISOString().slice(0, 10)
  if (d === today || d === yesterday) return iso.slice(11, 16)
  // 更早的记录：补上日期（如 08-04 22:29），只看时间不知道是哪天
  return d.slice(5) + " " + iso.slice(11, 16)
}

function isDone(status: string): boolean {
  return status === "done" || status === "success"
}

export default function ProductsView() {
  const [records, setRecords] = useState<FormatRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [searchQuery, setSearchQuery] = useState("")
  const [activeFilter, setActiveFilter] = useState("all")
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [batchMode, setBatchMode] = useState(false)
  // 下载格式菜单（2026-10-08：Word+PDF 都存在时让用户选格式/打包；单一格式直接下载）
  const [dlMenu, setDlMenu] = useState<{ id: number; name: string; word: string | null; pdf: string | null } | null>(null)

  async function loadRecords() {
    setLoading(true)
    try {
      const list = await invoke<FormatRecord[]>("get_format_history", { limit: 100 })
      setRecords(Array.isArray(list) ? list : [])
    } catch {
      setRecords([])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadRecords()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const filtered = useMemo(() => {
    let list = records
    if (activeFilter !== "all") {
      list = list.filter((r) => r.tool === activeFilter)
    }
    if (searchQuery.trim()) {
      const q = searchQuery.trim().toLowerCase()
      list = list.filter(
        (r) =>
          `${r.filename} ${r.file_path || ""} ${recordDisplayName(r)}`
            .toLowerCase()
            .includes(q),
      )
    }
    return list
  }, [records, activeFilter, searchQuery])

  const grouped = useMemo<TimeGroup[]>(() => {
    const now = new Date()
    const today = now.toISOString().slice(0, 10)
    const yesterday = new Date(now.getTime() - 86400000).toISOString().slice(0, 10)
    const groups: Record<string, FormatRecord[]> = { 今天: [], 昨天: [], 更早: [] }
    for (const rec of filtered) {
      const d = rec.created_at.slice(0, 10)
      const key = d === today ? "今天" : d === yesterday ? "昨天" : "更早"
      if (groups[key]) groups[key].push(rec)
    }
    return Object.entries(groups)
      .filter(([, items]) => items.length > 0)
      .map(([label, items]) => ({ label, items }))
  }, [filtered])

  /** 全选/取消全选（当前过滤结果集） */
  const allSelected = filtered.length > 0 && selectedIds.size === filtered.length
  const selectedCount = selectedIds.size

  async function onDownload(rec: FormatRecord) {
    const name = rec.file_path || rec.filename
    if (!name) return
    setDlMenu(null)
    const v = await fetchProductVariants(name)
    if (v.word && v.pdf) {
      // 两种格式都在 → 弹格式菜单（Word / PDF / 打包）
      setDlMenu({ id: rec.id, name, word: v.word, pdf: v.pdf })
      return
    }
    const single = v.word || v.pdf
    if (single) {
      await downloadResult(single).catch((err) => console.warn("Download failed:", err))
      return
    }
    if (!v.probed) {
      // 探测端点不可用（旧后端/网络）→ 回退直接下载，保持旧行为
      await downloadResult(name).catch((err) => console.warn("Download failed:", err))
      return
    }
    notify("error", "文件不存在或已被清理")
  }

  function downloadVariant(name: string | null) {
    setDlMenu(null)
    if (!name) return
    void downloadResult(name).catch((err) => console.warn("Download failed:", err))
  }

  function downloadBoth(name: string) {
    setDlMenu(null)
    void downloadPackage(name).catch((err) => console.warn("Download failed:", err))
  }

  function toggleSelect(id: number) {
    const next = new Set(selectedIds)
    if (next.has(id)) next.delete(id); else next.add(id)
    setSelectedIds(next)
  }

  function deleteSingle(id: number) {
    void invoke("delete_format_record", { id })
      .then(() => {
        setRecords(records.filter((r) => r.id !== id))
        notify("success", "已删除 1 条记录")
      })
      .catch((err) => notify("error", `删除失败: ${err}`))
  }

  function batchDelete() {
    const ids = selectedIds
    let failed = 0
    const tasks: Promise<void>[] = []
    for (const id of ids) {
      tasks.push(
        invoke("delete_format_record", { id }).catch(() => { failed++ }).then(() => {}),
      )
    }
    void Promise.all(tasks).then(() => {
      setRecords(records.filter((r) => !ids.has(r.id)))
      setSelectedIds(new Set())
      setBatchMode(false)
      notify("success", "已删除 " + (ids.size - failed) + " 条记录" + (failed ? `（${failed} 条失败）` : ""))
    })
  }

  function toggleSelectAll() {
    if (allSelected) {
      setSelectedIds(new Set())
    } else {
      setSelectedIds(new Set(filtered.map((r) => r.id)))
    }
  }

  function toggleBatchMode() {
    setBatchMode(!batchMode)
    setSelectedIds(new Set())
  }

  return (
    <div className="products history">
      <header className="page-header">
        <h1>产物</h1>
        <p className="page-desc">查看和下载已完成的排版结果</p>
      </header>

      {/* Search + filters */}
      <div className="toolbar">
        <div className="search-box">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.5" y2="16.5" /></svg>
          <input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索排版记录..."
            className="search-input"
            data-guide="h-search"
          />
        </div>
        <div className="filter-pills">
          {toolFilters.map((f) => (
            <button
              key={f.key}
              className={`filter-pill${activeFilter === f.key ? " active" : ""}`}
              onClick={() => setActiveFilter(f.key)}
            >{f.label}</button>
          ))}
        </div>
        <div className="toolbar-actions">
          {batchMode && (
            <button className={`btn-batch-toggle${allSelected ? " active" : ""}`} onClick={toggleSelectAll}>{allSelected ? "取消全选" : "全选"}</button>
          )}
          {batchMode && selectedCount > 0 && (
            <button className="btn-delete-batch" onClick={() => void batchDelete()}>删除 ({selectedCount})</button>
          )}
          <button className={`btn-batch-toggle${batchMode ? " active" : ""}`} onClick={toggleBatchMode}>{batchMode ? "取消" : "批量删除"}</button>
        </div>
      </div>

      {/* Loading */}
      {loading ? (
        <div className="state-box">
          <div className="spinner" />
          <span>加载中…</span>
        </div>
      ) : filtered.length === 0 ? (
        /* Empty */
        <div className="state-box empty">
          <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round">
            <path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
          </svg>
          <p>暂无排版记录</p>
          <p className="state-sub">上传文档开始第一次排版</p>
        </div>
      ) : (
        /* Time-grouped records */
        <div className="records-area">
          {grouped.map((group) => (
            <div key={group.label} className="time-group">
              <div className="group-heading">{group.label}</div>
              {group.items.map((rec) => (
                <div key={rec.id} className="record-card" data-guide="h-row">
                  {batchMode && (
                    <div className="card-check" onClick={() => toggleSelect(rec.id)}>
                      {selectedIds.has(rec.id) ? <span className="check-on">✓</span> : <span className="check-off" />}
                    </div>
                  )}
                  <div className="card-left">
                    <div className={`file-icon ${rec.tool}`}>
                      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                        {rec.tool === "thesis" ? (
                          <>
                            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                            <polyline points="14 2 14 8 20 8" />
                            <line x1="12" y1="18" x2="12" y2="12" />
                            <line x1="9" y1="15" x2="15" y2="15" />
                          </>
                        ) : rec.tool === "tech_doc" ? (
                          <>
                            <rect x="4" y="6" width="16" height="12" rx="2" />
                            <line x1="4" y1="10" x2="20" y2="10" />
                            <line x1="8" y1="2" x2="8" y2="6" />
                            <line x1="16" y1="2" x2="16" y2="6" />
                          </>
                        ) : rec.tool === "contract" ? (
                          <>
                            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                            <polyline points="14 2 14 8 20 8" />
                            <line x1="16" y1="13" x2="8" y2="13" />
                            <line x1="16" y1="17" x2="8" y2="17" />
                            <line x1="10" y1="9" x2="8" y2="9" />
                          </>
                        ) : (
                          <>
                            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                            <polyline points="14 2 14 8 20 8" />
                          </>
                        )}
                      </svg>
                    </div>
                    <div className="card-info">
                      <span className="card-name">
                        {recordDisplayName(rec)}
                      </span>
                      <div className="card-meta">
                        <span className="meta-tag">{toolTag(rec.tool)}</span>
                        {rec.fixed_count ? <span className="meta-fixes">{rec.fixed_count} 处修正</span> : null}
                        <span className="meta-time">{formatTime(rec.created_at)}</span>
                      </div>
                    </div>
                  </div>
                  <div className="card-right">
                    <span className={`status-pill ${isDone(rec.status) ? "ok" : "warn"}`}>
                      {isDone(rec.status) ? "已完成" : "处理中"}
                    </span>
                    {isDone(rec.status) && (
                      <div className="dl-wrap">
                        <button className="dl-btn" onClick={() => void onDownload(rec)} title="下载">
                          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                            <polyline points="7 10 12 15 17 10" />
                            <line x1="12" y1="15" x2="12" y2="3" />
                          </svg>
                        </button>
                        {dlMenu && dlMenu.id === rec.id && (
                          <>
                            <div className="dl-backdrop" onClick={() => setDlMenu(null)} />
                            <div className="dl-menu">
                              {dlMenu.pdf && (
                                <button className="dl-menu-item" onClick={() => downloadVariant(dlMenu.pdf)}>下载 PDF</button>
                              )}
                              {dlMenu.word && (
                                <button className="dl-menu-item" onClick={() => downloadVariant(dlMenu.word)}>下载 Word</button>
                              )}
                              <div className="dl-menu-sep" />
                              <button className="dl-menu-item" onClick={() => downloadBoth(dlMenu.name)}>打包下载（Word + PDF）</button>
                            </div>
                          </>
                        )}
                      </div>
                    )}
                    <button className="dl-btn dl-delete" onClick={() => deleteSingle(rec.id)} title="删除">×</button>
                  </div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      <style>{`/* ProductsView.vue <style scoped> 1:1 平移（class 名保留；选择器加 .products 前缀防冲突） */
.products {
  /* 源主题未定义 --secondary-container（Vue 端渲染为透明）；兜底为 --secondary 14% 淡色，对齐 success-soft 等 */
  --secondary-container: #33428214;
}
.dark .products { --secondary-container: #b8c4ff14; }

.products.history {
  height: 100%; overflow-y: auto;
  padding: 28px 40px 40px;
  display: flex; flex-direction: column; gap: 20px;
}

.products .page-header h1 {
  font-size: 20px; font-weight: 700; color: var(--text);
  font-family: 'Public Sans', var(--font-sans);
  letter-spacing: -0.01em; margin-bottom: 4px;
}
.products .page-desc { font-size: 13px; color: var(--text-muted); }

.products .toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.products .toolbar-actions { margin-left: auto; display: flex; gap: 8px; }
.products .search-box {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 14px; border-radius: 10px;
  background: var(--surface-low); border: 1px solid var(--border-subtle);
  color: var(--text-muted);
}
.products .search-input {
  flex: 1; border: none; outline: none; background: transparent;
  color: var(--text); font-size: 13px; font-family: inherit;
}
.products .search-input::placeholder { color: var(--text-muted); }

.products .filter-pills { display: flex; gap: 6px; flex-wrap: wrap; }
.products .filter-pill {
  padding: 5px 13px; border-radius: 20px; border: 1px solid var(--border-subtle);
  background: transparent; color: var(--text-muted);
  font-size: 12px; font-family: inherit; font-weight: 500; cursor: pointer;
  transition: all var(--transition-fast);
}
.products .filter-pill:hover { border-color: var(--primary); color: var(--text); }
.products .filter-pill.active {
  background: var(--primary-container); color: var(--on-primary-container);
  border-color: var(--primary-container);
}

.products .state-box {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 12px; padding: 80px 0;
  color: var(--text-muted); font-size: 13px;
}
.products .state-sub { font-size: 12px; color: var(--text-muted); opacity: 0.6; }
.products .state-box.empty svg { color: var(--text-muted); opacity: 0.4; }

.products .spinner {
  width: 24px; height: 24px; border: 2px solid var(--border-subtle);
  border-top-color: var(--primary); border-radius: 50%;
  animation: products-spin 0.7s linear infinite;
}
@keyframes products-spin { to { transform: rotate(360deg); } }

.products .records-area { display: flex; flex-direction: column; gap: 24px; }

.products .time-group { display: flex; flex-direction: column; gap: 1px; }
.products .group-heading {
  font-size: 10px; font-weight: 700; letter-spacing: 0.08em;
  color: var(--text-muted); text-transform: uppercase;
  padding: 12px 0 8px 4px;
}

.products .record-card {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 14px; border-radius: 10px;
  background: transparent; border: 1px solid transparent;
  transition: all var(--transition-fast);
}
.products .record-card:hover {
  background: var(--surface-hover);
  border-color: var(--border-subtle);
}

.products .card-left { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 0; }

.products .file-icon {
  width: 40px; height: 40px; border-radius: 10px;
  background: var(--surface-container);
  display: flex; align-items: center; justify-content: center;
  color: var(--text-muted); flex-shrink: 0;
}
.products .file-icon.thesis { background: var(--primary-container); color: var(--primary); }
.products .file-icon.tech_doc { background: var(--secondary-container); color: var(--secondary); }
.products .file-icon.contract { background: var(--success-soft); color: var(--success); }
.products .file-icon.gov_doc { background: var(--warning-soft); color: var(--warning); }

.products .card-info { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.products .card-name {
  font-size: 13.5px; font-weight: 500; color: var(--text);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.products .card-meta { display: flex; gap: 8px; align-items: center; font-size: 11px; color: var(--text-muted); }
.products .meta-tag {
  padding: 1px 6px; border-radius: 4px;
  background: var(--surface-hover); font-weight: 600;
  font-size: 10px; letter-spacing: 0.04em;
}
.products .meta-fixes { color: var(--text-muted); }
.products .meta-time { color: var(--text-muted); }

.products .card-right { display: flex; align-items: center; gap: 12px; flex-shrink: 0; }

.products .status-pill {
  font-size: 11px; font-weight: 600; padding: 3px 10px; border-radius: 6px;
}
.products .status-pill.ok { color: var(--success); background: var(--success-soft); }
.products .status-pill.warn { color: var(--warning); background: var(--warning-soft); }

.products .dl-btn {
  display: flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; border-radius: 8px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-low); color: var(--text-muted);
  cursor: pointer;
  transition: all var(--transition-fast);
}
.products .dl-btn:hover {
  border-color: var(--primary); color: var(--primary);
  background: var(--brand-accent-soft);
}

.products .state-box.empty p.state-sub { font-size: 12px; color: var(--text-muted); margin-top: 4px; }

/* Batch delete */
.products .btn-batch-toggle {
  padding: 6px 14px; border: 1px solid var(--border-subtle); border-radius: 8px;
  background: var(--surface-low); color: var(--text-muted);
  font-size: 12px; font-family: inherit; cursor: pointer;
  transition: all var(--transition-fast);
}
.products .btn-batch-toggle:hover { background: var(--surface-hover); color: var(--text); }
.products .btn-batch-toggle.active { background: var(--danger-soft); color: var(--danger); border-color: var(--danger); }
.products .btn-delete-batch {
  padding: 6px 14px; border: none; border-radius: 8px;
  background: var(--danger); color: var(--text-on-brand);
  font-size: 12px; font-family: inherit; cursor: pointer;
}
.products .card-check {
  display: flex; align-items: center; justify-content: center;
  width: 22px; height: 22px; border-radius: 6px;
  border: 1.5px solid var(--text-muted); cursor: pointer;
  flex-shrink: 0;
  background: var(--background);
  margin-right: 12px;
}
.products .card-check:hover { border-color: var(--primary); }
.products .card-check .check-on {
  width: 22px; height: 22px; display: flex; align-items: center; justify-content: center;
  background: var(--primary); color: var(--text-on-brand); border-radius: 6px; font-size: 13px;
}
.products .card-check .check-off { width: 14px; height: 14px; }
.products .dl-btn.dl-delete {
  width: 26px; height: 26px; font-size: 16px; line-height: 1;
  display: flex; align-items: center; justify-content: center;
}
.products .dl-btn.dl-delete:hover { background: var(--danger); color: var(--text-on-brand); }

/* 下载格式菜单（2026-10-08：Word/PDF/打包 选择） */
.products .dl-wrap { position: relative; display: flex; }
.products .dl-backdrop { position: fixed; inset: 0; z-index: 40; }
.products .dl-menu {
  position: absolute; top: calc(100% + 6px); right: 0; z-index: 41;
  min-width: 188px; padding: 5px;
  background: var(--surface-container); border: 1px solid var(--border-subtle);
  border-radius: 10px;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.18);
  display: flex; flex-direction: column; gap: 2px;
}
.products .dl-menu-item {
  display: block; width: 100%; text-align: left;
  padding: 8px 10px; border: none; border-radius: 7px; background: transparent;
  color: var(--text); font-size: 12.5px; font-family: inherit; font-weight: 500;
  cursor: pointer; transition: background var(--transition-fast);
  white-space: nowrap;
}
.products .dl-menu-item:hover { background: var(--surface-hover); }
.products .dl-menu-sep { height: 1px; background: var(--border-subtle); margin: 4px 2px; }
`}</style>
    </div>
  )
}
