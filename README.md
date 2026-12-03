# 早睡 (EarlyZ)

> 本地、确定性、可解释、可验证的 Word 格式编译系统（Format Compiler 3.2）——对话式排版桌面应用 + 开源 CLI。

用户上传 .docx（+ 可选规范模板），与 Agent 对话完成排版：理解模板 → 解释差异 → 修复 → 证明 Word 格式正确。运行时由 Python OOXML 引擎直接读写磁盘（无 COM / 无 Word 插件依赖）；校验走 Word COM / LibreOffice / 视觉模型三线，交付前有 package / Word / PDF / PNG 证明门禁。

## 仓库结构

```
api/          本地服务与 Agent（FastAPI :8765；宿主层在 api/host/）
earlyz/       排版内核（Format Compiler 3.2 / reports / mathtype / latex / validation）
earlyz-app/   Tauri 2 桌面壳（Rust；进程编排 / updater / 打包）
react-app/    React 19 前端（Vite + Tailwind 4）
scripts/      构建、语料评测与验收脚本
tests/        pytest 套件
docs/         专题设计文档
templates/    开发与用户自传模板（内置模板由服务端另行下发）
cli_new.py    开源 CLI 入口（AGPL-3.0；`earlyz format|enforce|analyze`）
```

## 开发

```bash
# Python 引擎与本地服务（包含 CLI 依赖）
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -e ".[dev]"
pytest tests/

# 前端
cd react-app
pnpm install
pnpm build

# 桌面应用（Tauri 2）
cd earlyz-app
pnpm install
pnpm tauri dev
```

桌面应用运行时会拉起本地 Python 引擎；前端改动需要重建 `dist`，只有 `pnpm tauri dev` 有 HMR。

> `earlyz-app/` 只提供 Tauri 壳；前端以 `react-app/` 为准（`tauri.conf.json` 的 `frontendDist` 指向 `react-app/dist`）。壳目录里的旧 Vue 资源不参与构建。

## 依赖与服务

本仓库是桌面客户端与本地引擎源码。**登录、内置模板下发、云端引擎依赖官方 auth 服务**；没有官方服务时，本地引擎仍可配合用户自传模板、使用自己的 API Key 工作（BYOK）。云端服务、模板包与管理后台不在本仓库范围内。

## 文档

- 架构：[`ARCHITECTURE.md`](ARCHITECTURE.md)
- 核心机制与 OOXML 踩坑：[`CORE_MECHANISMS.md`](CORE_MECHANISMS.md)
- 设计稿与审计记录：[`docs/`](docs/)
- 语料评测脚本（`scripts/corpus_*.py`）需要自备 manifest；公开仓不附带内部语料与基线。

## 许可证与商业授权

本仓库以 **AGPL-3.0-only** 发布；商业授权、贡献者协议与商标政策见：

- [`LICENSE`](LICENSE) / [`NOTICE`](NOTICE)
- [`LICENSING.md`](LICENSING.md)
- [`COMMERCIAL.md`](COMMERCIAL.md)
- [`CONTRIBUTING.md`](CONTRIBUTING.md) / [`CLA.md`](CLA.md)
- [`TRADEMARK.md`](TRADEMARK.md) / [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)

云端服务、管理后台与模板包不在本仓库范围内。用户文档与排版产物归用户所有。
