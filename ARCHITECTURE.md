# 早睡 (EarlyZ) 桌面应用架构文档

> 最后更新：2026-10-08（React 全量替换、Nuitka 引擎、模板包服务端化、组件化安装、云端体系现状同步）；2026-12-03 只修正文档指针与过期基线，架构描述未改
> 定位：**早睡 (EarlyZ) = 纯桌面排版应用**（Tauri 2 + React 19 + Python Format Compiler 引擎）
> 演进要点：①「多入口 + COM/OOXML 双路径」→「单桌面应用 + Python OOXML 单路径」；②前端 Vue → React 19（2026-08-29 全量替换，Vue 壳已删除）；③发布包引擎：明文 .py → Nuitka standalone；④内置模板服务端化 + 组件（venv/LibreOffice）按需安装
> **文档级别：实现概要（非架构基线）。权威架构文档：`docs/architecture/EarlyZ Format Compiler 3.2 架构设计（定稿）.md` Rev 1.7（2026-11-13，另见 §27 2026-12-02 复核）。技术现状以代码与测试为准。**

---

## 〇、产品定位与许可证模型

**早睡 (EarlyZ) 是一个开源桌面排版应用，附 CLI：**

| 入口 | 类型 | 开源 | 说明 |
|------|------|:--:|------|
| **早睡 (EarlyZ) App** | Tauri 桌面应用 | ✅ AGPL-3.0 | 上传 .docx → 对话式排版 → 交付；内置账户 / 历史 / 模板市场 / 订阅 |
| **CLI** | 命令行 | ✅ AGPL-3.0 | 仓库根 `cli.py`，终端运行，批量/脚本场景 |

> **许可证模型**：引擎、CLI 与桌面端以 **AGPL-3.0-only** 开源；闭源商用、白标、OEM、托管服务等无法履行 AGPL 义务的场景购买商业授权。商业化模型：卡密激活 / 在线订阅（日、周、月卡档）+ 免费额度；云端引擎按服务端配额策略（单任务与周期 token 限额，以服务端 `quota_policy` 为准）计费，**BYOK（自带 API key）直连官方、免费**。商业授权与贡献者协议见公开仓根目录 `LICENSING.md` / `COMMERCIAL.md` / `CLA.md`。

**用户侧没有 Word 插件、没有 COM 依赖、没有 Node 运行时。** 用户全程在桌面应用内操作，文档由 Python OOXML 引擎直接读写磁盘。（Node / Rust 仅构建期工具链需要。）

---

## 一、整体架构（纯桌面应用）

```
┌──────────────────────────────────────────────────────────────┐
│ 早睡 (EarlyZ) Desktop（Tauri 2 壳，Rust）                       │
│                                                              │
│  ┌──────────────────────────┐                                  │
│  │ React 19 前端 (react-app)  │  进程编排 / 生命周期 / updater    │
│  │  上传 / 对话 / 预览 / 订阅  │  （earlyz-app/src-tauri）        │
│  └───────────┬──────────────┘                                  │
│              │ HTTP 127.0.0.1:8765                             │
│  ┌───────────▼──────────────┐                                  │
│  │ Python 引擎 (api/+earlyz/) │ ← dev=源码 / release=Nuitka exe  │
│  │  Agent 对话 + Format       │                                  │
│  │  Compiler 3.2（6-step 闭环）│                                  │
│  └──────────────────────────┘                                  │
│  SQLite（会话 / 历史 / 设置）+ 产物目录（data/）                  │
└──────────────────────────────────────────────────────────────┘
             │ HTTPS（账户 / 云端 LLM 代理 / 模板下发 / 更新清单）
    baolongzhanshen.cn（Auth 服务 + 官网 + updates 清单）
```

### 用户流程

```
用户上传 .docx（+ 可选规范模板）
  │
  ├─ 与 Agent 对话（"按这个模板排版" / "改第三章页眉"）
  │
  ├─ Python OOXML Pipeline 处理（6-step）
  │
  └─ 交付排版后的 .docx / PDF（本地预览 + 下载）
```

**执行层恒走 Python OOXML**（`zipfile` 直接读写磁盘），不涉及文件锁、不依赖 Word 进程。

---

## 二、运行时与进程模型

