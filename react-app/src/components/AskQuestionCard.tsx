// AskQuestionCard — dsh QuestionComposer（packages/client/ui-user-questions）1:1 移植
// 保留：逐题翻页、单选即跳下一题、多选勾选、自定义答案行（自增高 textarea + 镜像层）、
//       跳过、收起/展开、放弃整组、「（推荐）」后缀 → 推荐徽章、Enter 继续 / Shift+Enter 换行、IME 守卫。
// 替换：dsh primitives（Button/Icon*/MarkdownText）→ 内联 SVG 线条图标 + 原生 button；
//       dsh 色板 --dsw-* → EarlyZ 令牌（--surface-*/--text*/--brand-accent*/--danger）；
//       Session Slot store → 父级持有的 key（组件 key 变化即重置草稿）。
// 回传协议同 dsh：{ answers: [{ id, selected: string[], custom? }] }。
import { useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { cn } from "@/lib/utils";

export interface AskOption {
  label: string;
  description?: string;
}
export interface AskQuestionItem {
  id: string;
  question: string;
  header?: string;
  options?: AskOption[];
  multi_select?: boolean;
}
export interface AskAnswer {
  answers: Array<{ id: string; selected: string[]; custom?: string }>;
}
export interface PendingQuestion {
  key: string;
  questions: AskQuestionItem[];
}

interface DraftAnswer {
  selected: string[];
  custom: string;
  skipped: boolean;
}

/** dsh zh 词典 1:1（question 命名空间里本组件用到的键） */
const T = {
  "error.incomplete": "请先完成这道问题。",
  "error.unanswered": "请选择一个选项或填写自定义答案。",
  "nav.prev": "上一题",
  "nav.next": "下一题",
  "nav.minimize": "收起问题卡片",
  "nav.maximize": "展开问题卡片",
  "nav.cancel": "放弃整组问题",
  "option.recommended": "推荐",
  "custom.placeholder": "输入你的答案",
  "action.skip": "跳过",
  "action.next": "下一题",
  submit: "提交",
  submitting: "提交中…",
} as const;

/** 拆出约定的推荐后缀，不改动回传值（dsh parseRecommendedLabel 1:1） */
export function parseRecommendedLabel(label: string): { label: string; recommended: boolean } {
  const suffix = /\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i;
  return suffix.test(label)
    ? { label: label.replace(suffix, ""), recommended: true }
    : { label, recommended: false };
}

function isComposing(event: KeyboardEvent<HTMLTextAreaElement>): boolean {
  // keyCode 229 = 旧式 IME 组字信号（部分引擎不带 isComposing）
  return event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229;
}

const svg = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;
const IconUp = () => (<svg width="14" height="14" viewBox="0 0 24 24" {...svg}><polyline points="6 15 12 9 18 15" /></svg>);
const IconDown = () => (<svg width="14" height="14" viewBox="0 0 24 24" {...svg}><polyline points="6 9 12 15 18 9" /></svg>);
const IconLeft = () => (<svg width="14" height="14" viewBox="0 0 24 24" {...svg}><polyline points="15 6 9 12 15 18" /></svg>);
const IconRight = () => (<svg width="14" height="14" viewBox="0 0 24 24" {...svg}><polyline points="9 6 15 12 9 18" /></svg>);
const IconClose = () => (<svg width="16" height="16" viewBox="0 0 24 24" {...svg}><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>);
const IconCheck = () => (<svg width="12" height="12" viewBox="0 0 24 24" {...svg} strokeWidth={2.4}><polyline points="5 12 10 17 19 7" /></svg>);
const IconEdit = () => (<svg width="12" height="12" viewBox="0 0 24 24" {...svg}><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" /></svg>);

interface AnswerFieldProps {
  variant: "inline" | "block";
  value: string;
  placeholder: string;
  disabled: boolean;
  autoFocus?: boolean;
  onFocus?: () => void;
  onChange: (event: ChangeEvent<HTMLTextAreaElement>) => void;
  onKeyDown: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
}

/** 自增高答案框：隐藏镜像层撑高网格行，textarea 同格拉伸（dsh AnswerField 1:1） */
function AnswerField(props: AnswerFieldProps) {
  return (
    <div className={cn("aq-field", props.variant === "inline" ? "aq-custom-inline" : "aq-custom-block")}>
      <div aria-hidden className="aq-field-mirror">{`${props.value}\n`}</div>
      <textarea
        autoFocus={props.autoFocus}
        className="aq-field-input"
        value={props.value}
        disabled={props.disabled}
        rows={1}
        placeholder={props.placeholder}
        onFocus={props.onFocus}
        onChange={props.onChange}
        onKeyDown={props.onKeyDown}
      />
    </div>
  );
}

export interface AskQuestionCardProps {
  pending: PendingQuestion;
  /** 提交答案（返回的 Promise reject → 卡片显示错误并解冻） */
  onAnswer: (answer: AskAnswer) => Promise<void> | void;
  /** 放弃整组 */
  onCancel: () => Promise<void> | void;
}

export default function AskQuestionCard({ pending, onAnswer, onCancel }: AskQuestionCardProps) {
  const questions = pending.questions;
  const [index, setIndex] = useState(0);
  // EarlyZ 与 dsh 唯一差异（用户拍板）：单选题首项带「（推荐）」时预选，用户一键「提交」即确认
  const [drafts, setDrafts] = useState<DraftAnswer[]>(() =>
    questions.map((q) => {
      const first = q.options?.[0]?.label;
      const preselect = !q.multi_select && first !== undefined && parseRecommendedLabel(first).recommended;
      return { selected: preselect ? [first] : [], custom: "", skipped: false };
    }),
  );
  const [busy, setBusy] = useState<"answer" | "cancel" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [minimized, setMinimized] = useState(false);
  const focusedQuestions = useRef(new Set<number>());
  const question = questions[index]!;
  const draft = drafts[index]!;
  const hasOptions = (question.options?.length ?? 0) > 0;
  const multi = question.multi_select === true;

  const replaceProgress = (nextIndex: number, nextDrafts: DraftAnswer[]) => {
    setIndex(nextIndex);
    setDrafts(nextDrafts);
  };

  const cancelFlow = () => {
    setBusy("cancel");
    setError(null);
    Promise.resolve()
      .then(() => onCancel())
      .catch((cause: unknown) => {
        setBusy(null);
        setError(cause instanceof Error ? cause.message : String(cause));
      });
  };

  const updateDraft = (update: (current: DraftAnswer) => DraftAnswer, nextIndex = index) => {
    const nextDrafts = drafts.map((item, i) => (i === index ? update(item) : item));
    replaceProgress(nextIndex, nextDrafts);
    setError(null);
  };

  const choose = (label: string) => {
    updateDraft((current) => {
      if (multi) {
        const selected = current.selected.includes(label)
          ? current.selected.filter((item) => item !== label)
          : [...current.selected, label];
        return { ...current, selected, skipped: false };
      }
      return { selected: [label], custom: "", skipped: false };
    }, !multi && index < questions.length - 1 ? index + 1 : index);
  };

  const answered = (item: DraftAnswer) => item.selected.length > 0 || item.custom.trim() !== "";
  const completed = (item: DraftAnswer) => answered(item) || item.skipped;

  const submitDrafts = (values: DraftAnswer[]) => {
    const missing = values.findIndex((item) => !completed(item));
    if (missing >= 0) {
      replaceProgress(missing, values);
      setError(T["error.incomplete"]);
      return;
    }
    const answer: AskAnswer = {
      answers: questions.map((item, i) => {
        const value = values[i]!;
        if (value.skipped) return { id: item.id, selected: [] };
        const custom = value.custom.trim();
        return {
          id: item.id,
          selected: custom === "" || item.multi_select === true ? value.selected : [],
          ...(custom === "" ? {} : { custom }),
        };
      }),
    };
    setBusy("answer");
    setError(null);
    Promise.resolve()
      .then(() => onAnswer(answer))
      .catch((cause: unknown) => {
        setBusy(null);
        setError(cause instanceof Error ? cause.message : String(cause));
      });
  };

  const continueFlow = () => {
    if (!answered(draft)) {
      setError(T["error.unanswered"]);
      return;
    }
    if (index < questions.length - 1) {
      replaceProgress(index + 1, drafts);
      setError(null);
      return;
    }
    submitDrafts(drafts);
  };

  const draftCustom = (event: ChangeEvent<HTMLTextAreaElement>) => {
    const value = event.target.value;
    updateDraft((current) => ({
      ...current,
      selected: multi ? current.selected : [],
      custom: value,
      skipped: false,
    }));
  };

  const continueFromCustom = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || isComposing(event)) return;
    event.preventDefault();
    continueFlow();
  };

  const skipQuestion = () => {
    const nextDrafts = drafts.map((item, i) =>
      i === index ? { selected: [], custom: "", skipped: true } : item,
    );
    replaceProgress(index < questions.length - 1 ? index + 1 : index, nextDrafts);
    setError(null);
    if (index < questions.length - 1) return;
    submitDrafts(nextDrafts);
  };

  const titleId = `question-${pending.key}-${index}`;
  return (
    <div className="aq-frame" data-question-key={pending.key}>
      <section className={cn("aq-card", minimized && "aq-card-minimized")} aria-labelledby={titleId}>
        <header className="aq-header">
          <div className="aq-heading">
            {question.header !== undefined && <div className="aq-eyebrow">{question.header}</div>}
            <h2 className="aq-title" id={titleId}>{question.question}</h2>
          </div>
          <div className="aq-header-actions">
            <button
              type="button"
              className="aq-icon-btn"
              aria-label={minimized ? T["nav.maximize"] : T["nav.minimize"]}
              title={minimized ? T["nav.maximize"] : T["nav.minimize"]}
              aria-expanded={!minimized}
              disabled={busy !== null}
              onClick={() => setMinimized((v) => !v)}
            >
              {minimized ? <IconUp /> : <IconDown />}
            </button>
            <button
              type="button"
              className="aq-icon-btn"
              aria-label={T["nav.cancel"]}
              title={T["nav.cancel"]}
              disabled={busy !== null}
              onClick={cancelFlow}
            >
              <IconClose />
            </button>
          </div>
        </header>

        {!minimized && (
          <>
            <div className="aq-body" data-question-scroll>
              <div className="aq-options" role={multi ? "group" : "radiogroup"}>
                {(question.options ?? []).map((option, optionIndex) => {
                  const selected = draft.selected.includes(option.label);
                  const display = parseRecommendedLabel(option.label);
                  return (
                    <button
                      type="button"
                      key={`${option.label}-${optionIndex}`}
                      className={cn("aq-option", selected && !multi && "aq-option-selected")}
                      role={multi ? "checkbox" : "radio"}
                      aria-checked={selected}
                      aria-label={display.label}
                      disabled={busy !== null}
                      onClick={() => choose(option.label)}
                      onKeyDown={(event) => {
                        if (event.key !== "Enter" || !drafts.every(completed)) return;
                        event.preventDefault();
                        submitDrafts(drafts);
                      }}
                    >
                      {multi ? (
                        <span className={cn("aq-checkbox", selected && "aq-checkbox-checked")} aria-hidden="true">
                          {selected && <IconCheck />}
                        </span>
                      ) : (
                        <span className="aq-number">{optionIndex + 1}</span>
                      )}
                      <span className="aq-option-copy">
                        <span className="aq-option-line">
                          <span className="aq-option-label">{display.label}</span>
                          {display.recommended && <span className="aq-badge">{T["option.recommended"]}</span>}
                          {option.description !== undefined && (
                            <span className="aq-description">{option.description}</span>
                          )}
                        </span>
                      </span>
                    </button>
                  );
                })}

                {hasOptions ? (
                  <div className={cn("aq-custom-row", draft.custom !== "" && "aq-custom-row-active")}>
                    {multi ? (
                      <span className={cn("aq-checkbox", draft.custom !== "" && "aq-checkbox-checked")} aria-hidden="true">
                        {draft.custom !== "" && <IconCheck />}
                      </span>
                    ) : (
                      <span className="aq-number" aria-hidden="true"><IconEdit /></span>
                    )}
                    <AnswerField
                      variant="inline"
                      value={draft.custom}
                      disabled={busy !== null}
                      placeholder={T["custom.placeholder"]}
                      onChange={draftCustom}
                      onKeyDown={continueFromCustom}
                    />
                  </div>
                ) : (
                  <AnswerField
                    autoFocus={!focusedQuestions.current.has(index)}
                    variant="block"
                    value={draft.custom}
                    disabled={busy !== null}
                    placeholder={T["custom.placeholder"]}
                    onFocus={() => focusedQuestions.current.add(index)}
                    onChange={draftCustom}
                    onKeyDown={continueFromCustom}
                  />
                )}
              </div>
            </div>

            <footer className="aq-footer">
              <div className="aq-pager">
                <button
                  type="button"
                  className="aq-icon-btn"
                  aria-label={T["nav.prev"]}
                  disabled={index === 0 || busy !== null}
                  onClick={() => { replaceProgress(index - 1, drafts); setError(null); }}
                >
                  <IconLeft />
                </button>
                <span className="aq-progress">{index + 1} / {questions.length}</span>
                <button
                  type="button"
                  className="aq-icon-btn"
                  aria-label={T["nav.next"]}
                  disabled={index === questions.length - 1 || busy !== null}
                  onClick={() => { replaceProgress(index + 1, drafts); setError(null); }}
                >
                  <IconRight />
                </button>
              </div>
              <div className="aq-feedback" role="status">{error}</div>
              <div className="aq-footer-actions">
                <button type="button" className="aq-btn aq-btn-outline" disabled={busy !== null} onClick={skipQuestion}>
                  {T["action.skip"]}
                </button>
                <button
                  type="button"
                  className="aq-btn aq-btn-primary"
                  disabled={busy !== null || !answered(draft)}
                  onClick={continueFlow}
                >
                  {busy === "answer" ? T.submitting : index === questions.length - 1 ? T.submit : T["action.next"]}
                </button>
              </div>
            </footer>
          </>
        )}
      </section>
      <style>{css}</style>
    </div>
  );
}

