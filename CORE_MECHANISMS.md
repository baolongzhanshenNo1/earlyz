# 早睡 (EarlyZ) 核心机制文档

> 最后更新：2026-10-08（Format Compiler 3.2；同步 2026-08-26 之后增量）；2026-12-03 只修正文档指针与基线注记
> 测试门禁：2026-11-18 全量基线 **2368 passed / 7 skipped**；本文里的 1498 passed 是 2026-10-08 快照
> 验证模板：IEEE、计算机学报、自动化学报长稿/短稿四模板

---

## 〇、3.2 无损处置契约

本文件保留具体 OOXML 陷阱和历史机制；属性生命周期的唯一权威定义见 `docs/architecture/EarlyZ Format Compiler 3.2 架构设计（定稿）.md` Rev 1.7（§27 为 2026-12-02 复核）。仓库 `ARCHITECTURE.md` 只是实现概要。所有新属性必须先进入 `earlyz/audit/ooxml_inventory.py`，再明确：

```text
inventory → analyzer/IR → decompiler/spec → planner/action
          → writer → verifier → Word render → disposition
```

类型化字段、canonical extras、专用结构 serializer 三条通道不得混用。Relationships、对象 ID、编辑历史和内容对象不能塞入 paragraph/run extras；必须明确 preserve、regenerate/remap 或 intentionally ignore，禁止静默丢失。当前路径矩阵及四模板验收证据位于 `output/template_inventory_full_v5/`、`output/audit_closure/` 和 `output/final_validation_v10/`。

---

## 一、整体架构：六步闭环

```
用户输入：spec.docx（规范模板）+ thesis.docx（目标论文）
                              │
┌─ Step 1: SpecReader ───────────────────────────────────────┐
│  从规范模板 OOXML 提取：字体/字号/页边距/页眉页脚格式           │
│  输出：spec_rules (dict)                                    │
└────────────────────┬────────────────────────────────────────┘
                     ▼
┌─ Step 2: DocDiscover ──────────────────────────────────────┐
│  从目标文档发现：节数/标题层级/样式ID/year/major              │
│  输出：doc_state                                            │
└────────────────────┬────────────────────────────────────────┘
                     ▼
┌─ Step 3: Reconciler ───────────────────────────────────────┐
│  对比规范+文档 → 生成 fix_plan（57条操作指令）                │
│  Phase 0: OCR 辅助检测（兜底）                               │
│  Phase 1: 检测共享 sectPr 的 H1 → 插入分节符拆分             │
│  Phase 2: 为每节生成独立 header XML                          │
└────────────────────┬────────────────────────────────────────┘
                     ▼
┌─ Step 4: Writer ───────────────────────────────────────────┐
│  执行 fix_plan：样式/分节符/页眉/页码/字体                    │
│  自动清除 settings.xml 全局 evenAndOddHeaders               │
└────────────────────┬────────────────────────────────────────┘
                     ▼
┌─ Step 5: Fixer ────────────────────────────────────────────┐
│  对比 fix_plan vs 实际 OOXML → 诊断差异                      │
└────────────────────┬────────────────────────────────────────┘
                     ▼
┌─ Step 6: Enforce (可选，print_mode=True) ─────────────────┐
│  检测每节起始页码 → 偶数页起始的节前插入空白页                  │
│  输出：打印版（_print.docx）                                 │
└────────────────────────────────────────────────────────────┘
```

---

## 二、空白页插入机制

### 2.1 为什么需要空白页

中文论文规范要求每章从**奇数页（右页）**开始。如果某一章恰好落在偶数页（左页），需要在此之前插入一个空白页将其推到奇数页。

### 2.2 核心原理

**在当前节内容前插入分页符 → 空白页属于当前节 → 继承当前节的页眉页码**

```
插入前：
  [前一节内容...]
  [前一节 sectPr]              ← 节结束
  [H1 标题段落]                 ← 新节开始（但落在偶数页❌）
  [本节内容...]

插入后：
  [前一节内容...]
  [前一节 sectPr]              
  [pb_para: 分页符 <w:br w:type="page"/>]  ← 撑出一页空白
  [ep: 空段落（确保渲染）]     
  [H1 标题段落]                 ← 被推到奇数页 ✅
  [本节内容...]
```

