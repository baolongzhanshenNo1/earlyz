// Chat 子任务契约：5 个子 agent 并行开发的 props/事件接口定义（单一事实源）
// 子任务文件：ChatMessage.tsx / ChatInput.tsx / ModelPicker.tsx / PreviewView.tsx / DragDropUpload.tsx
// 主会话先落 Chat.tsx 骨架 + 本契约；子 agent 只实现自己的文件，禁改本文件与 Chat.tsx。

import type { ChatMessageItem } from "@/stores/session";

/* ═══ 子任务 1: ChatMessage.tsx（消息气泡/结果卡/文件卡/错误/诊断） ═══ */
export interface ChatMessageProps {
  msg: ChatMessageItem;
  /** 是否最后一条 result 消息（显示动作按钮区） */
  isLastResult: boolean;
  /** 是否正在流式输出（显示光标/闪烁） */
  streaming: boolean;
  /** 等待占位文案用「文字扫光」渲染（如「思考中…」；正文不可用，见 TextShimmer） */
  shimmer?: boolean;
}
export type ChatMessageComponent = React.ComponentType<ChatMessageProps>;

/* ═══ 子任务 2: ChatInput.tsx（输入区：文本框/发送/停止/模板选择/打包/文件选择） ═══ */
export interface ChatInputProps {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  onStop: () => void;
  isSending: boolean;
  disabled?: boolean;
  /** 模板列表与当前选择 */
  selectedTemplate: string;
  yamlTemplates: Array<{ name: string; path?: string }>;
  onSelectTemplate: (name: string) => void;
  /** 文档/规格文件（实际为 File；类型放宽以兼容简化对象） */
  selectedFile: File | { name: string; size: number } | null;
  selectedSpecFile: File | { name: string; size: number } | null;
  onFilePicked: (f: File) => void;
  onFileRemove: () => void;
  onSpecPicked: (f: File) => void;
  onSpecRemove: () => void;
  /** 检测报告（维普批注版 docx；独立第三槽——报告不得占模板位，2026-10-07） */
  selectedReportFile?: File | { name: string; size: number } | null;
  onReportPicked?: (f: File) => void;
  onReportRemove?: () => void;
  /** 可用打包选项 */
  availablePacks: Array<{ id: string; name: string; trust: string }>;
  selectedPack: string;
  onPackSelect: (id: string) => void;
  /** + 菜单（模型/推理档外的附加项） */
  onOpenPlus: () => void;
  /** 附件角色切换（单卡 → 转为另一角色；文档/模板两卡皆在 → 交换） */
  onToggleRole: (target: "doc" | "spec") => void;
  /** 粘贴文件（Ctrl+V）：与拖拽同一入口，自动识别归类（2026-10-10 上传重设计） */
  onPasteFiles?: (files: File[]) => void;
  /** 删除用户模板 */
  onRemovePack: (packId: string) => void;
  /** 文件大小格式化（UI 展示） */
  formatFileSize?: (bytes: number) => string;
  /** 图片 OCR */
  onImagePicked: (f: File) => void;
  /** OCR 组件准备状态（只在图片附件上显示；不阻塞输入，准备由用户显式触发） */
  ocrState?: { status: "idle" | "preparing" | "ready" | "failed"; pct?: number };
  onPrepareOcr?: () => void;
  /** LaTeX 工程：.zip / .tex 文件（浏览器与 Tauri 通用） */
  onLatexPicked?: (f: File) => void;
  /** LaTeX 工程：本机文件夹（仅 Tauri 原生对话框；返回绝对路径） */
  onLatexFolderPicked?: (path: string) => void;
  /** 已选的本机工程文件夹（显示附件卡；发送后清空） */
  selectedFolder?: string | null;
  onFolderRemove?: () => void;
  /** 模板文件 input 选择路径（允许重复选同一文件需重置 value） */
  onSpecFileInput?: (e: React.ChangeEvent<HTMLInputElement>) => void;
  /** 空态提示（freeRemaining 信息） */
  freeRemaining: number | null;
  isMember: boolean;
}
export type ChatInputComponent = React.ComponentType<ChatInputProps>;

/* ═══ 子任务 3: ModelPicker.tsx（模型/推理档菜单 + EffortPanel） ═══ */
export interface ModelPickerProps {
  convId: number | null;
  model: string;
  effort: string;
  cloudMember?: boolean;
  onChangeModel: (id: string) => void;
  onChangeEffort: (level: string) => void;
}
export type ModelPickerComponent = React.ComponentType<ModelPickerProps>;

/* ═══ 子任务 4: PreviewView.tsx（页面预览：改前/改后 + 改动清单 + 诊断包导出）══ */
// 2026-09-23 轨迹→预览改版：TraceView 一级入口下线，轨迹数据保留在
// 单行状态/统计条/诊断包（诊断包 = 诊断数据的导出口）
export interface PreviewViewProps {
  /** 改前文档（服务端路径）——排版开始前的文档指针 */
  before: string | null;
  /** 改后文档（服务端路径）——排版产物 */
  after: string | null;
  /** 改动清单（决策依据链，与对话内「排版依据」同口径） */
  planDetails: Array<{ action: string; source: string; risk: string }>;
  /** 改动日志（planDetails 缺失时的回退展示） */
  changes: string[];
  onClose: () => void;
}
export type PreviewViewComponent = React.ComponentType<PreviewViewProps>;

/* ═══ 子任务 5: DragDropUpload.tsx（拖拽上传层/遮罩） ═══ */
export interface DragDropUploadProps {
  active: boolean;
  depth: number;
  onDropFiles: (files: File[]) => void;
  onDragEnter: (e: DragEvent) => void;
  onDragLeave: (e: DragEvent) => void;
  onDragOver: (e: DragEvent) => void;
}
export type DragDropUploadComponent = React.ComponentType<DragDropUploadProps>;
