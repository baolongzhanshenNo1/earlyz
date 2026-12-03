// DragDropUpload.tsx — 拖拽上传遮罩
// 1:1 平移自 earlyz-app/src/views/ChatView.vue：
//   - 模板 1140-1149 行（.drag-overlay 遮罩）
//   - scoped style 1629-1655 行（.drag-overlay/.drag-zone/.dz-icon/.dz-title/.dz-sub）
// 注意：dragenter/dragleave/dragover/drop 已由父级 ChatView 挂在 chat-view 容器上
// （与 Vue 源一致），本组件是纯展示遮罩，自身不挂任何拖拽事件，避免 double-handle。
import type { DragDropUploadProps } from "@/app/chat-contracts";

const overlayCss = `
.drag-overlay {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  background: color-mix(in srgb, var(--background, #fff) 78%, transparent);
  backdrop-filter: blur(2px);
  animation: drag-fade-in 120ms linear;
}
@keyframes drag-fade-in { from { opacity: 0; } to { opacity: 1; } }
.drag-zone {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 18px;
  border: 2px dashed var(--brand-accent, #494bd6);
  border-radius: 16px;
  color: var(--brand-accent, #494bd6);
  background: color-mix(in srgb, var(--brand-accent, #494bd6) 5%, transparent);
  transition: all 140ms linear;
}
.dz-title { font-size: 16px; font-weight: 600; color: inherit; }
.dz-sub { font-size: 12.5px; color: inherit; opacity: 0.75; }
.dz-icon { opacity: 0.9; }
`;

export default function DragDropUpload({ active }: DragDropUploadProps) {
  if (!active) return null;
  return (
    <>
      {/* 拖拽上传提示（上传重设计）：类型自动识别归类，无需手动指定 */}
      <div className="drag-overlay">
        <div className="drag-zone">
          <svg
            className="dz-icon"
            width="42"
            height="42"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
            <line x1="12" y1="18" x2="12" y2="12" />
            <polyline points="9 15 12 12 15 15" />
          </svg>
          <div className="dz-title">松开添加文件</div>
          <div className="dz-sub">文档、模板、检测报告自动识别归类；也可以直接粘贴（Ctrl+V）</div>
        </div>
      </div>
      <style>{overlayCss}</style>
    </>
  );
}
