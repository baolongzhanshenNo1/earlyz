import { useState, type InputHTMLAttributes } from "react";

/**
 * 密码/密钥输入 + 小眼睛可见性切换（2026-09-25 用户要求「给密码加上小眼睛」）。
 * 图标 = 内联 SVG 线条（stroke, currentColor），禁 emoji。
 * 用法：<PasswordInput className="modal-input" ...原有 input 属性 />（type 由组件接管）。
 */
export function PasswordInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="pw-wrap">
      <input {...props} type={visible ? "text" : "password"} className={className} />
      <button
        type="button"
        className="pw-eye"
        aria-label={visible ? "隐藏密码" : "显示密码"}
        title={visible ? "隐藏密码" : "显示密码"}
        onClick={() => setVisible((v) => !v)}
      >
        {/* 口径「眼睛=明文、划线眼=掩码」：图标反映当前状态（2026-09-27 用户纠正，原接反） */}
        {visible ? (
          <svg
            key="eye-plain"
            viewBox="0 0 24 24"
            width="15"
            height="15"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12Z" />
            <circle cx="12" cy="12" r="2.7" />
          </svg>
        ) : (
          <svg
            key="eye-slash"
            viewBox="0 0 24 24"
            width="15"
            height="15"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M4 4l16 16" />
            <path d="M9.9 5.8A10.7 10.7 0 0 1 12 5.5c6.5 0 10 6.5 10 6.5a17.9 17.9 0 0 1-3.3 4.1" />
            <path d="M6.3 7.7A17.6 17.6 0 0 0 2 12s3.5 6.5 10 6.5c1.3 0 2.5-.2 3.6-.7" />
            <path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" />
          </svg>
        )}
      </button>
    </div>
  );
}
