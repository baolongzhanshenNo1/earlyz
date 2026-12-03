# 早睡 (EarlyZ) Format Compiler 3.2 架构设计（定稿）

> **文档状态：** Architecture Baseline / 定稿  
> **版本：** 3.2 Rev 1.4  
> **定稿日期：** 2026-08-11  
> **修订日期：** 2026-08-21（Rev 1.2：新增 §21 全包属性生命周期与零遗漏门禁；补录 ADR-021~025；四模板 2139 路径 inventory、无损结构通道和 Word-first 证明闭环）  
> **修订日期：** 2026-08-25（Rev 1.3：新增 §1.4 结构性缺口-方案锚定表——逐缺口锚定已定稿答案与剩余工作，明确 §17 顺序推进；记录 2026-08-25 评审中纠正的 4 处方案偏差与方向自检判据）
> **修订日期：** 2026-08-26（Rev 1.4：§1.4 缺口状态更新——缺口 7 §22.5 P2 建议层后端闭环（action 参数治理 + 审计工作流 + changed 信号 + 链路约束）；缺口 8 §19.5 对话集成状态更新；会话上下文扩容与文档指针持久化落地（对话即界面的连续性与会话-文档绑定）；记录 08-26 真机缺陷系列（time/_t0 未定义、snippet 归一化、目录条目防护、罗马页码））  

> **修订日期：** 2026-10-08（Rev 1.5：新增 §24 增量档案——公式/MathType 与 LaTeX 工程层、PDFium 后端、格式检测报告接入、模板包服务端化与组件化安装、前端 React 化与产品层机制；各块附权威文档指针）  

> **修订日期：** 2026-10-27（Rev 1.6：新增 §25 增量档案 —— 基线校准（140 actions / pytest 1837 / 语料 199-199）、P0–P4 引擎闸门与密钥轮换、封面三段闸与包级不变量、增量更新（109 MiB→21 MiB）、COS 302 分发与成本、文档地图换版）  
> **修订日期：** 2026-11-13（Rev 1.7：新增 §26 增量档案 —— 基线校准（143 actions / Agent 可见 48 / pytest 2090 / 线上 0.1.91 / auth 路由 87 / 卡密前缀 EZ-）、0.1.91 页眉页码机制继承与期刊题名区修复、增量 20.3 MiB 实测、文档地图换版）  
> **修订日期：** 2026-12-02（Rev 1.8：新增 §27 复核 —— 目录 31 份不再当失败（源无 TOC 域，只迁移不生成）、v56 关键项 13 份作废、英文题注 `TABLE`/`Fig.` 识别进工作树未发版）
> **适用范围：** 早睡 (EarlyZ) Desktop、早睡 (EarlyZ) CLI、Python OOXML 排版内核  
> **核心定位：** 本地、确定性、可解释、可验证的 Word 格式编译系统  

---

## 0. 执行摘要

早睡 (EarlyZ) 3.2 不再把自身定义为“会调用很多排版 action 的聊天机器人”，而定义为：

> **能够理解、解释、修复并证明 Word 格式正确的本地文档工程系统。**

其核心形态是一个 Word Format Compiler：

```text
目标文档 .docx        → Document IR
规范模板 / 规则       → FormatSpec
Document IR + FormatSpec
                      → Format Linter
                      → RepairPlan
                      → Typed Actions
                      → Transaction Writer
                      → Action Verifiers
                      → Word-first Renderer
                      → Final Delivery Validator
                      → 已验证交付物 + 验收报告
```

对应编译器概念：

| 早睡 (EarlyZ) | 编译器概念 |
|---|---|
| Document IR | AST / 中间表示 |
| FormatSpec | 语言规范 / 类型约束 |
| Format Linter | 编译诊断 |
| RepairPlan | 中间代码 |
| Typed Actions | 指令集 |
| OOXML Writer | 编译后端 |
| Fixer | 静态验证器 |
| Word Renderer | 真实运行时 |
| Delivery Validator | 集成验收 |

**3.2 的首要目标不是增加更多领域工具，而是统一排版内核。**论文、公文、合同、标书、技术报告最终都只是不同的 FormatSpec 与 Policy Pack，共享同一套分析、计划、执行和验收链。

**Agent 化方向（2026-08-23 定稿）**：在统一内核之上构建智能层——**LLM 贯穿全程**（智能层/建议层/解释层），引擎仍是唯一执行体。智能层负责「理解、解释、修复建议与证明的可读化」，引擎负责「确定性执行」；诊断包升级为 v3.2（含 LLM 撰写的 explain 段与 engine_report），使 bug 反馈形成「用户→LLM 分析→开发定位→修复推送→验证」闭环。详见第 16 章。

---

## 1. 当前基线与问题定义

### 1.1 当前真实基线

基于 2026-08-21 当前代码与四模板审计（**本节是定稿时的基线快照，不再改写；当前数字见 §25.1**）：

| 项目 | 当前数量 / 状态 |
|---|---:|
| Action Registry | 98，handler/verifier 一致性为 0 gap |
| 全包 inventory | 四模板联合 2139 条规范化路径，0 unclassified，0 unowned pipeline |
| Agent `apply_operations` 可见 action | 22 |
| Agent 顶层工具 | 9 |
| `inspect_document` 主要输出 | styles / headings / images / tables / format_gaps / body_stats |
| 论文链路 | 新 Pipeline + 打印 finalizer + 最终 validator |
| 公文/技术文档 | 仍主要走旧 Steps + Writer/Fixer |
| 合同工具 | 内容审查，不是纯排版工具 |
| 翻译工具 | 修改内容，不属于排版内核 |

### 1.2 已有强项

- 深度 OOXML ZIP 级修改；
- 字体、字号、段落、样式、页边距、分节、页眉页脚、页码；
- TOC 条目样式、点线制表位；
- 表格字体、边框、列宽、表头重复、垂直对齐；
- 图片 inline、OLE 转图片、图文块保护；
- 奇数页、空白页、Roman/Arabic 页码体系；
- Word COM → PDF → PNG → 视觉验证；
- Writer/Fixer action-verifier 对应；
- 自动备份、输出接管、最终 artifact gate。

### 1.3 结构性缺口

1. **复杂对象语义改写仍有边界。**全包 member/XML/relationship 已可盘点并有 disposition；section、header/footer、table 公共属性和 numbering level 已闭环。脚注、公式、修订、内容控件、Drawing/OLE 等默认 preserve target，尚未全部提供通用语义改写器。
2. **定位不稳定。**大量 action 仍依赖 `para_index`、`tbl_index`、`section_index`，结构修改后容易漂移。
3. **契约漂移。**Action 注册、Fixer、Agent Prompt、工具说明由多处人工维护，已出现实现与描述不一致。
4. **领域链路分叉。**论文、公文、技术文档没有共享同一个最终强内核和统一交付门禁。
5. **LLM 权限过大。**LLM 仍可能直接生成低层索引与 twips，缺少确定性 Planner。
6. **中间成功容易冒充最终成功。**`success=True`、`fixed_count`、XML 属性存在不能替代 Word 真实渲染。
7. **缺少可解释性。**不能系统回答“这个段落为什么显示成这样”。
8. **缺少格式资产。**模板、规范和用户修正尚未沉淀为版本化 FormatSpec。用户对模板的心智模型是“规则包”，产品给的是“一次性文件槽”：前端只有一个裸 `<select>`、内置模板页下架后无替代、用户规则只能靠“上传 docx 提取”、无版本无预览无溯源、产物不可追溯所用模板版本。
9. **宿主内核与 Agent 层边界模糊。**LLM 调度、Pipeline 调用、额度检查、产物持久化耦合在 agent_loop 一处；宿主能力（Registry/Ledger/Validator/Artifact Store）没有与 Agent 能力（工具目录/Prompt）显式分层，引擎模式切换与未来 SaaS 化缺少结构支撑。
10. **任务事实源分散。**messages/tasks/llm_requests/tool_calls 分表散存，统计与追溯靠现查 join；无 append-only 任务事件流，UI 状态不是可重建的投影。

### 1.4 结构性缺口-方案锚定表（Rev 1.3 新增，2026-08-25 评审）

> 本节对 §1.3 十个缺口逐一锚定**已定稿答案**（ADR 编号 / 章节条款），标注落地状态、真正剩余工作及其 §17 实施顺序锚点。"剩余"一律引用定稿既有机理，**不引入定稿未提的新机制名、新端点、新交互路径**——凡引入即视为方向偏差（判据见本节末）。

| 缺口 | 定稿答案 | 落地状态 | 真正剩余 | §17 锚点 |
|---|---|---|---|---|
| 1 复杂对象改写 | §21.8 能力边界：Drawing/VML/chart/OLE/SDT/comments/footnotes/endnotes/复杂 fields **默认 preserve target 为有意设计**（closed ≠ 全量支持）；§21.3 三通道第三条=专用结构 serializer；§21.4 disposition 规则 | 边界已划定；OLE→图片已闭环 | preserve 路径的「内容/package invariant 证明未丢失」；新模板出现未覆盖语义→先进 inventory/证据矩阵再开新通道 | 第 11 项（增量） |
| 2 定位不稳定 | ADR-003 稳定 NodeSelector + §21.5「事务开始前冻结 paragraph selector，禁止 action 修改 outline/style 后重新分类导致目标漂移」 | **未实现**（writer 仍以 para_index 为主） | 实现 Stable Selector + 事务前冻结（静态快照，**禁动态重解析**） | **第 2 项（最优先）** |
| 3 契约漂移 | ADR-006：ActionRegistry 是 handler/verifier/schema/文档唯一真相源 | 已闭环（§21.7 实测 98 个 action，handler/verifier consistent） | 生成物补全（prompt 规则段/中文说明/verifier 映射自动生成）+ 契约回归测试 | 第 3 项（已过） |
| 4 领域链路分叉 | ADR-009 统一 Analyze→Lint→Plan→Apply→Validate；ADR-010 thesis 为迁移基准，Gov/Tech 后续迁入同一内核 | thesis 已迁（compile_format 统一终端）；其余域未迁 | gov/legal/bid/tech Policy Pack 迁入统一内核+统一交付门禁；旧 6-step 退役**待迁移完成后定** | 第 10-12 项 |
| 5 LLM 权限过大 | ADR-005（LLM 不直接规划全文低层索引和 twips）+ **ADR-012：apply_operations 降级为 Expert/Debug Mode** | **已闭环**（build_tools(expert_mode=True) 开关，默认关闭；SYSTEM_PROMPT 零引用） | 无（专家模式定位为调试兜底） | 第 5 项（已过） |
| 6 中间成功冒充最终成功 | ADR-014 Delivery Certificate + ADR-025（second lint + package/relationship gate + Word 打开/PDF/PNG 视觉）+ §21.6 六条证明门禁 | 引擎侧已闭环（res.validation.certificate 已存在；validation_level 透传 done） | 证书/验证缺口的用户可见展示（UI 收口） | 第 9 项（已过） |
| 7 缺少可解释性 | §22 Agent 化层：解释层=对话即界面（用户直接问→LLM 以诊断包为证据回答）；§22.3 诊断包 v3.2（explain 段 + engine_report）；§22.5 分期 P1 解释层→P2 建议层→P3 全自动闭环 | **P1/P2/P3 全部落地**；**P3 验收通过（2026-08-27 真机：触发②一次迭代收敛、failed=0、llm_calls=2、verify 0 错、status=ok——§22.6 里程碑达成）**；UI 会话由前端会话组件承接 | **§22.6 #9 真机验收（触发① compile 异常路）待自然场景验证** + UI 会话展示项 + task_events 粒度已完成 | 第 13-14 项 + §22.5 |
| 8 缺少格式资产 | ADR-015（用户修正只生成规则提案，确认后才发布新 FormatSpec 版本）+ ADR-016/017/018 + §19.5 分阶段（P0 目录化/元数据/版本戳；P1 copy 创作+用户层+溯源；P2 预览卡+修正 UI） | §19 A 批已实施（packs.py 资产发现/save_user_pack/pack_stamp/UI 徽标） | §19.5 P1/P2；**与 §22.5 P2 建议层耦合**（用户修正→对话确认→规则提案→发布——交互载体即建议层） | 第 15、17 项 |
| 9 宿主/Agent 边界模糊 | ADR-019 + §20（Registry/Ledger/Validator/Artifact Store 为宿主能力，Agent 仅持工具目录与 Prompt） | P0 已落地（api/llm_runtime.py + api/host/{artifacts,audit,runtime,components}；P2 capability seam + 配置系统 namespace 注册表） | 仅 §20.6 的 SSE 封装/请求生命周期抽出至 api/host.py（纯结构，SaaS 决策期再做） | 第 18 项（已过） |
| 10 任务事实源分散 | ADR-020：任务是事件流为唯一事实源（append-only），UI 统计与列表为可重建投影；§20.2 #6 生命周期锁（窗口期可换引擎，开始后锁死） | 仅 SSE 透传（stage/action/心跳），**未落库**；统计页聚合端点已备 | 事件写穿落库（host 审计记录 stage/action/heartbeat/tool_call/done）→ 统计页从事件流重放；**生命周期锁**（任务 start 快照 engine_mode） | 第 18 项 |

**评审结论（2026-08-25）**：

- **已闭环（不重复做）**：缺口 3（ADR-006 + §21.7）、缺口 5（ADR-012）、缺口 6（ADR-014/025 + §21.6）、缺口 9（ADR-019 + §20）、**缺口 1（2026-08-25 复核）**——delivery 层 2.5（complex_object_gate：脚注/尾注引用缺失=硬错误，修订/批注/书签=警告）+ 层 3（src/out content_hash 对比 + §10.1 授权例外）即 §21.6「preserve invariant 证明」落地。
- **实施中**：缺口 7（§22 解释层 P1 后端已落地）、缺口 8（§19 A 批已实施，P1/P2 随 UI + **§22.5 P2 建议层**——规则提案的交互载体即建议层，后端 diff→提案随其一并实施）。
- **进展（2026-08-25 落地）**：**缺口 2 已闭环**（11bd2a4：冻结泛化 §21.5 + AMBIGUOUS 门禁 §4.4 + 旧索引兼容层）；**缺口 10 已闭环**（88c42c4：task_events append-only 写穿 + 生命周期引擎快照 + /api/task-events 重放端点）；**缺口 8 后端种子已落地（8ad49dd）**——P2 建议层确定性核心（§22.1 归因 + ADR-015 提案生命周期 + 编译链 overrides 合并）；**缺口 8 对话流集成已落地（0f4d5a9，配合 UI 会话 faec929 对话区重构）**——无按钮流闭环（suggest_rule_proposal/confirm_rule_proposal 工具 + SYSTEM_PROMPT 第 16 条）；**§19.5 P1 后端已落地（ab9cabf）**——模板详情页规则清单（人话+溯源+用户层覆盖数，/api/templates/rules/）。
- **进展（2026-08-26 落地）**：**缺口 7 §22.5 P2 建议层后端闭环**——action 参数统一治理（89cf341：ACTION_PARAM_HINTS 57 条 + 空参拦截 missing_params + action_audit.py 3 秒全量审计工作流，用户「这样测会累死人」的正式解药）+ **真机缺陷系列修复**（9f6c6c8 run_agent_stream time/_t0/_ctx_trace 函数头初始化——LLM 路径 UnboundLocalError；fbe796b snippet 两侧归一化 + PROMPT 17 链路约束；a394c6c 罗马页码加粗 + clean_heading_text 目录条目防护（pStyle TOC* 只压空格禁拆 hyperlink/删 PAGEREF）；9eaf8a5 changed 信号（执行前后 document.xml hash 对比）——「已满足」场景一句话答复，不再绕圈）；**对话上下文扩容（f321d26）**——预算制全量携带（原 [-8:] 只留 8 条是「每次重新开始对话」根源）；**文档指针持久化（0ab9a2b/3da2fde/4634590/08b0c46）**——messages.file_path + 存量回填 + 会话恢复 + 双保险（重启后不丢文档，免重复上传）；**会话标题区分（427ea2c）**——「文档名/首句 · HH:mm」（同名会话不再混淆，8-26 用户实测点名）。
- **真正剩余**：仅缺口 4（第 12 项——gov/legal/bid/tech Policy Pack 迁入统一内核；**待领域模板素材**：取值铁律要求来自当前模板 OOXML，无素材不开链）+ §22.5 P3 全自动闭环（§22.5.1 边界已定稿，实施未开始——P3 边界见 §22.5.1，启动条件：P2 建议层真机稳定 + 对话流 UI 会话组件就绪）。§22.5 P2 建议层的剩余仅「前端会话组件展示项」（对话区重构/统计条展示细节由前端会话组件承接）。

