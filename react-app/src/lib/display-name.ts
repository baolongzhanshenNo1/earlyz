// 产物显示名（命名 v3，2026-10-08）：交付名/旧记录路径 → 文档名（去 uid 链、去戳、去扩展）。
// 与后端 earlyz/tools/naming.py 同规则；产物页对历史记录显示层自动清洗（不改库）。
const UID_RE = /^(?:[0-9a-f]{8}_)+/;
const SUGGEST_CHAIN_RE = /(-suggest-\d{8}-\d{6})+$/;
const COMPACT_CHAIN_RE = /(-\d{4}-\d{6})+$/;
const TX_RE = /^tx_[0-9a-f]{12}-(candidate|backup)$/;
const P3FIX_RE = /^p3fix_\d+_[0-9a-f]{8}_/;
const INTERNAL_RE = /^[0-9a-f]{8}_(formatted|scan_form)$/;
const CONFLICT_RE = /^(.+(?:-\d{4}-\d{6}|-suggest-\d{8}-\d{6}))-\d{1,2}$/;

export function displayProductName(raw: string, fallback = "文档排版结果"): string {
  let base = String(raw ?? "").replace(/\\/g, "/").split("/").pop() ?? "";
  base = base.replace(/\.(docx?|pdf|zip)$/i, "");
  if (TX_RE.test(base) || INTERNAL_RE.test(base)) return fallback;
  const m = base.match(CONFLICT_RE);
  if (m?.[1]) base = m[1];
  for (let i = 0; i < 8; i++) {
    const prev = base;
    base = base
      .replace(UID_RE, "")
      .replace(P3FIX_RE, "")
      .replace(SUGGEST_CHAIN_RE, "")
      .replace(COMPACT_CHAIN_RE, "")
      .replace(/^[ _-]+|[ _-]+$/g, "");
    if (base === prev) break;
  }
  if (!base || TX_RE.test(base) || INTERNAL_RE.test(base)) return fallback;
  return base.replace(/[ _-]+$/, ""); // 显示层不截断（40 字上限只约束文件名；列表用 CSS 省略）
}

/** 记录行显示名：产物指针优先；指针是内部名（tx_ 等）时回退记录标题；
 *  旧默认标题「文档」不回显（历史默认值，误认可读性）。 */
export function recordDisplayName(rec: {
  file_path?: string;
  filename?: string;
}): string {
  const fromPath = displayProductName(rec.file_path || "", "");
  if (fromPath) return fromPath;
  const fromTitle = displayProductName(rec.filename || "", "");
  return fromTitle && fromTitle !== "文档" ? fromTitle : "文档排版结果";
}
