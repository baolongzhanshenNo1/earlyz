/// <reference types="vite/client" />

// Tauri 桌面环境会在部分 File 对象上注入文件系统路径（Electron 同款行为；
// 标准输入选择器下通常为 undefined）。标准 DOM lib 无此成员 → 显式声明为
// 可选，保持「file.path ?? 回退值」写法可编译、运行时语义零变化。
// （2026-08-27 0.1.70 构建：vue-tsc 6 / TS 6.0.3 对 ed5cc69 的 file.path 报 TS2339）
interface File {
  readonly path?: string;
}
