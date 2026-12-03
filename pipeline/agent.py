"""
Agent 主循环 — 串联全流水线并支持用户反馈闭环。

流程:
    SpecReader → DocDiscover → Reconciler → Writer → Fixer → 报告
    ↓
    用户反馈 → 更新 fix_plan → 重新 Writer → Fixer → 报告
    （闭环直到用户满意）

用法:
    from pipeline.agent import EarlyZAgent

    agent = EarlyZAgent()
    result = agent.run(
        spec_path=Path('output/附件7：毕业设计（论文）撰写规范.docx'),
        target_path=Path('output/毕业设计.docx'),
        output_path=Path('output/毕业设计_修正版.docx'),
    )
    # result: {"plan": [...], "issues": [...], "fixed_count": N, "remaining": M}

    # 用户反馈闭环
    agent.handle_feedback("参考文献前面的空白页应该删除")
"""

import json
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from lxml import etree

from .writer_v2 import apply_fixes
from .fixer_v2 import diagnose, FixerDiagnostic, summary as fixer_summary
from .spec_reader_v2 import read_spec_v2 as read_spec

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@dataclass
class AgentResult:
    """Agent 运行结果"""
    plan: list[dict] = field(default_factory=list)       # fix_plan
    issues: list[FixerDiagnostic] = field(default_factory=list)
    fixed_count: int = 0
    remaining: int = 0
    output_path: Optional[Path] = None
    output_print: Optional[Path] = None
    logs: list[str] = field(default_factory=list)


@dataclass 
class FeedbackRule:
    """持久化的用户反馈规则"""
    key: str           # 规则键，如 "body_font_east"
    value: Any         # 规则值，如 "宋体"
    reason: str = ""   # 用户原始反馈
    when: str = ""     # ISO 时间戳