- **前端**：React 19 SPA（`react-app/`）；dev 走 Vite（`127.0.0.1:1421`），release 用构建产物（`react-app/dist`，构建含混淆）；
- **引擎**：FastAPI 服务，默认 `127.0.0.1:8765`（`EARLYZ_PORT` 可覆盖；`api/server.py`）。Tauri Rust 侧负责拉起 / 监控 / 关闭（`/api/lifecycle`、`/api/shutdown`）；
- **开发模式**：`pnpm tauri dev`——前端为活源码（HMR 即时生效）；引擎跑 Python 源码，改 `api/` / `earlyz/` 后由**应用内重启 python 服务**生效；
- **发布模式**：引擎经 Nuitka 编译为 standalone（`build-nuitka/server.dist/server.exe`），发布包不含明文 .py；
- **数据目录**：dev = `earlyz-app/src-tauri/target/debug/dev-data/`；安装版 = 安装目录下 `data/`（含 SQLite 库）；
- **组件**：Python venv 运行时 / LibreOffice 等按需下载安装、可在应用内升级（发布包因此保持「小包」形态，约 113MB）；
- **更新**：tauri updater（minisign 验签），清单 `https://baolongzhanshen.cn/updates/latest.json`；canary（出口 IP 白名单灰度）→ 验收 → promote。

---

## 三、Format Compiler 3.2 属性生命周期（实现摘要）

本节只同步仓库当前落地状态；架构定义、ADR、能力边界和后续演进以权威文档 §21 为准。

早睡 (EarlyZ) 3.2 的定义是：**理解模板 → 解释差异 → 修复 → 证明 Word 格式正确**。模板定义“怎么排”，目标文档提供“排什么”；取值只能来自当前模板反编译，禁止学校/期刊常量进入通用机制。

运行时仍由 Python OOXML 引擎执行；Microsoft Word COM 只用于开发、回归和发布验收，不进入用户侧排版依赖：

```
spec.docx + target.docx
  │
  ├─ Package Inventory  → 盘点 ZIP members、全部 XML 路径/属性、relationships
  ├─ Analyzer / IR      → 类型化属性 + canonical OOXML bundles + 结构身份
  ├─ Decompiler / Spec  → 按角色/节型/结构上下文生成当前模板规则
  ├─ Lint               → 比较目标有效值与模板规则
  ├─ Planner / Action   → 稳定目标、目标本地 ID 重映射、内容不变量
  ├─ Writer             → typed writer / extras writer / 专用结构 serializer
  ├─ Verifier           → action verifier + 重新分析 + second lint
  └─ Proof Gate         → package/relationship 完整性 + Word COM/PDF/PNG 视觉验证
```

### 3.1 三条属性通道

| 通道 | 适用对象 | 规则 |
|------|----------|------|
| **类型化字段** | 高频、需要语义比较的字体、字号、段距、缩进、页边距、编号文本等 | 明确缺失/继承/显式 false；保持模板原始单位 |
| **Canonical extras** | 同一属性域中未类型化但可迁移的 `pPr/rPr` 及公共结构子树 | XML canonicalize 后进入 IR/spec/writer/verifier；公共 bundle 是子属性交集，不得覆盖目标未声明属性 |
| **专用结构 serializer** | `sectPr`、table、header/footer、numbering、relationships、Drawing/OLE 等 | 解析结构语义并重建/重绑；禁止塞进普通 paragraph extras 或复制 package-local ID |

当前结构字段：

- paragraph/run：`ppr_extra_xml` / `rpr_extra_xml`；
- section：typed geometry + `section_extra_xml`；
- table：目标 grid/merge/content geometry 保留，公共 `tblpr_extra_xml` 单独迁移；
- header/footer：内容和 PAGE 域保留，只迁移公共 typed + extras；
- numbering：`numId → abstractNumId → ilvl` 在目标包内重新解析，迁移 `numFmt/lvlText/start/level_extra_xml`，不复制模板 ID。

### 3.2 全包路径 disposition（禁止静默丢失）

`earlyz/audit/ooxml_inventory.py` 为每条路径记录：

```text
package path → IR owner → spec owner → planner owner
             → writer owner → verifier owner → render owner → disposition/reason
```

“100% inventoried”不等于“100%复制”。每条路径必须明确进入以下一种：

| Disposition | 含义 |
|-------------|------|
| migrate/materialize | 模板格式经 typed/extras/structure 通道迁移 |
| preserve target | 内容、对象几何、主题资产、metadata 等保持目标所有权 |
| regenerate/remap | relationships、对象 ID、content types 按目标包重建 |
| intentionally ignore | `rsid/paraId/textId` 等生产者历史只盘点，不作为格式规则 |

任何空 decision、空生命周期 owner 或未解释的 fall-through 都是门禁失败。

### 3.3 证明门禁