**方向自检判据（防偏，必对照）**：

1. 凡方案引入**定稿未提的新机制名 / 新端点 / 新交互路径** = 偏差。2026-08-25 评审已纠正 4 例：①缺口 1 曾提「Rewriter 注册表」（应为：专用结构 serializer 通道 + §21.8 边界）；②缺口 2 曾提「语义键+锚点+每次执行前重解析 index 缓存」（应为：NodeSelector + 事务前**冻结**）；③缺口 5 曾提「精细路径 schema 语义化 + Intent Resolver」（应为：ADR-012 已降级）；④缺口 7 曾提「新增 /api/explain 反向查询端点」（应为：对话即界面，§2.2 非目标）。
2. 凡锚定 **ADR 编号 + §条款 + §17 顺序锚点** = 定稿方向本身。
3. 解释类方案必须同时遵守：**智能触发成本铁律**（§22.3/§9.4——正常产物零 LLM 调用，仅规则预检触发）+ **repro 规范化隐私契约**（§22.3——模板名/源稿名通用化 + 内容 hash，不可逆，无可识别信息）。
4. 复杂对象边界以 §21.8 为准；定位机制以 §21.5 为准（冻结，禁动态重解析）；取值一律走 ADR-021 TSD（当前模板 OOXML，禁学校/期刊常量）。
5. 任何开发任务若绕过 §17 第 0 项（inventory）与后续 9 项直接堆领域 action，视为偏离 3.2 架构（§17 明示）。

---

## 2. 目标、非目标与架构铁律

### 2.1 目标

1. 任意复杂 DOCX 可被解析为稳定、可寻址的 Document IR。
2. 任意规范模板可编译为有来源、有版本的 FormatSpec。
3. 所有格式差异可被 Linter 结构化报告。
4. 所有自动修改先生成确定性 RepairPlan。
5. 每个 Action 有类型、风险、前置条件、后置验证和回滚语义。
6. 结构修改后不依赖脆弱索引。
7. 最终交付必须通过真实 Word 或受控 fallback 验证。
8. 所有领域工具共享同一个内核。
9. 全链路本地可运行，文档内容不出电脑。
10. 用户修正可转化为可审计的规则提案。

### 2.2 非目标

- 不把 早睡 (EarlyZ) 做成另一个 Word 编辑器；
- 不以内容生成、润色、翻译、合同风险分析作为排版内核目标；
- 不让 LLM 直接操作 OOXML；
- 不让 LLM 在全文任务中手工生成数百个段落索引；
- 不以 LibreOffice 能打开作为 Word 兼容性证明；
- 不把截图视觉模型作为唯一判断来源；
- 不在 3.2 核心阶段追求覆盖 Word 的每一个冷门功能；
- 不在运行时擅自融合上传模板、规范 DOCX 与内置模板。
- **不引入第二个执行 runtime。**dsh（TS）与 codex-rs（Rust）只作为架构模式参照（循环模型/授权模型/记忆管理），源码不进入 早睡 (EarlyZ) 进程；早睡 (EarlyZ) Agent 化层为原生 Python，与引擎同 runtime。
- **不把对话包装成按钮流。**「解释问题」「规范纠正」等按钮化入口不属于 3.2 目标形态——对话即界面，意图即入口（见第 16 章）。

### 2.3 架构铁律

1. **不改内容。**核心排版链只改格式和结构元数据；任何内容变化必须由明确的非排版工具承担。
2. **运行时规范源互斥。**一次任务只能选择上传模板、规范 DOCX、内置 FormatSpec 之一作为权威输入；不得静默融合。
3. **差异驱动。**没有差异就不生成 Action。
4. **稳定定位。**全文排版禁止以裸 `para_index` 作为唯一定位依据。
5. **确定性规划。**LLM 负责意图和语义（贯穿智能层/建议层/解释层）；Planner 负责产生 Action；**OOXML 写入永远由确定性引擎完成**——LLM 只做归因、方案选择、证据链解释，永不直接改 XML。
6. **事务执行。**硬错误发生时自动回滚，不交付半成品。
7. **Action 必须可验证。**无 verifier 的 mutation 不得注册。
8. **Word-first 验收。**Windows 有 Word 时以 Word 为最终渲染权威；LibreOffice 仅作为 fallback。
9. **视觉验证是末端证据。**结构检查与视觉检查必须同时存在。
10. **幂等。**同一文档对同一 FormatSpec 第二次执行应产生零有效变更。
11. **可解释。**每条规则、诊断和 Action 都能说明来源与原因。
12. **版本化。**Document IR、FormatSpec、ActionSpec、RepairPlan 均带 schema version。
13. **Inventory first。**任何新属性、part 或 relationship 先进入全包路径矩阵，再增加 writer。
14. **No silent drop。**每条路径必须有 IR/spec/planner/writer/verifier/render owner 与 disposition/reason；空 owner、空 decision、默认 fall-through 均为硬失败。
15. **Relationship boundary。**package-local ID、relationship、对象身份和编辑历史不得塞入普通 formatting extras；必须 preserve、regenerate/remap 或 intentionally ignore。
16. **反馈闭环。**引擎缺陷（engine_bug）必须写入诊断包 v3.2 的 `engine_report`（根因+证据+复现+疑似模块+版本），形成「用户→LLM 分析→开发定位→修复推送→重排验证」闭环；低置信度判定必须标注「待人工确认」。

---

## 3. 总体架构

```text
┌────────────────────────────────────────────────────────────────────┐
│                      早睡 (EarlyZ) Desktop / CLI                         │
│  上传、模板选择、格式体检、修复预览、下载、历史、批量任务          │
└──────────────────────────────┬─────────────────────────────────────┘
                               │
┌──────────────────────────────▼─────────────────────────────────────┐
│                        Agent Orchestrator                          │
│  识别意图、选择领域 Policy Pack、调用高层工具；不直接写 OOXML      │
└──────────────────────────────┬─────────────────────────────────────┘
                               │
┌──────────────────────────────▼─────────────────────────────────────┐
│                     Format Compiler Core                          │
│                                                                    │
│  Package Reader → Document Analyzer → Document IR                  │
│  Spec Compiler  → FormatSpec                                       │
│  Format Linter  → Violations                                       │
│  Repair Planner → RepairPlan                                       │
│  Action Registry → Typed Actions                                   │
│  Transaction Writer → Action Verifiers                             │
└──────────────────────────────┬─────────────────────────────────────┘
                               │
┌──────────────────────────────▼─────────────────────────────────────┐
│                     Rendering & Validation                        │
│  Static OOXML Gate → Word Renderer → PDF/Page Map → Visual Gate    │
│  → Delivery Certificate                                             │
└──────────────────────────────┬─────────────────────────────────────┘
                               │
┌──────────────────────────────▼─────────────────────────────────────┐
│                   Artifact Store / Rule Store                     │
│  原始文档、工作副本、备份、RepairPlan、FormatSpec、验收报告         │
└────────────────────────────────────────────────────────────────────┘
```

### 3.1 编辑路径与验证路径边界

- **编辑路径：**纯 Python OOXML，禁止依赖 Word 进程。
- **验证路径：**Windows 优先 Word COM；无 Word 环境 fallback LibreOffice，并在报告中标注验证等级。
- COM 只用于本地渲染与验收，不作为格式修改后端。

---

## 4. Document IR 对象模型

### 4.1 设计目标

Document IR 是目标 DOCX 的只读语义模型，解决以下问题：

- Agent 看不见复杂 Word 对象；
- Action 依赖脆弱索引；
- 格式继承无法解释；
- 分析器与 Writer 对“同一对象”没有统一身份；
- 渲染后的物理页无法回映到 OOXML 对象。

### 4.2 基础对象 `DocumentNode`

```python
DocumentNode:
    node_id: str                 # 稳定 ID，不等于数组索引
    node_type: str               # paragraph/table/figure/field/...
    part_name: str               # word/document.xml 等
    structural_path: str         # OOXML 结构路径
    semantic_role: str | None    # chapter_title/body/caption/...
    text_hash: str | None        # 规范化文本 hash
    content_hash: str | None     # 对象内容 hash
    parent_id: str | None
    children_ids: list[str]
    source_span: SourceSpan
    direct_format: FormatProperties
    resolved_format: ResolvedFormat
    provenance: list[FormatProvenance]
    diagnostics: list[Diagnostic]
    capabilities: set[str]
```

### 4.3 稳定 `node_id`

`node_id` 由下列信息组合生成，不使用裸索引：

```text
part_name
+ node_type
+ semantic_role
+ normalized text hash / object relationship hash
+ parent identity
+ local structural fingerprint
```

结构修改后重新分析时，通过以下顺序恢复身份：

1. 精确 `node_id`；
2. relationship/media/bookmark/field 等固有 ID；
3. text/content hash；
4. parent + sibling fingerprint；
5. semantic role + occurrence；
6. 明确失败，不静默落到错误对象。

### 4.4 `NodeSelector`

所有新 Action 使用统一选择器：

```json
{
  "node_id": "paragraph:7f31...",
  "node_type": "paragraph",
  "semantic_role": "chapter_title",
  "text_hash": "c89e...",
  "section_id": "section:8",
  "occurrence": 0,
  "fallback": {
    "normalized_text": "第1章绪论",
    "near_node_id": "paragraph:ab12...",
    "max_distance": 10
  }
}
```

规则：

- `node_id` 优先；
- fallback 必须验证对象类型、文本和上下文；
- 多个候选时停止并报告 `AMBIGUOUS_SELECTOR`；
- 全文任务不得由 LLM 直接提供裸索引；
- 兼容层可继续接受旧索引，但必须立即解析成 NodeSelector。

### 4.5 Document IR 聚合对象

```python
DocumentIR:
    schema_version: str
    document_id: str
    package: PackageHealth
    metadata: DocumentMetadata
    settings: DocumentSettings
    theme: ThemeModel
    font_table: FontTableModel
    styles: StyleGraph
    numbering: NumberingModel
    sections: list[SectionNode]
    blocks: list[BlockNode]
    fields: list[FieldNode]
    bookmarks: list[BookmarkNode]
    hyperlinks: list[HyperlinkNode]
    notes: NotesModel
    revisions: RevisionModel
    content_controls: list[ContentControlNode]
    render_map: RenderMap | None
```

### 4.6 关键节点类型

| 节点 | 必须建模的属性 |
|---|---|
| `SectionNode` | sectPr、break type、page setup、columns、页码体系、header/footer variants、物理起始页 |
| `HeaderFooterSet` | first/even/default、rId、linkToPrevious、复杂内容 hash、PAGE/STYLEREF 等字段 |
| `ParagraphNode` | pStyle、outline、resolved format、tabs、borders、shading、keep、pageBreak、list binding |
| `RunNode` | 文字范围、语言、rStyle、字体、字号、粗斜体、域成员、revision 状态 |
| `StyleNode` | type、basedOn、next、link、pPr、rPr、tblPr、继承图 |
| `ListDefinitionNode` | abstractNum、numId、levels、restart、indent、lvlText、style link |
| `TableNode` | grid、width、layout、alignment、rows、merges、page overflow、caption |
| `RowNode` | header repeat、height、cantSplit |
| `CellNode` | span、vMerge、width、margins、borders、shading、vAlign、textDirection |
| `FigureNode` | image/shape/OLE、media rel、extent、crop、wrap、anchor、caption、alt text、bbox |
| `ShapeNode` | DrawingML/VML/SmartArt/TextBox、position、wrap、fill、stroke、text content |
| `FieldNode` | field type、instruction、result、begin/separate/end 完整性、targets |
| `CaptionNode` | type、SEQ、chapter number、label、cross-reference |
| `FootnoteNode` / `EndnoteNode` | numbering、separator、paragraph styles、reference mapping |
| `EquationNode` | OMML、alignment、number label、cross-reference、keep relation |
| `RevisionNode` | insert/delete/move/format change、author、date、scope |
| `CommentNode` | range、author、content、resolved state |
| `ContentControlNode` | SDT type、tag、alias、lock、binding、contained blocks |
| `RenderPageNode` | physical page、logical number、size、text blocks、image bbox、object node mapping |

### 4.7 格式级联模型

每个可格式化对象必须保存：

```text
Direct Formatting
→ Character / Paragraph Style
→ basedOn Style Chain
→ Numbering Level
→ Table Style Conditional Formatting
→ docDefaults
→ Theme Fonts / Theme Colors
→ Document Grid / Compatibility Settings
→ Resolved Effective Formatting
```

`explain_format` 必须能返回每个最终属性的生效来源。

---

## 5. FormatSpec 模型

### 5.1 定义

FormatSpec 是版本化、可审计的排版规范，不等于一组硬编码值。

```python
FormatSpec:
    schema_version: str
    spec_id: str
    name: str
    domain: str
    source_type: str
    source_artifact_id: str | None
    rules: list[FormatRule]
    invariants: list[Invariant]
    rendering_policy: RenderingPolicy
    delivery_policy: DeliveryPolicy
    provenance: list[SpecProvenance]
```

### 5.2 `FormatRule`

```python
FormatRule:
    rule_id: str
    selector: SemanticSelector
    expected: FormatProperties
    severity: error | warning | info
    auto_fix: bool
    fix_strategy: str
    risk_ceiling: R1 | R2 | R3
    provenance: SpecProvenance
    confidence: float
```

### 5.3 规范来源

运行时一次任务只允许一个权威源：

```text
uploaded_template_docx
specification_docx
built_in_format_spec
```

禁止静默合并。模板编制阶段可以离线对比多个来源，但必须输出冲突报告，由用户确认后生成一个新的、独立版本 FormatSpec。

