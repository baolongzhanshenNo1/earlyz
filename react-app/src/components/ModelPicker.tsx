/**
 * ModelPicker — dsh 原版三层模型选择器（1:1 移植 dsh-effort-slider 交互，自 ModelPicker.vue 平移）
 * 触发器：模型名 + 推理等级（斜体着色）+ 展开箭头（合一显示）
 * 点击 → 两行菜单：模型 ▸ 当前模型 / 推理等级 ▸ 当前档位（紫色斜体）
 * 点「推理等级」→ EffortPanel 黑卡（WebGL 火焰）；点「模型」→ 模型列表
 * 云端 LLM 会员：模型行禁用（照常拉取列表正常显示），提醒无法选择模型。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { activateLlmProvider, fetchLlmModels, getLlmConfig, type LlmProfile } from "@/lib/api";
import { T_MENU, T_MORPH } from "@/lib/motion";
import type { ModelPickerProps } from "@/app/chat-contracts";
import EffortPanel from "./EffortPanel";

const EFFORT_NAMES: Record<string, string> = {
  off: "OFF", low: "Low", high: "High", max: "Ultracode",
};
/** 旧版档位（服务端已不支持 reasoning_effort=medium）→ 按 dsh 默认档 high 归位。 */
export function normalizeEffort(raw: string | null | undefined): string {
  const v = (raw || "").trim().toLowerCase();
  return v === "medium" ? "high" : v;
}

type View = "menu" | "effort" | "models";

/** v2：按供应商分组的可选项（供应商 · 模型 两层展示，dsh 列表语言） */
interface PickGroup {
  pid: string;                     // "" = 云端统一列表（会员）
  pname: string;
  active: boolean;
  models: { id: string; name: string }[];
}