1. **静态闭环**：重新 analyze + lint 必须归零，内容 hash/结构身份不变量保持；
2. **Package**：ZIP CRC、所有 XML 可解析、内部 relationship target 存在、content type 完整、XML/rels 为 DEFLATED、`wp:docPr` 包级唯一、表格列宽非零；
3. **Microsoft Word**：无 repair 正常打开、重分页、导出 PDF；LibreOffice 只作对照，不能覆盖 Word 失败；
4. **视觉**：Word PDF → PNG → 视觉模型检查裁切、重叠、分栏、表图、页眉页脚和异常空白。

2026-08-21 四模板验收基线：2139/2139 路径 closed、0 unclassified、0 unowned pipeline、98 actions registry 一致、独立表格门禁 25/25、四模板 package/Word/LibreOffice/视觉全部通过。2026-11-18 测试基线：**2368 passed / 7 skipped**（`1498 passed` 是 2026-10-08 快照）。
**2026-10-27 基线**：140 actions（exposed 47）、**pytest 1837 passed / 8 skipped**、199 份裸内容 × 8 类模板的真实 agent 全量回归 **199/199**、线上 0.1.89。证据在 `output/audit_closure/`、`output/template_inventory_full_v5/` 和 `output/final_validation_v10/`。

### 为什么可以纯 OOXML 直写？

桌面应用场景下，用户上传的 .docx 不在 Word 中打开，文件未被锁定。`zipfile.ZipFile(docx, "r"/"w")` 可自由读写，无需 COM、无需锁检测。

---

## 四、工具模型（两层）

| 层 | 形态 | 示例 | 说明 |
|----|------|------|------|
| **Agent 对话工具** | 编排级工具（对话中可见） | 整篇排版编译、格式检测报告读取 / 按报告修复、模板应用等 | 由 `api/agent_loop.py` 调度，结果回注入对话 |
| **细粒度 Action** | `ActionRegistry` 注册表 | 字体 / 段距 / 页眉 / 标题 / 表格类原子动作 | 风险分级 R1/R2/R3；planner 与 P3 自动循环共用，未知 action 一律拒绝 |

---

## 五、CLI 入口（开源，AGPL-3.0）

```
cli.py（仓库根）
├─ earlyz thesis <target.docx> --spec <spec.docx>
├─ earlyz gov <target.docx> --spec <spec.docx>
├─ earlyz tech <target.docx> --spec <spec.docx>
├─ earlyz contract <target.docx>
├─ earlyz translate <target.docx>
└─ earlyz set-header <target.docx> --section 3 --text "第三章"
```

CLI 与桌面应用共享同一套 Python OOXML 引擎，执行层完全一致。

---

## 六、桌面应用实现（Tauri 2 + React 19）

`earlyz-app/`（Tauri 壳）+ `react-app/`（前端）+ `api/`、`earlyz/`（引擎）

