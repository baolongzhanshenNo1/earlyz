// PromptRail — 紧凑纵向提示词快速跳转条（Vue PromptRail.vue 1:1 平移，源自 dsh-prompt-rail）
// 每条横杠对应一条已加载的用户消息；悬停呈锥形距离渐变（28/20/14/10px）+ 预览气泡滑入；
// 点击滚动跳转到对应消息锚点。容器 pointer-events:none，仅横杠热区可点。
import { useState } from "react";

export interface RailItem {
  id: string;
  summary: string;
}

interface PromptRailProps {
  items: RailItem[];
  onJump: (id: string) => void;
}

export default function PromptRail({ items, onJump }: PromptRailProps) {
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  if (items.length === 0) return null;
  const activeIndex =
    activeKey === null ? -1 : items.findIndex((i) => i.id === activeKey);

  return (
    <nav
      className="prompt-rail"
      aria-label="提示词快速跳转"
      onPointerLeave={() => setActiveKey(null)}
    >
      <div className="prompt-rail-items">
        {items.map((item, index) => {
          const distance =
            activeIndex < 0 ? undefined : Math.min(3, Math.abs(index - activeIndex));
          const previewActive = activeKey === item.id || undefined;
          const selected = selectedKey === item.id || undefined;
          return (
            <button
              key={item.id}
              type="button"
              className="prompt-rail-item"
              data-distance={distance}
              data-preview-active={previewActive}
              data-selected={selected}
              aria-label={`跳转到提示词：${item.summary.slice(0, 40)}`}
              aria-current={selected}
              onPointerEnter={() => setActiveKey(item.id)}
              onFocus={() => setActiveKey(item.id)}
              onBlur={() => setActiveKey(null)}
              onClick={() => {
                setSelectedKey(item.id);
                onJump(item.id);
              }}
            >
              <span className="prompt-rail-mark" aria-hidden="true" />
              <span className="prompt-rail-preview" aria-hidden="true">
                {item.summary}
              </span>
            </button>
          );
        })}
      </div>
      <style>{`
.prompt-rail {
  position: absolute;
  z-index: 21;
  top: 50%;
  right: 22px;
  transform: translateY(-50%);
  width: 40px;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  pointer-events: none;
}
.prompt-rail-items {
  display: flex;
  flex-direction: column;
  width: 100%;
  pointer-events: none;
}
.prompt-rail-item {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  width: 40px;
  height: 10px;
  flex: 0 0 10px;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  pointer-events: auto;
}
.prompt-rail-mark {
  display: block;
  width: 8px;
  height: 3px;
  border-radius: 1.5px;
  background: var(--text-muted, #8a93a6);
  opacity: 0.55;
  transition: width 120ms linear, background-color 120ms linear, opacity 120ms linear;
}
.prompt-rail-preview {
  position: absolute;
  top: 50%;
  right: 34px;
  z-index: 1;
  width: min(300px, calc(100vw - 96px));
  max-height: 72px;
  overflow: hidden;
  padding: 10px 14px;
  border: 1px solid var(--surface-press, #e0e2ea);
  border-radius: 10px;
  color: var(--text, #1f2430);
  font-size: 12.5px;
  line-height: 18px;
  text-align: left;
  white-space: pre-line;
  background: var(--surface-container, #ffffff);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.14);
  opacity: 0;
  pointer-events: none;
  transform: translate(4px, -50%);
  transition: opacity 120ms linear, transform 120ms linear;
}
.prompt-rail-item[data-distance='0'] .prompt-rail-mark { width: 28px; }
.prompt-rail-item[data-distance='1'] .prompt-rail-mark { width: 20px; }
.prompt-rail-item[data-distance='2'] .prompt-rail-mark { width: 14px; }
.prompt-rail-item[data-distance='3'] .prompt-rail-mark { width: 10px; }
.prompt-rail-item[data-distance='0'] .prompt-rail-mark,
.prompt-rail-item[data-selected] .prompt-rail-mark {
  background: var(--brand-accent, #494bd6);
  opacity: 1;
}
.prompt-rail-item[data-preview-active] .prompt-rail-preview {
  opacity: 1;
  transform: translate(0, -50%);
}
.prompt-rail-item:focus-visible { outline: none; }
@media (max-width: 980px) {
  .prompt-rail-preview { right: 26px; }
}
@media (prefers-reduced-motion: reduce) {
  .prompt-rail-mark, .prompt-rail-preview { transition: none; }
}
`}</style>
    </nav>
  );
}