> **Rev 1.1 补充：** FormatSpec 的资产化形态为 Template Pack（目录 bundle），详见 §19；`built_in_format_spec` 与用户模板统一通过 Template Pack 管理，规范源互斥铁律不变。

### 5.4 规则来源优先级

仅用于模板编制阶段：

```text
用户明确确认
> 正式文字规范
> 规范模板 OOXML
> 模板示例段落
> 推断值
```

所有非直接来源必须带 `confidence`，不能把推断写成事实。

---

## 6. ActionSpec 与 Action 分级

### 6.1 Action 定义边界

Action 必须满足：

1. 单一确定性修改；
2. 参数可用 JSON Schema 描述；
3. 声明可修改的 OOXML parts；
4. 有前置条件；
5. 有 verifier；
6. 可判定幂等；
7. 有风险等级；
8. 能写入事务 journal；
9. 不承担分析、渲染或用户交互；
10. 不直接调用 LLM。

### 6.2 `ActionSpec`

```python
ActionSpec:
    name: str
    version: int
    category: str
    scope: str
    risk: R1 | R2 | R3
    exposed_to_agent: bool
    idempotent: bool
    selector_schema: dict | None
    params_schema: dict
    preconditions: list[str]
    mutates_parts: list[str]
    invariants: list[str]
    verifier: str
    rollback_strategy: str
    deprecated_by: str | None
```

ActionRegistry 是唯一真相源，自动生成：

- Writer dispatcher；
- Fixer 注册完整性检查；
- Agent JSON Schema；
- Action 文档；
- API 参数校验；
- 风险提示；
- 单元测试模板。

### 6.3 运行风险等级

| 风险 | 定义 | 执行政策 |
|---|---|---|
| `R0` | 只读分析，不修改文档 | 可自动执行；严格说属于工具，不属于 Writer Action |
| `R1` | 安全格式变更，不改变结构和内容 | 可由已确认 RepairPlan 自动执行 |
| `R2` | 结构变更，可能引起分页或引用变化 | 必须事务、预览、完整验证 |
| `R3` | 破坏性或不可逆语义变更 | 必须用户明确授权，默认禁用 |

### 6.4 当前 41 个 Action 的风险归类（2026-08-25 快照；当前 140 个，见 §25.1）

#### R1：安全格式类

```text
set_style
set_body_font_ascii
set_paragraph_alignment
set_paragraph_spacing
format_paragraph
set_code_block_style
set_header_font
set_page_margins
set_tbl_font
set_tbl_header_font
set_tbl_body_font
set_tbl_borders
set_tbl_cell_valign
set_tbl_col_widths
set_tbl_header_repeat
protect_image_para
ensure_toc_tabs
```

#### R2：结构与分页类

```text
add_footer_reference
add_page_number
clear_section_footers
clear_section_headers
create_section_headers
insert_red_header
insert_section_break
insert_toc
normalize_image_paragraphs
normalize_list_numbering
normalize_tbl_grid
remove_extra_sectpr
set_header_text
set_page_number_type
set_sectpr_type
set_toc_entry_styles
set_tr_cant_split
set_images_inline
```

#### R3：潜在破坏性/内容表示变化

```text
clean_heading_text
convert_ole_to_image
extract_textbox_captions
split_merged_cells
strip_style_numbering
normalize_cjk_spacing
```

说明：

- `split_merged_cells` 当前只检测、不拆分，应在 3.2 重命名为 `inspect_merged_cells` 并移出 mutation Action；
- `normalize_cjk_spacing` 会改变文字空格，虽然意图是格式净化，但违反“内容绝对不变”的默认边界，必须 R3；
- `clean_heading_text` 会移除域、超链接或空格结构，必须有文本不变量和明确规则来源；
- OLE 扁平化必须保留原始对象备份并做视觉等价验证。

### 6.5 实现优先级与风险等级分离

- `P0/P1/P2` 表示开发顺序；
- `R0/R1/R2/R3` 表示运行危险程度；
- 一个 P0 Action 也可能是 R2；
- Planner 同时检查优先级完成度和运行风险政策。

---

## 7. 新 Action 定稿清单

### 7.1 P0：编译器内核与高频格式能力

#### 样式与直接格式

| Action | 风险 | 目的 |
|---|---:|---|
| `create_or_update_style` | R1 | 创建或完整更新 paragraph/character/table style |
| `clone_style_from_spec` | R2 | 完整复制 basedOn/next/link/pPr/rPr/tblPr |
| `clear_direct_formatting` | R1 | 按属性清除直接格式，让样式重新生效 |
| `map_style` | R2 | 将目标样式引用映射到规范样式 |
| `set_doc_defaults` | R2 | 设置 docDefaults 与默认中西文字体 |
| `set_run_format` | R1 | 对稳定文本范围设置 run 级格式 |

#### 段落与列表

| Action | 风险 | 目的 |
|---|---:|---|
| `set_paragraph_layout` | R1 | 统一 jc/ind/spacing/keep/widow/grid/pageBreak |
| `set_paragraph_tabs` | R1 | 设置 tabs、位置和 leader |
| `set_paragraph_border_shading` | R1 | 设置段落边框与底纹 |
| `define_multilevel_list` | R2 | 定义多级编号模板 |
| `apply_list_numbering` | R2 | 按语义节点绑定 list/level |
| `restart_list_numbering` | R2 | 连续/重启/指定起始值 |
| `freeze_numbering_as_text` | R3 | 自动编号转普通文本，需明确授权 |

#### Section 与页眉页脚

| Action | 风险 | 目的 |
|---|---:|---|
| `set_section_page_setup` | R2 | 纸张、方向、边距、装订线、镜像、分栏、垂直对齐 |
| `configure_header_footer_variants` | R2 | first/even/default/linkToPrevious 统一配置 |
| `clone_header_footer_from_spec` | R2 | 完整复制图片、表格、域、边框和布局 |
| `set_page_border` | R2 | 页面边框 |
| `configure_page_numbering` | R2 | 页码格式、起始值、章节号、位置 |

#### 包完整性

| Action | 风险 | 目的 |
|---|---:|---|
| `repair_package_invariants` | R2 | 修复关系、ContentType、元素顺序、重复 ID、字段完整性 |
| `normalize_ooxml_order` | R2 | 按 Word 严格 schema 规范子元素顺序 |

### 7.2 P1：复杂 Word 对象

#### 表格

```text
set_table_layout
fit_table_to_page
set_row_layout
set_cell_format
merge_cells
split_cells
clone_table_format_from_spec
normalize_table_caption_block
```

其中 `merge_cells`、`split_cells` 为 R3；其余主要为 R1/R2。

#### 图片、形状与文本框

```text
normalize_figure_block
fit_media_to_page
set_image_wrap_position
normalize_textbox
normalize_shape
flatten_unsupported_object
set_alt_text
clone_media_layout_from_spec
```

#### 域、目录与交叉引用

```text
repair_fields
configure_caption_numbering
build_or_repair_toc
build_list_of_figures
build_list_of_tables
repair_cross_references
repair_bookmarks
normalize_hyperlinks
```

### 7.3 P2：专业与企业能力

```text
set_footnote_style
set_endnote_style
set_note_numbering
set_note_separator
normalize_equation_layout
configure_equation_numbering
inspect_revisions        # R0 工具能力
accept_revisions         # R3
reject_revisions         # R3
remove_comments          # R3
preserve_revisions       # R2 策略
set_document_protection  # R3
remove_personal_metadata # R3
normalize_content_control
set_accessibility_metadata
```

---

## 8. 工具契约

### 8.1 工具与 Action 的边界

- **工具：**跨分析、规划、渲染、事务、批量或用户决策的工作流；
- **Action：**单一确定性 OOXML mutation；
- **领域工具：**选择 Policy Pack 和 FormatSpec，不复制底层实现。

`apply_operations` 保留为 Expert/Debug 模式，不再作为全文排版主入口。

### 8.2 核心工具调用链

```text
analyze_document
→ compile_format_spec
→ lint_format
→ plan_format_repairs
→ render_diff_preview（R2/R3 或用户要求时）
→ apply_format_plan
→ validate_delivery
```

### 8.3 `analyze_document`

**用途：**构建 Document IR，不修改文件。

```json
{
  "input_path": "...docx",
  "mode": "full|quick|targeted",
  "render": "none|word|fallback",
  "targets": []
}
```

输出：

```json
{
  "document_id": "doc:...",
  "ir_version": "3.2",
  "artifact_path": "...document-ir.json",
  "summary": {},
  "diagnostics": [],
  "capabilities": []
}
```

禁止把完整 500 页 IR 直接塞进 LLM 上下文；LLM 只接收摘要和可分页查询句柄。

### 8.4 `compile_format_spec`

**用途：**从一个权威规范源编译 FormatSpec。

```json
{
  "source_type": "uploaded_template_docx|specification_docx|built_in_spec",
  "source_path_or_id": "...",
  "domain": "thesis|gov|legal|bid|general",
  "strict": true
}
```

输出：

```json
{
  "spec_id": "spec:...",
  "spec_version": 1,
  "artifact_path": "...format-spec.json",
  "rule_count": 0,
  "conflicts": [],
  "unresolved": [],
  "provenance_summary": {}
}
```

有 unresolved hard conflict 时，不允许进入自动全文修复。

### 8.5 `lint_format`

**用途：**比较 Document IR 与 FormatSpec，不修改文档。

```json
{
  "document_id": "doc:...",
  "spec_id": "spec:...",
  "scope": "full|selection",
  "severity_floor": "info|warning|error"
}
```

每条 `Violation`：

```json
{
  "violation_id": "v:...",
  "rule_id": "rule:...",
  "node_id": "paragraph:...",
  "page": 17,
  "expected": {},
  "actual": {},
  "source": "模板第42段 OOXML",
  "severity": "error",
  "auto_fixable": true,
  "risk": "R1"
}
```

### 8.6 `explain_format`

**用途：**解释某对象的最终格式为什么生效。

```json
{
  "document_id": "doc:...",
  "node_id": "paragraph:...",
  "properties": ["font", "size", "line_spacing", "indent"]
}
```

输出 direct/style/basedOn/numbering/default/theme/grid 的完整级联链，并指出覆盖来源。

> **Agent 化职责（解释层）**：`explain_format` 的引擎输出为事实级联链；由 LLM 在该事实集之上撰写自然语言解释（「为什么生效/哪个取值覆盖了谁」），形成对话区可读回答。LLM 只解释事实，不修改任何取值（铁律 5）。

### 8.7 `plan_format_repairs`

**用途：**把 violations 编译为确定性 RepairPlan。

```json
{
  "document_id": "doc:...",
  "spec_id": "spec:...",
  "violation_ids": ["v:..."],
  "policy": {
    "max_risk": "R2",
    "preserve_content": true,
    "require_preview_for": ["R2", "R3"]
  }
}
```

输出：

```json
{
  "plan_id": "plan:...",
  "schema_version": "3.2",
  "actions": [],
  "safe_count": 0,
  "structural_count": 0,
  "destructive_count": 0,
  "affected_nodes": [],
  "affected_parts": [],
  "affected_pages_estimate": [],
  "preconditions": [],
  "invariants": []
}
```

### 8.8 `render_diff_preview`

**用途：**生成修改前后关键页和视觉差异，不负责修改策略。

输出：

```text
before PDF
candidate PDF
changed page list
page-count delta
pixel/text/layout heatmap
objects affected
```

R3 默认必须预览；R2 根据策略决定；R1 可跳过预览但仍需最终验证。

### 8.9 `apply_format_plan`

**用途：**原子执行 RepairPlan。

```json
{
  "plan_id": "plan:...",
  "transaction": "atomic",
  "backup": true,
  "verify_each_action": true
}
```

输出：

```json
{
  "transaction_id": "tx:...",
  "status": "applied|rolled_back|failed",
  "output_path": "...candidate.docx",
  "journal_path": "...journal.json",
  "action_results": [],
  "hard_error_count": 0
}
```

任一 Action hard failure：停止、回滚、保留失败 journal，禁止把 candidate 当作最终产物。

### 8.10 `validate_delivery`

**用途：**最终交付门禁。

```json
{
  "input_path": "...candidate.docx",
  "source_path": "...original.docx",
  "spec_id": "spec:...",
  "renderer": "word_preferred",
  "profile": "thesis_print|electronic|gov|legal|bid|general"
}
```

验证层：

1. ZIP/package 静态完整性；
2. OOXML schema/invariant；
3. 内容保持；
4. 语义规则；
5. Word 可打开与实际分页；
6. PDF bbox/overflow；
7. PNG 关键页视觉门禁；
8. 幂等性抽检。

输出：最终交付物、验收 JSON、用户可读报告、验证等级。

### 8.11 `learn_format_correction`

**用途：**从用户手工修正的前后文档中提取格式差异，只生成规则提案，不自动改正式 FormatSpec。

必须满足：

- 文本内容一致；
- 差异仅限格式；
- 每条规则有证据；
- 用户确认后创建 FormatSpec 新版本；
- 不覆盖旧版本。

### 8.12 `batch_format`

**用途：**批量统一企业/律所/标书文档。

- 每份文档独立事务；
- 共享不可变 FormatSpec；
- 一份失败不污染其他文档；
- 输出批量一致性报告；
- 不让 LLM 逐份长循环。

---

## 9. 领域工具与内核关系

### 9.1 领域工具只提供 Policy Pack

```text
ThesisPolicy
GovPolicy
LegalFormatPolicy
BidPolicy
TechReportPolicy
GeneralRepairPolicy
```

Policy Pack 定义：

- 默认语义角色；
- 必需规则集合；
- lint severity；
- 允许的最高自动修复风险；
- 打印/电子版交付策略；
- 关键页视觉门禁；
- 禁止变更项。

### 9.2 当前工具迁移决策

| 当前工具 | 3.2 决策 |
|---|---|
| `thesis` | 第一批迁入 Format Compiler Core，作为基准实现 |
| `gov_doc` | 去除硬编码，改为 GovPolicy + FormatSpec |
| `tech_doc` | 去除独立旧 Steps，改为 TechReportPolicy |
| `contract` | 内容审查保留为外围插件；新增 `LegalFormatPolicy` 负责纯排版 |
| `translate` | 保留为非排版外围插件，不进入 Format Compiler Core |
| `scan_form_*` | 保持独立垂直工作流，共享 Package/Validation 能力 |

### 9.3 Agent 可见工具控制

Agent 默认只看见高层工具，不直接看 60+ Action。ActionRegistry 仅向 Expert Mode 暴露安全子集。

### 9.4 Agent 循环与授权模型（2026-08-23，参照 dsh 与 codex-rs）

**循环模型（turn/step，参照 dsh `agent-loop`）：**

```text
用户输入 (wake)
  → Turn 开始（任务生命周期绑定状态机 §10）
  → Step×N（每步=一个高层工具调用 / 一个 LLM 决策点）
     · 智能层：解释当前阶段状态，决定下一步（规则优先，LLM 兜底/仲裁）
     · 执行：引擎动作（analyze/compile/lint/apply/validate）
  → TurnEnd（阶段边界：编译完成/验证通过/异常转入建议层）
```