class EarlyZAgent:
    """早睡 (EarlyZ) 排版 Agent — 闭环编排器"""

    OVERRIDES_FILE = ".earlyz_overrides.json"

    def __init__(self):
        self._fix_plan: list[dict] = []
        self._spec_rules: dict = {}
        self._section_count: int = 0
        self._section_headers: dict = {}
        self._style_ids: dict = {}
        self._heading_info: dict[str, Any] = {}
        self._spec_path: Optional[Path] = None
        self._target_path: Optional[Path] = None
        self._output_path: Optional[Path] = None
        self._user_overrides: dict[str, Any] = {}
        self._feedback_rules: list[FeedbackRule] = []  # 持久化规则

    def run(
        self,
        spec_path: Union[str, Path] = None,
        target_path: Union[str, Path] = None,
        output_path: Union[str, Path] = None,
        print_mode: bool = False,
        output_print: Union[str, Path] = None,
        libreoffice_path: str = None,
        h1_pattern: str = None,
        front_skip_headings: set = None,
        template_name: str = None,
    ) -> AgentResult:
        """执行完整的排版闭环。

        Args:
            spec_path: 规范模板 docx 路径（可选）
            target_path: 目标文档 docx 路径
            output_path: 电子版输出路径
            print_mode: 是否生成打印版（奇数页强制）
            output_print: 打印版输出路径
            libreoffice_path: LibreOffice 路径
            h1_pattern: H1 标题正则（None=论文默认）
            front_skip_headings: 不设页眉的标题集合（None=论文默认）
            template_name: 内置模板名（如 "thesis"/"paper"），
                          优先于 spec_path。None 时有 spec_path 用 spec_path，
                          都没有默认用 "thesis"。
        """
        self._spec_path = Path(spec_path) if spec_path else None
        self._target_path = Path(target_path)
        self._output_path = Path(output_path) if output_path else self._target_path
        self._libreoffice_path = libreoffice_path

        # ── 领域参数：覆盖默认 thesis 行为 ──
        self._h1_pat = re.compile(h1_pattern) if h1_pattern else None
        self._front_skip = front_skip_headings

        # 自动加载持久化反馈规则
        self._load_overrides()

        # ── 创建备份（回滚保险 + 撤销历史栈）──
        from datetime import datetime
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        # 备份放在 output/ 下，按时间戳命名 → 支持撤销历史栈
        backup_dir = Path(__file__).resolve().parent.parent / "output"
        backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / (self._target_path.stem + f".earlyz_backup_{ts}")
        self._backup_path = backup
        try:
            shutil.copy2(self._target_path, backup)
        except OSError as e:
            # 回退到旧路径（兼容）
            backup_fallback = self._target_path.parent / (self._target_path.stem + ".earlyz_backup")
            self._backup_path = backup_fallback
            try:
                shutil.copy2(self._target_path, backup_fallback)
            except OSError as e2:
                print(f"  [WARN] 无法创建备份: {e2}")
                self._backup_path = None

        logs = []

        try:
            # ── Step 1: SpecReader / TemplateLoader ──
            logs.append("=" * 60)
            logs.append("STEP 1/5: 加载排版规则")
            logs.append("=" * 60)

            if template_name:
                # 内置 YAML 模板
                from .template_loader import load_template
                self._spec_rules = load_template(template_name)
                logs.append(f"  来源: 内置模板 '{template_name}'")
            elif self._spec_path and self._spec_path.exists():
                # 用户上传的 .docx 规范文件
                self._spec_rules = read_spec(self._spec_path)
                logs.append(f"  来源: 规范文件 '{self._spec_path.name}'")
            else:
                # 兜底：默认 thesis 模板
                from .template_loader import load_template
                self._spec_rules = load_template("thesis")
                logs.append(f"  来源: 默认模板 'thesis' (无规范文件)")
            logs.append(f"  规范规则: {list(self._spec_rules.keys())}")

            if "h1" in self._spec_rules:
                h1 = self._spec_rules["h1"]
                logs.append(f"  H1: {h1.get('font_east')} {h1.get('font_size_pt')}pt bold={h1.get('bold')}")

            if "body" in self._spec_rules:
                b = self._spec_rules["body"]
                logs.append(f"  Body: {b.get('font_east')} {b.get('font_size_pt')}pt")

            # ── Step 2: DocDiscover ──
            logs.append("")
            logs.append("=" * 60)
            logs.append("STEP 2/5: DocDiscover — 发现目标文档结构")
            logs.append("=" * 60)

            self._discover_doc()
            logs.append(f"  节数: {self._section_count}")
            logs.append(f"  样式 ID: {self._style_ids}")

            if self._heading_info:
                logs.append(f"  标题: H1={self._heading_info.get('h1_count', 0)} "
                            f"H2={self._heading_info.get('h2_count', 0)} "
                            f"H3={self._heading_info.get('h3_count', 0)}")

            # ── Step 3: Reconciler ──
            logs.append("")
            logs.append("=" * 60)
            logs.append("STEP 3/5: Reconciler — 对比生成 fix_plan")
            logs.append("=" * 60)

            self._fix_plan = self._reconcile()
            logs.append(f"  fix_plan 条目: {len(self._fix_plan)}")

            for i, action in enumerate(self._fix_plan):
                action_type = action.get("action", "?")
                params = action.get("params", {})
                brief = _brief_action(action_type, params)
                logs.append(f"    #{i}: {brief}")

            # ── Step 4: Writer ──
            logs.append("")
            logs.append("=" * 60)
            logs.append("STEP 4/5: Writer — 执行 fix_plan")
            logs.append("=" * 60)

            # 纯 OOXML 路径：直接修改磁盘文件
            logs.append("  → 使用 Python OOXML 直写磁盘")
            if self._output_path != self._target_path:
                shutil.copy2(self._target_path, self._output_path)

            try:
                writer_logs = apply_fixes(self._fix_plan, self._output_path)
            except Exception as we:
                logs.append(f"  [FAIL] Writer 异常: {we}")
                writer_logs = [f"[FAIL] {we}"]

            for line in writer_logs:
                logs.append(f"  {line}")

            fixed_count = sum(1 for l in writer_logs if l.startswith("[OK"))
            failed_count = sum(1 for l in writer_logs if l.startswith("[FAIL"))

            # ── Step 5: Fixer ──
            logs.append("")
            logs.append("=" * 60)
            logs.append("STEP 5/5: Fixer — 诊断执行结果")
            logs.append("=" * 60)

            issues = diagnose(self._fix_plan, self._output_path)
            stats = fixer_summary(issues)

            logs.append(f"  诊断结果: {stats['total']} 个问题")
            for code, count in stats["by_code"].items():
                logs.append(f"    {code}: {count}")

            if not stats["passed"]:
                for iss in issues:
                    logs.append(f"  {iss}")

            # ── 结果 ──
            result = AgentResult(
                plan=self._fix_plan,
                issues=issues,
                fixed_count=fixed_count,
                remaining=sum(1 for issue in issues if issue.severity == "error"),
                output_path=self._output_path,
                logs=logs,
            )

            # ── Step 6: Enforce ──
            if print_mode:
                logs.append("")
                logs.append("=" * 60)
                logs.append("STEP 6/6: Enforce — 打印版奇数页强制")
                logs.append("=" * 60)
                print_output = Path(output_print) if output_print else \
                    self._output_path.parent / (self._output_path.stem + "_print.docx")
                lo_path = libreoffice_path or "D:/LibreOffice/program/soffice.exe"
                try:
                    print_result = self._enforce_odd_pages(self._output_path, print_output, lo_path, logs)
                    result.output_print = print_output
                    from .print_validator import validate_print_output

                    final_issues = validate_print_output(
                        print_output,
                        source_docx=self._target_path,
                        libreoffice_path=lo_path,
                        section_pages=print_result.get("section_pages"),
                    )
                    result.issues.extend(final_issues)
                    result.remaining = sum(
                        1 for issue in result.issues if issue.severity == "error"
                    )
                    logs.append(
                        f"  [print] 最终门禁: {'通过' if not final_issues else '失败'}"
                    )
                    for issue in final_issues:
                        logs.append(f"  {issue}")
                except Exception as ee:
                    issue = FixerDiagnostic(
                        code="PRINT_FINALIZER_FAILED",
                        action_index=-1,
                        severity="error",
                        detail=f"打印版 finalizer/验收失败: {ee}",
                    )
                    result.issues.append(issue)
                    result.remaining += 1
                    logs.append(f"  {issue}")

            # ── 打印日志 ──
            for line in logs:
                print(line)

            return result

        except Exception as e:
            # ── 回滚：恢复备份 ──
            print(f"\n{'='*60}")
            print(f"[FAIL] Pipeline 异常: {e}")
            print(f"{'='*60}")
            if self._backup_path and self._backup_path.exists():
                try:
                    shutil.copy2(self._backup_path, self._target_path)
                    print(f"  [OK] 已从备份恢复原文件")
                except OSError as rollback_error:
                    print(f"  [FAIL] 回滚失败: {rollback_error}")
                    print(f"  备份文件: {self._backup_path}")
            import traceback
            traceback.print_exc()
            raise


    def _discover_doc(self) -> None:
        """使用 doc_discover 发现目标文档结构"""
        from .doc_discover import discover_doc

        doc_state = discover_doc(self._target_path)

        # 节数
        self._section_count = len(doc_state.get('sections', []))

        # 标题统计
        headings = doc_state.get('headings', [])
        h1 = [h for h in headings if h.get('level') == 1]
        h2 = [h for h in headings if h.get('level') == 2]
        h3 = [h for h in headings if h.get('level') == 3]

        self._heading_info = {
            "h1_count": len(h1),
            "h2_count": len(h2),
            "h3_count": len(h3),
            "h1_texts": [h['text'] for h in h1],
        }

        # 样式 ID 映射
        self._style_ids = {
            "h1": self._spec_rules.get("h1_style_id", "1"),
            "h2": self._spec_rules.get("h2_style_id", "20"),
            # 目标文档常用 body 样式 ID；规范模板的 'Normal' 映射到 'a8'
            "body": self._spec_rules.get("body_style_id", "a8"),
        }
        # 如果规范模板返回 'Normal' 但目标文档用 'a8'，自动修正
        if self._style_ids["body"] == "Normal":
            self._style_ids["body"] = "a8"

    def _reconcile(self) -> list[dict]:
        """对比规范规则与文档结构，生成 fix_plan。

        策略:
        1. 样式修改：将规范中的 H1/H2/Body 格式应用到目标文档
        2. 节类型：确保所有 sectPr 的 type 为 nextPage
        3. 页眉字体：设置 header XML 中的 rFonts
        4. 页码：在 footer XML 中添加页码域
        5. 清理：移除嵌入段落中的多余 sectPr（特别是 oddPage）
        """
        plan: list[dict] = []

        # ── 1. 样式修改 ──
        self._reconcile_styles(plan)

        # ── 2. 节类型修改 ──
        self._reconcile_section_types(plan)

        # ── 3. 页眉文件独立化（先建立最终 section 结构）──
        # 该步骤会在 reconcile 阶段直接插入缺失的 sectPr。所有按
        # section index 生成的 action 必须放在它之后，否则新增 sections
        # 会令页码/页脚引用落到错误的节。
        self._reconcile_header_files(plan)

        # ── 4. 页眉字体 ──
        self._reconcile_header_fonts(plan)

        # ── 4a. 页码（基于最终 section 结构）──
        self._reconcile_page_numbers(plan)

        # ── 4b. 页脚链接（基于最终 section 结构）──
        self._reconcile_footer_links(plan)

        # ── 4b1. 序号普通化：清除样式层/段落层自动编号（numPr），
        # 编号文字一律为普通文本（用户要求：不做自动编号特殊处理）
        plan.append({"action": "strip_style_numbering", "params": {}})

        # ── 4b2. OLE 嵌入对象（如 Visio 流程图）转普通图片：
        # 用户机器无对应程序时 Word 只显示占位符，图片不可见
        plan.append({"action": "convert_ole_to_image", "params": {}})

        # ── 4c. 目录条目样式化：PAGEREF 条目 → 书签 → 标题级别 → pStyle ──
        # （学校模板目录条目常无 pStyle，TOC1/2/3 样式修改不生效；
        #   按书签定位标题文字、按编号模式定级，给条目补 pStyle）
        self._reconcile_toc_entries(plan)

        # ── 4d. 确保 TOC 样式有右对齐点线制表位 ──
        # （学校模板 TOC2/3 常缺 tabs，二级条目无点线引导 → 不像标准目录）
        self._ensure_toc_tabs(plan)

        # ── 4e. 内容级格式化：识别标题/关键词/正文 → 按模板写直接格式 ──
        # （纯文本/无格式文档：段落无 pPr/rPr，样式级修正不生效，
        #   按内容角色直接写入段落与 run 格式）
        self._reconcile_content_formats(plan)

        # ── 5. 清理多余 sectPr（仅在确认有重复时才做）
        # 注意：python-docx 把 sectPr 嵌入内容段落是正常的，不能全删
        # 只在文档本身已带重复分节符（而非 python-docx 的常规嵌入）时才清理
        # self._reconcile_extra_sectpr(plan)

        # ── 6. TOC 样式（目录字体/行间距）──
        self._reconcile_toc(plan)

        # ── 7. 图片段落保护 ──
        self._reconcile_images(plan)

        # ── 8. 表格格式 ──
        self._reconcile_tables(plan)

        # ── 9. 段间距/行间距强制 ──
        self._reconcile_paragraph_spacing(plan)

        # ── 10. 列表编号一致性 ──
        self._reconcile_list_numbering(plan)

        # ── 11. 页边距检查 ──
        self._reconcile_page_margins(plan)

        # ── 应用用户覆盖 ──
        self._apply_user_overrides(plan)

        return plan

    def _reconcile_styles(self, plan: list[dict]) -> None:
        """从 spec_rules 生成样式修改 actions"""
        # H1 样式
        h1_rules = self._spec_rules.get("h1", {})
        if h1_rules:
            h1_params = {"style_id": self._style_ids.get("h1", "1")}
            _copy_format_params(h1_rules, h1_params)
            if len(h1_params) > 1:  # 除了 style_id 还有别的
                plan.append({"action": "set_style", "params": h1_params})

        # H2 样式
        h2_rules = self._spec_rules.get("h2", {})
        if h2_rules:
            h2_params = {"style_id": self._style_ids.get("h2", "20")}
            _copy_format_params(h2_rules, h2_params)
            if len(h2_params) > 1:
                plan.append({"action": "set_style", "params": h2_params})

        # H3 样式
        h3_rules = self._spec_rules.get("h3", {})
        if h3_rules:
            h3_params = {"style_id": "30"}  # 默认 Heading 3
            _copy_format_params(h3_rules, h3_params)
            if len(h3_params) > 1:
                plan.append({"action": "set_style", "params": h3_params})

        # Body 样式
        body_rules = self._spec_rules.get("body", {})
        if body_rules:
            body_params = {"style_id": self._style_ids.get("body", "a8")}
            _copy_format_params(body_rules, body_params)
            if len(body_params) > 1:
                plan.append({"action": "set_style", "params": body_params})

    def _reconcile_section_types(self, plan: list[dict]) -> None:
        """确保所有 sectPr 的 type 为 nextPage（排除 oddPage 等）"""
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))

        sects = list(root.iter(f"{{{W}}}sectPr"))
        for i, sp in enumerate(sects):
            type_el = sp.find(f"{{{W}}}type")
            current = type_el.get(f"{{{W}}}val") if type_el is not None else None

            # oddPage → nextPage
            if current == "oddPage":
                plan.append({
                    "action": "set_sectpr_type",
                    "params": {"section_index": i, "val": "nextPage"},
                })

    def _reconcile_header_fonts(self, plan: list[dict]) -> None:
        """设置 header XML 文件中的字体（使用规范中的 body 字体作为参考）"""
        body_rules = self._spec_rules.get("body", {})
        font_east = body_rules.get("font_east", "宋体")
        font_ascii = body_rules.get("font_ascii", "Times New Roman")

        # 页眉字号：从规范 header_format 读，读不到 fallback 到 10.5pt(小四)=21 half-points
        hdr_fmt = self._spec_rules.get("header_format", {}) or {}
        hdr_size_pt = hdr_fmt.get("font_size_pt")
        header_font_size = str(int(round(hdr_size_pt * 2))) if hdr_size_pt else "21"

        with zipfile.ZipFile(self._target_path, "r") as z:
            header_names = [n for n in z.namelist() if "header" in n and n.endswith(".xml")]

        for hdr_name in header_names:
            plan.append({
                "action": "set_header_font",
                "params": {
                    "header_path": hdr_name,
                    "font_ascii": font_ascii,
                    "font_eastAsia": font_east,
                    "font_size": header_font_size,
                },
            })

    def _reconcile_page_numbers(self, plan: list[dict]) -> None:
        """添加页码到 footer XML 文件 + 设置罗马/阿拉伯格式。"""
        fmt = "第{PAGE}页"  # 默认格式

        if "page_number_format" in self._user_overrides:
            fmt = self._user_overrides["page_number_format"]

        # 从规范模板读取页码对齐方式
        footer_fmt = self._spec_rules.get("footer_format", {}) or {}
        alignment = footer_fmt.get("alignment", "right")  # 中文论文默认右对齐

        with zipfile.ZipFile(self._target_path, "r") as z:
            footer_names = [n for n in z.namelist() if "footer" in n and n.endswith(".xml")]

        body_rules = self._spec_rules.get("body", {})
        font_ascii = body_rules.get("font_ascii", "Times New Roman")

        # 页码字号：从规范 footer_format 读，读不到 fallback 到 9pt(小五)=18 half-points
        ftr_size_pt = footer_fmt.get("font_size_pt")
        footer_font_size = str(int(round(ftr_size_pt * 2))) if ftr_size_pt else "18"

        for ftr_name in footer_names:
            plan.append({
                "action": "add_page_number",
                "params": {
                    "footer_path": ftr_name,
                    "format": fmt,
                    "alignment": alignment,
                    "font_eastAsia": font_ascii,
                    "font_ascii": font_ascii,
                    "font_size": footer_font_size,
                },
            })

        # ── 页码格式 ──
        # 郑重声明 = 前部 (同封面)，无页码
        # 摘要→目录 = 大罗马
        # 正文（第一个编号章起）= 阿拉伯从1开始

        # 自行构建 section_sectpr_map（_reconcile_header_files 在后面才执行）
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body = root.find(f"{{{W}}}body")

        h1_pat = re.compile(
            r'^(?:封面|郑\s*重\s*声\s*明|郑重声明|摘\s*要|ABSTRACT|'
                        r'目\s*录|目录|\d+[\u4e00-\u9fff]|'
                        r'第\s*[一二三四五六七八九十百\d]+\s*章|'
                        r'结\s*论|结论|参考\s*文献|参考文献|致\s*谢|致谢|'
                        r'附\s*录|附录)'
        )
        h1_positions = []
        for i, child in enumerate(body):
            paras = []
            if child.tag == f"{{{W}}}p":
                paras = [child]
            elif child.tag == f"{{{W}}}sdt":
                sdt_content = child.find(f"{{{W}}}sdtContent")
                if sdt_content is not None:
                    paras = sdt_content.findall(f"{{{W}}}p")
            for para in paras:
                txt = ''.join(t.text or '' for t in para.iter(f"{{{W}}}t")).strip()
                if not txt:
                    continue
                norm = re.sub(r'\s+', '', txt)
                if not h1_pat.match(norm):
                    continue
                # 目录条目排除：带非默认 pStyle（TOC1/2/3 等）的段跳过
                pPr0 = para.find(f'{{{W}}}pPr')
                ps0 = pPr0.find(f'{{{W}}}pStyle') if pPr0 is not None else None
                sid0 = ps0.get(f'{{{W}}}val', '') if ps0 is not None else ''
                if sid0 and sid0 not in ('Normal', 'a', 'a0', 'a8'):
                    continue
                # sdt 内的"第X章"段 = 目录条目（正文章标题在 body 直接子元素）
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) \
                        and para.getparent().tag == f'{{{W}}}sdtContent':
                    continue
                # "第X章"长段落（>30字）= 章节引言（"第一章：绪论。阐述…"），非标题
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) and len(norm) > 30:
                    continue
                # 尾随页码/罗马数字排除（如"致谢I"）；"第X章"正文章标题
                # 允许尾随 PAGEREF 页码残留（"绪论1"——源文档目录超链接尾巴）
                if re.search(r'[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM\d]+$', norm) \
                        and not re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm):
                    continue
                h1_positions.append((i, txt))

        sectpr_map = []
        last_heading = ""
        phys_sectpr_idx = 0
        for child_idx, child in enumerate(body):
            sp = None
            if child.tag == f"{{{W}}}sectPr":
                sp = child
            elif child.tag == f"{{{W}}}p":
                pp = child.find(f"{{{W}}}pPr")
                if pp is not None:
                    sp = pp.find(f"{{{W}}}sectPr")
            if sp is not None:
                heading_text = ""
                for hi, ht in reversed(h1_positions):
                    if hi < child_idx:
                        heading_text = ht
                        break
                if heading_text and heading_text != last_heading:
                    sectpr_map.append((phys_sectpr_idx, heading_text))
                    last_heading = heading_text
                phys_sectpr_idx += 1

        body_start_phys = None
        toc_end_phys = None
        front_declaration_phys = None  # 郑重声明的 phys index
        for phys_idx, heading in sectpr_map:
            h_norm = re.sub(r'\s+', '', heading)
            if "目录" in h_norm:
                toc_end_phys = phys_idx
            if "郑重声明" in h_norm or "郑重" in heading:
                front_declaration_phys = phys_idx
            if body_start_phys is None and re.match(r'\d+[\u4e00-\u9fff]', h_norm):
                body_start_phys = phys_idx

        # 摘要→目录 → 大罗马（跳过郑重声明，它无页码）
        for phys_idx, heading in sectpr_map:
            h_norm = re.sub(r'\s+', '', heading)
            if toc_end_phys is not None and phys_idx <= toc_end_phys:
                # 郑重声明不设页码格式
                if front_declaration_phys is not None and phys_idx == front_declaration_phys:
                    continue
                p = {"section_index": phys_idx, "fmt": "upperRoman"}
                if phys_idx == (front_declaration_phys or 0) + 1:
                    p["start"] = 1  # 摘要 = I（郑重声明后的第一节）
                plan.append({"action": "set_page_number_type", "params": p})

        # 第一个 body 节 → 阿拉伯从1开始
        if body_start_phys is not None:
            plan.append({
                "action": "set_page_number_type",
                "params": {"section_index": body_start_phys, "fmt": "decimal", "start": 1},
            })

        # 后续 body 节 → 阿拉伯，继续编号
        for phys_idx, heading in sectpr_map:
            if body_start_phys is not None and phys_idx > body_start_phys:
                plan.append({
                    "action": "set_page_number_type",
                    "params": {"section_index": phys_idx, "fmt": "decimal"},
                })

    def _reconcile_footer_links(self, plan: list[dict]) -> None:
        """为每节 sectPr 添加 footerReference，确保页码实际显示。

        前置节（封面/郑重声明/版权授权，无 governing H1）不设页脚页码；
        有 H1 的正文节从摘要起添加 footerReference。
        历史 bug：硬编码 range(2,14) + 只清节0/1——目标文档若封面后有
        声明/授权等多节，会被错误加上页码。
        """
        if not self._target_path:
            return
        import zipfile as _zipfile
        with _zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body = root.find(f"{{{W}}}body")

        h1_pat = re.compile(
            r'^(?:封面|郑\s*重\s*声\s*明|郑重声明|摘\s*要|ABSTRACT|'
            r'目\s*录|目录|\d+[\u4e00-\u9fff]|'
            r'结\s*论|结论|参考\s*文\s*献|参考文献|致\s*谢|致谢|'
            r'附\s*录|附录)'
        )
        # 收集 H1（sdt 全段遍历 + 排除目录条目——与页眉逻辑同规则）
        h1_positions = []
        for i, child in enumerate(body):
            paras = []
            if child.tag == f"{{{W}}}p":
                paras = [child]
            elif child.tag == f"{{{W}}}sdt":
                sdt_content = child.find(f"{{{W}}}sdtContent")
                if sdt_content is not None:
                    paras = sdt_content.findall(f"{{{W}}}p")
            for para in paras:
                txt = ''.join(t.text or '' for t in para.iter(f"{{{W}}}t")).strip()
                if not txt:
                    continue
                norm = re.sub(r'\s+', '', txt)
                if not h1_pat.match(norm):
                    continue
                # 目录条目排除：带非默认 pStyle（TOC1/2/3 等）的段跳过
                pPr0 = para.find(f'{{{W}}}pPr')
                ps0 = pPr0.find(f'{{{W}}}pStyle') if pPr0 is not None else None
                sid0 = ps0.get(f'{{{W}}}val', '') if ps0 is not None else ''
                if sid0 and sid0 not in ('Normal', 'a', 'a0', 'a8'):
                    continue
                # sdt 内的"第X章"段 = 目录条目（正文章标题在 body 直接子元素）
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) \
                        and para.getparent().tag == f'{{{W}}}sdtContent':
                    continue
                # "第X章"长段落（>30字）= 章节引言（"第一章：绪论。阐述…"），非标题
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) and len(norm) > 30:
                    continue
                # 尾随页码/罗马数字排除（如"致谢I"）；"第X章"正文章标题
                # 允许尾随 PAGEREF 页码残留（"绪论1"——源文档目录超链接尾巴）
                if re.search(r'[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM\d]+$', norm) \
                        and not re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm):
                    continue
                h1_positions.append((i, txt))

        sects_in_order = []
        for child_idx, child in enumerate(body):
            sp = None
            if child.tag == f"{{{W}}}sectPr":
                sp = child
            elif child.tag == f"{{{W}}}p":
                pp = child.find(f"{{{W}}}pPr")
                if pp is not None:
                    sp = pp.find(f"{{{W}}}sectPr")
            if sp is not None:
                sects_in_order.append((child_idx, sp))

        for si, (child_idx, sp) in enumerate(sects_in_order):
            governing = False
            for h1_idx, _h1_txt in reversed(h1_positions):
                if h1_idx < child_idx:
                    governing = True
                    break
            if governing:
                plan.append({
                    "action": "add_footer_reference",
                    "params": {"section_index": si},
                })
            else:
                # 前置节（封面/声明/授权）：无页眉也无页码
                plan.append({
                    "action": "clear_section_headers",
                    "params": {"section_index": si},
                })
                plan.append({
                    "action": "clear_section_footers",
                    "params": {"section_index": si},
                })

    def _ocr_section_audit(self, libreoffice_path: str = None) -> list:
        """Phase 0: OCR 辅助检测 — 发现 OOXML H1 正则遗漏的视觉标题。

        将文档转 PDF → OCR 扫描所有页 → 检测页顶区域的标题级文字
        → 与 OOXML H1 列表对比 → 返回 OCR 发现但 OOXML 遗漏的标题。

        作为 OOXML 拆分的兜底方案：当模板中的标题没有标准样式标记
        （如 ABSTRACT 只是加粗段落而非 Heading 1），OOXML 层检测不到，
        但 OCR 可以看到渲染后的视觉标题。
        """
        # ocr_observer 模块不存在 → 直接跳过（省去 LibreOffice 转换 ~47s）
        try:
            from ocr_observer import OcrObserver  # noqa: F401
        except ImportError:
            return []
        import subprocess

        libreoffice_path = libreoffice_path or getattr(self, '_libreoffice_path', None)
        if not libreoffice_path:
            return []

        lo = Path(libreoffice_path)
        if not lo.exists():
            return []

        src = self._target_path
        try:
            # ── 转 PDF ──
            pdf_path = src.parent / f"{src.stem}_ocr_audit.pdf"
            result = subprocess.run(
                [str(lo), '--headless', '--convert-to', 'pdf',
                 '--outdir', str(src.parent), str(src)],
                capture_output=True, text=True, timeout=120,
            )
            if result.returncode != 0 or not pdf_path.exists():
                return []

            # ── PDF → PNG → OCR ──
            from ocr_observer import OcrObserver
            obs = OcrObserver(model_type='medium')
            audits = obs.audit_docx(src, dpi=120, verbose=False)
            if not audits:
                return []

            # ── 提取页顶区域标题候选 ──
            page_height = getattr(audits[0], 'page_height', None) or 842
            body_top_max_y = page_height * 0.30
            header_max_y = page_height * 0.15
            max_heading_len = 20

            page_headings = {}
            for audit in audits:
                pn = audit.page_index
                candidates = []
                for region in audit.body_texts:
                    if header_max_y < region.center_y < body_top_max_y:
                        txt = region.text.strip()
                        if 1 <= len(txt) <= max_heading_len:
                            if txt[-1] not in '.。，,;；：:':
                                candidates.append(txt)
                if candidates:
                    page_headings[pn] = candidates

            # ── 收集 OOXML H1 列表 ──
            h1_norm = set()
            with zipfile.ZipFile(src, 'r') as z:
                root = etree.fromstring(z.read('word/document.xml'))
            body = root.find(f'{{{W}}}body')
            h1_pat = re.compile(
                r'^(?:封面|郑\s*重\s*声\s*明|摘\s*要|ABSTRACT|'
                r'目\s*录|目录|\d+[一-鿿]|'
                r'结\s*论|结论|参考\s*文献|参考文献|致\s*谢|致谢|'
                r'附\s*录|附录)'
            )
            for child in body:
                para = None
                if child.tag == f'{{{W}}}p':
                    para = child
                elif child.tag == f'{{{W}}}sdt':
                    sc = child.find(f'{{{W}}}sdtContent')
                    if sc is not None:
                        para = sc.find(f'{{{W}}}p')
                if para is not None:
                    txt = ''.join(t.text or '' for t in para.iter(f'{{{W}}}t')).strip()
                    if txt:
                        norm = re.sub(r'\s+', '', txt)
                        if h1_pat.match(norm):
                            h1_norm.add(norm)

            # ── 对比：OCR 有但 OOXML 没有的标题 ──
            missed = []
            for pn, candidates in page_headings.items():
                for c in candidates:
                    c_norm = re.sub(r'\s+', '', c)
                    if c_norm and c_norm not in h1_norm:
                        if (len(c_norm) >= 2
                            and not c_norm.isdigit()
                            and not all(ord(ch) < 128 for ch in c_norm if ch.isalpha())):
                            missed.append(c)

            # 清理临时 PDF
            try:
                pdf_path.unlink()
            except OSError:
                pass

            return missed

        except Exception as e:
            print(f"  [OCR audit] 跳过: {e}")
            return []


    def _reconcile_header_files(self, plan: list[dict]) -> None:
        """为每节创建独立 header 文件。"

        检测共享 sectPr 的 H1（如摘要→ABSTRACT），先插入分节符，再创建独立 header。
        全部在 reconcile 阶段完成——不依赖 Writer 执行顺序。
        """
        font_east = self._spec_rules.get('body', {}).get('font_east', '宋体')
        font_ascii = self._spec_rules.get('body', {}).get('font_ascii', 'Times New Roman')

        # ═══ Phase 0: OCR 辅助检测（兜底方案） ═══
        ocr_missed = self._ocr_section_audit()
        if ocr_missed:
            print(f"  [OCR] 发现 OOXML 遗漏的视觉标题: {ocr_missed}")

        # ═══ Phase 1: 检测共享 sectPr 的 H1，直接插入分节符 ═══
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body = root.find(f"{{{W}}}body")

        h1_pat = re.compile(
            r'^(?:封面|郑\s*重\s*声\s*明|郑重声明|摘\s*要|ABSTRACT|'
                        r'目\s*录|目录|\d+[\u4e00-\u9fff]|'
                        r'第\s*[一二三四五六七八九十百\d]+\s*章|'
                        r'结\s*论|结论|参考\s*文献|参考文献|致\s*谢|致谢|'
                        r'附\s*录|附录)'
        )
        h1_positions = []
        for i, child in enumerate(body):
            paras = []
            if child.tag == f"{{{W}}}p":
                paras = [child]
            elif child.tag == f"{{{W}}}sdt":
                sdt_content = child.find(f"{{{W}}}sdtContent")
                if sdt_content is not None:
                    paras = sdt_content.findall(f"{{{W}}}p")
            for para in paras:
                txt = ''.join(t.text or '' for t in para.iter(f"{{{W}}}t")).strip()
                if not txt:
                    continue
                norm = re.sub(r'\s+', '', txt)
                if not h1_pat.match(norm):
                    continue
                # 目录条目排除：带非默认 pStyle（TOC1/2/3 等）的段跳过
                pPr0 = para.find(f'{{{W}}}pPr')
                ps0 = pPr0.find(f'{{{W}}}pStyle') if pPr0 is not None else None
                sid0 = ps0.get(f'{{{W}}}val', '') if ps0 is not None else ''
                if sid0 and sid0 not in ('Normal', 'a', 'a0', 'a8'):
                    continue
                # sdt 内的"第X章"段 = 目录条目（正文章标题在 body 直接子元素）
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) \
                        and para.getparent().tag == f'{{{W}}}sdtContent':
                    continue
                # "第X章"长段落（>30字）= 章节引言（"第一章：绪论。阐述…"），非标题
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) and len(norm) > 30:
                    continue
                # 尾随页码/罗马数字排除（如"致谢I"）；"第X章"正文章标题
                # 允许尾随 PAGEREF 页码残留（"绪论1"——源文档目录超链接尾巴）
                if re.search(r'[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM\d]+$', norm) \
                        and not re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm):
                    continue
                h1_positions.append((i, txt))

        sects_in_order = []
        for child_idx, child in enumerate(body):
            sp = None
            if child.tag == f"{{{W}}}sectPr":
                sp = child
            elif child.tag == f"{{{W}}}p":
                pp = child.find(f"{{{W}}}pPr")
                if pp is not None:
                    sp = pp.find(f"{{{W}}}sectPr")
            if sp is not None:
                sects_in_order.append((child_idx, sp))

        # 检测共享 sectPr 的 H1
        h1_to_sectpr = {}
        for si, (child_idx, sp) in enumerate(sects_in_order):
            for h1_idx, h1_txt in h1_positions:
                if h1_idx < child_idx:
                    if h1_idx not in h1_to_sectpr or child_idx < h1_to_sectpr[h1_idx][1]:
                        h1_to_sectpr[h1_idx] = (si, child_idx, h1_txt)

        # 找需要拆分的 H1 对
        splits = []
        for i in range(len(h1_positions)):
            h1_idx_a, h1_txt_a = h1_positions[i]
            if h1_idx_a not in h1_to_sectpr:
                continue
            si_a = h1_to_sectpr[h1_idx_a][0]
            for j in range(i + 1, len(h1_positions)):
                h1_idx_b, h1_txt_b = h1_positions[j]
                if h1_idx_b not in h1_to_sectpr:
                    continue
                if h1_to_sectpr[h1_idx_b][0] == si_a and h1_txt_a != h1_txt_b:
                    splits.append(h1_txt_b)
                    break

        # ── OCR 辅助拆分：将 OCR 发现的遗漏标题注入 splits ──
        for missed_heading in ocr_missed:
            norm_missed = re.sub(r'\s+', '', missed_heading)
            # 避免重复
            if not any(re.sub(r'\s+', '', s) == norm_missed for s in splits):
                splits.append(missed_heading)

        # ── 封面拆分：如果第一段包含封面内容 + 第一个 H1，在 H1 前插分节符 ──
        if h1_positions:
            first_h1_idx, first_h1_txt = h1_positions[0]
            if first_h1_idx in h1_to_sectpr:
                si_first = h1_to_sectpr[first_h1_idx][0]
                # 如果第一个 H1 在第一个 sectPr 中，且前面有足够的内容（封面页）
                if si_first == 0 and first_h1_idx > 3:
                    # 封面本身不是 H1，但内容在第一个 section 中
                    # 需要拆分：封面独立一节，郑重声明另起一节
                    splits.insert(0, first_h1_txt)

        # 直接插入分节符（在 reconcile 阶段，不经过 Writer）
        inserted = 0
        for heading_text in splits:
            for child in list(body):
                if child.tag == f"{{{W}}}p":
                    txt = ''.join(t.text or '' for t in child.iter(f"{{{W}}}t")).strip()
                    if re.sub(r'\s+', '', txt) == re.sub(r'\s+', '', heading_text):
                        # 新的 nextPage 分节已经负责换页；如果标题段还保留
                        # 源文档的分页符/pageBreakBefore，Word 会先建立新节，
                        # 再额外翻一页，产生“只有页眉页码的空白页”。
                        for br in list(child.findall(f'.//{{{W}}}br')):
                            if br.get(f"{{{W}}}type") == "page":
                                parent = br.getparent()
                                parent.remove(br)
                        child_pPr = child.find(f"{{{W}}}pPr")
                        page_break_before = (
                            child_pPr.find(f"{{{W}}}pageBreakBefore")
                            if child_pPr is not None else None
                        )
                        if page_break_before is not None:
                            child_pPr.remove(page_break_before)

                        new_sp = etree.Element(f"{{{W}}}p")
                        new_pPr = etree.SubElement(new_sp, f"{{{W}}}pPr")
                        sectPr_el = etree.SubElement(new_pPr, f"{{{W}}}sectPr")
                        etree.SubElement(sectPr_el, f"{{{W}}}type", {f"{{{W}}}val": "nextPage"})
                        etree.SubElement(sectPr_el, f"{{{W}}}pgSz", {f"{{{W}}}w": "11906", f"{{{W}}}h": "16838"})
                        child.addprevious(new_sp)
                        inserted += 1
                        break

        if inserted > 0:
            new_xml = etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)
            tmp = str(self._target_path) + '.split_tmp'
            try:
                with zipfile.ZipFile(self._target_path) as zin:
                    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zout:
                        for item in zin.infolist():
                            data = zin.read(item.filename)
                            if item.filename == 'word/document.xml':
                                data = new_xml
                            zout.writestr(item, data)
                shutil.move(tmp, str(self._target_path))
            finally:
                # 异常或 move 失败时清理残留——残留文件会被用户下载流程
                # 误识别为「最新产物」/ 被 Word 打开时检测到外部改动弹窗
                if Path(tmp).exists():
                    try:
                        Path(tmp).unlink()
                    except OSError:
                        pass

        # ═══ Phase 2: 重新读取，计算正确的 section_headers ═══
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body = root.find(f"{{{W}}}body")

        # 重建 sects_in_order
        sects_in_order = []
        for child_idx, child in enumerate(body):
            sp = None
            if child.tag == f"{{{W}}}sectPr":
                sp = child
            elif child.tag == f"{{{W}}}p":
                pp = child.find(f"{{{W}}}pPr")
                if pp is not None:
                    sp = pp.find(f"{{{W}}}sectPr")
            if sp is not None:
                sects_in_order.append((child_idx, sp))

        # 重建 h1_positions（sdt 全段遍历 + 排除目录条目）
        h1_positions = []
        for i, child in enumerate(body):
            paras = []
            if child.tag == f"{{{W}}}p":
                paras = [child]
            elif child.tag == f"{{{W}}}sdt":
                sdt_content = child.find(f"{{{W}}}sdtContent")
                if sdt_content is not None:
                    paras = sdt_content.findall(f"{{{W}}}p")
            for para in paras:
                txt = ''.join(t.text or '' for t in para.iter(f"{{{W}}}t")).strip()
                if not txt:
                    continue
                norm = re.sub(r'\s+', '', txt)
                if not h1_pat.match(norm):
                    continue
                # 目录条目排除：带非默认 pStyle（TOC1/2/3 等）的段跳过
                pPr0 = para.find(f'{{{W}}}pPr')
                ps0 = pPr0.find(f'{{{W}}}pStyle') if pPr0 is not None else None
                sid0 = ps0.get(f'{{{W}}}val', '') if ps0 is not None else ''
                if sid0 and sid0 not in ('Normal', 'a', 'a0', 'a8'):
                    continue
                # sdt 内的"第X章"段 = 目录条目（正文章标题在 body 直接子元素）
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) \
                        and para.getparent().tag == f'{{{W}}}sdtContent':
                    continue
                # "第X章"长段落（>30字）= 章节引言（"第一章：绪论。阐述…"），非标题
                if re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm) and len(norm) > 30:
                    continue
                # 尾随页码/罗马数字排除（如"致谢I"）；"第X章"正文章标题
                # 允许尾随 PAGEREF 页码残留（"绪论1"——源文档目录超链接尾巴）
                if re.search(r'[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM\d]+$', norm) \
                        and not re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm):
                    continue
                h1_positions.append((i, txt))

        # 为每个 sectPr 匹配 governing H1（向前搜索）
        # 封面/郑重声明区域不设页眉
        FRONT_SKIP_HEADER = {'封面', '郑重声明', '毕业设计'}
        section_headers = []
        for si, (child_idx, sp) in enumerate(sects_in_order):
            heading_text = None
            for h1_idx, h1_txt in reversed(h1_positions):
                if h1_idx < child_idx:
                    heading_text = h1_txt
                    break
            if heading_text:
                norm = re.sub(r'\s+', '', heading_text)
                # 封面/郑重声明不设页眉（它们的空白页应干净）
                even = None
                if norm in FRONT_SKIP_HEADER:
                    heading_text = None  # 跳过
                if heading_text:
                    # 标准化页眉文字: 去空格 + 去章节编号前缀 + 截断
                    # （标题段可能含正文，如"结论与展望。总结研究成果…"——只取标题核心）
                    header_text = re.sub(r'\s+', '', heading_text)
                    m = re.match(r'^\d+([\u4e00-\u9fff].*)', header_text)
                    if m:
                        header_text = m.group(1)
                    else:
                        m2 = re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章([\u4e00-\u9fff].*)', header_text)
                        if m2:
                            header_text = m2.group(1)
                    trimmed = re.split(r'[。，,；;：]', header_text, 1)[0].strip()
                    if len(trimmed) > 15:
                        trimmed = trimmed[:15]
                    if trimmed:
                        header_text = trimmed
                    section_headers.append({
                        'sectpr_index': si,
                        'default_text': header_text,
                        'even_text': even,
                    })

        if section_headers:
            # 页眉字号：从规范 header_format 读，读不到 fallback 到 10.5pt(小四)=21 half-points
            hdr_fmt = self._spec_rules.get("header_format", {}) or {}
            hdr_size_pt = hdr_fmt.get("font_size_pt")
            header_font_size = str(int(round(hdr_size_pt * 2))) if hdr_size_pt else "21"
            plan.append({
                'action': 'create_section_headers',
                'params': {
                    'section_headers': section_headers,
                    'font_eastAsia': font_east,
                    'font_ascii': font_ascii,
                    'font_size': header_font_size,
                },
            })

    def _enforce_odd_pages(self, src: Path, dst: Path, libreoffice_path: str, logs: list) -> dict:
        """调用 enforce/odd_pages.py，传递正确的 sectPr 索引映射。"""
        from .print_finalizer import enforce_print_layout

        result = enforce_print_layout(
            input_docx=src,
            output_docx=dst,
            libreoffice_path=libreoffice_path,
        )
        logs.extend(f"  [print] {line}" for line in result.get("logs", []))
        if not result.get("success"):
            raise RuntimeError("打印版 finalizer 未通过")
        logs.append(f"  [print] 输出: {result['output']}")
        return result

    def _reconcile_extra_sectpr(self, plan: list[dict]) -> None:
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))

        body = root.find(f"{{{W}}}body")
        if body is None:
            return

        extra_indices = []
        for child in body:
            if child.tag != f"{{{W}}}p":
                continue
            pPr = child.find(f"{{{W}}}pPr")
            if pPr is None:
                continue
            if pPr.find(f"{{{W}}}sectPr") is not None:
                extra_indices.append(len(extra_indices))

        if extra_indices:
            plan.append({
                "action": "remove_extra_sectpr",
                "params": {"preserve_body_sectpr": True},
            })

    def _apply_user_overrides(self, plan: list[dict]) -> None:
        """将用户反馈持久化覆盖到 fix_plan"""
        if not self._user_overrides:
            return

        # 覆盖样式
        for key, override in [
            ("h1_font_east", ("h1", "font_eastAsia")),
            ("h1_font_ascii", ("h1", "font_ascii")),
            ("h1_size_pt", ("h1", "font_size_pt")),
            ("body_font_east", ("body", "font_eastAsia")),
            ("body_font_ascii", ("body", "font_ascii")),
            ("body_size_pt", ("body", "font_size_pt")),
        ]:
            if key in self._user_overrides:
                style_key, param_key = override
                style_id = self._style_ids.get(style_key, "1" if style_key == "h1" else "a8")
                val = self._user_overrides[key]

                # 查找已有 set_style action 或创建新的
                found = False
                for action in plan:
                    if action["action"] == "set_style" and action["params"].get("style_id") == style_id:
                        action["params"][param_key] = val
                        found = True
                        break
                if not found:
                    plan.append({
                        "action": "set_style",
                        "params": {"style_id": style_id, param_key: val},
                    })

        # 覆盖页眉字体
        if "header_font_east" in self._user_overrides or "header_font_ascii" in self._user_overrides:
            for action in plan:
                if action["action"] == "set_header_font":
                    if "header_font_east" in self._user_overrides:
                        action["params"]["font_eastAsia"] = self._user_overrides["header_font_east"]
                    if "header_font_ascii" in self._user_overrides:
                        action["params"]["font_ascii"] = self._user_overrides["header_font_ascii"]

    # ── 6-8. TOC / 图片 / 表格 reconcile ──────────────────

    def _reconcile_toc(self, plan: list[dict]) -> None:
        """从 spec_rules['toc_styles'] 生成 TOC 样式修改 actions。

        使用已有的 set_style action，直接改 TOC1/TOC2/TOC3 的 styles.xml 定义。
        Word 打开文档时自动生效，无需手动更新域。
        """
        toc_spec = self._spec_rules.get('toc_styles', {})
        if not toc_spec:
            return

        for toc_key in ('TOC1', 'TOC2', 'TOC3'):
            fmt = toc_spec.get(toc_key)
            if not fmt:
                continue

            params = {'style_id': toc_key}
            _copy_format_params(fmt, params)
            # 行间距（_copy_format_params 不处理 spacing，需手动加）
            if 'line' in fmt and fmt['line'] is not None:
                params['line'] = int(fmt['line'])
            if 'lineRule' in fmt and fmt['lineRule'] is not None:
                params['lineRule'] = fmt['lineRule']
            if 'left_indent' in fmt and fmt['left_indent'] is not None:
                params['left_indent'] = int(fmt['left_indent'])

            if len(params) > 1:  # 除了 style_id 还有别的
                plan.append({'action': 'set_style', 'params': params})

    def _reconcile_toc_entries(self, plan: list[dict]) -> None:
        """目录条目样式化：给 PAGEREF 目录条目段落补 pStyle=TOC{n}。

        学校模板（如西安理工）的目录条目是域缓存段落，通常无 pStyle——
        即使 styles.xml 的 TOC1/2/3 改了也不生效（Word 按 Normal 渲染）。
        这里按条目的 PAGEREF 书签定位标题段落，按标题文字的编号模式
        判断级别（x.y.z→3、x.y→2、其他→1），生成 set_toc_entry_styles
        action 由 writer 执行。
        """
        try:
            with zipfile.ZipFile(self._target_path, 'r') as z:
                root = etree.fromstring(z.read('word/document.xml'))
        except Exception:
            return

        # 书签 → 标题段落文字
        bookmark_text = {}
        for p in root.iter(f'{{{W}}}p'):
            bms = p.findall(f'.//{{{W}}}bookmarkStart')
            if not bms:
                continue
            txt = ''.join(t.text or '' for t in p.iter(f'{{{W}}}t')).strip()
            for bm in bms:
                name = bm.get(f'{{{W}}}name', '')
                if name.startswith('_Toc'):
                    bookmark_text[name] = txt

        # 目录条目：PAGEREF 域段落 → 书签 → 级别
        entries = []
        for p in root.iter(f'{{{W}}}p'):
            instr = ''.join(t.text or '' for t in p.iter(f'{{{W}}}instrText'))
            m = re.search(r'PAGEREF\s+(_Toc\w+)', instr)
            if not m:
                continue
            bm = m.group(1)
            title = bookmark_text.get(bm, '')
            if not title:
                continue
            level = self._toc_level_for_text(title)
            entries.append({'bookmark': bm, 'style': f'TOC{level}'})

        if entries:
            plan.append({
                'action': 'set_toc_entry_styles',
                'params': {'entries': entries},
            })

    @staticmethod
    def _toc_level_for_text(text: str) -> int:
        """按标题文字编号模式判断目录级别（中文论文惯例）。"""
        norm = re.sub(r'\s+', '', text)
        if re.match(r'^\d+\.\d+\.\d+', norm):
            return 3
        if re.match(r'^\d+\.\d+', norm):
            return 2
        return 1

    def _ensure_toc_tabs(self, plan: list[dict]) -> None:
        """确保 TOC1/2/3 样式都有右对齐点线制表位（标准目录外观）。

        学校模板的 TOC2/TOC3 常缺 w:tabs——二级条目渲染成制表符
        直接连页码（无点线），不像标准 Word 自动目录。
        制表位位置：页面宽度 - 右边距（页码右对齐在内容区右缘）。
        """
        page = self._spec_rules.get('page', {}) or {}
        width = page.get('width', 11906)
        right = page.get('right', 1803)
        pos = width - right
        plan.append({
            'action': 'ensure_toc_tabs',
            'params': {'pos': pos},
        })

    def _reconcile_content_formats(self, plan: list[dict]) -> None:
        """内容级格式化：纯文本/无格式段落按内容角色写直接格式。

        识别（行首+模式匹配，保守）：
        - H1 章标题/大标题："第X章"、"1 绪论"（数字+空格）、
          固定词整段（摘要/ABSTRACT/目录/参考文献/致谢/结论/附录/郑重声明）
        - H2+ 节标题："1.1"、"1.4.1"、"1.4.1.1"（数字编号）
        - 关键词行："关键词：" / "Key words:"
        - 正文：其他

        边界（铁律）：
        - 只处理 body 直接子段落（表格内/sdt 内不动）
        - 跳过 PAGEREF 目录条目（TOC 体系已有）
        - 跳过已有 pStyle 的段落（样式驱动不动）
        - 差异驱动：有格式段落对比目标，不匹配才改；纯文本全改
        """
        h1_rules = self._spec_rules.get("h1", {})
        h2_rules = self._spec_rules.get("h2", {})
        sub_rules = self._spec_rules.get("subheading", {})
        sub2_rules = self._spec_rules.get("subheading2", {})
        item_rules = self._spec_rules.get("item", {})
        body_rules = self._spec_rules.get("body", {})
        ref_rules = self._spec_rules.get("reference", {})
        h1_en_rules = self._spec_rules.get("heading_en", {})
        kw_cn = self._spec_rules.get("keywords_cn", {})
        kw_en = self._spec_rules.get("keywords_en", {})
        table_rules = self._spec_rules.get("table_title", {})
        figure_rules = self._spec_rules.get("figure_title", {})
        if not (h1_rules or sub_rules or body_rules or kw_cn):
            return

        with zipfile.ZipFile(self._target_path, 'r') as z:
            root = etree.fromstring(z.read('word/document.xml'))
        body = root.find(f'{{{W}}}body')
        if body is None:
            return

        for pi, p in enumerate(body.iter(f'{{{W}}}p')):
            # 只处理 body 直接子段落
            if p.getparent() is not body:
                continue
            # 跳过目录条目（PAGEREF 域）
            instr = ''.join(t.text or '' for t in p.iter(f'{{{W}}}instrText'))
            if 'PAGEREF' in instr or 'TOC' in instr:
                continue
            text = ''.join(t.text or '' for t in p.iter(f'{{{W}}}t'))
            stripped = text.strip()
            if not stripped:
                continue
            norm = re.sub(r'\s+', '', stripped)

            # ── 固定词大标题（目录/摘要/参考文献/致谢等）：即使带 pStyle 也格式化 ──
            # （Word 自动目录/摘要标题常带 TOC Heading 等样式——用户期望统一为黑体小2）
            fixed_title = re.match(
                r'^(摘\s*要|ABSTRACT|目\s*录|参考\s*文献|致\s*谢|结\s*论|附\s*录|郑\s*重\s*声\s*明)$', norm)

            # ── 角色识别 ──
            role = None
            outline_lvl = None
            kw = None
            if fixed_title:
                if len(norm) > 12:
                    continue  # 正文句子里出现"摘要"等词——保守跳过
                role = 'h1_en' if norm == 'ABSTRACT' else 'h1'
                outline_lvl = 0
            else:
                # 跳过带 pStyle 的段落（样式驱动）——Normal/a8/a 等默认样式不算
                pPr0 = p.find(f'{{{W}}}pPr')
                if pPr0 is not None:
                    ps0 = pPr0.find(f'{{{W}}}pStyle')
                    if ps0 is not None:
                        sid0 = ps0.get(f'{{{W}}}val', '')
                        if sid0 not in ('Normal', 'a8', 'a', 'a0', ''):
                            continue

                if re.match(r'^(表|图)\s*\d', stripped):
                    # 图表标题：表→黑体小4粗居中、图→宋体小4居中（撰写规范）
                    role = 'table_title' if stripped.startswith('表') else 'figure_title'
                elif re.match(r'^第\s*[一二三四五六七八九十百\d]+\s*章', norm):
                    role = 'h1' if len(norm) <= 30 else 'body'  # 长段落=章节描述，非标题
                    outline_lvl = 0 if role == 'h1' else None
                elif re.match(r'^\d{1,2}\s+[\u4e00-\u9fffA-Za-z]', stripped):
                    role = 'h1' if len(norm) <= 30 else 'body'  # "1 绪论"（数字+空格，无点）
                    outline_lvl = 0 if role == 'h1' else None
                elif re.match(r'^(关键词|Key words)[：:]', stripped):
                    role = 'keywords'
                elif re.match(r'^\[\d+\]', stripped):
                    role = 'reference'   # 参考文献条目：[N] 顶格
                else:
                    m = re.match(r'^(\d{1,2}(?:\.\d{1,2}){1,3})\s*\S', stripped)
                    if m and len(norm) <= 30:
                        depth = m.group(1).count('.')
                        # 1.1→黑体4号；1.1.1/1.1.1.1→黑体小4（撰写规范）
                        role = 'subheading' if depth == 1 else 'subheading2'
                        outline_lvl = depth  # 1.1→1、1.4.1→2、1.4.1.1→3
                    elif re.match(r'^[（(][一二三四五六七八九十]+[）)]', stripped) or re.match(r'^①', stripped):
                        # 款项（（一）/①）：黑体小4加粗；(1)(2) 数字序号为普通文本（用户要求）
                        role = 'item'
                    else:
                        role = 'body'

            # ── 目标格式 ──
            params: dict = {"para_index": pi}
            if role in ('h1', 'h1_en'):
                rules = (h1_en_rules or h1_rules or h2_rules) if role == 'h1_en' else (h1_rules or h2_rules)
                if rules.get('alignment'):
                    params['jc'] = rules['alignment']
                if rules.get('font_east'):
                    params['font_eastAsia'] = rules['font_east']
                if rules.get('font_ascii'):
                    params['font_ascii'] = rules['font_ascii']
                if rules.get('font_size_pt'):
                    params['font_size_pt'] = rules['font_size_pt']
                if rules.get('bold'):
                    params['bold'] = True
                if rules.get('before_lines'):
                    params['before_lines'] = rules['before_lines']
                if rules.get('after_lines'):
                    params['after_lines'] = rules['after_lines']
                if outline_lvl is not None:
                    params['outline_lvl'] = outline_lvl
            elif role in ('subheading', 'subheading2'):
                rules = (sub_rules or sub2_rules or h2_rules) if role == 'subheading' else (sub2_rules or sub_rules or h2_rules)
                if rules.get('font_east'):
                    params['font_eastAsia'] = rules['font_east']
                if rules.get('font_size_pt'):
                    params['font_size_pt'] = rules['font_size_pt']
                if rules.get('bold'):
                    params['bold'] = True
                if outline_lvl is not None:
                    params['outline_lvl'] = outline_lvl
            elif role == 'item':
                rules = item_rules
                if len(norm) > 40 and ('：' in stripped or ':' in stripped):
                    # 款项+内容混排（"（1）Vue 3 框架：Vue.js 是一套…"）：
                    # 前缀（到第一个冒号）黑体小4加粗 + 内容宋体小4
                    sep = '：' if '：' in stripped else ':'
                    prefix = stripped.split(sep)[0] + sep
                    params['run_formats'] = [
                        {"match": prefix,
                         "font_eastAsia": rules.get('font_east') or '黑体',
                         "font_ascii": 'Times New Roman',
                         "font_size_pt": rules.get('font_size_pt') or 12,
                         "bold": True},
                        {"font_eastAsia": body_rules.get('font_east') or '宋体',
                         "font_ascii": 'Times New Roman',
                         "font_size_pt": body_rules.get('font_size_pt') or 12},
                    ]
                else:
                    if rules.get('font_east'):
                        params['font_eastAsia'] = rules['font_east']
                    if rules.get('font_size_pt'):
                        params['font_size_pt'] = rules['font_size_pt']
                    if rules.get('bold'):
                        params['bold'] = True
            elif role in ('table_title', 'figure_title'):
                # 表标题：黑体小4加粗居中；图标题：宋体小4居中（撰写规范）
                rules = table_rules if role == 'table_title' else figure_rules
                if rules.get('alignment'):
                    params['jc'] = rules['alignment']
                if rules.get('font_east'):
                    params['font_eastAsia'] = rules['font_east']
                if rules.get('font_size_pt'):
                    params['font_size_pt'] = rules['font_size_pt']
                if rules.get('bold'):
                    params['bold'] = True
                if rules.get('first_line_indent_chars'):
                    params['ind_first_line_chars'] = rules['first_line_indent_chars']
            elif role == 'reference':
                rules = ref_rules or body_rules
                if rules.get('alignment'):
                    params['jc'] = rules['alignment']
                if rules.get('font_east'):
                    params['font_eastAsia'] = rules['font_east']
                if rules.get('font_size_pt'):
                    params['font_size_pt'] = rules['font_size_pt']
                if rules.get('line'):
                    params['line'] = rules['line']
                if rules.get('lineRule'):
                    params['lineRule'] = rules['lineRule']
                if rules.get('before_twips') is not None:
                    params['before_twips'] = rules['before_twips']
                if rules.get('after_twips') is not None:
                    params['after_twips'] = rules['after_twips']
                if rules.get('first_line_indent') is not None:
                    params['ind_first_line'] = rules['first_line_indent']
            elif role == 'keywords':
                kw = kw_en if stripped.startswith('Key') else kw_cn
                if kw:
                    params['run_formats'] = [
                        {"match": stripped.split('：')[0] + '：' if '：' in stripped else
                         (stripped.split(':')[0] + ':' if ':' in stripped else ''),
                         "font_eastAsia": kw.get('prefix_name'),
                         "font_ascii": kw.get('prefix_name'),
                         "font_size_pt": kw.get('prefix_size'),
                         "bold": kw.get('prefix_bold', False)},
                        {"font_eastAsia": kw.get('content_name'),
                         "font_ascii": kw.get('content_name'),
                         "font_size_pt": kw.get('content_size')},
                    ]
                    if kw.get('first_line_indent_chars'):
                        params['ind_first_line_chars'] = kw['first_line_indent_chars']
            else:  # body
                rules = body_rules
                if rules.get('alignment'):
                    params['jc'] = rules['alignment']
                if rules.get('font_east'):
                    params['font_eastAsia'] = rules['font_east']
                if rules.get('font_size_pt'):
                    params['font_size_pt'] = rules['font_size_pt']
                if rules.get('line'):
                    params['line'] = rules['line']
                if rules.get('lineRule'):
                    params['lineRule'] = rules['lineRule']
                if rules.get('before_twips') is not None:
                    params['before_twips'] = rules['before_twips']
                if rules.get('after_twips') is not None:
                    params['after_twips'] = rules['after_twips']
                if rules.get('first_line_indent_chars'):
                    params['ind_first_line_chars'] = rules['first_line_indent_chars']

            # 英文/数字统一 Times New Roman（撰写规范：所有英文数字必须 TNR）
            if not params.get('run_formats') and 'font_ascii' not in params:
                params['font_ascii'] = 'Times New Roman'

            if not params.get('run_formats') and not params.get('font_eastAsia') \
                    and not params.get('jc') and not params.get('line') \
                    and not params.get('outline_lvl') and params.get('before_lines') is None:
                continue

            # ── 标题净化：无条件生成（差异驱动跳过不影响——空格/页码/超链接必须清）──
            if role in ('h1', 'h1_en', 'subheading', 'subheading2', 'figure_title', 'table_title'):
                plan.append({'action': 'clean_heading_text',
                             'params': {'para_index': pi,
                                        'text_snippet': re.sub(r'\s+', '', stripped)[:20]}})

            # ── 差异驱动：有格式段落对比，匹配则跳过 ──
            if self._para_matches_target(p, params):
                continue

            # 文字快照：执行时防索引漂移（前面 action 可能增删段落）
            params['text_snippet'] = re.sub(r'\s+', '', stripped)[:20]
            plan.append({'action': 'format_paragraph', 'params': params})

    def _para_matches_target(self, p, params: dict) -> bool:
        """段落现有格式是否已匹配目标（差异驱动：匹配则不动）。"""
        pPr = p.find(f'{{{W}}}pPr')
        if params.get('jc'):
            if pPr is None or pPr.find(f'{{{W}}}jc') is None:
                return False
            if pPr.find(f'{{{W}}}jc').get(f'{{{W}}}val') != params['jc']:
                return False
        if params.get('line'):
            if pPr is None or pPr.find(f'{{{W}}}spacing') is None:
                return False
            sp = pPr.find(f'{{{W}}}spacing')
            if sp.get(f'{{{W}}}line') != str(int(params['line'])):
                return False
            if params.get('lineRule') and sp.get(f'{{{W}}}lineRule') != params['lineRule']:
                return False
        if params.get('font_size_pt'):
            szs = [r.find(f'{{{W}}}sz') for r in p.findall(f'{{{W}}}r')]
            szs = [s for s in szs if s is not None]
            if not szs:
                return False
            if int(szs[0].get(f'{{{W}}}val')) != int(round(params['font_size_pt'] * 2)):
                return False
        if params.get('outline_lvl') is not None:
            if pPr is None or pPr.find(f'{{{W}}}outlineLvl') is None:
                return False
            if int(pPr.find(f'{{{W}}}outlineLvl').get(f'{{{W}}}val')) != int(params['outline_lvl']):
                return False
        if params.get('ind_first_line_chars'):
            if pPr is None or pPr.find(f'{{{W}}}ind') is None:
                return False
            ind = pPr.find(f'{{{W}}}ind')
            if ind.get(f'{{{W}}}firstLineChars') != str(int(params['ind_first_line_chars'])):
                return False
        if params.get('before_twips') is not None:
            if pPr is None or pPr.find(f'{{{W}}}spacing') is None:
                return False
            sp = pPr.find(f'{{{W}}}spacing')
            if sp.get(f'{{{W}}}before') != str(int(params['before_twips'])):
                return False
        if params.get('after_twips') is not None:
            if pPr is None or pPr.find(f'{{{W}}}spacing') is None:
                return False
            sp = pPr.find(f'{{{W}}}spacing')
            if sp.get(f'{{{W}}}after') != str(int(params['after_twips'])):
                return False
        # run_formats：暂不精细比对（前缀格式段落直接重写）
        if params.get('run_formats'):
            return False
        return True

    def _reconcile_images(self, plan: list[dict]) -> None:
        """在最终结构上统一处理图片段和直接图题。

        不再按 reconcile 阶段的 paragraph index 生成几十个保护 action：
        convert_ole_to_image/set_images_inline 可能改变 drawing 数量和段落
        结构，最终由 writer 在执行阶段重新扫描 document.xml，避免索引漂移。
        """
        import zipfile
        with zipfile.ZipFile(self._target_path, 'r') as z:
            root = etree.fromstring(z.read('word/document.xml'))
        body = root.find(f'{{{W}}}body')
        if body is None:
            return

        if body.find('.//{%s}drawing' % W) is not None:
            # 必须先转换/统一 inline，再按最终 XML 扫描保护图片段。
            plan.append({'action': 'set_images_inline', 'params': {}})
            plan.append({'action': 'normalize_image_paragraphs', 'params': {}})

    def _reconcile_tables(self, plan: list[dict]) -> None:
        """扫描 document.xml 找到所有 <w:tbl>，为每个表格生成：
        - set_tbl_header_repeat (表头跨页重复)
        - set_tr_cant_split (行不跨页截断)
        - set_tbl_font (表格内字体，可选，仅当规范有要求时)
        """
        import zipfile
        with zipfile.ZipFile(self._target_path, 'r') as z:
            root = etree.fromstring(z.read('word/document.xml'))
        body = root.find(f'{{{W}}}body')
        if body is None:
            return

        tables = list(body.iter(f'{{{W}}}tbl'))
        if not tables:
            return

        # 检查规范是否要求表格字体
        body_rules = self._spec_rules.get('body', {})
        tbl_font_east = body_rules.get('font_east')
        tbl_font_ascii = body_rules.get('font_ascii')
        tbl_font_size = body_rules.get('font_size_pt')

        for idx, tbl in enumerate(tables):
            # 1. 表头重复
            first_row = tbl.find(f'{{{W}}}tr')
            if first_row is not None:
                trPr = first_row.find(f'{{{W}}}trPr')
                has_header = False
                if trPr is not None:
                    has_header = trPr.find(f'{{{W}}}tblHeader') is not None
                if not has_header:
                    plan.append({
                        'action': 'set_tbl_header_repeat',
                        'params': {'tbl_index': idx},
                    })

            # 2. 行不跨页 — 不再默认启用（cantSplit 导致多行文本行整个跳下一页 → 底部留白）
            # 用户需要时可通过对话指令显式调用 set_tr_cant_split
            # plan.append({
            #     'action': 'set_tr_cant_split',
            #     'params': {'tbl_index': idx, 'skip_header': True},
            # })

            # 3. 表格字体 — header 黑体加粗 + body 宋体（跳表头）
            if tbl_font_east or tbl_font_ascii or tbl_font_size:
                # Header：黑体加粗
                hfp: dict = {'tbl_index': idx}
                if tbl_font_size:
                    hfp['font_size_pt'] = tbl_font_size
                plan.append({
                    'action': 'set_tbl_header_font',
                    'params': hfp,
                })
                # Body：宋体（skip_header=True 保护表头）
                fp: dict = {'tbl_index': idx, 'skip_header': True}
                if tbl_font_east:
                    fp['font_eastAsia'] = tbl_font_east
                if tbl_font_ascii:
                    fp['font_ascii'] = tbl_font_ascii
                if tbl_font_size:
                    fp['font_size_pt'] = tbl_font_size
                plan.append({
                    'action': 'set_tbl_font',
                    'params': fp,
                })

    # ── 9. 段间距/行间距强制 ──────────────────────────────

    def _reconcile_paragraph_spacing(self, plan: list[dict]) -> None:
        """对比目标文档段落的 spacing 与规范规则，生成修正 actions。

        检查内容：段前间距(before_twips)、段后间距(after_twips)、
        行距(line/lineRule)。所有值从 _spec_rules 读取。

        策略：
        - 正文段落：对比 body 规范中的 spacing
        - 标题段落：对比对应 h1/h2/h3 规范中的 spacing
        - 仅对与规范显著不同的段落生成定向 set_paragraph_spacing action
        """
        body_rules = self._spec_rules.get("body", {})
        h1_rules = self._spec_rules.get("h1", {})
        h2_rules = self._spec_rules.get("h2", {})
        h3_rules = self._spec_rules.get("h3", {})

        # 检查是否有 spacing 规则需要强制
        spacing_keys = ["before_twips", "after_twips", "line", "lineRule",
                        "before_lines", "after_lines"]

        # 收集需要检查的 spacing 目标值
        spec_spacing = {}
        for rule_name, rules in [("body", body_rules), ("h1", h1_rules),
                                  ("h2", h2_rules), ("h3", h3_rules)]:
            for k in spacing_keys:
                if k in rules and rules[k] is not None:
                    spec_spacing.setdefault(rule_name, {})[k] = rules[k]

        # 如果规范中没有 spacing 信息，跳过
        has_body = any(k in body_rules and body_rules[k] is not None for k in spacing_keys)
        has_headings = any(
            any(k in rules and rules[k] is not None for k in spacing_keys)
            for rules in [h1_rules, h2_rules, h3_rules]
        )
        if not has_body and not has_headings:
            return

        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body_el = root.find(f"{{{W}}}body")
        if body_el is None:
            return

        # 收集所有段落的 pPr/spacing
        paras = list(body_el.iter(f"{{{W}}}p"))
        spacing_actions = 0

        for pi, p in enumerate(paras):
            pPr = p.find(f"{{{W}}}pPr")
            if pPr is None:
                continue

            sp = pPr.find(f"{{{W}}}spacing")
            actual_spacing = {}
            if sp is not None:
                for attr in ("before", "after", "beforeLines", "afterLines", "line", "lineRule"):
                    val = sp.get(f"{{{W}}}{attr}")
                    if val is not None:
                        actual_spacing[attr] = val

            # 判断段落类型
            outline_lvl = None
            ol = pPr.find(f"{{{W}}}outlineLvl")
            if ol is not None:
                outline_lvl = int(ol.get(f"{{{W}}}val"))

            # 选择对应的规范
            if outline_lvl == 0:
                target_rules = h1_rules
            elif outline_lvl == 1:
                target_rules = h2_rules
            elif outline_lvl == 2:
                target_rules = h3_rules
            else:
                target_rules = body_rules

            # 构建 params，仅包含与规范不同的属性
            fix_params: dict = {"para_index": pi}
            has_diff = False

            attr_map = {
                "before_twips": ("before", str),
                "after_twips": ("after", str),
                "before_lines": ("beforeLines", str),
                "after_lines": ("afterLines", str),
                "line": ("line", str),
                "lineRule": ("lineRule", lambda x: x),
            }

            for spec_key, (xml_attr, converter) in attr_map.items():
                if spec_key not in target_rules or target_rules[spec_key] is None:
                    continue
                expected = converter(target_rules[spec_key])
                actual = actual_spacing.get(xml_attr)
                if actual != expected:
                    fix_params[spec_key] = target_rules[spec_key]
                    has_diff = True

            if has_diff:
                plan.append({
                    "action": "set_paragraph_spacing",
                    "params": fix_params,
                })
                spacing_actions += 1

        # 限制生成过多的 spacing actions（避免 plan 过大）
        # 如果超过 50 条单独的 spacing action，改用 set_style 级别
        if spacing_actions > 50:
            # 撤销所有单独的 spacing actions，改为在 set_style 中处理
            plan[:] = [a for a in plan if a["action"] != "set_paragraph_spacing"]
            # spacing 已在 set_style 中通过 before_lines/after_lines/line/lineRule 处理

    # ── 10. 列表编号一致性 ──────────────────────────────────

    def _reconcile_list_numbering(self, plan: list[dict]) -> None:
        """检测文档中的编号列表（<w:numPr>），确保同级列表编号格式一致。

        策略：
        - 扫描所有带 numPr 的段落
        - 按 numId 分组，检查 ilvl 是否一致
        - 不一致时生成 normalize_list_numbering action
        """
        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))
        body = root.find(f"{{{W}}}body")
        if body is None:
            return

        # 收集所有 numId 的 ilvl 分布
        num_groups: dict[str, list] = {}
        for p in body.iter(f"{{{W}}}p"):
            pPr = p.find(f"{{{W}}}pPr")
            if pPr is None:
                continue
            numPr = pPr.find(f"{{{W}}}numPr")
            if numPr is None:
                continue
            numId_el = numPr.find(f"{{{W}}}numId")
            ilvl_el = numPr.find(f"{{{W}}}ilvl")
            if numId_el is None:
                continue
            num_id = numId_el.get(f"{{{W}}}val", "0")
            ilvl = int(ilvl_el.get(f"{{{W}}}val", "0")) if ilvl_el is not None else 0
            num_groups.setdefault(num_id, []).append(ilvl)

        # 检查是否有不一致的 numId 组
        has_inconsistent = False
        for num_id, ilvls in num_groups.items():
            if len(set(ilvls)) > 1:
                has_inconsistent = True
                break

        if has_inconsistent:
            plan.append({
                "action": "normalize_list_numbering",
                "params": {},  # 使用投票策略自动修复
            })

    # ── 11. 页边距检查 ──────────────────────────────────────

    def _reconcile_page_margins(self, plan: list[dict]) -> None:
        """检查目标文档的 sectPr/pgMar 是否匹配规范中的 page.margins 设置。

        所有值从 _spec_rules["page"] 读取。
        """
        page_rules = self._spec_rules.get("page", {})
        if not page_rules:
            return

        # 需要检查的边距属性（twips 单位）
        margin_attrs = ("top", "bottom", "left", "right", "header", "footer")
        spec_margins = {}
        for attr in margin_attrs:
            if attr in page_rules and page_rules[attr] is not None:
                spec_margins[attr] = int(page_rules[attr])

        if not spec_margins:
            return

        with zipfile.ZipFile(self._target_path, "r") as z:
            root = etree.fromstring(z.read("word/document.xml"))

        sects = list(root.iter(f"{{{W}}}sectPr"))
        for si, sp in enumerate(sects):
            pm = sp.find(f"{{{W}}}pgMar")
            if pm is None:
                # 没有 pgMar 元素 → 需要全部设置
                plan.append({
                    "action": "set_page_margins",
                    "params": {"section_index": si, **spec_margins},
                })
                continue

            # 检查每个属性
            fix_params: dict = {"section_index": si}
            has_diff = False
            for attr, expected_val in spec_margins.items():
                actual = pm.get(f"{{{W}}}{attr}")
                if actual is None or int(actual) != expected_val:
                    fix_params[attr] = expected_val
                    has_diff = True

            if has_diff:
                plan.append({
                    "action": "set_page_margins",
                    "params": fix_params,
                })

    # ── 用户反馈闭环 ──────────────────────────────────────

    def handle_feedback(self, feedback_text: str) -> AgentResult:
        """处理用户反馈，更新 fix_plan 并重新执行 Writer → Fixer。

        反馈自动持久化到 .earlyz_overrides.json，下次 run() 自动加载。
        """
        self._parse_feedback(feedback_text)
        self._save_overrides(reason=feedback_text)  # 持久化

        self._fix_plan = self._reconcile()

        # ── 重新执行 Writer（纯 OOXML）──
        logs = []
        if self._output_path != self._target_path:
            shutil.copy2(self._target_path, self._output_path)
        try:
            writer_logs = apply_fixes(self._fix_plan, self._output_path)
        except Exception as we:
            writer_logs = [f"[FAIL] Writer 异常: {we}"]

        logs.extend(writer_logs)

        fixed_count = sum(1 for l in writer_logs if l.startswith("[OK"))

        # ── 重新诊断 ──
        issues = diagnose(self._fix_plan, self._output_path)
        stats = fixer_summary(issues)

        logs.append(f"  Fixer: {stats['total']} issues")

        for line in logs:
            print(f"[feedback] {line}")

        return AgentResult(
            plan=self._fix_plan,
            issues=issues,
            fixed_count=fixed_count,
            remaining=len(issues),
            output_path=self._output_path,
            logs=logs,
        )

    def _parse_feedback(self, feedback_text: str) -> None:
        """解析用户反馈文本，更新 user_overrides。

        支持格式:
        - key=value 对（逗号分隔）
        - 自然语言关键词
        """
        import re

        # ── 尝试解析 key=value 格式 ──
        kv_pattern = re.compile(r'(\w+)\s*=\s*([^,]+)')
        kvs = kv_pattern.findall(feedback_text)

        if kvs:
            for k, v in kvs:
                v = v.strip().strip("'\"")
                # 尝试转换数值
                try:
                    v = float(v)
                    if v == int(v):
                        v = int(v)
                except ValueError:
                    pass
                self._user_overrides[k] = v
            return

        # ── 自然语言关键词匹配 ──
        text = feedback_text.lower()

        # 删除空白页
        if any(kw in text for kw in ["空白页", "删除空白页", "多余空白"]):
            # 找到 remove_extra_sectpr action 并确保其存在
            self._user_overrides["remove_blank_pages"] = True

        # 参考文献页眉
        if any(kw in text for kw in ["参考文献", "reference"]):
            if "页眉" in text:
                self._user_overrides["back_matter_header"] = "参考文献"

        # 致谢页眉
        if any(kw in text for kw in ["致谢", "acknowledge"]):
            if "页眉" in text:
                self._user_overrides["back_matter_header"] = "致谢"

        # 字体修改
        font_match = re.search(r'(?:改成|改为|修改为|用)\s*([\u4e00-\u9fff]{2,6})', text)
        if font_match and any(kw in text for kw in ["字体", "改成", "修改为", "用"]):
            font_name = font_match.group(1)
            if "页眉" in text:
                self._user_overrides["header_font_east"] = font_name
            elif "标题" in text:
                self._user_overrides["h1_font_east"] = font_name
            elif "正文" in text:
                self._user_overrides["body_font_east"] = font_name

        # 字号修改
        size_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:pt|号|磅)', text)
        if size_match:
            size_val = float(size_match.group(1))
            if "页眉" in text:
                self._user_overrides["header_size_pt"] = size_val
            elif "标题" in text:
                self._user_overrides["h1_size_pt"] = size_val
            elif "正文" in text:
                self._user_overrides["body_size_pt"] = size_val

        # 加粗
        if any(kw in text for kw in ["加粗", "粗体", "bold"]):
            if "标题" in text:
                self._user_overrides["h1_bold"] = True
            elif "正文" in text:
                self._user_overrides["body_bold"] = False

    # ── 便利方法 ──────────────────────────────────────────

    def preview_plan(self) -> list[str]:
        """预览当前 fix_plan（不执行）"""
        lines = []
        for i, action in enumerate(self._fix_plan):
            action_type = action.get("action", "?")
            params = action.get("params", {})
            lines.append(f"#{i}: {action_type} {_brief_action(action_type, params)}")
        return lines

    def get_overrides(self) -> dict:
        """获取当前用户覆盖"""
        return dict(self._user_overrides)

    def reset_overrides(self) -> None:
        """清除所有用户覆盖并删除持久化文件"""
        self._user_overrides.clear()
        self._feedback_rules.clear()
        try:
            override_path = self._target_path.parent / self.OVERRIDES_FILE if self._target_path else None
            if override_path and override_path.exists():
                override_path.unlink()
        except Exception:
            pass

    def _overrides_path(self) -> Optional[Path]:
        """返回持久化文件路径（与目标文档同目录）"""
        if self._target_path:
            return self._target_path.parent / self.OVERRIDES_FILE
        return None

    def _load_overrides(self) -> None:
        """从 .earlyz_overrides.json 加载持久化规则"""
        path = self._overrides_path()
        if not path or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            self._user_overrides = data.get('overrides', {})
            self._feedback_rules = [
                FeedbackRule(**r) for r in data.get('rules', [])
            ]
        except Exception:
            pass

    def _save_overrides(self, reason: str = "") -> None:
        """保存覆盖规则到 .earlyz_overrides.json"""
        path = self._overrides_path()
        if not path:
            return
        now = __import__('datetime').datetime.now().isoformat()
        for k, v in self._user_overrides.items():
            existing = next((r for r in self._feedback_rules if r.key == k), None)
            if existing:
                existing.value = v
                existing.when = now
                if reason:
                    existing.reason = reason
            else:
                self._feedback_rules.append(FeedbackRule(key=k, value=v, reason=reason, when=now))
        data = {
            'overrides': self._user_overrides,
            'rules': [{'key': r.key, 'value': r.value, 'reason': r.reason, 'when': r.when}
                      for r in self._feedback_rules],
            'updated': now,
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


# ── 辅助函数 ──────────────────────────────────────────────

def _copy_format_params(rules: dict, params: dict) -> None:
    """将 spec_rules 中的格式参数复制到 action params"""
    key_map = {
        "font_east": "font_eastAsia",
        "font_ascii": "font_ascii",
        "font_size_pt": "font_size_pt",
        "bold": "bold",
        "alignment": "alignment",
        "before_twips": "before_twips",
        "after_twips": "after_twips",
        "line": "line",
        "lineRule": "lineRule",
        "left_indent": "left_indent",
        "right_indent": "right_indent",
        "first_line_indent": "first_line_indent",
    }
    for spec_key, param_key in key_map.items():
        if spec_key in rules and rules[spec_key] is not None:
            params[param_key] = rules[spec_key]


def _brief_action(action_type: str, params: dict) -> str:
    """生成 action 的简短描述"""
    if action_type == "set_style":
        return f"style_id={params.get('style_id')} " + " ".join(
            f"{k}={v}" for k, v in params.items() if k != "style_id"
        )
    elif action_type == "set_sectpr_type":
        return f"sec[{params.get('section_index')}] → {params.get('val')}"
    elif action_type == "set_header_font":
        return f"{params.get('header_path')} font={params.get('font_eastAsia')}/{params.get('font_ascii')}"
    elif action_type == "add_page_number":
        return f"{params.get('footer_path')} format={params.get('format')}"
    elif action_type == "remove_extra_sectpr":
        return f"cleanup embedded sectPr"
    elif action_type == "set_paragraph_spacing":
        return f"para[{params.get('para_index')}] spacing " + " ".join(
            f"{k}={v}" for k, v in params.items() if k != "para_index"
        )
    elif action_type == "normalize_list_numbering":
        changed = params.get("_changed", "?")
        return f"list numbering: fixed {changed} inconsistent"
    elif action_type == "set_page_margins":
        return f"sec[{params.get('section_index')}] margins " + " ".join(
            f"{k}={v}" for k, v in params.items() if k != "section_index"
        )
    else:
        return str(params)