### 2.3 关键 OOXML 结构

```xml
<!-- 分页符段落（必须有空格 run，否则 Word 不渲染） -->
<w:p>
  <w:r><w:br w:type="page"/></w:r>
  <w:r><w:t xml:space="preserve"> </w:t></w:r>
</w:p>
<!-- 空段落（确保分页符生效） -->
<w:p></w:p>
<!-- H1 标题段落（被推后一页） -->
<w:p>...</w:p>
```

### 2.4 执行流程

```
Step 6: Enforce
  ├─ 1. 目标文档 → LibreOffice PDF → PyMuPDF 读取每页文字
  ├─ 2. 归一化匹配：规范化标题文本（去空格）与 PDF 文字比对
  │     - 非"目录"标题：LAST 匹配（反向搜索，避免 TOC 误匹配）
  │     - "目录"标题：FIRST 匹配（正向搜索，TOC 多页时每页都有"目录"）
  │     - Y 坐标过滤：50 < y0 <= 200（正文标题区，排除页眉 y<50）
  ├─ 3. 计算每节起始页码
  ├─ 4. 对于偶数起始页的节，在 H1 标题前插入 pb_para + ep
  └─ 5. 逆序处理（致谢→…→摘要），避免索引偏移
```

### 2.5 空白页继承规则

| 空白页位置 | 所属节 | 页眉 | 页码 |
|-----------|--------|------|------|
| 封面→郑重声明 | 封面节 | 无 | 无 |
| 郑重声明→摘要 | 郑重声明节 | 无 | 无 |
| 摘要→ABSTRACT | 摘要节 | "摘要" | 罗马 |
| ABSTRACT→目录 | ABSTRACT节 | "ABSTRACT" | 罗马 |
| 目录→第1章 | 目录节 | "目录" | 罗马 |
| 章间 | 前章节 | 章标题 | 阿拉伯 |

---

## 三、页眉生成机制

### 3.1 页眉文字来源

```
目标文档段落文字 → H1 正则匹配 → 标准化 → default_text
                                         │
                          ┌──────────────┴──────────────┐
                          │  去空格：re.sub(r'\s+', '', text)  │
                          │  去编号：re.match(r'^\d+([\u4e00-\u9fff].*)')  │
                          └──────────────┬──────────────┘
                                         ▼
                            "摘    要" → "摘要"
                            "1 绪论"   → "绪论"
```

### 3.2 页眉文件创建（Writer: create_section_headers）

```
1. 为每节生成独立 header XML 文件（header21.xml, header22.xml...）
2. 注册到 word/_rels/document.xml.rels（rId38 → header21.xml）
3. 注册到 [Content_Types].xml
4. 更新 sectPr 中的 headerReference
5. 清除 sectPr 中的 evenAndOddHeaders + titlePg 残留
6. 如果 sectPr 嵌在内容段落中，提取到独立空段
7. 清除 settings.xml 中的全局 evenAndOddHeaders
```

### 3.3 页眉文字标准化规则

| 原始标题 | 标准化后 | 规则 |
|---------|---------|------|
| `摘    要` | `摘要` | 去空格 |
| `ABSTRACT` | `ABSTRACT` | 不变 |
| `目    录` | `目录` | 去空格 |
| `1 绪论` | `绪论` | 去空格 + 去编号前缀 |
| `2 核心技术与开发环境` | `核心技术与开发环境` | 去空格 + 去编号前缀 |
| `参考文献` | `参考文献` | 不变 |
| `致    谢` | `致谢` | 去空格 |

### 3.4 偶数页页眉缺失问题（v79 修复）

**症状**：OOXML 层面所有 sectPr 的 `evenAndOddHeaders` 已清除，但偶数页仍无页眉。

**根因**：`word/settings.xml` 中有文档级全局 `<w:evenAndOddHeaders/>`。
Pipeline 从未处理 settings.xml，原始模板的全局标志一直残留。