- 维护动作（会话压缩/记忆）与主循环解耦（dsh `maintenance` 模式），不阻塞对话；
- 任务锁与 Turn 活跃锁同构（codex `thread.active_turn` 语义）：一个会话同时只执行一个 Turn。

**授权模型（PreToolUse，2026-08-25 用户拍板：**用户明确指令即授权，取消二次确认**）：**

- 用户明确修正指令（如「第1章与绪论之间应为一个空格」「目录页码应加粗」）= 授权确认——建议层/循环内的 R1/R2/R3 动作**随指令直接执行**（§10.1 内容变化授权由用户指令表达；§6.3 R3 的「用户明确授权」由用户指令满足）；
- **授权粒度按风险等级与指令提及度联动**：R1 直通；R2/R3 仅当**用户指令明确提及**时执行——未被提及的变更型动作不执行（LLM 禁加戏——提示约束+白名单），改为在结果报告中告知用户可选动作；
- 真机实证（2026-08-25 23:31-23:33）：连续三次「确认」仍失败（clean_heading_text KeyError），确认环节反复打断且徒增轮数——用户拍板取消；
- 取消/中断：任意时刻可中止（dsh `AbortController` 模式），中止后立即释放任务锁（用户拍板 2026-08-25：「中断即释放，不等 TTL」）。

**智能触发（成本铁律）：**正常排版直通引擎（零 LLM 延迟）；智能层/建议层在「解释请求/异常/差异/精细排版意图」时激活；不因 LLM 在场而改变确定性输出。

---

## 10. Pipeline 状态机与事务

```text
UPLOADED
  → ANALYZED
  → SPEC_READY
  → LINTED
  → PLANNED
  → PREVIEWED（可选/按风险强制）
  → APPLYING
  → APPLIED
  → VALIDATING
  → VALIDATED
  → DELIVERED
```

失败状态：

```text
ANALYSIS_FAILED
SPEC_CONFLICT
PLAN_REJECTED
ACTION_FAILED
ROLLED_BACK
VALIDATION_FAILED
```

规则：

- `APPLIED` 之后全文任务不得重新进入 LLM 多轮 `apply_operations`；
- 任何追加修改都必须重新 Analyze→Lint→Plan；
- 工作副本与最终产物分离；
- Final Validator 通过前不得标记完成；
- Journal 记录 action 前后对象 hash、parts hash 和 verifier 结果。

### 10.1 内容保持不变量

默认必须保持：

```text
规范化正文文本 hash
表格单元格文本 hash
图片/媒体内容 hash
超链接目标
书签目标
批注/修订状态（除非明确 action）
脚注/尾注内容
公式内容
```

允许的例外必须由 ActionSpec 声明并由用户授权。

---

## 11. 验证体系

### 11.1 四层门禁

| 层 | 验证内容 |
|---|---|
| Static Package Gate | ZIP、ContentTypes、relationships、重复 entry、缺失 part |
| OOXML Invariant Gate | 子元素顺序、ID 唯一、字段完整、section/header/footer 引用 |
| Semantic Format Gate | FormatSpec 规则、内容保持、列表/目录/图题关系 |
| Render Gate | Word 打开、分页、bbox、空白页、视觉截图 |

### 11.2 验证等级

```text
LEVEL_A_WORD_VERIFIED
LEVEL_B_FALLBACK_RENDERED
LEVEL_C_STATIC_ONLY
FAILED
```

只有 `LEVEL_A_WORD_VERIFIED` 才能声明“已通过真实 Word 验收”。

### 11.3 Delivery Certificate

每份最终文档生成：

- 原始文件 hash；
- 输出文件 hash；
- FormatSpec ID/version；
- RepairPlan ID；
- Action 数量及风险分布；
- 内容保持结果；
- Word 页数与 section 数；
- 图片/表格/字段计数；
- 视觉越界结果；
- hard errors / warnings；
- 验证等级。

---

## 12. 三阶段实施计划

## Phase 1：Format Compiler Kernel

### 目标

建立统一 IR、规范、Action 契约、差异检查、事务执行和最终验收；先迁移论文链路，不扩新领域。

### 工作包

1. 创建 `Document IR 3.2` schema 与稳定 NodeSelector；
2. 实现全量 Analyzer，覆盖 section/style/list/table/figure/field/package；
3. 创建 ActionRegistry 与 ActionSpec；
4. 将当时 41 个 Action 纳入注册表，自动校验 handler/verifier/schema（当前 140 个）；
5. 创建 FormatSpec schema 与三个互斥 compiler adapter；
6. 实现 Format Linter 与 Violation 模型；
7. 实现 RepairPlan 与确定性 Planner；
8. 实现原子 Transaction Writer 与 journal；
9. 将论文 Pipeline 迁到 Analyze→Lint→Plan→Apply；
10. 将现有 print validator 通用化为 Delivery Validator；
11. 保留旧 action 名兼容适配层；
12. 更新 API/Agent，只向 LLM 暴露高层工具。

### Phase 1 验收指标

- 当前 41 Action 全部注册，handler/verifier/schema 差集为 0；
- Agent 工具描述完全由 registry/schema 生成；
- 全文论文任务不再由 LLM 提供裸段落/节索引；
- 同一文档同一 FormatSpec 第二次运行有效 Action 数为 0；
- 非授权内容 hash 变化为 0；
- T12 真实论文基线保持：Word 可开、72 页、18 节、53 drawing、0 object、0 duplicate docPr、0 bbox overflow；
- 所有 hard error 都能阻断交付；
- 回滚测试通过率 100%；
- 现有主测试基线不回退。

### 建议新增路径

```text
earlyz/ir/models.py
earlyz/ir/analyzer.py
earlyz/ir/selectors.py
earlyz/ir/format_cascade.py
earlyz/spec/models.py
earlyz/spec/compilers.py
earlyz/actions/registry.py
earlyz/actions/spec.py
earlyz/lint/engine.py
earlyz/lint/diagnostics.py
earlyz/planner/models.py
earlyz/planner/planner.py
earlyz/transaction/executor.py
earlyz/validation/delivery.py
earlyz/validation/renderers.py
```

## Phase 2：疑难 Word 对象覆盖

### 目标

补齐高价值复杂排版对象，迁移公文和技术报告，形成论文/合同排版/标书/通用修复共同内核。

### 工作包顺序

1. 样式创建、克隆、映射、直接格式清理；
2. 多级列表定义、应用、连续与重启；
3. 完整 section/page/header/footer 变体；
4. 表格几何、宽度自适应、单元格格式和安全合并；
5. 图片、文本框、VML/DrawingML/SmartArt 兼容；
6. 字段、TOC、图表目录、书签、交叉引用；
7. 脚注、尾注；
8. OMML 公式及编号；
9. 修订、批注、内容控件与文档保护；
10. OOXML package repair；
11. GovPolicy、LegalFormatPolicy、BidPolicy、TechReportPolicy；
12. 建立真实异常文档基准库。

### Phase 2 验收指标

- 至少 100 份真实异常 DOCX；
- 覆盖论文、公文、合同排版、标书、技术报告五类；
- 所有样本 Word 打开成功；
- 非授权文本、图片和表格内容丢失为 0；
- 图片/表格页面越界为 0；
- Critical 格式缺陷检测准确率目标 ≥95%；
- R1 自动修复成功率目标 ≥95%；
- R2 自动修复成功率目标 ≥90%，且全部经过预览/验证；
- 500 页文档不因上下文长度要求 LLM 逐段处理；
- 每个失败样本能给出结构化原因，而不是静默失败。

## Phase 3：产品护城河与规模化

### 目标

将内核能力转化为用户可感知、企业可购买、长期可积累的产品能力。

### 工作包

1. Word 格式体检报告；
2. `explain_format` 格式继承调试器；
3. 修改前后视觉 Diff；
4. `learn_format_correction` 规则提案与版本管理；
5. 批量文档统一格式；
6. 学校/律所/企业私有 FormatSpec Pack；
7. 标书废标风险 Preflight；
8. 企业离线部署、审计日志与权限；
9. 公共基准测试与前后对比案例；
10. CLI/Open Core 能力分层。

### Phase 3 验收指标

- 批量 100 份文档独立事务执行，一份失败不影响其他任务；
- 同一 FormatSpec 下同类对象格式方差为 0；
- 用户可定位任一对象并看到格式级联解释；
- 用户修正文档可产生规则提案，未经确认不自动写入正式 Spec；
- 所有 Spec 版本可追溯、可回滚、可比较；
- 交付报告能明确区分已验证、warning 和未验证项；
- 本地模式下文档内容不上传云端。

---

## 13. 迁移策略

### 13.1 不采用 Big Bang

1. 先建立新 schema 和 registry；
2. 给当前 Writer/Fixer 加 adapter；
3. 当前 41 Action 保持可运行；
4. 先迁论文；
5. 新旧链路对同一真实文档做差分；
6. 新链路达到同等或更高验收后，旧链路只读冻结；
7. 再迁公文和技术文档；
8. 最后删除重复 Steps。

### 13.2 兼容策略

- `para_index` 等旧参数暂时支持，但进入 Writer 前解析为 NodeSelector；
- `split_merged_cells` 先 deprecate，再替换为 `inspect_merged_cells`；
- `apply_operations` 保留 Expert Mode；
- `format_document` 保持对前端兼容，内部改为新工具链；
- `enforce_odd_pages` 下沉为 DeliveryPolicy/finalizer，不再作为 LLM 自由调用的独立后处理；
- 旧备份文件仍可恢复；新 journal 与旧历史并存一个迁移周期。

---

## 14. 非功能要求

### 14.1 性能

- 分析器按 OOXML part 增量缓存；
- Writer 保持一次读入、一次写盘；
- 大 IR 存 artifact，只向 LLM 返回摘要；
- 500 页文档不逐段调用 LLM；
- Batch 任务限制并发，避免 Word Renderer 争用。

### 14.2 安全

- 路径必须在允许的工作区/数据目录内；
- 禁止 Action 访问未声明 parts；
- R3 Action 必须明确授权；
- 备份和 journal 不记录 API Key；
- 本地模式不上传文档内容；
- 输出下载前验证 MIME、ZIP 和扩展名一致；
- 外部 renderer 进程必须有超时、清理和句柄关闭。

### 14.3 可观测性

每个阶段记录：

```text
trace_id
job_id
document_id
spec_id
plan_id
transaction_id
action_id
validator_stage
artifact_path
elapsed_ms
```

用户界面只显示可理解状态，技术细节进入诊断报告。

---

## 15. 测试与基准体系

### 15.1 测试金字塔

1. Action 单元测试：输入 part → 精确 XML 断言；
2. Action verifier 测试；
3. Selector 漂移测试；
4. Analyzer/IR snapshot 测试；
5. Spec compiler 测试；
6. Linter 与 Planner 测试；
7. Transaction rollback 测试；
8. Pipeline 集成测试；
9. Word COM 打开与页数测试；
10. PDF bbox 与 PNG 视觉测试；
11. 真实文档 corpus 回归；
12. Batch 与性能测试。

### 15.2 必测不变量

- Action 幂等；
- 结构修改后 Selector 不误命中；
- `pPr/rPr/tblPr/tcPr/trPr` 顺序合法；
- docPr/relationship/bookmark ID 唯一；
- 内容 hash 保持；
- 没有重复 ZIP entry；
- Word 能打开；
- 最终 hard error=0 才交付；
- PyMuPDF/Word 句柄全部关闭；
- rollback 产物与原始 hash 一致。

---

## 16. 已定架构决策

| ID | 决策 |
|---|---|
| ADR-001 | 早睡 (EarlyZ) 3.2 定位为 Word Format Compiler，而非 action 聊天机器人 |
| ADR-002 | 编辑路径继续使用 Python OOXML；Word 仅用于本地最终验证 |
| ADR-003 | 引入 Document IR 和稳定 NodeSelector |
| ADR-004 | 引入版本化 FormatSpec，运行时规范源互斥 |
| ADR-005 | LLM 不直接规划全文低层索引和 twips |
| ADR-006 | ActionRegistry 是 handler/verifier/schema/文档唯一真相源 |
| ADR-007 | Action 同时采用实现优先级 P0-P2 和运行风险 R0-R3 双轴分级 |
| ADR-008 | 所有 mutation 必须事务化、有 verifier、可回滚 |
| ADR-009 | 全文排版统一 Analyze→Lint→Plan→Apply→Validate |
| ADR-010 | Thesis 作为首个迁移基准，Gov/Tech 后续迁入同一内核 |
| ADR-011 | Contract Review 与 Translate 属于外围能力，不进入排版内核 |
| ADR-012 | `apply_operations` 降级为 Expert/Debug Mode |
| ADR-013 | `enforce_odd_pages` 下沉为 DeliveryPolicy/finalizer |
| ADR-014 | 最终交付必须生成 Delivery Certificate |
| ADR-015 | 用户修正只生成规则提案，确认后才发布新 FormatSpec 版本 |
| ADR-016 | 模板资产化为 Template Pack：目录 bundle，生效内容（pack.json）与显示元数据（meta.yml）分离（Rev 1.1） |
| ADR-017 | 模板信任由根目录决定（system/user），不自报；用户层同名规则覆盖内置层（system < user）（Rev 1.1） |
| ADR-018 | 任务启动时按文件戳快照模板版本，运行中不漂移；Delivery Certificate 记录 spec 版本戳（Rev 1.1） |
| ADR-019 | 宿主内核与 Agent 层显式分层：Registry/Ledger/Validator/Artifact Store 为宿主能力，Agent 仅持工具目录与 Prompt（Rev 1.1） |
| ADR-020 | 任务事件流为唯一事实源（append-only），UI 统计与列表为可重建投影（Rev 1.1） |
| ADR-021 | Template Semantic Decompiler（TSD）从当前模板 OOXML 编译 FormatSpec；取值保持来源、单位和继承语义，不允许学校/期刊常量进入通用机制（Rev 1.2 补录） |
| ADR-022 | Inventory-first + no-silent-drop：全包每条路径必须有六段生命周期 owner 与 disposition/reason（Rev 1.2） |
| ADR-023 | 属性实现分为类型化字段、canonical same-domain extras、专用结构 serializer 三条互斥通道（Rev 1.2） |
| ADR-024 | Relationships、对象 ID、编辑历史和目标内容处于结构/身份边界，采用 preserve、regenerate/remap 或 intentionally ignore，不做模板字节盲拷贝（Rev 1.2） |
| ADR-025 | 最终证明由 second lint + package/relationship gate + Word 正常打开/PDF/PNG 视觉验证共同组成；LibreOffice 只作对照（Rev 1.2） |

---

## 17. 最终实施顺序

```text
0. Full-package Inventory + Path Lifecycle / Disposition Matrix
1. Document IR
2. Stable Selector
3. ActionSpec Registry
4. FormatSpec
5. Analyze Tool
6. Format Linter
7. Repair Planner
8. Transaction Writer
9. General Delivery Validator
10. Thesis Migration
11. Complex Action Packs
12. Gov/Legal/Bid/Tech Policy Packs
13. Explain Format
14. Visual Diff
15. Correction Learning
16. Batch / Enterprise
17. Template Pack 资产化（§19：P0 目录化+元数据+版本戳；P1 copy 创作+用户层+溯源；P2 预览卡+修正 UI）（Rev 1.1）
18. Host/Agent 分层重构与任务事件流（§20：P0 宿主服务抽出+组件 inventory+prompt 快照；P1 事件流投影+错误三分+决策依据链）（Rev 1.1）
```