- **前端**：React 19 + Vite + Tailwind 4 + shadcn/ui + Motion；视图：Splash / Welcome / Chat / Result / Preview / History / 模板市场 / 订阅 / 账户 / 设置 / 仪表盘 / 产物 / 批量排版；状态：`stores/{auth,env,session}.ts`；关键库：`lib/{api,task-stats*,updater-security,safe-markdown,tauri}.ts`；
- **Tauri 壳**：进程编排、单实例、自绘窗口、日志（`%LOCALAPPDATA%\com.earlyz.desktop\logs\`）、更新检查；配置见 `tauri.conf.json`（productName `EarlyZ` / identifier `com.earlyz.desktop` / `frontendDist ../../react-app/dist` / devUrl 1421 / updater pubkey + endpoint）；
- **本地存储**：SQLite（会话 / 消息 / 任务 / 设置；`zaoshu.db`），产物落输出目录；
- **安全**（防破解四件套）：免费额度账号锚定 / 账号共享冻结 + 设备绑定 / 模板服务端化 / 前端构建混淆。

---

## 七、云端与分发体系

- **Auth 服务**（`earlyz-auth-server` 仓，香港高防 `<auth-server-ip>`）：注册登录、卡密激活、会员校验、设备绑定、云端 LLM 代理（配额与计量）、内置模板包下发、问题反馈、管理门户（`admin.baolongzhanshen.cn`）；
- **官网**（`baolongzhanshen.cn`）：下载页双通道——COS 主链（`earlyz-pub-1258624770`）+ 服务器备链；版本文案随发版切换；
- **更新分发**：`updates/latest.json`（**永指 app 小包**，不指含 LibreOffice 的完整包）；canary = nginx map 出口 IP 白名单（灰度验收 → promote）；
- **下载链路**：所有安装包字节经 nginx `302` 到 COS（`earlyz-pub-1258624770`，实测 1.5 MB/s），服务器只承担 API/账号；单位成本约 0.057 元/用户/次；
- **增量更新（0.1.89+）**：逐文件 `zstd --patch-from` 补丁 + minisign 清单验签，实测 109.1 MiB → 21.3 MiB（两版之间 342 个文件只有 `server.exe` 变化）。客户端 `src-tauri/src/delta.rs`：验签 → 下载 → 字典解码 → 三级 sha256 → 停引擎 → 原地替换（失败逆序回滚）→ 重启；文件集合有增删则回退整包；
- **发版 SOP**：`<workdir>\scripts\server-operations.md` §6（Nuitka 重编 → preflight → 重签 → 验包 → 双通道上传 → canary → 验收 → promote）。

---

## 八、核心原则（铁律）

| # | 原则 | 说明 |
|---|------|------|
| 1 | **不改内容** | 只修格式，不改文字；翻译是唯一例外 |
| 2 | **差异驱动** | 只输出需改项 |
| 3 | **视觉验证** | 禁止凭 OOXML 猜渲染：docx → PDF → PNG → 视觉模型 |
| 4 | **零硬编码** | 值从规范模板或文档自身读取 |
| 5 | **回滚兜底** | 自动备份 + 异常恢复 |
| 6 | **工具共享引擎** | 所有领域复用同一套 Writer/Verifier/Enforce |
| 7 | **许可证** | AGPL-3.0 开源 + 商业授权 |
| 8 | **分析不改写** | 分析层只读 docx，执行层才写 |
| 9 | **先讨论再动手** | 架构决策先对齐再写代码 |
| 10 | **Inventory first** | 新属性/part 先进入全包路径矩阵，再实现 writer |
| 11 | **No silent drop** | 每条路径必须 migrate、preserve、remap 或 intentionally ignore |
| 12 | **Relationship boundary** | package-local ID/relationship 不进入普通 extras，必须专用重绑 |

---

## 九、文件索引

| 文件 | 内容 |
|------|------|
| `ARCHITECTURE.md` | 本文件 — 实现概要 |
| `CORE_MECHANISMS.md` | 核心机制 + 踩坑 |
| `<workdir>\docs	ech\EarlyZ Format Compiler 3.2 架构设计（定稿）.md` | 权威架构基线（Rev 1.6，2026-10-27） |
| 维护者内部状态 | 不随开源仓发布 |
| `<workdir>\archive\` | 版本流水与历次交接归档 |
| `cli.py` | CLI 入口（AGPL-3.0） |
| `api/server.py` | Python HTTP 服务 (8765) |
| `api/agent_loop.py` | Agent 循环 / 工具调度 / 回合统计 |
| `api/host/` | 宿主层（artifacts / audit / components / runtime / origin_guard / latex_intake） |
| `earlyz/spec/decompiler.py` | TSD 模板语义反编译器（ADR-021，3.2 新链路 spec 提取） |
| `earlyz/spec/TSD_DESIGN.md` | ADR-021 设计文档（规则来源/封面边界/验收指标） |
| `earlyz/audit/ooxml_inventory.py` | 全包路径 inventory、disposition 与六段生命周期矩阵 |
| `earlyz/ir/ooxml_format.py` | Canonical pPr/rPr/section/table/numbering bundle 机制 |
| `earlyz/pipeline/format_compiler.py` | 3.2 编译管线入口（另有 batch / print_layout） |
| `earlyz/validation/` | 交付验证（delivery / preview / renderers；PDF 后端 = PDFium） |
| `earlyz/reports/` | 格式检测报告（vpcs / checks / remediate） |
| `earlyz/mathtype/` | MathType 兼容组件（mtef / cfb / ole / render / from_latex） |
| `earlyz/latex/` | LaTeX 工程层（解析 / 展开 / 编号 / 前页字段） |
| `scripts/validate_docx_artifacts.py` | Package、Word COM、LibreOffice、PDF/PNG 统一验收 |
| `earlyz-app/src-tauri/src/delta.rs` | 增量更新（清单验签 / 补丁解码 / 原地替换与回滚） |
| `scripts/make_delta.py` | 生成增量包与清单（造完即解码回验） |
| `earlyz/actions/cover_guard.py` | 封面还原（文本指纹配对）与交付前大纲清洗 |
| `earlyz-app/` | 桌面应用壳（Tauri 2，Rust；进程编排 + updater + 打包） |
| `react-app/` | React 19 前端（唯一前端） |
| `templates/` | 模板资产（内置模板已服务端化下发；此处为开发与用户自传模板） |
