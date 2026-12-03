// ChatInput（React 版）：自 ChatView.vue 输入区 1:1 平移
// 覆盖：模板选择器（通用模板 + yaml 模板列表 + 我的模板/删除）、附件栏（单栏自动识别；Ctrl+V 粘贴）、
//       + 上传菜单（文档/图片）、多行输入框（Enter 发送 / Shift+Enter 换行 / 自动扩展）、发送/停止按钮
// 样式：ChatView.vue <style scoped> 输入区相关 CSS 全量平移（class 名语义保留）
// 动效：菜单进场 T_MENU（120ms linear，fade + 4px 上移），离场硬切
import { useEffect, useRef, useState } from "react";
import { isTauri } from "@/lib/tauri";
import { isImeComposing } from "@/lib/ime";
import { motion } from "motion/react";
import { T_MENU } from "@/lib/motion";
import { useT } from "@/lib/i18n";
import type { ReactNode } from "react";
import type { ChatInputProps } from "@/app/chat-contracts";

/** 扩展 props：children = ModelPicker 槽（Vue input-trailing 1:1：模型选择器在发送键左侧） */
type ChatInputPropsWithChildren = ChatInputProps & { children?: ReactNode };

/** 通用模板（默认，不绑定特定 YAML 规范）—— 与 Vue 版常量一致 */
const GENERIC_TEMPLATE = "通用模板";

/** 文件大小格式化（Vue formatFileSize 1:1）；props.formatFileSize 提供时优先用父级 */
function defaultFormatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * yaml 模板标识：契约类型为 { name, path? }，真实数据（TemplateInfo）带 file 字段。
 * Vue 语义：selectTemplate(file) 存 file.replace('.yaml','')，此处 1:1。
 */
function templateId(tp: { name: string; path?: string }): string {
  const file = (tp as { file?: string }).file ?? tp.path ?? tp.name;
  return file.replace(".yaml", "");
}