任何开发任务若绕过第 0 项和随后 9 项直接继续堆领域 action，均视为偏离 3.2 架构。

---

## 18. 成功定义

早睡 (EarlyZ) 3.2 完成的标志不是“新增了多少 action”，而是用户可以得到以下闭环：

```text
这是哪里错了
→ 为什么错
→ 应该是什么
→ 早睡 (EarlyZ) 准备怎么改
→ 哪些页面会变化
→ 已经改了什么
→ Word 是否真实通过
→ 是否有任何未验证风险
```

最终产品定位：

> **早睡 (EarlyZ)——专治 Word 排版疑难杂症的本地格式编译器、检查器和调试器。**

---

## 19. Template Pack 模板资产系统（Rev 1.1 新增）

> 源自 2026-08-14 DeepSeek Harness 源码全量审计（`packages/preset/agent-presets` 全链：discovery/mount/authoring/metadata/session + settings seam + 四个 UI 组件）。Harness 里对标"模板"的抽象不是任何 template 文件，而是 Agent Preset 的"目录即资产包"设计。

### 19.1 定位

模板 = **排版规则资产包（Template Pack）**，一等公民对象，贯穿"发现 → 理解 → 使用 → 修正 → 积累"全生命周期。不改 3.2 编译内核（DocumentIR→FormatSpec→Lint→Plan→Apply→Validate 原样），只把 FormatSpec 的"文件"形态升级为"受管资产"形态。规范源互斥铁律不变——Template Pack 就是 spec 的受管形态。

### 19.2 数据模型（目录 bundle）

```text
templates/                      ← 本地目录（全离线，市场 = 目录不是网络）
  thesis-standard/              ← id = 目录名（白名单语法：^[a-z0-9][a-z0-9-]*$）
    pack.json                   ← 生效内容：FormatSpec 规则 + 每规则 provenance
    meta.yml                    ← 显示元数据：name/description/order/tags/version
    preview/                    ← 预览资源（可缺省）
  user-overrides/               ← 用户层（system 只读，user 层同名规则优先）
```

设计要点：

- **生效内容与显示元数据分离**（对应 Harness `agent.cordis.yml` + `preset.yml` 分文件）：元数据损坏不影响模板可用——"presentation is not a capability"。
- **信任由根目录决定，不自报**（对应 trust='system'|'user'）：用户模板无法冒充内置模板。
- **版本 = 文件戳（mtimeMs + size）**（对应 `compositionStamp`）：不引入正式版本号体系，文件戳世代足够且零维护成本。
- 每规则带三层 provenance（沿用 SpecProvenance）：`builtin / template / user_confirmed`。

### 19.3 关键机制（每条均有 Harness 源码依据）

| # | 机制 | 对应 Harness 依据 |
|---|---|---|
| 1 | 发现 = 每次重新读盘，新增/删除立即可见；坏模板留在列表并显示原因，不幽灵消失 | `scanRoot` 无缓存 + broken 目录保留 |
| 2 | 错误分型：模板不存在（Unknown）vs 模板在但不可用（Broken）分开报 | `UnknownPresetError` vs `PresetMountError` |
| 3 | 校验器 = 执行器：预检与编译用同一 spec 解析器，杜绝"校验说行、执行说不行" | `compositionProblem` 复用 loader 解析器 |
| 4 | 任务启动时快照模板版本（文件戳），运行中编辑不影响进行中任务 | standing mount + 文件戳世代 |
| 5 | 会话中途禁换模板：提示"新模板请新开任务" | `select` 仅限 blank session（agent-preset-locked） |
| 6 | copy-only 创作起点 + 结构化表单编辑（path ops 语义：只改用户碰过的字段）+ 注释保留 leaf diff（ruamel.yaml 实现）+ 原子写 | `copyComposition` + settings `mutate` + `patchNode` |
| 7 | 分层：system < user 同名规则用户赢；前端永不出文件路径，host 按 id 解析 | first-root-wins + 路径不跨 wire |
| 8 | 模板编辑文件热生效，解析失败保 last-good；写路径遇解析失败 fail loud | settings-file 热重载双轨 |

### 19.4 UI 信息架构（三面职责互斥）

| 面 | 位置 | 职责 |
|---|---|---|
| 选模板（Seat） | 新建任务区 | 选择只在任务开始前可用；模板卡 = 名字 + 一句话描述 + 规则数 |
| 模板标签（Label） | 会话/任务 header | 只读显示当前模板名，不给切换按钮——不做做不到的事 |
| 管理页（Row+Section） | 模板管理 | system/user 分组、坏模板 badge+原因、复制对话框（仅 id+显示名）、内置只读查看器、自定义模板"打开所在目录"（原文件才是编辑器）、删除确认 |

### 19.5 分阶段实施

- **P0 资产化最小闭环**（不动编译内核，纯外壳）：packs 目录化 + meta.yml；`/api/templates` 返回完整元数据；模板卡选择器；任务记录模板版本戳；任务 header 只读标签。
- **P1 理解与修正闭环**：模板详情页（规则清单人话描述 + provenance 溯源，复用 `explain_format` 级联解析）；copy 创作 + 结构化编辑 + 注释保留；修正入口复活（ChatView 结果区 → user 层，同 rule_id 幂等）。
- **P2 积累**：模板预览卡（内置样例文档跑 lint → "N 条规则命中 M 处差异" + 效果 PNG，复用 Render Gate）；使用统计投影；导出/分享 pack 目录。

### 19.6 明确不做

在线模板市场、模板文本编辑器、正式版本号体系、对话中途热切换模板。迁移：现有 `spec/packs/*.json` 原地升级（加 provenance 字段）；`uploaded_template_docx` 路径保留为"导入"通道（上传 docx → 提取规则 → 存成 pack 而非一次性 spec）。

---

## 20. 宿主内核与 Agent 层分层演进（Rev 1.1 新增）

> 源自同一轮 Harness 全量审计（host/agent composition 判据、session-projection、settings seam、plugin-inventory、error 三分、blank-session 锁定）。

### 20.1 总判断

Harness 对 早睡 (EarlyZ) 最大的架构启发不是任何单个机制，而是**分层哲学**："确定性宿主内核（host plane）+ 可组合模型层（agent plane）"。判据：**凡在会话存在前就要解析的能力属于宿主**（registry/sandbox/persistence/model route）；Agent 只拥有 per-session 的工具注册与 Prompt 段。早睡 (EarlyZ) 3.2 已不自觉走在这条路的中途——Format Compiler Core 就是 host plane 的种子，Agent Orchestrator 就是 agent plane——但 agent_loop 里两类能力仍耦合，需显式分层落地。

### 20.2 八组借鉴

| # | 启发 | Harness 证据 | 早睡 (EarlyZ) 落点 |
|---|---|---|---|
| 1 | **宿主能力抽出**：Registry/Ledger/Validator/Artifact Store 为宿主服务，Agent 仅经工具接口触碰 | agent.cordis.yml host-plane 归属注释 | agent_loop 分层重构；引擎模式切换/SaaS 多租户免费获得结构支撑 |
| 2 | **任务事件流唯一事实源 + 投影**：UI 统计/列表为可重建投影，缓存标注非权威 | `session-stats/projection.ts` 纯 fold + Object.is 门控 + finally 恰好一次计数 | task 域 append-only 事件流；统计页投影化（task ledger 已具雏形，推到统计层闭环） |
| 3 | **日志不变量补完**：llm_requests 补 prompt 快照；plan 操作带 provenance——"为什么改成黑体"可从日志证明"模板规则+实际状态+操作" | "模型可见 ⟺ 日志可重建"铁律 | 决策依据链日志（排版场景价值高于编码场景：用户质疑排版结果时日志即证据） |
| 4 | **Capability seam 铺开**：验证器（Word COM/LibreOffice/纯 OOXML）、OCR、模板源 provider 化，配置化而非 if-else | settings/tools/skills 同构注册表+provider | SaaS 化前置；CI 用纯 OOXML、桌面用 Word COM |
| 5 | **错误三分系统化**：caller（喂回 LLM）/ operational（重试+提示）/ invariant（任务硬失败，绝不吞） | dsh 错误三分法 | 工具调用错误当前被 agent 循环吞掉，须分类；Splash 检查器与执行器统一（同一检查器） |
| 6 | **生命周期锁定**：任务创建→首条消息为窗口期（可换模板/引擎），开始后锁定 | blank session 可 recompose / 之后 agent-preset-locked | 引擎模式中途切换设边界约束，计费与行为可解释 |
| 7 | **组件 inventory**：统一清单端点（未安装/已安装/版本/损坏原因/自检结果），Splash 直接消费 | `plugin-inventory` fiber phase 投影 | 组件安装痛点（0xC0000142 类）用户可读性质变 |
| 8 | **配置系统升级**：namespace schema + 三层解析 + revision 冲突检测 + 注释保留 leaf diff + 热重载双轨 | dsh-settings + settings-file | config 从整文件覆写升级为受管配置（低优先级） |

### 20.3 演进路线（结合桌面 → SaaS 目标）

- **P0（近期）**：agent_loop 分层重构（宿主服务抽出）+ 组件 inventory + llm_requests 补 prompt 快照。
- **P1（中期）**：任务事件流 + 投影式统计页 + 错误三分系统化 + 决策依据链日志。
- **P2（SaaS 前）**：capability seam 全面铺开（验证器/OCR provider 化）+ 配置系统升级。

结构化动作（P0 分层重构、P1 事件流）越晚做越贵——当前 agent_loop 尚在可控规模，是动手窗口期。

**P0/P1 落地状态（2026-08-24）**：

| 项 | 状态 |
|---|---|
| P0 · llm_requests 补 prompt 快照 | ✅ 已落地（prompt_hash/prompt_len/model 列+请求签名时写入；双路径部署） |
| P0 · 组件 inventory | ✅ 已落地（见 20.5 组件盘点表） |
| P0 · agent_loop 分层重构（宿主服务抽出） | ✅ 已落地（api/llm_runtime.py+api/host/runtime.py——server/agent_loop 接入，SSE 契约不变） |
| P1 · 任务事件流 | ✅ 后端落地（stage/action/心跳 SSE；executor+compiler 进度事件化） |
| P1 · 投影式统计页 | ✅ 后端落地（llm_requests 统计列+聚合端点；**投影页 UI 由对话区重构会话实现**） |
| P1 · 错误三分系统化 | ✅ 已落地（api/error_taxonomy.py 单一真相源：caller/operational/invariant——agent_loop 接入，prompt 规则 15 同步） |
| P1 · 决策依据链日志 | ⏳ plan_details 已透传前端；持久化日志待实施 |

### 20.5 组件 inventory（P0，2026-08-24 盘点）

**Agent 层（api/）**：

| 组件 | 职责 | 规模 |
|---|---|---|
| `api/server.py` | 宿主服务：HTTP/SSE/静态资源/会话持久化（1750 行——宿主层待抽出） | 1750 |
| `api/agent_loop.py` | Agent 主循环：工具循环/LLM 决策/直接编译路径/进度事件/决策依据链（含线程化编译） | ~2200 |
| `api/llm_client.py` | LLM 客户端（BYOK/Cloud 双模式+任务统计） | 651 |
| `api/llm.py` / `api/providers.py` | LLM 配置/供应商 | — |
| `api/config_store.py` | 配置持久化（llm_config 等） | — |
| `api/lifecycle_auth.py` | 生命周期鉴权（激活/会员） | — |
| `api/parent_watchdog.py` | 父进程看门狗（宿主绑定） | — |
| `api/scan_form*.py` / `api/cell_classify.py` / `api/form_generate.py` | OCR 表单链路 | — |

**引擎层（earlyz/）**：actions（动作库）、audit（ooxml_inventory/生命周期矩阵 §21）、engine（驱动）、ir（中间表示）、lint（差异）、planner（动作规划）、pipeline（compile_document 主链+进度回调）、spec（模板反编译/规范）、steps（步骤库）、transaction（执行器+进度回调）、validation（交付验证）、tools（工具层）、corpus/learning（语料/学习）。

### 20.6 agent_loop 分层重构方案（P0 待实施）

目标：把 agent_loop 拆为三层，为 SaaS 化准备 seam（不改变行为，纯结构）：

1. **宿主服务层**（从 server.py 抽出）：SSE 事件封装/请求生命周期/任务态管理 → `api/host.py`；
2. **LLM 运行时层**（从 agent_loop 抽出）：client 构造/重试/退避/用量聚合 → `api/llm_runtime.py`；
3. **Agent 核心层**（agent_loop 保留）：工具循环/决策/直接编译路径。

重构约束：pytest 723 全绿守护；行为零变化；SSE 事件契约不变（前端无感知）。

### 20.4 明确不借鉴

| Harness 机制 | 不借原因 |
|---|---|
| Cordis DI / isolate realm / standing scope | 进程内服务隔离是 JS 生态需求；早睡 (EarlyZ) 单进程单用户无对应痛点。SaaS 多租户阶段重新评估 |
| 子代理 fork / 进程内多 agent 编排 | 早睡 (EarlyZ) 单 agent 调度足够；真需并行排版用 Python 多进程更简单 |
| Typert 自动 schema 契约生成 | 前后端仅一个 server.py，手写契约成本低于引入生成器 |
| session-projection 持久化缓存层 | 本地 sqlite 直查足够快，投影缓存是 HTTP 场景优化 |

---

## 21. 全包属性生命周期与零遗漏门禁（Rev 1.2 新增）

### 21.1 定义与边界

“能够 100% 拆解模板”必须拆成三种不同承诺：

1. **全包可盘点**：DOCX 中所有 ZIP members、可解析 XML 元素/属性、relationships 和非 XML parts 均可列出；
2. **格式生命周期闭环**：需要从模板迁移的格式路径进入 analyzer/IR、decompiler/spec、planner/action、writer、verifier 和 Word render；
3. **非迁移路径有意识处置**：内容、对象几何、package-local identity、缓存和编辑历史明确 preserve、regenerate/remap 或 intentionally ignore。

因此，`100% inventoried` 绝不等于 `100% copy`。复制 `rsid`、缓存、对象 ID、关系 ID 或模板示例内容会制造身份冲突和内容污染，不属于无损。

### 21.2 路径级生命周期矩阵

`earlyz/audit/ooxml_inventory.py` 为每条联合路径生成：

```text
package path
  → analyzer / IR owner
  → decompiler / FormatSpec owner
  → planner / Action owner
  → writer owner
  → verifier owner
  → Word render owner
  → disposition + reason + template evidence
```

门禁：

- `unclassified_count == 0`；
- `unowned_pipeline_count == 0`；
- 每条路径 `coverage == closed`；
- `closed` 表示“有可执行迁移或明确的 no-action policy”，不表示该路径一定写入目标。

Preserve/remap/ignore 路径的 `spec/planner` 可标记 `not_applicable_by_*_policy`，但不可留空；这样可以区分“有意识不改”与“系统没看见”。

### 21.3 三条属性通道