export default function ModelPicker({
  convId,
  model,
  effort,
  cloudMember,
  onChangeModel,
  onChangeEffort,
}: ModelPickerProps) {
  const [view, setView] = useState<View>("menu");
  const [menuOpen, setMenuOpen] = useState(false);
  const rootEl = useRef<HTMLDivElement | null>(null);
  const [groups, setGroups] = useState<PickGroup[]>([]);
  const [activePid, setActivePid] = useState("");
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelsError, setModelsError] = useState("");
  // 供应商分组折叠态（只记用户手动切换过的；未记的按默认：使用中的展开、其余折叠）
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  // 面板高度：移植 transaction-list 的 useMeasure + animate({height}) 手法——
  // 内容变了先量出自然高度，外层 motion 再弹性过渡（卡片自己「长出来」，不跳变）。
  const panelInner = useRef<HTMLDivElement | null>(null);
  const [panelH, setPanelH] = useState(0);

  // 外部点击关闭（document mousedown，组件内 addEventListener/cleanup）
  useEffect(() => {
    function onDocMouseDown(e: MouseEvent) {
      if (rootEl.current && !rootEl.current.contains(e.target as Node)) {
        setMenuOpen(false);
        setView("menu");
      }
    }
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, []);

  const loadModels = useCallback(async () => {
    setModelsLoading(true);
    setModelsError("");
    try {
      if (cloudMember) {
        // 云端会员：模型由云端统一提供（服务端代理列表）
        const r = await fetchLlmModels({});
        if (r.ok && r.models) setGroups([{ pid: "", pname: "", active: true, models: r.models }]);
        else {
          setGroups([]);
          setModelsError(r.error || "无法获取模型列表");
        }
        return;
      }
      // 本地 / 免费试用 / BYOK：来自本地供应商配置（多供应商 → 分组展示）
      const cfg = await getLlmConfig();
      const gs: PickGroup[] = (cfg.providers ?? []).map((p: LlmProfile) => ({
        pid: p.id,
        pname: p.name,
        active: p.id === cfg.active_id,
        models: (p.models.length ? p.models : p.model ? [p.model] : []).map((id) => ({ id, name: id })),
      }));
      setGroups(gs);
      setActivePid(cfg.active_id || "");
      if (!gs.length) setModelsError("还没有配置模型：到「设置 → 模型设置」添加供应商");
      else if (gs.every((g) => !g.models.length)) setModelsError("供应商还没有模型：到「设置 → 模型设置」获取并保存");
    } catch (e: any) {
      setGroups([]);
      setModelsError(e?.message || "获取模型列表失败");
    } finally {
      setModelsLoading(false);
    }
  }, [cloudMember]);

  // convId 变化或首次挂载即拉取模型（不等用户展开菜单——触发器要第一时间显示模型名）
  useEffect(() => {
    void loadModels();
  }, [convId, loadModels]);

  // 面板自然高度测量：菜单（两行）与模型列表（分组+行）高度差很大，
  // 换内容时由 ResizeObserver 重新量，外层再过渡——这就是 transaction-list 的 morph 手感。
  useEffect(() => {
    const el = panelInner.current;
    if (!el || !menuOpen || view === "effort") return;
    const ro = new ResizeObserver((entries) => {
      for (const en of entries) setPanelH(en.contentRect.height);
    });
    ro.observe(el);
    setPanelH(el.offsetHeight);
    return () => ro.disconnect();
  }, [menuOpen, view]);

  const eff = normalizeEffort(effort) || "high"; // 空=默认档（dsh 默认 high）：class/高亮/面板统一归一，避免 e- 无色
  const effortLabel = EFFORT_NAMES[eff] || "High";
  const flatCount = groups.reduce((n, g) => n + g.models.length, 0);
  const firstModel = groups.find((g) => g.active)?.models[0]?.id || groups[0]?.models[0]?.id || "";
  // 触发器：显式选择 > 使用中供应商首个模型 > 占位
  const triggerLabel = cloudMember ? "云端模型" : model || firstModel || (modelsLoading ? "加载中…" : "模型");
  const cloudModelLabel = "云端模型";
  const activeProviderName = groups.find((g) => g.active)?.pname || "";

  function toggleMenu() {
    const next = !menuOpen;
    setMenuOpen(next);
    setView("menu");
    if (next && !flatCount && !modelsLoading) void loadModels();
  }
  /** 该分组是否为「使用中」：以 activePid 为准（切换后即时生效，不等重新拉取） */
  function isActiveGroup(g: PickGroup): boolean {
    return g.pid ? g.pid === activePid : g.active;
  }
  function openEffort() {
    setView("effort");
  }
  function openModels() {
    if (cloudMember) return;
    setView("models");
    if (!flatCount && !modelsLoading) void loadModels();
  }
  function backToMenu() {
    setView("menu");
  }
  function closeAll() {
    setMenuOpen(false);
    setView("menu");
  }
  /** 分组是否展开：用户手动切过按用户，没切过则「使用中的展开、其余折叠」 */
  function isOpen(g: PickGroup): boolean {
    const k = g.pid || "cloud";
    return !(folded[k] ?? !isActiveGroup(g));
  }
  function toggleGroup(g: PickGroup) {
    const k = g.pid || "cloud";
    setFolded((prev) => ({ ...prev, [k]: !(prev[k] ?? !isActiveGroup(g)) }));
  }
  /** 选择模型：跨供应商先切换生效供应商（全局激活），再落到会话内模型 */
  async function selectModel(pid: string, id: string) {
    if (cloudMember) return;
    if (pid && pid !== activePid) {
      setActivePid(pid); // 先切状态，反馈即时
      try {
        const r = await activateLlmProvider(pid);
        if (!r.success) {
          setModelsError(r.error || "切换供应商失败");
          await loadModels();
          return;
        }
      } catch (e: any) {
        setModelsError(e?.message || "切换供应商失败");
        await loadModels();
        return;
      }
    }
    onChangeModel(id);
    closeAll();
  }

  return (
    <div ref={rootEl} className="model-picker" onClick={(e) => e.stopPropagation()}>
      {/* ── 触发器：模型 + 推理等级（dsh 合一显示）。模型名换值时扫入（参考件的共享元素位移，
             这里退一步做成换值过渡：两个元素抢同一个 layoutId 会在关闭瞬间打架） ── */}
      <button
        className={`mp-trigger${cloudMember ? " locked" : ""}`}
        title={
          cloudMember
            ? "云端引擎使用早睡提供的云端模型"
            : `模型：${model || "默认"}${activeProviderName ? "（" + activeProviderName + "）" : ""} · 推理等级：${effortLabel}`
        }
        onClick={toggleMenu}
      >
        <motion.span
          key={triggerLabel}
          className="mp-name"
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
          transition={T_MENU}
        >
          {triggerLabel}
        </motion.span>
        <span className={`mp-effort e-${eff}`}>{effortLabel}</span>
        <svg className={`mp-chevron${menuOpen ? " up" : ""}`} width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><polyline points="6 9 12 15 18 9" /></svg>
      </button>

      {/* ── 菜单 / 模型列表：同一张卡片换内容，高度自己「长出来」（transaction-list 手法：
             量自然高度 → animate({height})；这里用 ResizeObserver 替代它的 useMeasure） ── */}
      {menuOpen && view !== "effort" && (
        <motion.div
          className="mp-panel"
          initial={{ opacity: 0, height: 0 }}
          animate={{ opacity: 1, height: panelH || 0 }}
          transition={T_MORPH}
          onClick={(e) => e.stopPropagation()}
        >
          <div ref={panelInner} className="mp-panel-inner">
            {view === "menu" ? (
              <motion.div key="menu" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={T_MENU}>
                {cloudMember && (
                  <div className="mp-row-cloud">云端引擎使用早睡提供的云端模型，无需选择；推理等级可用。</div>
                )}
                <button className={`mp-row${cloudMember ? " disabled" : ""}`} onClick={openModels}>
                  <span className="mp-row-label">模型</span>
                  <span className="mp-row-value">
                    {cloudMember ? (
                      <span className="mp-model-cur">{cloudModelLabel}</span>
                    ) : (
                      <>
                        <span className="mp-model-cur">{model || "默认"}</span>
                        <svg className="mp-arrow" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 18 15 12 9 6" /></svg>
                      </>
                    )}
                  </span>
                </button>
                <button className="mp-row" onClick={openEffort}>
                  <span className="mp-row-label">推理等级</span>
                  <span className="mp-row-value">
                    <span className={`mp-effort e-${eff}`}>{effortLabel}</span>
                    <svg className="mp-arrow" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 18 15 12 9 6" /></svg>
                  </span>
                </button>
              </motion.div>
            ) : (
              <motion.div key="models" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={T_MENU}>
                <button className="mp-back" onClick={backToMenu}>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><polyline points="15 18 9 12 15 6" /></svg>
                  模型
                </button>
                {modelsLoading ? (
                  <div className="mp-note">加载模型列表…</div>
                ) : (
                  <div className="mp-models">
                    {groups.map((g) => {
                      const gk = g.pid || "cloud";
                      const open = isOpen(g);
                      const isOn = isActiveGroup(g);
                      const single = g.models.length === 1 ? g.models[0].name : "";
                      return (
                        <div key={gk} className={`mp-group${isOn ? " on" : ""}${open ? " open" : ""}`}>
                          {g.pname && (
                            <button
                              type="button"
                              className="mp-group-head"
                              aria-expanded={open}
                              onClick={() => toggleGroup(g)}
                              title={open ? "收起" : "展开"}
                            >
                              <svg className="mp-group-chev" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                                <polyline points="9 18 15 12 9 6" />
                              </svg>
                              <span className="mp-group-name" title={g.pname}>{g.pname}</span>
                              {isOn && <em className="mp-group-on">使用中</em>}
                              <span className="mp-group-meta" title={open ? `${g.models.length} 个模型` : single || `${g.models.length} 个模型`}>{open ? `${g.models.length} 个模型` : single || `${g.models.length} 个模型`}</span>
                            </button>
                          )}
                          {/* 分组展开/收起：高度弹性过渡（参考件「行点开变详情卡」那段动效，
                              这里改用在「供应商 ⇄ 它的模型列表」上——模型本身没有详情可展开） */}
                          <AnimatePresence initial={false}>
                            {open && (
                              <motion.div
                                key="rows"
                                initial={{ height: 0, opacity: 0 }}
                                animate={{ height: "auto", opacity: 1 }}
                                exit={{ height: 0, opacity: 0 }}
                                transition={T_MORPH}
                                style={{ overflow: "hidden" }}
                              >
                                {g.models.length ? (
                                  g.models.map((m) => (
                                    <button
                                      key={gk + ":" + m.id}
                                      className={`mp-model${m.id === model && (!g.pid || isOn) ? " on" : ""}`}
                                      disabled={cloudMember}
                                      onClick={() => void selectModel(g.pid, m.id)}
                                    >
                                      <span className="mp-model-name">{m.name}</span>
                                      {m.id === model && (!g.pid || isOn) && (
                                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><polyline points="20 6 9 17 4 12" /></svg>
                                      )}
                                    </button>
                                  ))
                                ) : (
                                  <div className="mp-note">该供应商还没有模型（到设置里「获取模型」）</div>
                                )}
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                      );
                    })}
                    {modelsError && <div className="mp-note mp-error">{modelsError}</div>}
                    {!groups.length && !modelsError && (
                      <div className="mp-note">列表为空：请先在「模型设置」添加供应商</div>
                    )}
                  </div>
                )}
              </motion.div>
            )}
          </div>
        </motion.div>
      )}

      {/* ── 第二层：Effort 黑卡（WebGL 火焰） ── */}
      {menuOpen && view === "effort" && (
        <motion.div
          onClick={(e) => e.stopPropagation()}
          initial={{ opacity: 0, y: 4 }}
          animate={{ opacity: 1, y: 0 }}
          transition={T_MENU}
        >
          <EffortPanel
            className="mp-effort-layer"
            effort={eff}
            onChangeEffort={onChangeEffort}
            onClose={backToMenu}
          />
        </motion.div>
      )}

      <style>{`/* ModelPicker.vue <style scoped> 1:1 平移 */
/* ── 触发器（dsh 图1：模型名 + 斜体等级 + 箭头） ── */
.model-picker { position: relative; }
.mp-trigger {
  display: inline-flex; align-items: center; gap: 6px;
  background: none; border: none; cursor: pointer;
  font-size: 13px; font-weight: 500; color: var(--text);
  padding: 6px 8px; border-radius: 8px;
  transition: background 150ms linear;
  font-family: inherit;
}
.mp-trigger:hover { background: var(--surface-hover); }
.mp-trigger.locked { cursor: default; }
.mp-name { max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mp-effort {
  font-family: Georgia, 'Palatino Linotype', serif; font-style: italic; font-weight: 700;
  font-size: 13px; letter-spacing: .01em;
}
.mp-effort.e-off { color: #c882a0bf; }
.mp-effort.e-low { color: #c8aa82bf; }
.mp-effort.e-medium { color: #82aac8bf; }
.mp-effort.e-high { color: var(--brand-accent); }
.mp-effort.e-max { color: var(--brand-accent); text-shadow: 0 0 10px var(--brand-accent); }
.mp-chevron { color: var(--text-muted); transition: transform 180ms linear; }
.mp-chevron.up { transform: rotate(180deg); }

/* ── 面板（菜单 / 模型列表共用一张卡：同宽，高度由内容弹性过渡 = transaction-list 手法） ── */
.mp-panel {
  position: absolute; bottom: calc(100% + 8px); right: 0;
  width: 336px; z-index: 80; overflow: hidden;
  background: var(--surface-container);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  box-shadow: 0 12px 32px rgba(0,0,0,.18);
}
.mp-panel-inner { padding: 6px; }
.mp-row-cloud {
  font-size: 11.5px; line-height: 1.5; color: var(--text-muted);
  background: var(--surface-hover); border-radius: 8px;
  padding: 7px 9px; margin: 2px 2px 6px;
}
.mp-row {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; background: none; border: none; cursor: pointer;
  padding: 9px 10px; border-radius: 9px; text-align: left;
  font-size: 13.5px; color: var(--text); font-family: inherit;
  transition: background 120ms linear;
}
.mp-row:hover:not(.disabled) { background: var(--surface-hover); }
.mp-row.disabled { cursor: default; opacity: .75; }
.mp-row-label { color: var(--text-muted); font-weight: 500; }
.mp-row-value { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.mp-model-cur { max-width: 150px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mp-arrow { color: var(--text-muted); }

/* ── Effort 黑卡层 ── */
.mp-effort-layer { bottom: calc(100% + 8px); right: 0; }

/* ── 模型列表层（卡壳复用 .mp-panel，这里只管内部节奏） ── */
.mp-back {
  display: inline-flex; align-items: center; gap: 6px;
  background: none; border: none; cursor: pointer;
  font-size: 12.5px; font-weight: 600; color: var(--text-muted);
  padding: 7px 10px; border-radius: 8px; font-family: inherit;
}
.mp-back:hover { background: var(--surface-hover); color: var(--text); }
.mp-note { font-size: 12px; color: var(--text-muted); padding: 6px 10px; }
.mp-note.mp-error { color: var(--danger); }
/* 每个 key 一个区块：独立底色 + 描边 + 间距（组间区分明显，不靠一条细线） */
.mp-models {
  display: flex; flex-direction: column; gap: 6px; max-height: 300px;
  overflow-y: auto; overflow-x: hidden; margin-top: 2px;
  overscroll-behavior: contain;
}
.mp-group {
  display: flex; flex-direction: column; gap: 1px;
  border: 1px solid var(--border-subtle); border-radius: 10px;
  background: var(--surface-low); padding: 3px;
}
.mp-group.on {
  border-color: color-mix(in srgb, var(--primary) 40%, transparent);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--primary) 16%, transparent) inset;
}
.mp-group-head {
  display: flex; align-items: center; gap: 7px; width: 100%;
  background: none; border: none; cursor: pointer; text-align: left;
  padding: 7px 8px; border-radius: 8px; font-family: inherit;
  transition: background 120ms linear;
}
.mp-group-head:hover { background: var(--surface-hover); }
.mp-group-chev { color: var(--text-muted); flex: none; transition: transform 160ms linear; }
.mp-group.open .mp-group-chev { transform: rotate(90deg); }
.mp-group-name { font-size: 12px; font-weight: 650; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 0 1 auto; }
.mp-group-on { font-style: normal; font-size: 10px; font-weight: 600; color: var(--primary); background: var(--brand-accent-soft); border-radius: 999px; padding: 1px 7px; flex: none; }
.mp-group-meta { margin-left: auto; font-size: 10.5px; color: var(--text-muted); max-width: 104px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 0 3 auto; min-width: 40px; }
.mp-model {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  background: none; border: none; cursor: pointer; text-align: left;
  font-size: 13px; color: var(--text); font-family: inherit;
  padding: 8px 10px; border-radius: 8px;
  transition: background 120ms linear;
}
.mp-model:hover:not(:disabled) { background: var(--surface-hover); }
.mp-model:disabled { cursor: default; opacity: .7; }
.mp-model.on { background: var(--brand-accent-soft); color: var(--brand-accent); font-weight: 600; }
.mp-model-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
`}</style>
    </div>
  );
}
