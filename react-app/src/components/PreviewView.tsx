// PreviewView（React 版）：页面预览（改前/改后）+ 改动清单 + 诊断包导出
// 2026-09-23 轨迹→预览改版：一级入口从开发者轨迹移到用户可读的页面证据
//（价值主张「改了什么、为什么改、证据在哪」——证据就是页面预览）
// 渲染链 = officecli 截图（禁 LibreOffice：双栏文档失真，台架实锤）；
// 渲染器 ≠ Word，最终交付以 Word 真机为准（文案口径已注明）
import { useEffect, useState } from "react";
import { fetchRenderPages, renderPageUrl, downloadResult } from "@/lib/api";
import type { PreviewViewProps } from "@/app/chat-contracts";
import { NapMask } from "@/components/NapMask";

type Mode = "before" | "after";

/** 预览文档状态（ChatView 持有；会话切换时重置） */
export type PreviewDocState = Omit<PreviewViewProps, "onClose">;

interface PageSet {
  loading: boolean;
  error: string;
  pages: string[];
  page_count: number;
}

const EMPTY_SET: PageSet = { loading: false, error: "", pages: [], page_count: 0 };

export default function PreviewView({
  before,
  after,
  planDetails,
  changes,
  onClose,
}: PreviewViewProps) {
  // 有改后默认看改后（用户最关心结果）；只有改前时只显示改前
  const [mode, setMode] = useState<Mode>(after ? "after" : "before");
  const [pageSet, setPageSet] = useState<PageSet>(EMPTY_SET);
  const [listOpen, setListOpen] = useState(false);

  const target = mode === "after" ? after : before;

  useEffect(() => {
    if (!target) {
      setPageSet(EMPTY_SET);
      return;
    }
    let alive = true;
    setPageSet({ loading: true, error: "", pages: [], page_count: 0 });
    fetchRenderPages(target)
      .then((r) => {
        if (!alive) return;
        if (r.success) {
          setPageSet({ loading: false, error: "", pages: r.pages, page_count: r.page_count });
        } else {
          setPageSet({ loading: false, error: r.error || "页面生成失败", pages: [], page_count: 0 });
        }
      })
      .catch((e: Error) => {
        if (!alive) return;
        setPageSet({ loading: false, error: e.message || "页面生成失败", pages: [], page_count: 0 });
      });
    return () => {
      alive = false;
    };
  }, [target]);

  // 改动清单：按依据分组（与对话内「排版依据」同口径），无明细时回退改动日志
  const groups = new Map<string, number>();
  for (const d of planDetails) {
    const key = d.source || "规范规则";
    groups.set(key, (groups.get(key) ?? 0) + 1);
  }

  const hasBefore = !!before;
  const hasAfter = !!after;

  return (
    <div className="preview-panel">
      {/* 头栏 */}
      <div className="preview-panel-header">
        <div className="preview-panel-title">
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="var(--primary)"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
            <line x1="8" y1="13" x2="16" y2="13" />
            <line x1="8" y1="17" x2="13" y2="17" />
          </svg>
          <span>预览</span>
        </div>
        <div className="flex items-center gap-2">
          <button
            className="pv-tool-btn"
            title="导出诊断包"
            onClick={() => void downloadResult("diagnose-latest.json")}
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            导出诊断包
          </button>
          <button className="preview-close-btn" onClick={onClose} title="关闭">
            ×
          </button>
        </div>
      </div>

      {/* 工具条：改前/改后 切换 + 页数 */}
      <div className="pv-toolbar">
        <div className="pv-seg">
          <button
            className={`pv-seg-btn ${mode === "before" ? "active" : ""}`}
            onClick={() => setMode("before")}
            disabled={!hasBefore}
          >
            改前
          </button>
          <button
            className={`pv-seg-btn ${mode === "after" ? "active" : ""}`}
            onClick={() => setMode("after")}
            disabled={!hasAfter}
          >
            改后
          </button>
        </div>
        {pageSet.page_count > 0 && (
          <span className="pv-count">共 {pageSet.page_count} 页</span>
        )}
        <span className="pv-hint">效果预览 · 以 Word 打开为准</span>
      </div>

      {/* 改动清单（折叠——轨迹的一级入口下放到这里） */}
      {(planDetails.length > 0 || changes.length > 0) && (
        <div className="pv-changes">
          <button className="pv-changes-toggle" onClick={() => setListOpen(!listOpen)}>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" style={{ transform: listOpen ? "rotate(180deg)" : "none", transition: "transform .2s linear" }}>
              <polyline points="6 9 12 15 18 9" />
            </svg>
            改动清单（{planDetails.length || changes.length} 项）
          </button>
          {listOpen && (
            <div className="pv-changes-body">
              {planDetails.length > 0
                ? [...groups.entries()].map(([source, count]) => (
                    <div key={source} className="pv-change-row">
                      <span className="pv-change-name">{source}</span>
                      <span className="pv-change-count">{count} 处</span>
                    </div>
                  ))
                : changes.map((c, i) => (
                    <div key={i} className="pv-change-row">
                      <span className="pv-change-name">{c}</span>
                    </div>
                  ))}
            </div>
          )}
        </div>
      )}

      {/* 页面栈 */}
      <div className="pv-pages">
        {!hasBefore && !hasAfter ? (
          <div className="trace-empty">
            <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <polyline points="14 2 14 8 20 8" />
            </svg>
            <p>上传文档并完成排版后，这里显示页面效果</p>
          </div>
        ) : pageSet.loading ? (
          <NapMask />
        ) : pageSet.error ? (
          <div className="trace-empty">
            <p>页面生成失败：{pageSet.error}</p>
          </div>
        ) : (
          pageSet.pages.map((u, i) => (
            <div key={u} className="pv-page">
              <img src={renderPageUrl(u)} alt={`第 ${i + 1} 页`} loading="lazy" />
              <div className="pv-page-label">第 {i + 1} 页</div>
            </div>
          ))
        )}
      </div>

      <style>{`
.preview-panel {
  flex: 1; min-height: 0;
  overflow-y: auto;
  padding: 18px 22px;
  background: var(--surface-high, var(--surface));
}
.preview-panel-header {
  display: flex; align-items: center; justify-content: space-between;
  margin-bottom: 12px;
}
.preview-panel-title {
  display: flex; align-items: center; gap: 8px;
  font-size: 15px; font-weight: 600; color: var(--text);
}
.preview-close-btn {
  background: none; border: none;
  color: var(--text-muted); font-size: 20px;
  cursor: pointer; padding: 4px 8px; line-height: 1;
}
.preview-close-btn:hover { color: var(--text); }
.pv-tool-btn {
  display: inline-flex; align-items: center; gap: 5px;
  background: none; border: 1px solid var(--border, #e5e7eb);
  border-radius: 8px; padding: 4px 10px;
  font-size: 12px; color: var(--muted-foreground, #6b7280);
  cursor: pointer; transition: color .15s linear, border-color .15s linear;
}
.pv-tool-btn:hover { color: var(--text); border-color: var(--text-muted); }
/* 吸顶常驻（2026-09-27 用户要求）：下滑看页面时改前/改后仍可点 */
.pv-toolbar {
  display: flex; align-items: center; gap: 12px;
  position: sticky; top: -18px; z-index: 5;
  margin: 0 -22px 10px;
  padding: 10px 22px;
  background: var(--surface-high, var(--surface));
  border-bottom: 1px solid var(--border, #e5e7eb);
}
.pv-seg {
  display: inline-flex; padding: 2px;
  border-radius: 9px; background: var(--surface, #fafafa);
  border: 1px solid var(--border, #e5e7eb);
}
.pv-seg-btn {
  border: none; background: none; cursor: pointer;
  padding: 4px 14px; border-radius: 7px;
  font-size: 12.5px; color: var(--muted-foreground, #6b7280);
  transition: background .15s linear, color .15s linear;
}
.pv-seg-btn.active {
  background: var(--surface-hover, #f3f4f6);
  color: var(--text); font-weight: 500;
}
.pv-seg-btn:disabled { opacity: .4; cursor: default; }
.pv-count { font-size: 12px; color: var(--muted-foreground, #6b7280); }
.pv-hint { margin-left: auto; font-size: 11px; color: var(--muted-foreground, #9ca3af); }
.pv-changes {
  margin-bottom: 12px;
  border: 1px solid var(--border, #e5e7eb);
  border-radius: 10px; overflow: hidden;
}
.pv-changes-toggle {
  display: flex; align-items: center; gap: 6px;
  width: 100%; padding: 8px 12px;
  background: none; border: none; cursor: pointer;
  font-size: 12.5px; color: var(--muted-foreground, #6b7280);
  transition: color .15s linear;
}
.pv-changes-toggle:hover { color: var(--text); }
.pv-changes-body { padding: 2px 12px 8px; }
.pv-change-row {
  display: flex; align-items: center; justify-content: space-between;
  gap: 12px; padding: 4px 0; font-size: 12.5px;
  border-top: 1px solid var(--border-subtle, transparent);
}
.pv-change-name { color: var(--text); word-break: break-all; }
.pv-change-count { color: var(--muted-foreground, #6b7280); flex-shrink: 0; }
.pv-pages {
  display: flex; flex-direction: column; align-items: center; gap: 16px;
  padding-bottom: 24px;
}
.pv-page { position: relative; width: min(100%, 640px); }
.pv-page img {
  display: block; width: 100%; height: auto;
  border-radius: 4px;
  box-shadow: 0 2px 10px rgba(0,0,0,.14);
  background: #fff;
}
.pv-page-label {
  margin-top: 4px; text-align: center;
  font-size: 11px; color: var(--muted-foreground, #9ca3af);
}
/* ── 打盹遮罩（2026-11-21 用户拍板：客户多为女性 → 萌系暖色，不用科技蓝）──
   暖色只作用于本组件，不写进全站 token；暗色用暖深底而非夜蓝。 */
.pv-nap {
  width: min(100%, 640px); aspect-ratio: 1 / 1.414;
  border-radius: 6px; background: #fffdfb;
  box-shadow: 0 2px 10px rgba(0,0,0,.14);
  position: relative; overflow: hidden;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px;
  padding-bottom: 3%;
}
/* 纸面淡横线：不给 640px 大页留一片死白 */
.pv-nap::before, .pv-nap::after {
  content: ""; position: absolute; left: 14%; right: 14%; height: 3px; border-radius: 2px;
  background: rgba(43,37,35,.055);
}
.pv-nap::before { top: 13%; box-shadow: 0 11px 0 rgba(43,37,35,.05); }
.pv-nap::after { bottom: 15%; box-shadow: 0 -11px 0 rgba(43,37,35,.05); }
.dark .pv-nap::before, .dark .pv-nap::after { background: rgba(255,255,255,.10); }
.dark .pv-nap::before { box-shadow: 0 11px 0 rgba(255,255,255,.075); }
.dark .pv-nap::after { box-shadow: 0 -11px 0 rgba(255,255,255,.075); }
.dark .pv-nap { background: #241c19; box-shadow: 0 2px 10px rgba(0,0,0,.5); }
.pv-nap-stage { position: relative; display: inline-flex; align-items: center; justify-content: center; }
.pv-nap-face {
  font-family: "Microsoft YaHei", "MS Gothic", sans-serif;
  font-size: 56px; line-height: 68px; color: #2b2523; white-space: pre;
  animation: pvNapBreathe 3.2s linear infinite;
}
.dark .pv-nap-face { color: #f4ece7; }
@keyframes pvNapBreathe { 0%, 100% { opacity: 1; } 50% { opacity: .72; } }
.pv-nap-z { position: absolute; color: #fb0f43; font-weight: 600; }
.dark .pv-nap-z { color: #ff6180; }
.pv-nap-z.z1 { left: 100%; top: 10px; font-size: 15px; animation: pvNapZ 2.8s linear infinite; }
.pv-nap-z.z2 { left: 107%; top: -10px; font-size: 20px; animation: pvNapZ 2.8s linear infinite .9s; }
.pv-nap-z.z3 { left: 114%; top: -32px; font-size: 26px; animation: pvNapZ 2.8s linear infinite 1.8s; }
@keyframes pvNapZ {
  0% { opacity: 0; transform: translateY(8px) rotate(-6deg); }
  25% { opacity: 1; }
  100% { opacity: 0; transform: translateY(-34px) rotate(9deg); }
}
.pv-nap-cap { margin: 0; font-size: 12.5px; line-height: 18px; color: #8a7b74; text-align: center; }
.dark .pv-nap-cap { color: #b6a49c; }
.pv-nap-cap em {
  display: block; font-style: normal; font-size: 10.5px; line-height: 15px;
  margin-top: 3px; opacity: .82; font-variant-numeric: tabular-nums;
}
@media (prefers-reduced-motion: reduce) {
  .pv-nap-face, .pv-nap-z { animation: none; }
  .pv-nap-z { opacity: .9; }
}
`}</style>
    </div>
  );
}