| 通道 | 适用对象 | 不变量 |
|---|---|---|
| 类型化字段 | 高频、需要语义比较的字体、字号、段距、缩进、页边距、编号文本等 | 显式 false ≠ 缺失；保留模板原始单位；有效值沿 basedOn/docDefaults 解析 |
| Canonical extras | 同一属性域内未类型化但可迁移的 `pPr/rPr` 及公共结构子树 | canonical XML 贯穿 IR/spec/writer/verifier；公共 bundle 为子属性交集，不删除目标未声明 child |
| 专用结构 serializer | section、table、header/footer、numbering、relationships、Drawing/OLE 等 | 按目标结构和 package identity 重建/重绑，不进入 paragraph/run extras |

Canonical extras 的边界：

- paragraph/run：`ppr_extra_xml` / `rpr_extra_xml`；
- section：typed geometry + `section_extra_xml`；
- table：保留目标 `tblGrid/tcW/merge/content geometry`，只迁移公共 `tblpr_extra_xml` 和显式表规则；
- header/footer：保留 part 内容、PAGE 域和 relationship，只迁移非空段公共 typed + extras；
- numbering：目标 `numId → abstractNumId → ilvl` 重新解析，迁移 `numFmt/lvlText/start/level_extra_xml`，禁止复制模板 `numId/abstractNumId/nsid/tmpl`。

### 21.4 Disposition 规则

| Disposition | 典型对象 | 行为 |
|---|---|---|
| migrate/materialize | 角色格式、公共 section/table/header/footer、同质 numbering level | 通过 typed/extras/structure action 写回并验证 |
| preserve target | 正文内容、字段/书签/SDT、对象几何、主题资产、metadata | 不从模板覆盖；通过内容/package invariant 证明未丢失 |
| regenerate/remap | relationships、content types、对象 ID、part identity | 由 package owner 基于目标包重建 |
| intentionally ignore | `rsid/paraId/textId`、生产者历史和缓存 | 进入 inventory 和理由清单，但不进入迁移计划 |

主题/fontTable 当前策略是 preserve target theme asset。四审计模板的正文角色没有依赖 theme-font 引用；若未来模板以 `asciiTheme/hAnsiTheme/eastAsiaTheme` 表达规范，必须新增“解析为具体有效字体或迁移主题资产”的专用生命周期，不允许沿用静默 preserve。

### 21.5 稳定目标与结构共享

- 事务开始前冻结 paragraph selector，禁止 action 修改 outline/style 后重新分类导致目标漂移；
- numbering rule 按语义角色生成，但 writer 使用目标自己的 abstractNumId/ilvl；多个角色共享同一 level 且 action+params 相同时只写一次，并合并 provenance；
- section/table 公共 bundle 采用“expected children 必须存在”的包含语义，不把某一节/示例表的专有结构提升为全文规则；
- header/footer typed+extras writer 不改文字、PAGE 域、part relationship；
- relationship、content types、docPr、ZIP compression 都由 package gate 单独验证。

### 21.6 证明门禁

最终成功必须同时满足：

1. **静态闭环**：action verifier 通过，重新 analyze + second lint 归零；
2. **不变量**：正文内容 hash、目标 section/table/numbering identity、字段与关系保持；
3. **Package**：ZIP CRC、全部 XML 可解析、内部 relationship target 存在、content type 完整、XML/rels 为 DEFLATED、`wp:docPr` 包级唯一、`gridCol > 0`；
4. **Microsoft Word**：`OpenNoRepairDialog` 正常打开、Repaginate、ComputeStatistics、ExportAsFixedFormat；DOCX/PDF 必须传绝对 Windows 路径；
5. **对照渲染**：LibreOffice 使用独立 profile，仅记录差异，不能覆盖 Word 失败；
6. **视觉**：Word PDF → PNG，检查裁切、重叠、分栏、表图、页眉页脚和异常空白。

统一验收脚本：`scripts/validate_docx_artifacts.py`。

### 21.7 2026-08-21 已验证基线

四份双栏模板（IEEE、计算机学报、自动化学报长稿/短稿）实测：

| 门禁 | 结果 |
|---|---:|
| 全包联合路径 | 2139 |
| Closed / unclassified / unowned | 2139 / 0 / 0 |
| Action Registry | 98，handler/verifier consistent |
| paragraph/run 破坏—恢复 | 四模板 second lint 0，extras 0，内容 hash 不变 |
| section/table/header/footer 破坏—恢复 | 四模板 second lint 0，语义结构不变 |
| numbering 破坏—恢复 | 四模板 second lint 0，numId/abstractNumId identity 不变 |
| pytest | 723 passed / 1 skipped |
| 独立表格 OOXML 脚本 | 25 / 25 passed |
| Package / Word / LibreOffice / 视觉 | 四模板全部通过 |

证据目录：`output/template_inventory_full_v5/`、`output/audit_closure/`、`output/final_validation_v10/`。

### 21.8 能力边界

当前 `closed` 不是宣称所有 Word 冷门对象都具备自动语义修复：

- styles 已解析 basedOn/docDefaults 并 materialize 有效角色格式；latent/UI metadata 保留目标；
- table 已闭环公共 tblPr 和既有显式表规则；row/cell 个性格式、merge、grid 仍由目标所有，除非用户/FormatSpec 明确请求；
- Drawing、VML、chart、OLE、SDT、comments、footnotes/endnotes、复杂 fields 默认 preserve target content/package owner；
- relationships 和对象 ID 只有在专用 owner 重建对象时才 regenerate/remap；
- 新模板若出现当前四样本未覆盖的格式语义，先进入 inventory/证据矩阵，再新增专用通道；禁止用“closed”口径自动推断已支持。

---

## 22. Agent 化层：LLM 职责、诊断包 v3.2 与反馈闭环（2026-08-23 定稿）

> 本章定义内核之上的智能层。引擎（§1-21）不变；智能层只做「理解、解释、修复建议、证明的可读化与反馈」，执行永远由确定性引擎完成（铁律 5）。架构参照：dsh（DeepSeek Harness，TS/MIT）提供循环与会话骨架模式；codex-rs（Rust/Apache-2.0）提供工程化执行与授权模式；**二者源码不进入 早睡 (EarlyZ) 进程**（非目标：单一 Python runtime）。

### 22.1 LLM 三层职责

#### 智能层（Intelligence）——贯穿全程每阶段
| 职责 | 具体 | 执行者 |
|---|---|---|
| 理解/解读 | 文档结构/模板/IR 语义解读（如「该模板 11 节、参考文献节有 start=1 的 WPS 残留」）| LLM 解读（规则产数据，LLM 给意义）|
| 决策/判断 | 段落语义分类兜底、模板/引擎模式选择、规范化取舍（异常值保留 vs 修复）| 规则+LLM 混合（规则优先，LLM 兜底/仲裁）|
| 调控/调度 | 每阶段状态判定与下一步建议（编译卡住/验签失败/分页异常→决定动作进入）| LLM 循环调度（引擎执行）|

#### 建议层（Suggestion）——用户触发或异常出现
| 职责 | 具体 | 执行者 |
|---|---|---|
| 归因 | 「参考文献=2」→ 根因假设（引用 OOXML 证据链）| LLM（证据链）|
| 方案 | 建议动作（清 start/转 nextPage/规则修正清单）→ 用户确认或引擎执行 | LLM 出方案、引擎执行 |
| 监管 | 执行后复验（verifier+渲染结果解读——「已修好，证据：p75=61」）| LLM 解读、verifier 裁判 |

#### 解释层（Explanation）——对话即界面
| 职责 | 具体 | 执行者 |
|---|---|---|
| 问答 | 「为什么这页空白」「图标题怎么不居中」——直接对话回答（根因+证据）| LLM 对话（诊断包为证据库）|
| 报告 | 诊断包 explain 段（三分：引擎缺陷/模板差异/文档问题+一键反馈）| LLM 撰写（诊断指纹驱动）|
| 证明 | 验证结果解读（verifier/渲染差异/视觉结论可读化）| LLM 解读（裁判=verifier+渲染+视觉）|

### 22.2 对话即界面（交互形态）

- **无按钮流**：不设「解释问题/规范纠正」等动作按钮（非目标 §2.2）；意图即入口——用户直接说「图 1.2 没居中」→ 智能层理解 → 建议层方案 → 对话确认 → 引擎执行 → 解释层报告（含证据链）；
- **轨迹 Tab**：agent 事件流可视化（阶段级：拆解→配置→编译→验证→渲染→诊断）——透明=信任（呈现层，不影响交互闭环）；
- **统计透明**：LLM token/耗时/动作数（云端引擎与 BYOK 共用 llm_requests 已记账——本地引擎无 LLM 仅动作数/耗时；纯展示，无需新计量）。

### 22.3 诊断包 v3.2（explain 段与 engine_report）

> **隐私约束（用户拍板 2026-08-23）**：诊断包不得含可识别用户/场景信息——模板名/源稿名一律**通用化+内容 hash**（详见 repro 规范化）；文本全量 hash 化约束延续。

诊断包在 v3.1 指纹（节/行距/表格/图片/域/页眉结构/编译状态）之上增加 LLM 撰写段：

```json
"explain": {
  "model": "deepseek-v4-flash",
  "summary": "参考文献页码=2——引擎缺陷（尾部节 start 残留）",
  "severity": "error",
  "findings": [{
    "issue": "目录「参考文献」显示 2",
    "root_cause": "分节符克隆继承 start=1，尾部节未纳入清理",
    "evidence": ["sectPr[9].pgNumType@start=1", "PAGEREF 缓存=2", "模板 TAIL 无 start"],
    "classification": "engine_bug",
    "template_delta": "模板参考文献节=连续计数——产物多出 start=1",
    "suggested_action": ["尾部节清除 start=1", "重编译验证"],
    "confidence": 0.9
  }]
}
```

**engine_report（开发定位级，闭环核心）：**

```json
"engine_report": {
  "classification": "engine_bug",
  "confidence": 0.95,
  "title": "参考文献页码=2：尾部节 start=1 未清除",
  "user_explanation": "这是 早睡 (EarlyZ) 引擎缺陷（非你文档/模板问题）——已生成报告，可反馈",
  "root_cause": "apply_section_columns 分节符克隆继承 start=1，尾部节未纳入 start 清理",
  "evidence": ["sectPr[9].pgNumType@start=1", "PAGEREF 缓存=2", "模板 TAIL 无 start"],
  "suspected_module": "earlyz/actions/new_actions.py → apply_section_columns（尾部节处理）",
  "repro": {"template": "用户上传模板（tpl-hash: a1b2c3d4…）", "source": "用户文档（doc-hash: e5f6a7…，节指纹：11 节/双栏）", "trigger": "参考文献在结论后有分节符"},
  "suggested_fix": "尾部节 start=1 清理（与 65dedfb 同类）",
  "related_version": "0.1.66"
}
```

**repro 规范化契约（防泄密）**：`template`/`source` 仅允许「通用词+内容 hash」；复现信息由 `trigger`+`evidence`+诊断包指纹（节数/栏型/分页结构）+`related_version` 承载——开发侧无需真实文件名即可定位（hash=内容指纹，不可逆）。

**护栏**：
- `confidence < 0.8` → 标注「疑似——需人工确认」（防误报：避免把用户文档问题当引擎 bug 反馈）；
- `related_version` 记录用户版本（对照已修复集，避免重复排障）；
- classification 三分：`engine_bug` / `template_mismatch` / `user_doc`；
- **智能触发（成本铁律）**：规则预检（差异段/域错误/结构异常）才触发 LLM 解释；正常产物零 LLM 调用（§9.4 智能触发）。

### 22.4 Engine Bug 闭环（铁律 16 落地）

```text
用户：排版产物有问题（如「参考文献=2」）
  ↓ 智能层检测 engine_bug 嫌疑（指纹 vs 模板语义冲突 + 非文档/模板问题）
  ↓ 解释层：对话区说明（「这是 早睡 (EarlyZ) 引擎问题，不是你的文档/模板问题」）+ 诊断包 engine_report 详版
  ↓ 用户：反馈载体=诊断包文件（自动落盘+现有下载入口，已含 engine_report——无需复制/导出动作）
  ↓ 开发侧：读报告（suspected_module+evidence+repro）→ 修复（以 OOXML 直查铁律验证）
  ↓ 新版本推送 → 用户升级 → 重排验证（同文档同问题消除）→ 闭环
```

### 22.5 实施分期（与 §12 引擎能力阶段并行）

| 期 | 内容 | 估计 |
|---|---|---|
| P1 解释层 | 对话区 Tab+轨迹流（基座）+ explain 端（server 接口+LLM 管线+诊断包 v3.2）——**报告直接在对话流呈现**（结构化消息：severity 徽章+证据折叠+根因，无弹窗/无独立界面）；反馈载体=诊断包文件（自动落盘+现有下载） | 2-3 天 |
| P2 建议层 | LLM 归因→建议动作→对话确认（PreToolUse）→引擎执行→verifier 复验→结果解读 | 约 1 周 |
| P3 全自动闭环 | 异常/精细排版时自动 agent 循环（诊断→修→验证→重排→报告证据链），用户确认即生效 | 2-3 周 |

### 22.5.1 P3 边界（2026-08-25 拍板，方案见 §22.6 循环调度设计）

**触发边界（三路，绝不扩）**：
1. compile 异常（验证未过/渲染失败/engine_bug 嫌疑/剩余 violations 超出 auto 门槛）；
2. 用户精细排版意图（单点问题如「参考文献=2」「图 1.2 不居中」）；
3. 差异驱动（用户修正版上传 → 与建议层衔接）。
普通整篇排版仍直通 compile（零 LLM）；P3 循环是 compile 的失败/不满足增强回路，不是取代。

**授权边界（风险分级截断）**：
- R1/R2 自动直通（verifier 门禁 + TransactionExecutor 回滚兜底）；
- **R3（破坏性/内容变化类）永远保持对话确认，P3 不自动**——§10.1 内容变化须用户授权 + ADR-015 规则提案确认后才发布（循环内规则提案不自动发布）。

**预算熔断（成本铁律延续）**：
- 循环内 LLM 决策点 ≤4（诊断归因 1 + 最终报告 1 + 再诊断兜底 ≤2）；
- 修复-验证迭代 ≤3（第 3 次仍失败 → 降级）；
- **降级路径（不静默不裸报错）**：超预算 → 明确告知用户 → **自动转 P2 对话确认模式**（已实现），同时保留诊断包；P2 也说清 → 解释层报告闭环（P3→P2→P1 分层，每层有归路）；
- 对话轮 max_iters=16 维持不变（P3 是 Turn 内 Step 链，不占用对话轮）。

**「确认即生效」语义 = 事务语义**：循环直接在事务工作副本上执行（TransactionExecutor 已有），最终确认=验收交付；用户拒绝=备份恢复（回滚到循环前状态，完整还原）。

**防偏列表（不做）**：不改内容（§10.1）；不引入新端点/新交互路径（对话流内循环，无按钮流，复用现有工具）；不静默收敛（超限必降级告知）；循环事件全部写 task_events（轨迹 Tab 透明）；LLM 永不直接改 OOXML（铁律 5）；正常产物零 LLM 调用（智能触发铁律）。