**修复**：Writer 的 `create_section_headers` 现在读取并清除 settings.xml 中的 `evenAndOddHeaders`。

### 3.5 奇偶页设置

```
默认行为：
  - 不启用奇偶页不同
  - 所有页使用相同的 default header
  - 从 spec 模板读取 even_and_odd_headers 标志决定

特殊情况（模板要求奇偶页不同）：
  - sectPr 中设 evenAndOddHeaders=true
  - 同时必须有 default + even 两种 headerReference
  - 否则偶数页页眉消失
```

---

## 四、页码生成机制

### 4.1 页码格式

```
前部（摘要→ABSTRACT→目录）：大写罗马数字（I, II, III...）
正文（第1章起）：阿拉伯数字（1, 2, 3...）
封面/郑重声明：无页码
```

### 4.2 页码位置

从规范模板 `footer_format.alignment` 读取：
- 模板有 `<w:jc w:val="center"/>` → 居中
- 模板有 `<w:jc w:val="right"/>` → 右侧
- 模板无 `w:jc`（绝对定位等）→ 默认右侧

### 4.3 页码 OOXML 结构

```xml
<w:p>
  <w:pPr>
    <w:jc w:val="right"/>  <!-- 对齐方式 -->
  </w:pPr>
  <w:r><w:t>第</w:t></w:r>
  <w:r><w:fldChar w:fldCharType="begin"/></w:r>
  <w:r><w:instrText> PAGE </w:instrText></w:r>
  <w:r><w:fldChar w:fldCharType="separate"/></w:r>
  <w:r><w:t>1</w:t></w:r>         <!-- Word 会自动替换为实际页码 -->
  <w:r><w:fldChar w:fldCharType="end"/></w:r>
  <w:r><w:t>页</w:t></w:r>
</w:p>
```

---

## 五、OCR 辅助检测（兜底方案）

### 5.1 触发条件

当模板中的标题没有标准 OOXML 样式标记（如 ABSTRACT 只是加粗段落而非 Heading 1），
OOXML H1 正则检测不到。OCR 作为兜底方案介入。

### 5.2 流程

```
docx → LibreOffice PDF → RapidOCR 扫描所有页
  → 检测 body 区顶部（y=15%-30%）的短文本（<20字）
  → 与 OOXML H1 列表对比
  → 发现遗漏 → 注入 Phase 1 拆分 → 自动插入 sectPr
```

### 5.3 容错

- OCR 异常不阻塞 pipeline，静默回退到 OOXML-only 模式
- 仅报告发现，不强制拆分

---

## 六、回滚与降级

### 6.1 自动备份

```
启动时：{文件名}.earlyz_backup
成功时：保留备份
失败时：自动恢复原文件
备份失败：不阻塞 pipeline（仅 [WARN]）
```

### 6.2 各环节容错

| 环节 | 失败处理 |
|------|---------|
| Writer | `try/except` — 记 `[FAIL]`，继续执行 |
| Fixer | 只读，不会失败 |
| Enforce | `try/except` — 记 `[WARN]`，非致命 |
| OCR | `try/except` — 静默回退 `[]` |
| 整体 | `try/except` — 自动回滚 + 打印 traceback |

---

## 七、关键文件

| 文件 | 职责 |
|------|------|
| `pipeline/agent.py` | 主编排器，六步闭环 |
| `pipeline/reconciler_v2.py` | 对比规范+文档，生成 fix_plan |
| `pipeline/writer_v2.py` | 执行 fix_plan，写 OOXML |
| `pipeline/fixer_v2.py` | 诊断 Writer 执行结果 |
| `pipeline/spec_reader_v2.py` | 从规范模板提取格式规则 |
| `enforce/odd_pages.py` | 奇数页强制（空白页插入） |
| `enforce/pdf_reader.py` | PDF 页码检测 |
| `ocr_observer.py` | OCR 视觉验证引擎 |
| `generator/pdf_converter.py` | Word COM / LibreOffice PDF 转换 |

---

## 八、常见问题速查