/* dsh QuestionComposer.module.css 1:1（尺寸/间距/圆角/过渡不变；色值换 EarlyZ 令牌） */
const css = `
.aq-frame { display: flex; justify-content: center; padding: 6px 16px 10px; }
.aq-card {
  display: flex; flex-direction: column; width: 100%; max-width: 760px;
  max-height: min(60vh, 520px); padding: 0 0 10px; border: 1px solid var(--border-subtle);
  border-radius: 20px; background: var(--surface-low); box-shadow: var(--shadow-lg);
  color: var(--text); overflow: hidden;
}
.aq-card, .aq-card * { box-sizing: border-box; }
.aq-card-minimized { max-height: none; }
.aq-card-minimized .aq-header { padding-bottom: 14px; }
.aq-header-actions { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }
.aq-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-shrink: 0; padding: 20px 16px 0 24px; }
.aq-heading { min-width: 0; }
.aq-eyebrow { margin-bottom: 5px; color: var(--text-muted); opacity: .8; font-size: 11px; line-height: 16px; }
.aq-title { margin: 0; font-size: 16px; line-height: 22px; font-weight: 500; }
.aq-footer-actions { display: flex; align-items: center; gap: 12px; flex-shrink: 0; }
.aq-pager { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.aq-progress { padding: 0 4px; color: var(--text-muted); font-size: 14px; line-height: 24px; font-weight: 500; white-space: nowrap; word-spacing: -2px; }
.aq-icon-btn {
  display: grid; place-items: center; width: 24px; height: 24px; padding: 0; border: none;
  border-radius: 999px; background: transparent; color: var(--text-muted); cursor: pointer; font-family: inherit;
}
.aq-icon-btn:hover:not(:disabled) { background: var(--surface-hover); color: var(--text); }
.aq-icon-btn:disabled { opacity: .35; cursor: default; }
.aq-body { display: flex; flex: 1 1 auto; flex-direction: column; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
.aq-options { display: flex; flex-direction: column; gap: 1px; margin: 8px 0 0; padding: 4px 12px; }
.aq-option {
  display: flex; align-items: flex-start; gap: 8px; width: 100%; min-height: 40px; flex-shrink: 0;
  padding: 8px 12px 8px 8px; border: 1px solid transparent; border-radius: 12px; background: transparent;
  color: inherit; text-align: left; cursor: pointer; font-family: inherit;
  transition: background-color 120ms ease, border-color 120ms ease;
}
.aq-option:hover:not(:disabled), .aq-option-selected { background: var(--surface-hover); }
.aq-option-selected { border-color: var(--brand-accent-line); }
.aq-option:disabled { cursor: default; }
.aq-number {
  display: grid; place-items: center; flex: 0 0 20px; width: 20px; height: 20px; margin-top: 2px;
  border-radius: 6px; background: var(--surface-press); color: var(--text-muted);
  font-size: 12px; font-weight: 500; line-height: 18px;
}
.aq-checkbox { display: grid; place-items: center; flex: 0 0 20px; width: 20px; height: 20px; margin-top: 2px; }
.aq-checkbox::before {
  content: ''; grid-area: 1 / 1; width: 14px; height: 14px; border: 0.5px solid var(--outline);
  border-radius: 4px; transition: background-color 120ms ease, border-color 120ms ease;
}
.aq-checkbox > svg { grid-area: 1 / 1; }
.aq-checkbox-checked { color: var(--text-on-brand); }
.aq-checkbox-checked::before { border-color: var(--brand-accent); background: var(--brand-accent); }
.aq-option-copy { min-width: 0; flex: 1; }
.aq-option-line { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 6px; }
.aq-option-label { font-size: 14px; line-height: 24px; font-weight: 500; word-break: break-all; }
.aq-badge {
  padding: 0 4px; border-radius: 6px; background: var(--brand-accent-soft); color: var(--brand-accent);
  font-size: 11px; line-height: 18px; font-weight: 600;
}
.aq-description { color: var(--text-muted); font-size: 14px; line-height: 24px; font-weight: 400; }
.aq-custom-row {
  display: flex; align-items: flex-start; gap: 8px; width: 100%; min-height: 40px; flex-shrink: 0;
  padding: 8px 12px 8px 8px; border: 1px solid transparent; border-radius: 12px;
  transition: background-color 120ms ease, border-color 120ms ease;
}
.aq-custom-row:hover, .aq-custom-row:focus-within, .aq-custom-row-active { background: var(--surface-hover); }
.aq-custom-row:focus-within, .aq-custom-row-active { border-color: var(--brand-accent-line); }
.aq-field { display: grid; min-width: 0; --aq-field-padding: 0; }
.aq-field > * {
  grid-area: 1 / 1; min-width: 0; padding: var(--aq-field-padding); font: inherit; font-size: 14px;
  line-height: 24px; white-space: pre-wrap; word-break: break-word; overflow-wrap: anywhere;
}
.aq-field-mirror { box-sizing: content-box; max-height: 144px; overflow: hidden; visibility: hidden; }
.aq-field-input {
  resize: none; overflow-y: auto; border: none; outline: none; background: transparent;
  color: var(--text); caret-color: var(--brand-accent);
}
.aq-field-input::placeholder { color: var(--text-muted); opacity: .7; }
.aq-custom-inline { flex: 1; }
.aq-custom-block {
  min-height: 64px; flex-shrink: 0; margin: 0 12px; border: 0.5px solid var(--outline);
  border-radius: 10px; background: var(--surface-container); --aq-field-padding: 8px 12px;
}
.aq-custom-block:focus-within { border-color: var(--brand-accent); }
.aq-footer {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-shrink: 0;
  margin-top: 12px; padding: 0 10px 0 18px;
}
.aq-feedback { flex: 1; min-height: 16px; color: var(--danger); font-size: 11px; line-height: 16px; text-align: right; }
.aq-btn {
  height: 32px; padding: 0 14px; border-radius: 999px; font-size: 13px; font-weight: 500;
  font-family: inherit; cursor: pointer; transition: background-color 120ms ease, opacity 120ms ease;
}
.aq-btn:disabled { opacity: .45; cursor: default; }
.aq-btn-outline { border: 1px solid var(--border-subtle); background: transparent; color: var(--text); }
.aq-btn-outline:hover:not(:disabled) { background: var(--surface-hover); }
.aq-btn-primary { border: none; background: var(--brand-accent); color: var(--text-on-brand); }
.aq-btn-primary:hover:not(:disabled) { background: var(--brand-accent-hi); }
@media (max-width: 720px) {
  .aq-card { border-radius: 16px; }
  .aq-header { padding: 10px 12px 0 18px; }
  .aq-options { padding: 4px 8px; }
  .aq-title { font-size: 15px; line-height: 21px; }
  .aq-option, .aq-custom-row { padding: 8px 6px; }
  .aq-footer { align-items: flex-end; padding: 0 10px; }
}
@media (prefers-reduced-motion: reduce) {
  .aq-option, .aq-custom-row { transition: none; }
}
`;