### 22.6 P3 全自动循环调度设计（2026-08-25）

**1. 循环定位**：run_agent_stream 的异常增强回路——一次触发 = 1 个 Turn；Turn 内 Step×N；TurnEnd = 最终确认报告。普通整篇排版直通 compile，不进入本循环。

**2. Step 模型**：

| Step | 执行者 | 说明 |
|---|---|---|
| DIAGNOSE | LLM（首诊 1 次，再诊断 ≤2 兜底） | 输入=诊断包 v3.2（指纹+证据）+ spec 规则摘要 + 风险上限；输出=根因清单（classification 三分 + evidence + 建议动作集） |
| FIX | 确定性引擎 | 建议动作 → ActionRegistry handler 批次执行（仅 R1/R2），TransactionExecutor 事务内，verifier 逐动作门禁 |
| VERIFY | 确定性引擎 | verifier + delivery 门禁（package、二次 lint、内容保持、复杂对象） |
| RECOMPILE | 确定性引擎 | compile_format 重排（仅当 FIX 涉及规则类修正时） |
| REPORT | LLM（1 次） | 证据链可读化（已修/未修/待确认规则提案分类呈现）→ 用户最终确认 |

**3. 状态机**：

```text
DIAGNOSE → FIX → VERIFY → PASS → （RECOMPILE?） → VERIFY → REPORT → 用户确认
                    └─ FAIL → iter<3 → 再 DIAGNOSE → FIX → VERIFY …
                              └─ iter=3 → DEGRADE（转 P2 对话确认，保留诊断包）
用户中断（任意时刻）→ AbortController → 释放任务锁 → 回滚至循环前状态
```

**4. 授权点（2026-08-25 用户拍板：**用户明确指令即授权，取消二次确认**）**：
- 循环启动：用户报异常/精细意图/修正指令 → 自动启动（默认自动），启动时告知一次（透明）；**无需「完成后请确认」环节**——用户指令本身即确认；用户可随时中断（AbortController→释放锁→回滚）；
- 循环内 R3 检查：**用户明确指令的 R3 动作随指令直接执行**（指令=授权，§10.1 内容变化授权由用户指令表达）；**用户指令未明确提及的 R3/动作不执行**（LLM 禁加戏——提示约束+白名单）；本次真机实证（23:31-23:33）连续三次确认仍失败，用户拍板取消确认环节；
- 规则提案不自动发布（ADR-015）——REPORT 阶段列出待确认提案，用户确认后走 suggest 链路发布（资产化发布仍是独立决策，保留）。

**5. 熔断点**：
- LLM 决策计数：DIAGNOSE 首诊 + REPORT + 再诊断，合计 ≤4；
- FIX-VERIFY 迭代 ≤3；
- 超限 → DEGRADE：yield 状态消息「自动修复未收敛，转逐步确认」→ 挂起为 P2 对话确认（现有 run_agent_stream 主循环承接，每步用户确认，沿用 max_iters=16）；
- 事件：每 Step 写 task_events（event_type 复用 stage/action/done 现有类型，phase 记 fix_1/verify_1/report，detail 存摘要——**不扩展 DDL CHECK 约束**）。

**6. LLM 输入输出契约（DIAGNOSE/REPORT）**：
- 输入：诊断包 v3.2 JSON + spec 规则摘要 + risk_ceiling（R2）；
- DIAGNOSE 输出 JSON schema：`{findings: [{classification: engine_bug|template_mismatch|user_doc, evidence: [str], actions: [{action, params}], confidence: number}]}`；
- **铁律约束**：actions 的 action 名必须来自 ActionRegistry（未知 action 跳过+记录，防 LLM 自创）；params 禁裸 para_index（§4.4，必须 selector 形态）；action 的 risk 判定由 registry 权威（非 LLM 自报）。

**7. 与现有链接线**：
- compile 分支：compile_format 返回（成功但剩余 violations 超 auto 门槛 / 失败非 fatal）→ P3 DIAGNOSE；
- 精细意图：单点问题意图检测（「参考文献=2」「图 1.2 不居中」等）→ P3；
- 建议层耦合：suggest_rule_proposal 产物在 REPORT 中列示（不自动发布）。

**8. 常数**：`MAX_P3_LLM_CALLS=4`、`MAX_P3_ITER=3`（默认写死；设置页暴露留 UI 会话，不改核心）。

**9. 验收（P3 里程碑）**：真实案例（参考文献页码=2）一次触发 → 自动 DIAGNOSE→FIX→VERIFY→REPORT → 用户确认 → 交付；全程仅 1 次最终确认；同时验证普通整篇排版零 LLM（compile 直通不变）。

验收里程碑：
- P1：真实案例（图标题/空白页/页码误报）解释质量人工验收；诊断包含 explain 段；
- P2：用户说「修参考文献页码」→ 对话式修复+证明闭环跑通；
- P3：一次异常触发全自动循环（无需逐步确认，仅最终确认）+ 正常排版零 LLM 延迟。

## 23. 图片理解（多模态输入）（2026-09-20 定稿）

> 本章定义对话层图片理解能力：用户上传图片后，Agent 不仅能用 OCR 填表（scan_form，
> §22 既有链路），还能直接「看」图片内容——识别截图文字、理解图表/单据、基于图片信息
> 生成或排版文档。架构参照：DeepSeek Harness 0.1.6-alpha.2（`packages/fs/tool-fs/src/read-image.ts`、
> `packages/attachment`、`packages/llm/llm-deepseek/src/protocols/messages/serialize.ts`）
> 的能力门禁（inputModalities 声明→拒绝）、归一化（长边 2048px / 编码 ≤4MiB 上限）、
> 预算超限降级（最旧图片 offload 为占位文本）三套机制；**只取模式，不引源码**（铁律：单一 Python runtime）。

### 23.1 能力前提（2026-09-20 官方文档 + 真机实证）

- **deepseek-flash 原生支持图像理解**（官方 vision guide：JPEG/PNG/GIF/WebP；
  旧名 deepseek-v4-flash-vision-exp 仍可调用，由 V4.1-Flash 服务）；**deepseek 的 pro 系列不支持**（发图返回 400）；
- **图片只允许出现在 user 消息**；system/assistant 消息放图 = 400；
- **注入方式**：base64 data URL 内联（`data:image/jpeg;base64,...`）——官方「外部 URL ≤8192 字符」
  限制**不适用于** data URL（文档明示「If your link is longer, use a base64 data URL」）；
- **官方限制**（设计红线）：请求体 ≤48MiB；单图（base64/URL）≤32MiB；每请求 ≤600 图；
  单边 ≤8192px（≥15 图时降至 4096px）；服务端自动缩放至 ≈800×800、**单图 ≤384 tokens**；
- 真机验证（2026-09-20，官方 API + deepseek-flash + 640×220 测试图）：模型正确读出图内文字，✔。

### 23.2 消息注入设计（_prepare_vision_block + _build_msgs）

- **触发条件**：`input_path` 扩展名 ∈ {.png, .jpg, .jpeg, .webp, .gif} 且文件存在；
- **能力门禁**（`_model_supports_vision(model)`）：
  - deepseek-flash 家族（含 flash/vision 关键词）→ 支持；
  - deepseek pro/r1/v3/reasoner → 明确不支持（400 风险）；
  - 其他厂商按模型名关键词（vision/vl/4v/4o/gemini/claude-3-5/claude-sonnet-4/claude-opus-4/qwen-vl/glm-4v/gpt-4o/gpt-4.1/gpt-5/kimi-latest）→ 支持；
  - **无法判定 → 保守 False**（宁可提示切模型，不让 400 炸掉对话；scan_form OCR 不受影响）；
- **归一化**（cv2，本地延迟导入）：长边 ≤2048px（INTER_AREA 降采样）；带 alpha 先合成白底；
  JPEG q85 编码；**编码后 base64 >4MiB 拒绝注入**（48MiB 请求体红线的预留防线）；
  单边 >8192px 直接拒绝（不硬塞降采样，避免细节丢失误导模型）；
- **消息形态**：本轮 user 消息 content 变为数组
  `[{type:"text", text:"[已上传: name]\n\n<message>"}, {type:"image_url", image_url:{url:"data:image/jpeg;base64,..."}}]`；
- **system_notice 注入**（三种状态）：
  - `[图片已提供: name]`（含归一化后尺寸）→ 模型直接看图可用；
  - `[图片已上传但当前模型不支持图像理解]` → 填表走 scan_form，看图如实告知切模型；
  - `[图片过大/读取失败/编码失败]` 等 → 回退文本路径，绝不阻塞对话（铁律：任何异常降级不抛）。

### 23.3 历史与成本控制

- **历史重放不携带图片本体**：多轮对话重放历史时，任何多模态结构（list/dict 形态的 content）
  降级为占位文本（`[图片已提供]` + text 部分拼接）——**仅当轮付图片 token 成本**；
- 服务端自动缩放（≈800×800）→ 单图 token 上限 384，成本可预期；
- 与 Hermes vision 分析（本机工具）同源策略：长图/大图先裁剪再注入，不整页盲发。

### 23.4 与既有链路的关系（零冲突）

| 链路 | 触发 | 归属 |
|---|---|---|
| scan_form_extract / scan_form_generate | 显式填表意图（请假条/申请表/离职报告） | 不变（OCR，不受模型视觉能力限制） |
| 图片理解（§23） | 看图/识别/分析/基于图片生成文档 | 新增（依赖模型视觉能力） |
| 排版工具（compile_format/format_document） | 文档排版意图 | 不变（不处理图片文件） |

- SYSTEM_PROMPT 规则 9（默认模式）/ 规则 11（专家模式）已同步改写为「二选一」分流；
- 能力门禁不通过时 scan_form 兜底完整保留——**填表功能在任何模型下都可用**。

### 23.5 边界与降级矩阵

| 场景 | 行为 |
|---|---|
| 模型不支持视觉（pro 等） | 不注入图 + system_notice 提示；填表走 scan_form |
| 单边 >8192px | 拒绝注入 + 提示用户裁剪后重传 |
| 编码后 >4MiB | 拒绝注入 + 提示压缩后重传 |
| 损坏/非图片字节 | 拒绝注入 + 提示重传（不臆造字段） |
| cv2 缺失 | 拒绝注入 + 提示表单提取仍可用 |
| 多模态历史消息 | 重放为文本占位（不重放图） |
| 任何未预期异常 | 降级为纯文本路径，对话不中断 |

### 23.6 验收（2026-09-20）

- 单元测试：`api/test_vision_block.py` 18 项全绿（能力门禁 7 / 注入主路径 3 / 降采样 2 /
  超限拒绝 1 / 非图片 2 / pro 不注入 1 / 损坏图 1 / 透明 PNG 1）；
- 集成测试：`api/test_build_msgs_vision.py` 4 项全绿（多模态注入 / pro 门禁 / 历史占位 / 常规不变）；
- 端到端（本地引擎 = BYOK 官方 API）：官方 API + deepseek-flash + 真实图片 → 正确识别文字 ✔；
- 端到端（云端引擎 = llm-proxy，2026-09-20 真机）：注册测试账号 → `llm-tasks/start`（plan=free,
  token_limit=300K）→ 带图 `llm-proxy` → **deepseek-flash 正确读出图内文字**，usage prompt_tokens=274
  （图片仅 ~250 tokens，IMAGE_TOKENS_PER_IMAGE=512 预占充足）；测试账号与任务零残留清理 ✔；
- 服务器配套改动（`quota_policy.py`，需随 Auth 发布）：`MAX_PROXY_PAYLOAD_CHARS` 500K→8M
  （base64 图片 payload 超旧限 413）；`estimate_input_upper_bound` 图片感知（image_url/file 块
  每图固定 512 预占，防 base64 字符虚估 → 误 429）；
- 途中发现并修复迁移遗留事故：顶层 `main.py` 缺 `llm_tasks` 挂载 → `/api/llm-tasks/start` 404、
  云端 LLM 自 09-17 迁移后全挂（health 200 掩盖）——已同步挂载并真机验证恢复；
- 前端无界面改动（图片上传入口与缩略图提示复用 ChatInput 既有文件槽；发送链路不变）。
---

## 24. 增量档案：2026-09-20 之后的架构增量（Rev 1.5，2026-10-08）

> 本节只做「索引 + 边界」：每块的定义性内容以其权威文档为准，避免两处维护。

### 24.1 公式与 LaTeX（2026-09-28/29 定案方向）

- 定位：EarlyZ = 排版 agent（Word + LaTeX 两线）；公式是短板 → 集成自研无 UI「MathType」组件全面对标：MTEF 读写 + 自研渲染（WMF）+ 编号/引用/「Format Equations」；**产物保持 DSMT4 OLE，不转 OMML**；
- LaTeX：场景 A（LaTeX 源 → Word 产物）与 B（Word → LaTeX）都做；**禁 pandoc，全自研**（`earlyz/latex/` 工程层：cls_envs / document / expand / front_fields / macros / numbering / parse_blocks / ir）；
- 开发裁判：TeX Live（`<texlive>`，仅开发用，不进发布包）；公式素材：`<journal-corpus-root>\Latex\学位论文`；
- 权威文档：`docs/公式与LaTeX实现边界-2026-09-29.md`、`docs/公式引擎与LaTeX方向-2026-09-28.md`、`docs/公式与LaTeX残留处理方案.md`；
- 代码：`earlyz/mathtype/`（MTEF/OLE/渲染）、`earlyz/latex/`、宿主侧 `api/host/latex_intake.py`。

### 24.2 PDF 后端 = PDFium（2026-09-30）

`earlyz/validation/pdf_backend.py` 以 PDFium（pypdfium2）替换 PyMuPDF；渲染/校验统一走该后端。

### 24.3 格式检测报告接入（2026-10-07 落地方案）

- 入口：平台「批注 docx」（维普/泛语）唯一入口；检测报告槽识别（**报告永不进模板位**）；「按本报告修复」走短路直编快路径；报告流程失败必须响亮（不得静默降级为整篇重排）；
- 逐条问题处置分类（可自动修复 / 仅核查 / 不支持）；auto_fix 只接真实样本验证过的问题类型，每项 handler + verifier 成对（verifier 遵 apply=false 恒真约定）；
- 权威文档：`docs/方案-格式检测报告接入与A档七项-2026-10-07.md`；代码：`earlyz/reports/`（vpcs / checks / remediate）、`api/agent_loop.py`（read_format_report / fix_format_report_issues 工具）。

### 24.4 模板包服务端化（0.1.75+）与组件化安装

- 内置模板不再随安装包分发：登录态从 Auth 服务 `/api/templates` 拉取；改模板只需服务端 promote、**不必发版**；用户自传模板不受影响；
- 组件（Python venv 运行时 / LibreOffice）按需下载安装、可升级；发布包 = app 小包（约 113MB）；**updater 清单永指小包**（不指含 LibreOffice 的完整包）。

### 24.5 前端：Vue → React 19（2026-08-29 全量替换，`2e8fe3c`）