| 问题 | 原因 | 解决 |
|------|------|------|
| 偶数页无页眉 | settings.xml 全局 evenAndOddHeaders | v79 已自动清除 |
| 页眉文字有空格 | 直接用了文档原始文字 | v79 已自动 `re.sub(r'\s+', '', text)` |
| 页眉带章节编号 | 同上 | v79 已自动去编号前缀 |
| 页码居中而非右侧 | Writer 硬编码 center | v81 从 spec 模板读取 alignment |
| 空白页双页 | sectPr 前插分页符 | 改为 H1 前插分页符 |
| 空页眉报 Fixer 错误 | Fixer 检查空 header 字体 | v80 已跳过空页眉 |
| Pipeline 崩溃丢文件 | 无回滚 | v81 自动备份+恢复 |

---

## 九、踩坑记录

> ⚠️ 以下是 20+ 轮迭代中踩过的坑。每一个都是真实血泪，不要再犯。

### 🔴 空白页

#### 分页符后必须有空格 run（最隐蔽的坑）

分页符段落里如果只有 `<w:br w:type="page"/>`，没有后面的空格 run，
**Word 完全不渲染这一页**。表面上看 OOXML 结构正确，实际 PDF 里啥也没有。

```xml
<!-- ❌ 错误：Word 不渲染 -->
<w:p><w:r><w:br w:type="page"/></w:r></w:p>

<!-- ✅ 正确 -->
<w:p>
  <w:r><w:br w:type="page"/></w:r>
  <w:r><w:t xml:space="preserve"> </w:t></w:r>
</w:p>
```

#### 分页符和分节符必须各自独立段落

如果放在同一个 `<w:p>` 里，Word 会忽略分页符。
分页符段在前、分节符段在后，各为独立 `<w:p>`。

#### sectPr 前插入会切断内容段落

早期方案在 sectPr 前 `addprevious(pb_para)`。但 sectPr 经常嵌入内容段落中
（如"本人签名：______ 日期：______"），插入后会切断签名行→内容漂移到空白页上。

✅ **正确做法**：插在下一节的 H1 标题段落前，不碰 sectPr。

#### 已有分页符导致双空白页

页顶空行脚本可能在章节前插了分页符，enforce 再插一个 → 双空白页。
修复：插入前检查前面段落是否已有 `<w:br>`，有则复用不新增。

#### sectPr 索引映射错位

`sectpr_map` 中的索引是逻辑索引（去重后），`sectpr_paras` 是物理索引（全部 sectPr）。
如果"目录"段没有匹配的 H1，其 sectPr 被去重跳过 → 后续所有索引偏移+1，
空白页被插到错误段落。修复：改用物理索引。

#### PDF 标题匹配方向选错

- 正文标题在 TOC 中也会出现，FIRST 命中 TOC 条目而非实际章节首页。
  → 非"目录"标题用 **LAST** 匹配（反向搜索）
- "目录"标题在 TOC 多页时每页页眉都有，LAST 命中最后一页。
  → "目录"用 **FIRST** 匹配（正向搜索）

#### 全页回退匹配到页眉文字

早期用全页回退（不限 y 坐标），导致 LAST 搜索匹配到 running header 中的标题
（如 ABSTRACT 出现在每页页眉 y≈43），LAST 命中最后一个出现页眉的页面。
→ 绝不用全页回退，严格限制 y=50-200。

#### Y 坐标边界条件

代码 `50 < y0 < 200` 排除了 y0=200，但文档说范围是 50-200。
→ 改为 `50 < y0 <= 200`

#### Section 0 空白页插入被跳过

旧代码 `if sec_idx == 0: continue` 假设 section 0 总是封面（必定奇数页）。
但封面和郑重声明可能共享同一 sectPr，郑重声明落在偶数页时需要空白页。
→ Reconciler 阶段先拆分封面/郑重声明共享节。

---

### 🔴 页眉

#### settings.xml 全局 evenAndOddHeaders — 最坑的坑

