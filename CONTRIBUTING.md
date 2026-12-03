# 贡献指南

EarlyZ 是 AGPL-3.0-only 项目。提交贡献前请先读 `LICENSING.md` 并签署 `CLA.md`；未签署 CLA 的 PR 不会合并。

## 开发环境

```bash
# Python 引擎与本地服务
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r requirements.txt
pytest tests/

# 前端
cd react-app
pnpm install
pnpm build

# 桌面壳（需要 Rust / Tauri 2）
cd earlyz-app
pnpm install
pnpm tauri dev
```

## 提交前

- 新增或修改引擎行为时，补对应 pytest；只改格式、不改文字。
- 不提交 `.env`、密钥、数据库、用户文档、生成产物、`node_modules`、`dist`、`target`。
- 不提交学校/期刊模板、商业字体、真实用户文档；测试夹具用合成或自制文件。
- 不在 Issue/PR 里粘贴生产服务器地址、账号、密钥或用户数据。
- 大改动先开 Issue 说明动机与影响范围，避免直接大 PR。

## 提交信息

- 用一句话说明「为什么」而不是「改了什么」。
- 一个 PR 只做一件事；重构与行为变更分开。

## 安全

漏洞不要公开提 Issue，按 `SECURITY.md` 私下报告。

## 行为

讨论保持技术化，不人身攻击；维护者有权关闭偏离范围的 PR。