- 唯一前端 = `react-app/`（React 19 + Vite + Tailwind 4 + shadcn/ui）；Tauri 壳仅保留进程编排 / updater / 打包；Vue 壳已删除；
- 产品层机制（快照；权威实现以代码 + HANDOFF 为准）：产物命名 v3（`<文档名>-MMDD-HHMMSS`，Word/PDF 同茎，`earlyz/tools/naming.py`）、统计条三源（done 载荷 `_build_round_stats` / 运行中本地推进 / 切会话·重启回填 `pickRestoredStats`）、下载双格式（Word / PDF / 打包 zip）、防破解四件套（免费额度账号锚定 / 账号共享冻结 + 设备绑定 / 模板服务端化 / 前端混淆）。

### 24.6 发布与分发（现行走 §6 清单）

- 双通道：COS（官网主链，`earlyz-pub-1258624770`）+ 服务器（备链）；updater `latest.json` → 服务器直链；canary（nginx map 出口 IP 白名单）→ 验收 → promote；Nuitka 引擎重编为发布固定步骤；
- 权威：`<workdir>\scripts\server-operations.md` §6 + 技能 `tauri-release-engineering`。

### 24.7 文档地图（谁是谁，2026-10-08 版；最新版见 §25.7）

| 文档 | 角色 |
|---|---|
| 本基线（Rev 1.5） | 架构定义（唯一权威） |
| `项目内部状态文档（不随开源仓发布）` | 滚动状态 / 待办 / 发版进展（当前权威） |
| `scripts/server-operations.md` | 服务器 / 发版运维 SOP |
| 仓库 `ARCHITECTURE.md` | 实现概要（本基线的简化同步） |
| 仓库 `CORE_MECHANISMS.md` | OOXML 机制与踩坑 |
| 仓库 `docs/` | 专题设计文档（公式 / 报告 / 表格 / 目录 / 封面 / 能力盘点） |

---

## 25. 增量档案：2026-10-08 之后的架构增量（Rev 1.6，2026-10-27）

### 25.1 基线校准

| 项目 | 2026-08-21（§1.1 快照） | 2026-10-27 实测 |
|---|---:|---:|
| Action Registry | 98（一致性 0 gap） | **140**（Agent 可见 47） |
| `pytest` | 1498 passed / 3 skipped | **1837 passed / 8 skipped**（790 s） |
| 真实语料验收 | — | **199 / 199**（199 份裸内容 × 8 类模板，走 `/api/agent`） |
| 线上版本 | 0.1.7x | **0.1.89** |
| 引擎 | Python 源码 / Nuitka 过渡 | Nuitka standalone，`server.exe` 184,376,832 B，dist 内 `.py` = 0 |

口径说明：§1.1 保留为定稿时快照，不回改。**本表是 2026-10-27 快照**；2026-11-13 之后以 §26.1 为准，任何对外陈述以最新表为准。

### 25.2 安全与授权（2026-10-09 定案，随 0.1.87+ 发布）

- 引擎四道闸门全部收敛到 `_check_access`：启动签名校验、**环境变量白名单**（除 6 个显式变量外一律 `env_remove`，杜绝 `AUTH_BASE` 重定向）、**引擎完整性**（`build.rs` 把引擎 sha256 编进 app，启动时比对，不匹配 fail-closed）、生命周期令牌；
- updater 密钥轮换为 minisign `83308D37BCD6502C`，私钥 DPAPI 托管（`scripts/release_security.py`）；安装包与增量清单**共用同一把密钥**验签；
- 定案口径：钱和服务在服务端，客户端只做摩擦；P3 反调试不做，OV 证书挂起。
- 记录：`EarlyZ-攻防实测总结-2026-10-09.md`、`运行时渗透-R1-2026-10-13.md`、`REA逆向审计-2026-10-13.md`（均在 `docs/tech/` 与 `archive/evidence/`）。

### 25.3 排版质量：封面与表格的两组硬约束

**封面三段闸**

1. 模板有封面区块且槽位有值 → `build_cover_from_template` 重建（块级克隆 + 槽位等宽回填），重建后快照封面段 pPr，交付前回填；
2. 本次**没有**重建封面 → 交付前按**文本指纹配对**把封面段落逐字节还原（`earlyz/actions/cover_guard.py::restore_cover_from_source`）；
3. 交付前统一剥除句子形态段落（含 `。`/`；`）上的 `outlineLvl`，兜住后续动作重新写入。

关键教训：保护器一旦自带「段落数必须相等」这类前置条件，管道补一个空段就整体静默失效——**放弃条件必须可观测**。

**还原/克隆后的包级不变量**（顺序固定，缺一即换一种门报错）

```
restore → repair_package_invariants（wp:docPr id 唯一）→ fit_tables_to_page（表宽封顶）
```

**自动布局表**：`tblW=auto` + `tblLayout=autofit` 时 `gridCol` 写的宽度不算数，Word 按内容撑开（实测一份 80 字填写示例把行拉到 755pt，页宽 595）。判据 = autofit 且单元格最长文本 ≥40 字 → 按版心宽 + fixed 布局封顶。

**其他三处**：交叉引用写域绝不前置清空 `w:t`（曾整句被吞）；关键词纯标签段做作用域豁免（`label_only_pat`，禁用 `_checked==0` 式放宽）；标题形态门零星命中降级 warning、≥3 段才硬拦。

### 25.4 验收方法（本项目铁律）

模板测试与排版问题复现**一律走真实应用链路**：debug app（引擎跑仓库源码）+ `/api/agent`，让 agent 自己读文档、选动作、跑校验、出交付结论。直调 `compile_format_tool` 只用于秒级拿 traceback/门原文，**不能作为验收结论**。

判据：同一份文档直调通过、真实链路失败 = 链路层缺陷（模板识别、模板位、会话记忆、额度、交付通报），修链路，不许调低判据。
细则：技能 `earlyz-typesetting-engine`「验收口径」+ `references/corpus-agent-sweep.md`。

### 25.5 增量更新（0.1.89+）

- 动因：安装包 109 MiB 里 99% 是引擎；实测 0.1.87→0.1.88 之间 **342 个文件只有 `server.exe` 变了**（其余 245 MiB 逐字节相同）。
- 机制：逐文件 `zstd --patch-from` 补丁 + minisign 签名的清单（`delta-<from>.json`）；实测 **109.1 MiB → 21.3 MiB**。
- 客户端（`earlyz-app/src-tauri/src/delta.rs`）：验签 → 下载 → 以旧文件为字典解码 → 补丁/大小/结果三级 sha256 → 停引擎 → 原地替换（失败逆序回滚）→ 前端重启；文件集合有增删 → `full_only` 回退整包。
- 生成与签名：`scripts/make_delta.py`、`scripts/release_security.py sign-manifest`（走 `tauri signer`，私钥经进程环境传入不落盘）。
- 生效边界：**0.1.89 → 下一版**首次生效；0.1.88 及更早客户端不认识增量清单，仍走整包。

### 25.6 分发与成本

- 安装包字节一律走 COS（`earlyz-pub-1258624770`，广州），nginx 把 `/updates/*.exe` **302** 到 COS；服务器只承担 API/账号。
- 实测：服务器直链 14 KB/s（且断流）→ COS 2.33 MB/s → 经 302 约 1.5 MB/s。
- 单位成本：整包 114 MB ≈ **0.057 元/用户/次**；增量 21 MB ≈ **0.011 元/次**。省钱杠杆是发版频率与包体，不是存储单价。

### 25.7 文档地图（2026-10-27 版）

| 文档 | 角色 |
|---|---|
| 本基线（Rev 1.6） | 架构定义（唯一权威） |
| `项目内部状态文档（不随开源仓发布）` | 当前状态 / 待办 / 环境入口（运行时唯一权威） |
| `<workdir>rchive\HANDOFF-历史-2026-10-27.md` | 0.1.7x–0.1.89 版本流水归档 |
| `<workdir>\docs/tech/` | 设计与审计专档（安全 / 模型 / 模板机制 / 排版链路） |
| `<workdir>\README.md` | 工作目录结构说明 |
| 仓库 `ARCHITECTURE.md` | 实现概要（本基线的简化同步） |
| 仓库 `CORE_MECHANISMS.md` | OOXML 机制与踩坑 |
| 仓库 `docs/` | 引擎侧专题设计（表格跨页 / 目录 / 公式 / 报告 / 封面 / 能力盘点） |
| `<workdir>\scripts\server-operations.md` §6 | 服务器与发版运维 SOP |

### 25.8 未决边界（2026-10-08 当时；此后见 §26.5 / §27）

- `titlePg` 未在真正使用「首页不同」页眉的模板上验证；
- P3a 节条引用仍 dry-run；
- `mark_continued_tables`（动作 140）与 `apply_continuation_splits` 的关系未厘清（重复入口风险）。

---

## 26. 增量档案：0.1.91 之后（Rev 1.7，2026-11-13）

### 26.1 基线校准（2026-11-13 实测）

| 项目 | 2026-10-27（§25.1 快照） | 2026-11-13 实测 |
|---|---:|---:|
| Action Registry | 140（Agent 可见 47） | **143（Agent 可见 48）** |
| `pytest` | 1837 passed / 8 skipped | **2090 passed / 8 skipped**（2098 collected，1384.5 s） |
| 真实语料（199 份） | 199 / 199 | 均分 **98.77**；关键项失败 **13**；heading_number 失败 **0**；目录按 F9 更新后 29/60 通过 |
| 线上版本 | 0.1.89 | **0.1.91** |
| 安装包 | 114,460,272 B | **114,984,438 B**，sha256 `fd32335fff415b7ca3c238f43e3acdd68a5892a8435989b2124c8e7fefd66d18` |
| 引擎 | `server.exe` 184,376,832 B | **186,212,352 B**，sha 前缀 `3f3539748905…`，dist 内 `.py` = 0 |
| auth 服务 | — | 路由 **87** 条；unit `earlyz-auth`；卡密前缀 **EZ-**（存量 `DM-` 兼容） |

口径：pytest 跑法 `PYTHONPATH="仓库;仓库/api;_archive/earlyz"`（**不能**加 `office` 根目录，否则 `earlyz` 变命名空间包、收集期报错）；语料口径与 v56 评分器一致。这行是 2026-11-13 的实测，不是 2026-12-02 的现况（见 §27）。

### 26.2 0.1.91 的排版修复（引擎侧）

- **页眉只继承机制**：模板页眉含 PAGE 域、目标页眉为空 → 注入域链（`fldChar begin` / `instrText PAGE` / `separate` / 结果 run / `end`）+ 段落格式，**零文字**；目标段已有 PAGE 域时不重复包裹（否则域结果缓存被二次包坏）。细节见技能 `earlyz-typesetting-engine` 的 `references/header-footer-and-sections.md`。
- **页眉双向红线**：既不写模板页眉文字，也**不清**源文档里用户自己的页眉文字（`2 XXX 20??年` 这类是用户故意留的占位）。
- **期刊题名区不再被当封面**：`strip_cover_header_text` 的判据与 writer/lint/交付门统一为 `zone_is_article_head` → 中文期刊首页 masthead 与内页 running head 保留；学位论文封面仍按原逻辑清空。
- **封面还原保分节**：`restore_cover_from_source` 整段替换时把目标段 `w:pPr/w:sectPr`（含 `w:cols`）挂回，避免题名区 1 栏与正文 2 栏合并。
- **英文期刊题名区识别**：`zone_is_article_head` 只看「开头连续前部段」，避免把 `I. INTRODUCTION` 算进封面区导致题名/作者/摘要整块被跳过。
- **诊断判空修正**：页眉只有 `instrText PAGE` 时不再判为空（`text_sig = "page-field"`），否则「模板有页码、产物有页码」会被误报成「模板有内容、产物为空」。

### 26.3 分发与授权现状（2026-11-13）

- 生产 `latest.json → latest-0.1.91.json`；canary `latest-canary.json → latest-canary-0.1.91.json`（nginx `map $remote_addr`，本机出口已入表）；回滚底 `latest-0.1.90-bak.json`。
- 增量：`delta-0.1.90.json`（`full_only=false`，**20.3 MiB** = `app.exe` 1.4 MB + `server.exe` 19.86 MB）；补丁与整包都在 COS，nginx 对 `/updates/*.exe` 302。
- 官网三页（`download.html` / `index.html` / `help.html`）随版本切换；`download.html` 保留安装包 SHA-256 与校验说明（用户 2026-11-13 明确「不用管」，不改）。
- 卡密：`gen_card_code` 前缀 `EZ-`（2026-11-11 部署；`activate.py` 只做 `strip().upper()`，不校验前缀，存量 `DM-` 卡照常可兑）。

### 26.4 文档地图（2026-11-13 版）

| 文档 | 角色 |
|---|---|
| 本基线（Rev 1.7） | 架构定义（唯一权威） |
| `项目内部状态文档（不随开源仓发布）` | 当前状态 / 待办 / 环境入口（运行时唯一权威） |
| `<workdir>rchive\HANDOFF-历史-2026-11-13.md` | 0.1.83–0.1.91 版本流水归档（含更早历史） |
| `<workdir>rchive\HANDOFF-历史-2026-10-27.md` | 0.1.7x 及更早流水 |
| `<workdir>\docs	ech\` | 设计与审计专档（安全 / 模型 / 模板机制 / 排版链路 / 分节页眉） |
| `<workdir>\README.md` | 工作目录结构说明 |
| 仓库 `earlyz/docs/` | 引擎侧专题设计（表格跨页 / 目录 / 公式 / 页眉页脚 / 封面） |
| 技能 `earlyz-typesetting-engine` | 排版引擎调试口径与机制（含 `references/header-footer-and-sections.md`） |
| 技能 `tauri-release-engineering` | 发版 SOP（构建 / 签名 / 增量 / canary / 回滚） |

### 26.5 未决边界（2026-11-13 当时；前两条的复核见 §27）

- IEEE 产物 `TABLE I — SIMULATION PARAMETERS` 表题 `keepNext=False`（当时未修；2026-12-02 工作树已补识别，见 §27）；
- 目录不达标 31 份、关键项失败 13 份（2026-11-13 的计数；2026-12-02 复核后不再当现况，见 §27）；
- `titlePg` 未在真正使用「首页不同」页眉的模板上验证；P3a 节条引用仍 dry-run；`mark_continued_tables` 与 `apply_continuation_splits` 不是同一个动作（标注 vs 拆表），调用点是否重叠当时未追。

---

## 27. 2026-12-02 复核（未发版）

运行时本文是当时的记录。本节只记相对 §26.5 变了什么。线上仍是 0.1.93，安装包引擎没有这些改动。

- **目录 31 份**：源文档没有 TOC 域。当前引擎按 EZI-0038 只迁移、不生成，重编后的产物也没有目录域，Word 复验因此跳过。11 月的同页 / 缺条 / 页码不符是旧的「按标题造目录」路径上的失败。933 段合同类页码不一致没有重测。
- **关键项 13 份**：v56 那张清单不能再当现况。2026-11-22 门禁集里，项目立项申请表、开封市招标文件、深圳国资委采购需求已经满分。其余没有在当前引擎上重打分。
- **英文题注**：工作树识别 `TABLE` / `Tab.`（表题，`keepNext` 在题段）和 `Fig.` / `Figure`（图题，`keepNext` 在前面的图段）。单测过，没有在真机双栏稿上重看，也没有提交、没有发版。