每个 sectPr 的 `evenAndOddHeaders` 都已经清除了，但偶数页仍然没有页眉。
花了大量时间检查 sectPr、header XML、rels……最后发现是 `word/settings.xml` 里的
文档级全局默认值。pipeline 从来没人处理过这个文件。

→ Writer 的 `create_section_headers` 现在自动清除。

#### evenAndOddHeaders=Y 但无 even 引用

开启了奇偶页不同但没有对应的 even 类型 headerReference/footerReference →
Word 在偶数页完全不渲染页眉/页脚。

#### namespace 污染

`etree.parse()` 读取原始文档后保留了所有 namespace（最多 32 个），
`tostring()` 全量输出 → XML 膨胀，Word 渲染异常。
→ `etree.cleanup_namespaces()` 只保留 `w:` 和 `r:`。

#### python-docx 的 is_linked_to_previous 副作用

`section.header.is_linked_to_previous = False` 会移除 sectPr 中的 `footerReference`，
导致所有页码消失。→ 不可用，已废弃。

#### 多节共享 header rId 导致页眉"冻结"

多个 sectPr 引用同一个 rId → 修一个 header 文件影响所有共享该 rId 的节。
→ Writer v2 的 `create_section_headers` 为每节创建独立 header XML。

#### 手写 OOXML header 不渲染

`_make_hdr_xml()` 生成的 header XML 在 LibreOffice PDF 中不渲染。
python-docx 创建的 header 可以渲染，但与现有 sectPr 引用体系冲突。
→ 保留 python-docx 方案备用，当前使用 `_make_hdr_xml_via_python_docx`。

#### titlePg 残留

原始文档的 `titlePg` 标志残留 → Word 抑制该节首页的页眉。
→ Writer 的 `create_section_headers` 显式清除。

---

### 🔴 页码

#### 段落后续节缺少 pgNumType

只为第一个 body 节设置了 `decimal, start=1`，后续节未设置。
→ `_reconcile_page_numbers` 为所有 body 节设置 pgNumType。

#### footerReference 缺失

有 footer XML 文件但 sectPr 中没有 `footerReference` → 页码不显示。
→ `add_footer_reference` 操作补充。

#### 页码对齐硬编码

Writer 的 `add_page_number` 硬编码 `<w:jc w:val="center"/>`。
→ 改为从 spec 模板 `footer_format.alignment` 读取，默认 right。

---

### 🔴 模板分析

#### 空模板 body 字体误判

纯模板 docx 无正文内容，body 区域的文字可能只采到标题→ body 字体与 heading 相同。
→ 检测到 body 与 heading 字体完全相同时，fallback 到默认值宋体 12pt。

#### 字间空格导致标题匹配失败

学校模板常在标题中加空格（"致  谢"、"摘  要"），精确匹配全挂。
→ 匹配前先 `re.sub(r'\s+', '', text)` 归一化。

#### SDT 容器隐藏段落

目录等内容在 `<w:sdt>` 结构化文档标签中，不是 body 的直接子元素。
遍历 body 子元素找不到这些标题。→ 递归进入 `sdtContent` 搜索。

#### 同类型节重复被吞

早期 YAML 生成器只保留每种类型的第一节（如多个声明节只留一个）。
→ 重复类型自动加计数器后缀（statement2, statement3...）。

#### GB/T 引用格式非 [N]

中文论文参考文献常用 `[R]`/`[J]`/`[M]`/`[C]`/`[D]`/`[S]`/`[P]` 格式，
仅靠 `\[\d+\]` 匹配不到。→ 检测这两种格式。

---

### 🔴 通用工程

#### patch 工具正则转义陷阱

`patch` 工具传参时会对反斜杠额外转义。写 `r'\s+'` → 文件里变成 `\\s+`（四个反斜杠）
→ 正则失效，全返回 NOT FOUND。→ patch 后用 `read_file` 验证。

#### format code 's' bug

`f"{int_var or '?':>3s}"` — `int_var` 是 int 时 `or` 短路返回 int，
`:s` 格式符不接受 int → 报错。
→ 先 `str(int_var) if int_var is not None else '?'`

#### H1 正则不完整导致关键章节被忽略