export default function ChatInput(props: ChatInputPropsWithChildren) {
  const { t } = useT();
  const [plusOpen, setPlusOpen] = useState(false);
  const [templateOpen, setTemplateOpen] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  // 图片预览（§23 图片理解）：selectedFile 为图片时生成 objectURL 缩略图，卸载回收
  const [imgPreview, setImgPreview] = useState<string | null>(null);
  useEffect(() => {
    const f = props.selectedFile;
    // 运行时守卫：仅真 File（带 type 字段）才生成预览（简化对象无 type）
    if (f && typeof (f as File).type === "string" && (f as File).type.startsWith("image/")) {
      const url = URL.createObjectURL(f as File);
      setImgPreview(url);
      return () => URL.revokeObjectURL(url);
    }
    setImgPreview(null);
  }, [props.selectedFile]);

  const disabled = props.disabled ?? false;
  const formatSize = props.formatFileSize ?? defaultFormatFileSize;

  // 我的模板（C3：用户上传的 spec 资产；内置 systemPacks 已于 2026-08-14 下架，保留注释不渲染）
  const userPacks = props.availablePacks.filter((p) => p.trust === "user");

  // 模板下拉标签（Vue 1174 行 1:1）：pack 优先 → 通用模板 → yaml 模板名
  const templateLabel = props.selectedPack
    ? props.availablePacks.find((p) => p.id === props.selectedPack)?.name || "模板"
    : props.selectedTemplate === GENERIC_TEMPLATE
      ? GENERIC_TEMPLATE
      : props.yamlTemplates.find((tp) => templateId(tp) === props.selectedTemplate)?.name ||
        props.selectedTemplate;

  const genericActive = props.selectedTemplate === GENERIC_TEMPLATE && !props.selectedPack;

  /** 自动扩展（grow）：随内容增高，上限 120px——交给 CSS `field-sizing: content`
      （见本文件 `.chat-input` 样式），删掉原 scrollHeight 命令式测量。 */

  /** 输入区 Enter 发送 / Shift+Enter 换行（Vue handleKeydown 1:1，2026-11 加 IME 门） */
  function handleKeydown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !props.isSending) {
      e.preventDefault();
      if (isImeComposing(e.nativeEvent)) return; // 输入法确认候选的回车 ≠ 发送
      props.onSend();
    }
  }

  /** 粘贴文件（Ctrl+V，2026-10-10 上传重设计）：收集剪贴板文件交给父级自动归类；
      不阻断文字粘贴——混合粘贴（文字 + 图片/文件）两者都保留（dsh 同款行为）。 */
  function handlePaste(e: React.ClipboardEvent<HTMLTextAreaElement>) {
    if (!props.onPasteFiles) return;
    const dt = e.clipboardData;
    if (!dt) return;
    const files: File[] = [];
    if (dt.items && dt.items.length) {
      for (const it of Array.from(dt.items)) {
        if (it.kind === "file") {
          const f = it.getAsFile();
          if (f) files.push(f);
        }
      }
    }
    if (!files.length && dt.files && dt.files.length) files.push(...Array.from(dt.files));
    if (files.length) props.onPasteFiles(files);
  }

  /** + 菜单开关：组件内自管打开状态，并同步通知父级（onOpenPlus 契约） */
  function togglePlus() {
    setPlusOpen((v) => !v);
    props.onOpenPlus();
  }

  /** 上传文档（Vue onFileInput 1:1：取第一个文件 + 重置 input.value 允许重复选同一文件） */
  function onDocInput(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) props.onFilePicked(f);
    e.target.value = "";
    setPlusOpen(false);
  }

  /** 上传图片（Vue onImageInput 1:1：文档槽 + OCR 检查由父级 onImagePicked 处理） */
  function onImageInput(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) props.onImagePicked(f);
    e.target.value = "";
    setPlusOpen(false);
  }

  /** LaTeX 工程（.zip / .tex）：同文档槽，父级按后缀分流到工程入口 */
  function onLatexInput(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) props.onLatexPicked?.(f);
    e.target.value = "";
    setPlusOpen(false);
  }

  /** LaTeX 工程文件夹：WebView 拿不到文件夹绝对路径，只能走 Tauri 原生对话框 */
  async function pickLatexFolder() {
    setPlusOpen(false);
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const picked = await open({ directory: true, multiple: false });
      if (typeof picked === "string" && picked) props.onLatexFolderPicked?.(picked);
    } catch (err) {
      console.warn("打开文件夹对话框失败:", err);
    }
  }

   /** 上传检测报告（维普批注版 docx）：父级识别后落「检测报告」槽 */
  function onReportInput(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (f) props.onReportPicked?.(f);
    e.target.value = "";
    setPlusOpen(false);
  }

  return (
    <div className="chat-input-area">
      {/* 模板选择器（Hermes 模型选择器风格）：通用模板 = 默认；yaml 模板 + 我的模板（§19）可选 */}
      <div className="template-bar">
        <div className="template-dropdown" onClick={() => setTemplateOpen((v) => !v)}>
          <span className="template-label">{templateLabel}</span>
          <svg
            className={`template-chevron${templateOpen ? " open" : ""}`}
            width="10"
            height="6"
            viewBox="0 0 10 6"
            fill="none"
          >
            <path d="M1 1l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        </div>
        {templateOpen && <div className="template-menu-overlay" onClick={() => setTemplateOpen(false)} />}
        {templateOpen && (
          <motion.div
            className="template-menu"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            transition={T_MENU}
          >
            {/* 通用模板（默认，不绑定特定规范） */}
            <div
              className={`template-menu-item${genericActive ? " active" : ""}`}
              onClick={() => {
                props.onSelectTemplate(GENERIC_TEMPLATE);
                props.onPackSelect("");
                setTemplateOpen(false);
              }}
            >
              <div className="tmi-name">通用模板</div>
              <div className="tmi-desc">按原文排版；按学校/期刊规范排版请上传模板</div>
              {genericActive && (
                <svg
                  className="tmi-check"
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="var(--primary)"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                >
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              )}
            </div>

            {/* 内置模板（YAML 模板列表）已下架（2026-09-21 用户拍板：内置模板
                规则太泛、实测等于没排）：入口屏蔽不渲染，代码保留可恢复 */}
            {false && props.yamlTemplates.length > 0 && (
              <>
                <div className="tmi-group">内置模板</div>
                {props.yamlTemplates.map((tp) => {
                  const id = templateId(tp);
                  const desc = (tp as { description?: string }).description;
                  const active = id === props.selectedTemplate && !props.selectedPack;
                  return (
                    <div
                      key={id || tp.name}
                      className={`template-menu-item${active ? " active" : ""}`}
                      title={desc}
                      onClick={() => {
                        props.onSelectTemplate(id);
                        setTemplateOpen(false);
                      }}
                    >
                      <div className="tmi-row">
                        <div className="tmi-name tmi-name-flex">{tp.name}</div>
                        {active && (
                          <svg
                            className="tmi-check"
                            width="14"
                            height="14"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="var(--primary)"
                            strokeWidth="2.5"
                            strokeLinecap="round"
                          >
                            <polyline points="20 6 9 17 4 12" />
                          </svg>
                        )}
                      </div>
                      {desc && <div className="tmi-desc">{desc}</div>}
                    </div>
                  );
                })}
              </>
            )}

            {/* 我的模板（C3：上传 spec 资产化，可复用；带删除） */}
            {userPacks.length > 0 && (
              <>
                <div className="tmi-group">我的模板</div>
                {userPacks.map((p) => (
                  <div
                    key={p.id}
                    className={`template-menu-item${props.selectedPack === p.id ? " active" : ""}`}
                    title={(p as { description?: string }).description}
                    onClick={() => {
                      props.onPackSelect(p.id);
                      setTemplateOpen(false);
                    }}
                  >
                    <div className="tmi-row">
                      <div className="tmi-name tmi-name-flex">{p.name}</div>
                      {props.selectedPack === p.id && (
                        <svg
                          className="tmi-check"
                          width="14"
                          height="14"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="var(--primary)"
                          strokeWidth="2.5"
                          strokeLinecap="round"
                        >
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      )}
                    </div>
                    <div className="tmi-desc tmi-desc-row">
                      用户上传的模板
                      <button
                        className="tmi-del"
                        title="删除此模板"
                        onClick={(e) => {
                          e.stopPropagation();
                          props.onRemovePack?.(p.id);
                        }}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </>
            )}
          </motion.div>
        )}
      </div>

      {/* 附件栏（2026-10-10 上传重设计）：单栏平铺、角色自动识别、卡片一键切换；
          dsh AttachmentRail 同款——不再有「文档槽/模板槽」，无需手动指定文件到对应槽 */}
      {(props.selectedFile || props.selectedFolder || props.selectedSpecFile || props.selectedReportFile) && (
        <div className="attach-rail">
      {/* 目标文档卡（§23：图片显示缩略图+识别提示） */}
      {props.selectedFile && (
        <div className="attached-file">
          {imgPreview ? (
            <img src={imgPreview} alt="" className="attached-img" />
          ) : (
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <polyline points="14 2 14 8 20 8" />
            </svg>
          )}
          <span className="attached-name">{props.selectedFile.name}</span>
          <span className="attached-size">{formatSize(props.selectedFile.size)}</span>
          <span className="attached-tag attached-tag-doc">{imgPreview ? "图片" : t("chat.docTag")}</span>
          {imgPreview && props.ocrState === undefined && (
            <span className="attached-hint" title={t("chat.imageRecognizeHint")}>
              {t("chat.imageRecognizeHint")}
            </span>
          )}
          {imgPreview && props.ocrState !== undefined && (
            props.ocrState.status === "ready" ? (
              <span className="attached-hint" title="文字识别组件已就绪">
                可识别文字
              </span>
            ) : props.ocrState?.status === "preparing" ? (
              <span className="attached-hint attached-hint-busy" aria-busy="true">
                准备识别{props.ocrState.pct != null ? ` ${props.ocrState.pct}%` : "…"}
              </span>
            ) : (
              <button
                type="button"
                className="attached-hint attached-hint-action"
                title="首次使用需要下载文字识别组件（约 140MB）；不影响发送图片给模型"
                onClick={() => props.onPrepareOcr?.()}
              >
                {props.ocrState?.status === "failed" ? "识别不可用 · 重试" : "识别文字"}
              </button>
            )
          )}
          <button
            className="attached-role"
            title={t("chat.roleSwitchHint")}
            onClick={() => props.onToggleRole("doc")}
          >
            {props.selectedSpecFile ? t("chat.swapRoles") : t("chat.toTemplate")}
          </button>
          <button
            className="attached-remove"
            onClick={props.onFileRemove}
            title={t("chat.attachRemove")}
          >
            &times;
          </button>
        </div>
      )}

      {/* LaTeX 工程文件夹卡（本机路径，发送时随 folder_path 传给本地服务） */}
      {props.selectedFolder && (
        <div className="attached-file">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
          </svg>
          <span className="attached-name" title={props.selectedFolder}>
            {props.selectedFolder.split(/[\\/]/).filter(Boolean).pop() || props.selectedFolder}
          </span>
          <span className="attached-tag">{t("chat.latexFolderTag")}</span>
          <button className="attached-remove" onClick={props.onFolderRemove} title={t("chat.attachRemove")}>
            &times;
          </button>
        </div>
      )}

      {/* 上传模板（第二个文件）：已选 → 显示标签；未选且已有目标文档 → 添加按钮；与内置模板互斥 */}
      {props.selectedSpecFile ? (
        <div className="attached-file attached-spec">
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
            <line x1="9" y1="15" x2="15" y2="15" />
          </svg>
          <span className="attached-name">{props.selectedSpecFile.name}</span>
          <span className="attached-size">{formatSize(props.selectedSpecFile.size)}</span>
          <span className="attached-tag">{t("chat.templateTag")}</span>
          <button
            className="attached-role"
            title={t("chat.roleSwitchHint")}
            onClick={() => props.onToggleRole("spec")}
          >
            {props.selectedFile ? t("chat.swapRoles") : t("chat.toDoc")}
          </button>
          <button
            className="attached-remove"
            onClick={props.onSpecRemove}
            title={t("chat.attachRemove")}
          >
            &times;
          </button>
        </div>
      ) : null}

      {/* 检测报告卡（维普批注版；独立第三槽——报告不得占模板位，2026-10-07） */}
      {props.selectedReportFile && (
        <div className="attached-file attached-report">
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
            <path d="M9 14l2 2 4-4" />
          </svg>
          <span className="attached-name">{props.selectedReportFile.name}</span>
          <span className="attached-size">{formatSize(props.selectedReportFile.size)}</span>
          <span className="attached-tag">{t("chat.reportTag")}</span>
          <button
            className="attached-remove"
            onClick={props.onReportRemove}
            title={t("chat.attachRemove")}
          >
            &times;
          </button>
        </div>
      )}

        </div>
      )}

      <div className="input-shell">
        {/* 左：+ 号 → Hermes 式上传菜单 */}
        <div className="plus-wrap">
          <button
            className={`plus-btn${plusOpen ? " active" : ""}`}
            title={t("chat.upload")}
            data-guide="a-upload"
            disabled={props.isSending || disabled}
            onClick={togglePlus}
          >
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <line x1="12" y1="5" x2="12" y2="19" />
              <line x1="5" y1="12" x2="19" y2="12" />
            </svg>
          </button>

          {/* 弹出菜单 + 遮罩 */}
          {plusOpen && <div className="plus-overlay" onClick={() => setPlusOpen(false)} />}
          {plusOpen && (
            <motion.div
              className="plus-menu"
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={T_MENU}
            >
              <label className="plus-menu-item">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                >
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                </svg>
                <span className="plus-menu-label">{t("chat.uploadDoc")}</span>
                <span className="plus-menu-ext">{t("chat.uploadDocHint")}</span>
                <input type="file" accept=".docx,.doc" hidden onChange={onDocInput} />
              </label>
              <label className="plus-menu-item">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                >
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                  <path d="M9 14l2 2 4-4" />
                </svg>
                <span className="plus-menu-label">{t("chat.reportUpload")}</span>
                <span className="plus-menu-ext">{t("chat.reportUploadHint")}</span>
                <input type="file" accept=".docx" hidden onChange={onReportInput} />
              </label>
              <label className="plus-menu-item">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                >
                  <rect x="3" y="3" width="18" height="18" rx="2" />
                  <circle cx="8.5" cy="8.5" r="1.5" />
                  <polyline points="21 15 16 10 5 21" />
                </svg>
                <span className="plus-menu-label">{t("chat.uploadImage")}</span>
                <span className="plus-menu-ext">{t("chat.uploadImageHint")}</span>
                <input type="file" accept=".png,.jpg,.jpeg" hidden onChange={onImageInput} />
              </label>
              {props.onLatexPicked && (
                <label className="plus-menu-item">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                    <polyline points="14 2 14 8 20 8" />
                    <polyline points="10 13 8 15 10 17" />
                    <polyline points="14 13 16 15 14 17" />
                  </svg>
                  <span className="plus-menu-label">{t("chat.uploadLatex")}</span>
                  <span className="plus-menu-ext">{t("chat.uploadLatexHint")}</span>
                  <input type="file" accept=".zip,.tex" hidden onChange={onLatexInput} />
                </label>
              )}
              {props.onLatexFolderPicked && isTauri && (
                <button type="button" className="plus-menu-item" onClick={() => void pickLatexFolder()}>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
                  </svg>
                  <span className="plus-menu-label">{t("chat.uploadLatexFolder")}</span>
                  <span className="plus-menu-ext">{t("chat.uploadLatexFolderHint")}</span>
                </button>
              )}
              <div className="plus-menu-hint">
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                >
                  <circle cx="12" cy="12" r="10" />
                  <line x1="12" y1="16" x2="12" y2="12" />
                  <line x1="12" y1="8" x2="12.01" y2="8" />
                </svg>
                {t("chat.plusHint")}
              </div>
            </motion.div>
          )}
        </div>

        {/* 中：文本输入（Enter 发送 / Shift+Enter 换行 / 自动扩展） */}
        <textarea
          ref={textareaRef}
          className="chat-input"
          data-guide="a-input"
          placeholder={t("chat.placeholder")}
          rows={1}
          value={props.value}
          onChange={(e) => props.onChange(e.target.value)}
          onKeyDown={handleKeydown}
          onPaste={handlePaste}
          disabled={props.isSending || disabled}
        />

        {/* 右：模型选择器 + 发送 / 停止（Vue input-trailing 1:1：ModelPicker 在发送键左侧） */}
        <div className="input-trailing">
          {props.children}
          {props.isSending ? (
            <button
              className="stop-btn"
              onClick={props.onStop}
              title={t("chat.stop") || "停止生成"}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                <rect x="4" y="4" width="16" height="16" rx="2" />
              </svg>
            </button>
          ) : (
            <button
              className="send-btn"
              data-guide="a-send"
              disabled={(!props.value.trim() && !props.selectedFile && !props.selectedFolder) || props.isSending || disabled}
              onClick={props.onSend}
              title={t("chat.send")}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <line x1="12" y1="19" x2="12" y2="5" />
                <polyline points="5 12 12 5 19 12" />
              </svg>
            </button>
          )}
        </div>
      </div>

      <style>{`/* ChatView.vue <style scoped> 输入区 CSS 1:1 平移（class 名语义保留） */
.chat-input-area { flex-shrink: 0; padding: 0 16px 18px; }

/* ── 模板选择器（Hermes 风格）── */
.template-bar { position: relative; margin-bottom: 8px; }
.template-dropdown {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 5px 10px; border-radius: 8px;
  background: var(--surface-hover); border: 1px solid var(--surface-press);
  cursor: pointer; font-size: 12px; color: var(--text);
  transition: var(--transition-fast); user-select: none;
}
.template-dropdown:hover { background: var(--surface-hover); border-color: var(--surface-press); }
.template-label { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.template-chevron { color: var(--text-muted); transition: transform .2s linear; }
.template-chevron.open { transform: rotate(180deg); }
.template-menu-overlay { position: fixed; inset: 0; z-index: 49; }
.template-menu {
  position: absolute; bottom: 100%; left: 0; margin-bottom: 4px;
  min-width: 260px; max-width: 340px;
  background: var(--surface-low); border: 1px solid var(--border-subtle);
  border-radius: 12px; box-shadow: 0 8px 32px var(--overlay);
  z-index: 50; padding: 4px;
  /* 模板多了要能滚（2026-11-21 用户要求）：上限按视口收，滚动条自定义不用原生 */
  max-height: min(58vh, 460px);
  overflow-y: auto; overflow-x: hidden;
  overscroll-behavior: contain;
}
.template-menu-item {
  display: flex; flex-direction: column; gap: 2px;
  padding: 8px 10px; border-radius: 8px; cursor: pointer;
  transition: background .1s linear; position: relative;
}
.template-menu-item:hover { background: var(--brand-accent-soft); }
.template-menu-item.active { background: var(--brand-accent-soft); }
.tmi-name { font-size: 13px; color: var(--text); font-weight: 500; }
.tmi-desc { font-size: 11px; color: var(--text-muted); line-height: 1.3; }
.tmi-check { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); }
.tmi-group {
  padding: 8px 10px 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-muted);
  border-top: 1px solid var(--border-subtle);
  margin-top: 4px;
}
.tmi-row { display: flex; align-items: center; gap: 8px; }
.tmi-name-flex { flex: 1; }
.tmi-desc-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.tmi-del {
  padding: 1px 8px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--danger);
  font-size: 11px;
  font-family: inherit;
  cursor: pointer;
}
.tmi-del:hover { background: var(--danger-soft, rgba(220, 60, 60, 0.12)); }

/* ── 附件卡 ── */
.attached-file {
  display: inline-flex; align-items: center; gap: 6px;
  background: var(--brand-accent-soft);
  border: 1px solid var(--brand-accent-line);
  border-radius: 8px; padding: 6px 12px; margin-bottom: 8px;
  font-size: 12px; color: var(--info);
}
.attached-name { max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.attached-size { color: var(--text-muted); }
/* §23 图片理解：缩略图 + 识别提示 */
.attached-img { width: 40px; height: 40px; object-fit: cover; border-radius: 6px; border: 1px solid var(--border); }
.attached-hint {
  font-size: 11px; color: var(--brand-accent);
  border: 1px dashed var(--brand-accent-line, var(--border));
  border-radius: 4px; padding: 1px 6px; white-space: nowrap;
}
/* 图片附件上的「识别文字」：可点按钮 + 准备中进度；均不阻塞输入 */
.attached-hint-action {
  background: none; cursor: pointer;
  transition: background var(--transition-fast), color var(--transition-fast);
}
.attached-hint-action:hover { background: var(--brand-accent-soft, var(--hover)); }
.attached-hint-busy { color: var(--text-muted); border-style: solid; }
.attached-remove {
  background: none; border: none; color: var(--text-muted);
  cursor: pointer; font-size: 16px; line-height: 1; padding: 0 2px; transition: color var(--transition-fast);
}
.attached-remove:hover { color: var(--danger); }
/* ── 附件栏（2026-10-10 上传重设计）：单栏平铺 + 横向滚动（dsh AttachmentRail 同款） ── */
.attach-rail {
  display: flex; align-items: center; gap: 8px;
  flex-wrap: nowrap; overflow-x: auto; overflow-y: hidden;
  margin-bottom: 8px; padding-bottom: 2px;
}
.attach-rail::-webkit-scrollbar { height: 0; }
.attach-rail .attached-file { margin-bottom: 0; flex-shrink: 0; }
/* 卡片角色切换（文档 ↔ 模板）：点击即换，无需手动指槽 */
.attached-role {
  display: inline-flex; align-items: center; gap: 3px;
  background: none; border: 1px solid var(--brand-accent-line, var(--border));
  border-radius: 4px; cursor: pointer;
  font-size: 11px; color: var(--brand-accent);
  padding: 1px 6px; font-family: inherit; white-space: nowrap;
  transition: background var(--transition-fast);
}
.attached-role:hover { background: var(--brand-accent-soft); }

/* 上传模板（第二个文件）：标签 + 添加按钮 */
.attached-spec { border-style: dashed; color: var(--brand-accent); }
/* 检测报告卡（第三槽）：虚线 + 青色强调，和模板位一眼区分 */
.attached-report { border-style: dashed; color: var(--info); }
.attached-tag {
  font-size: 10px; padding: 1px 6px; border-radius: 4px;
  background: var(--brand-accent); color: var(--text-on-brand); white-space: nowrap;
}
/* 文档卡标签（2026-10-10）：灰描边弱化——与模板卡紫标对称，角色一眼可见 */
.attached-tag-doc {
  background: none; color: var(--text-muted);
  border: 1px solid var(--border-subtle, var(--border));
}


/* ── 输入外壳 ── */
.input-shell {
  display: flex; align-items: center; gap: 8px;
  background: var(--surface-hover);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 8px 10px 8px 8px;
  transition: border-color 0.2s linear, box-shadow 0.2s linear;
}
.input-shell:focus-within {
  border-color: var(--brand-accent-line);
  box-shadow: 0 0 0 3px var(--brand-accent-soft);
}

/* 左侧 + 按钮 + 弹出菜单 */
.plus-wrap { position: relative; flex-shrink: 0; }
.plus-btn {
  display: flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; border-radius: 10px; border: none; background: transparent;
  cursor: pointer; color: var(--text-muted);
  transition: all var(--transition-fast); font-family: inherit;
}
.plus-btn:hover:not(:disabled), .plus-btn.active { color: var(--brand-accent-hi); background: var(--brand-accent-soft); }
.plus-btn.active { transform: rotate(45deg); }
.plus-btn:disabled { opacity: 0.3; cursor: not-allowed; }

.plus-overlay { position: fixed; inset: 0; z-index: 40; }
.plus-menu {
  position: absolute;
  bottom: calc(100% + 10px);
  left: 0;
  z-index: 41;
  min-width: 230px;
  background: var(--surface-low);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  box-shadow: 0 12px 32px var(--overlay);
  padding: 6px;
}
/* 进场动效由 motion T_MENU 负责（Vue menuIn 关键帧保留备查） */
@keyframes menuIn {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
.plus-menu-item {
  display: flex; align-items: center; gap: 10px;
  padding: 9px 10px; border-radius: 8px;
  color: var(--text);
  font-size: 13px; cursor: pointer;
  transition: background var(--transition-fast); font-family: inherit;
}
.plus-menu-item:hover { background: var(--surface-hover); }
button.plus-menu-item { width: 100%; border: none; background: transparent; text-align: left; }
button.plus-menu-item:hover { background: var(--surface-hover); }
.plus-menu-item svg { color: var(--brand-accent-hi); flex-shrink: 0; }
.plus-menu-label { flex: 1; }
.plus-menu-ext { font-size: 11px; color: var(--text-muted); }
.plus-menu-hint {
  display: flex; align-items: center; gap: 6px;
  margin-top: 4px; padding: 8px 10px 4px;
  border-top: 1px solid var(--border-subtle);
  font-size: 11px; color: var(--text-muted);
}
.plus-menu-hint svg { color: var(--text-muted); flex-shrink: 0; }

/* 中间输入 */
.chat-input {
  flex: 1; background: none; border: none; outline: none;
  color: var(--text);
  font-size: 13.5px; font-family: inherit;
  resize: none; line-height: 1.5; max-height: 120px; min-height: 22px;
  padding: 6px 0;
  field-sizing: content;
}
.chat-input::placeholder { color: var(--text-muted); }
.chat-input:disabled { opacity: 0.4; cursor: not-allowed; }

/* 右侧尾部 */
.input-trailing { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }

/* 发送：圆形渐变 */
.send-btn {
  display: flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; border-radius: 50%; border: none;
  background: var(--brand-gradient);
  color: var(--text-on-brand); cursor: pointer;
  transition: all var(--transition-fast); flex-shrink: 0;
  box-shadow: 0 2px 8px var(--brand-accent-soft); font-family: inherit;
}
.send-btn:hover:not(:disabled) { transform: translateY(-1px); box-shadow: 0 4px 12px var(--brand-accent-line); }
.send-btn:active:not(:disabled) { transform: scale(0.94); }
.send-btn:disabled {
  background: var(--surface-hover);
  color: var(--text-muted);
  box-shadow: none; cursor: not-allowed;
}

/* ── 停止按钮 ── */
.stop-btn {
  display: flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; border-radius: 50%; border: none;
  background: var(--danger-soft);
  color: var(--danger); cursor: pointer;
  transition: all var(--transition-fast); flex-shrink: 0; font-family: inherit;
}
.stop-btn:hover { background: var(--danger-soft); transform: scale(1.05); }
.stop-btn:active { transform: scale(0.94); }
`}</style>
    </div>
  );
}
