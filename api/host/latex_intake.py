"""LaTeX 工程入口（宿主层）：上传的 .zip / .tex / 本机文件夹 → 工程识别 → 主文件问答 → 分析报告。

纯确定性，不调 LLM、不占额度、不启 Auth 任务：识别工程是「收件」，不是排版。
场景 A（.tex → 学校 Word）/ B（换期刊 cls）的转换引擎（L1 TeX 前端 + L2 文档 IR，边界文档 §2.4）
尚未落地——本层如实告知「已识别、转换待上线」，不假装排版成功。

问答协议 1:1 对齐 dsh ask_user_question：
  事件 {"type": "question", "key", "questions": [{id, header?, question, options?:[{label, description?}],
        multi_select}]}，推荐项排第一、label 以「（推荐）」结尾；
  回传 {answers: [{id, selected: [label], custom?}]}。
EarlyZ 是无状态 SSE（每轮一个请求），回传走下一轮 multipart 的 `answers` 字段 + `file_path` 指回工程。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Iterator

LATEX_SUFFIXES = (".zip", ".tex")
_WORK_DIRNAME = "latex_projects"
_KINDS = {"tex": "子文件", "image": "图片", "bib": "参考文献库"}


def is_latex_source(path: str | Path | None) -> bool:
    """是否走 LaTeX 工程入口：.zip / .tex 文件，或本机文件夹。"""
    if not path:
        return False
    p = Path(path)
    if p.is_dir():
        return True
    return p.suffix.lower() in LATEX_SUFFIXES


def validate_folder(raw: str) -> Path:
    """前端传来的本机文件夹路径（Tauri 原生对话框选的）：必须是绝对路径、存在、是目录。"""
    from earlyz.latex.project import MAX_FILES, ProjectError

    p = Path(raw)
    if not p.is_absolute() or not p.is_dir():
        raise ProjectError("找不到选中的文件夹")
    # 选错成盘符根/用户目录时 rglob 会扫整盘：先数条目，超限直接拒绝（与 zip 的 MAX_FILES 同口径）
    n = 0
    stack = [p]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    n += 1
                    if n > MAX_FILES:
                        raise ProjectError(f"文件夹里的文件超过 {MAX_FILES} 个，请选择论文工程所在的那一层文件夹")
                    if e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
        except PermissionError:
            continue
    return p


def parse_answers(raw: str | None) -> dict[str, dict]:
    """answers JSON → {id: {selected, custom}}；格式不对一律视为没回答（不抛）。"""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    items = data.get("answers") if isinstance(data, dict) else None
    out: dict[str, dict] = {}
    for a in items or []:
        if not isinstance(a, dict) or not isinstance(a.get("id"), str):
            continue
        sel = [s for s in (a.get("selected") or []) if isinstance(s, str)]
        custom = a.get("custom") if isinstance(a.get("custom"), str) else ""
        out[a["id"]] = {"selected": sel, "custom": custom.strip()}
    return out


def _chosen_main(answers: dict[str, dict]) -> str | None:
    a = answers.get("latex_main")
    if not a:
        return None
    pick = a["custom"] or (a["selected"][0] if a["selected"] else "")
    return pick or None


def _workdir(uploads: Path, src: Path) -> Path:
    """zip 解包目录：同一份上传包复用同一目录（续答轮不重复解包成新目录）。"""
    tag = re.sub(r"[^0-9A-Za-z_-]", "", src.stem.split("_", 1)[0])[:16] or uuid.uuid4().hex[:8]
    return uploads / _WORK_DIRNAME / tag


def _report(src: Path, proj, ana) -> str:
    """面向用户的中文报告（markdown）。不出现命令名/开发术语之外的实现细节。"""
    name = src.name
    lines = [f"已识别 LaTeX 工程「{name}」。", ""]
    lines.append(f"- 主文件：`{ana.main}`")
    cls = ana.cls.name or "未声明"
    lines.append(f"- 文档类：{cls}")
    enc = ana.encoding.upper()
    if ana.encoding_mismatch and ana.declared_encoding:
        lines.append(f"- 编码：{enc}（源码声明为 {ana.declared_encoding.upper()}，已按实际编码读取）")
    else:
        lines.append(f"- 编码：{enc}")
    if ana.included:
        lines.append(f"- 子文件：{len(ana.included)} 个")
    lines.append(f"- 本机 TeX：{'已检测到' if ana.tex_available else '未安装'}")
    if ana.front and ana.front.fields:
        from earlyz.latex.front_fields import FIELD_LABELS

        shown = []
        for k in ("title", "title_en", "author", "supervisor", "department", "keywords"):
            v = ana.front.fields.get(k)
            if v:
                shown.append(f"  - {FIELD_LABELS.get(k, k)}：{v[:60]}")
        if shown:
            lines.append("- 读到的封面信息：")
            lines += shown
    other = [n for n in ana.notes if not n.startswith("主文件实际是")]
    if other:
        lines.append("")
        lines += [f"> {n}" for n in other]
    lines += ["", "LaTeX 转 Word（套学校模板）和换期刊模板的转换功能正在接入，"
              "这一步先完成了工程识别与完整性检查。缺失的文件可以先补齐再上传。"]
    return "\n".join(lines)


def intake_events(src: str | Path, *, uploads: Path, answers_raw: str | None = None) -> Iterator[dict[str, Any]]:
    """工程入口事件流：file → status → (question | delta) → done。异常转成用户可读 error + done。

    指针只走 file 事件（前端 onFile 回填 chatFilePath，续答轮带回）；done 不带 file_path——
    带上会点亮预览角标，而预览只认 .docx。
    """
    from earlyz.latex.project import ProjectError, open_project, select_main

    src = Path(src)
    # 单个 .tex 上传落在 uploads 根目录：原地识别会把所有上传件当同一工程扫——先挪进独立目录
    if src.is_file() and src.suffix.lower() == ".tex" and src.parent.resolve() == uploads.resolve():
        dest_dir = _workdir(uploads, src)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / (src.name.split("_", 1)[-1] or src.name)
        shutil.copyfile(src, dest)
        src = dest
    yield {"type": "file", "file_path": str(src)}
    yield {"type": "status", "text": "正在识别 LaTeX 工程…"}
    try:
        proj = open_project(src, _workdir(uploads, src))
        answers = parse_answers(answers_raw)
        main = _chosen_main(answers)
        if main is None and not proj.unique:
            q = proj.to_question()
            yield {"type": "question", "key": f"latex_main:{src.name}", "questions": [q]}
            yield {"type": "done", "reply": "", "changes": [], "success": True,
                   "awaiting_answer": True}
            return
        ana = select_main(proj, main)
    except ProjectError as e:
        msg = str(e)
        # 选中的文件夹里只有压缩包（期刊官网下载的原样）→ 直接告诉用户该传什么，而不是「没找到主文件」
        if src.is_dir() and not any(src.rglob("*.tex")):
            zips = sorted(p.name for p in src.glob("*.zip"))
            if zips:
                msg = f"这个文件夹里没有 .tex 文件，只有压缩包（{'、'.join(zips[:3])}）。请用「LaTeX 工程」直接上传压缩包。"
        yield {"type": "error", "message": msg}
        yield {"type": "done", "reply": msg, "changes": [], "success": False}
        return
    # 场景 A 闭环：LaTeX Document IR → docx → compile_document
    from earlyz.latex.to_docx import latex_document_to_docx
    from earlyz.latex.document import parse_project
    
    yield {"type": "status", "text": "正在解析 LaTeX 内容…"}
    doc_ir = parse_project(proj.root, ana.main)
    
    yield {"type": "status", "text": "正在生成 Word 文档骨架…"}
    output_dir = uploads / "latex_output"
    output_dir.mkdir(exist_ok=True)
    docx_path = output_dir / f"{src.stem}.docx"
    latex_document_to_docx(doc_ir, docx_path)
    
    yield {"type": "file", "file_path": str(docx_path)}
    
    report = _report(src, proj, ana)
    report += f"\n\n已生成初始 Word 文档：`{docx_path.name}`\n"
    report += "（公式、图表、参考文献等复杂元素尚在完善中）"
    
    yield {"type": "delta", "text": report}
    yield {"type": "done", "reply": report, "changes": [], "success": True,
           "file_path": str(docx_path),
           "latex": {"kind": proj.kind, "main": ana.main, "analysis": ana.to_dict()}}