缺少 `封面`、`郑重声明`、`结论`、`附录` 等模式 → 这些章节不在 H1 列表
→ enforce 不检查其起始页 → 偶数页无空白页。→ 补全正则。

#### 视觉验证铁律

**不能根据 OOXML 结构猜测 Word 渲染结果！**
OOXML 说 evenAndOddHeaders=false 应该有页眉 → 实际 Word 可能没有（settings.xml 覆盖）。
docx → PDF → PNG → vision_analyze 是唯一可靠的验证路径。

#### LibreOffice PDF ≠ Word 渲染

LibreOffice 生成的 PDF 可能比 Word 少几页，或者页眉渲染位置不同。
→ 最终验证必须在 Word 中进行（如果有许可），或者接受 LibreOffice 的差异。

#### 文件被 Word 锁定

Word 打开着目标文件时，`shutil.move` 会失败。
→ 关闭 Word 或换文件名。v81 加了自动备份+回滚作为保险。

---

## 后续增量（2026-08-26 之后速查）

> 本节只作索引；机制细节详见各权威文档。

- **公式与 LaTeX**：`earlyz/mathtype/`（MTEF / OLE / 渲染）、`earlyz/latex/`（工程层）；方向与边界见 `docs/公式与LaTeX实现边界-2026-09-29.md`（对标 MathType、产物保持 DSMT4 OLE 不转 OMML、禁 pandoc）；
- **格式检测报告**：`earlyz/reports/`（vpcs / checks / remediate）；平台「批注 docx」唯一入口、「按报告修复」走短路快路径；方案见 `docs/方案-格式检测报告接入与A档七项-2026-10-07.md`；
- **PDF 后端**：PDFium（`earlyz/validation/pdf_backend.py`，2026-09-30 替换 PyMuPDF）；
- **产物命名 v3**：`<文档名>-MMDD-HHMMSS`（Word/PDF 同茎；共享实现 `earlyz/tools/naming.py`）；
- **统计条三源**：done 载荷（`api/agent_loop.py::_build_round_stats`）/ 运行中前端本地推进 / 切会话·重启回填（`react-app/src/lib/task-stats.ts::pickRestoredStats`）；
- **长路径防护**：目标全路径 ≥ 约 258~260（MAX_PATH）时 Word 静默卡死 → 渲染前 staged copy 到短路径；
- **发布**：Nuitka 引擎重编 + 双通道（COS 主 + 服务器备）+ canary/promote；SOP 见 `<workdir>\scripts\server-operations.md` §6。

### 更后增量（2026-10-26/27：真实语料回归驱动）

- **封面是模板托管区**：未重建封面时，交付前按**文本指纹配对**把封面段落逐字节还原（`earlyz/actions/cover_guard.py`）；重建封面则重建后快照 pPr、交付前回填。原来「段落数必须相等才还原」的条件会让保护器静默空转（管道补一个空段即失效）。
- **还原/克隆之后必补包级不变量**：固定顺序 `restore → repair_package_invariants（wp:docPr id 唯一）→ fit_tables_to_page`；漏一步就换一种门报错（`duplicate docPr` / `bbox overflow`）。
- **`tblW=auto` + `tblLayout=autofit` 的表，`gridCol` 写的宽度不算数**：Word 按内容撑开，一个 80 字填写示例能把行拉到 755pt（页宽 595）。判据 = autofit 且单元格最长文本 ≥40 字 → 按版心宽 + fixed 布局封顶。
- **交叉引用写域前先落前缀**：`create_caption_cross_refs._field()` 里清空 `t_el.text` 会把整句吞掉（产物只剩「1-6」），动作自身 changed=True 无报错，只有交付门 `content preservation` 能兜住。
- **关键词段单 run 混排**：`Key words: a; b` 整段一个 run 时，不能既当纯标签（只加粗不写字号）又当内容；判据改用整段锚定的 `label_only_pat`，单 run 同时进 label/content 两个角色。
- **标题形态门分级**：零星命中（封面说明行、摘要里的居中句）降级 warning，≥3 段（系统性误升特征）才硬拦。
