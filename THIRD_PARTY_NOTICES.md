# 第三方组件与许可证

本文件列出直接依赖的主要许可证。完整列表应以发布时的 lockfile 为准，并在发布前用工具生成（Python：`pip-licenses`；Rust：`cargo license`；前端：`pnpm licenses list`）。

## Python

| 组件 | 许可证 |
|---|---|
| python-docx | MIT |
| PyYAML | MIT |
| lxml | BSD-3-Clause |
| pypdfium2 | BSD-3-Clause / Apache-2.0（含 PDFium 依赖许可证） |
| click | BSD-3-Clause |
| matplotlib | Matplotlib License（BSD 风格） |
| pytest | MIT |

## Rust / Tauri

| 组件 | 许可证 |
|---|---|
| Tauri 2 | MIT OR Apache-2.0 |
| 其余 Rust crates | 见 `earlyz-app/src-tauri/Cargo.lock` 对应仓；发布前用 `cargo license` 生成完整清单 |

## 前端

| 组件 | 许可证 |
|---|---|
| React 19 | MIT |
| Vite | MIT |
| Tailwind CSS | MIT |
| 其余 npm 包 | 见 `react-app/pnpm-lock.yaml`；发布前生成完整清单 |

## 发行构建

| 组件 | 许可证 |
|---|---|
| Nuitka（桌面引擎编译） | Apache-2.0 |
| Python | PSF License |

## 不随仓库分发

- 学校/期刊模板包（服务端下发，版权归各自权利人）；
- 第三方商业字体；
- 用户文档与测试用真实文档。

如发现遗漏或许可证不兼容，请按 `SECURITY.md` 或普通 Issue 联系维护者。
