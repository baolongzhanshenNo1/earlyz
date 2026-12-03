// 模型输出 markdown → 安全 HTML（安全审查 C-1）。
//
// marked 不做任何过滤：模型回复里的 <img onerror> / <script> / <iframe> 会原样进 DOM，
// 而模型回复可被用户上传文档里的隐藏文字诱导（prompt injection）。这里统一过一道
// DOMPurify：只留排版类标签，去掉事件属性、脚本、内嵌框架、表单；链接只允许
// http(s)/mailto，并强制新窗口 + noopener。
import DOMPurify from "dompurify";
import { marked } from "marked";

marked.setOptions({ gfm: true, breaks: true });

const ALLOWED_TAGS = [
  "p", "br", "hr", "strong", "b", "em", "i", "del", "s", "code", "pre", "blockquote",
  "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
  "table", "thead", "tbody", "tr", "th", "td", "a", "span", "sup", "sub", "kbd", "input",
];
const ALLOWED_ATTR = ["href", "title", "class", "align", "colspan", "rowspan", "start", "type", "checked", "disabled"];
const SAFE_URL = /^(?:https?:|mailto:|#)/i;

let hooked = false;
function ensureHooks(): void {
  if (hooked) return;
  hooked = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      const href = node.getAttribute("href") || "";
      if (!SAFE_URL.test(href.trim())) node.removeAttribute("href");
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
    // GFM 任务列表只允许只读勾选框
    if (node.tagName === "INPUT") {
      if ((node.getAttribute("type") || "").toLowerCase() !== "checkbox") {
        node.remove();
        return;
      }
      node.setAttribute("disabled", "");
    }
  });
}

/** 模型回复里的链接：交给系统浏览器打开（webview 本身不跳转离开应用——安全审查 L-1）。 */
export function openMarkdownLink(e: { target: EventTarget | null; preventDefault(): void }): void {
  const el = e.target instanceof Element ? e.target.closest("a") : null;
  if (!el) return;
  e.preventDefault();
  const href = (el.getAttribute("href") || "").trim();
  if (!/^(?:https?:|mailto:)/i.test(href)) return;
  void import("@tauri-apps/api/core")
    .then(({ invoke }) => invoke("plugin:shell|open", { path: href }))
    .catch(() => window.open(href, "_blank", "noopener,noreferrer"));
}

/** markdown → 已净化 HTML。 */
export function renderSafeMarkdown(md: string): string {
  ensureHooks();
  const html = marked.parse(md || "", { async: false }) as string;
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    ALLOW_DATA_ATTR: false,
  }) as string;
}
