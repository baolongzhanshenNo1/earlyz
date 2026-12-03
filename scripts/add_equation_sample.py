# -*- coding: utf-8 -*-
"""给模板 docx 注入「居中公式 + 右对齐编号」样本段（2026-09-28 用户拍板「可以」）。

## 为什么

模板里没有公式样本时，公式取值只能靠模板的文字规范推断（如 CJC 第 14 条）。
放进样本后：
  · 版式取值（居中 + 编号右对齐的制表位）**真正出自模板 OOXML**（用户铁律）；
  · 编号形态（`(1)` 顺序 / `(2-1)` 章编号 + 括号半/全角）可从样本读出，
    `generate_equation_numbers` 会**优先采用模板样本**的形态。

## 用法

    python scripts/add_equation_sample.py <模板.docx>
    python scripts/add_equation_sample.py <模板.docx> -o 输出.docx --latex "E = mc^2"

幂等：模板里已有带编号的公式样本 → 什么都不做（打印 already-present 退出）。

## 机制（不重造轮子）

公式本体用现成的 `earlyz.tools.latex_omml.latex_to_omml` 编译（真 OMML，不是文本）；
版式复用 `normalize_equation_paragraphs`（居中制表位 + 右制表位，Word 真机验证过的
那套）；编号形态由反编译器 `_equation_number_style` 从样本读出。
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import zipfile
from pathlib import Path

import lxml.etree as LET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from earlyz.actions.new_actions import normalize_equation_paragraphs  # noqa: E402
from earlyz.spec.decompiler import _EQ_NUM_ANY_RE, decompile_template  # noqa: E402
from earlyz.tools.latex_omml import latex_to_omml  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

LABEL = "公式示例："
DEFAULT_LATEX = r"E = mc^2"
DEFAULT_NUMBER = "(1)"


def _has_equation_sample(root) -> bool:
    """模板里是否已有带编号的公式样本（幂等判据）。"""
    for p in root.iter(f"{W}p"):
        if p.find(f".//{M}oMath") is None and p.find(f".//{M}oMathPara") is None:
            continue
        text = "".join(t.text or "" for t in p.iter(f"{W}t"))
        if _EQ_NUM_ANY_RE.search(text):
            return True
    return False


def _make_sample(latex: str, number: str):
    """标签段 + 公式段（OMML 真公式 + 行尾编号）。"""
    label = LET.fromstring(f'<w:p xmlns:w="{W[1:-1]}"><w:r><w:t>{LABEL}</w:t></w:r></w:p>')
    omml = latex_to_omml(latex)
    para = LET.Element(f"{W}p")
    para.append(omml)                                  # m:oMathPara（行间公式）
    num_run = LET.SubElement(para, f"{W}r")
    t = LET.SubElement(num_run, f"{W}t")
    t.text = number
    return label, para


def main() -> int:
    ap = argparse.ArgumentParser(description="给模板注入「居中公式 + 右对齐编号」样本段")
    ap.add_argument("template", help="模板 docx 路径")
    ap.add_argument("-o", "--out", help="输出路径（默认原地覆盖，先备份 .bak）")
    ap.add_argument("--latex", default=DEFAULT_LATEX, help=f"样本公式 LaTeX（默认 {DEFAULT_LATEX}）")
    ap.add_argument("--number", default=DEFAULT_NUMBER, help=f"样本编号（默认 {DEFAULT_NUMBER}）")
    ap.add_argument("--dry-run", action="store_true", help="只检查不写盘")
    args = ap.parse_args()

    tpl = Path(args.template)
    if not tpl.exists():
        print(f"✗ 模板不存在：{tpl}")
        return 2
    out = Path(args.out) if args.out else tpl

    with zipfile.ZipFile(tpl) as z:
        doc = LET.fromstring(z.read("word/document.xml"))
    root = doc
    if _has_equation_sample(root):
        print("already-present：模板里已有带编号的公式样本，未改动")
        return 0
    if args.dry_run:
        print("dry-run：模板里没有公式样本，会插入标签段 + 公式段（居中 + 编号右对齐）")
        return 0

    body = root.find(f"{W}body")
    if body is None:
        print("✗ 模板 document.xml 里没有 w:body")
        return 2
    label, para = _make_sample(args.latex, args.number)
    sect = body.find(f"{W}sectPr")
    if sect is not None:
        sect.addprevious(label)
        sect.addprevious(para)
    else:
        body.append(label)
        body.append(para)

    if out == tpl:
        bak = tpl.with_suffix(tpl.suffix + ".bak")
        if not bak.exists():
            shutil.copy2(tpl, bak)
            print(f"已备份原模板 → {bak}")
    # 写回（保留其它 part 原样）——**必须先写临时文件再替换**：同路径同时开读+写
    # 会把输入截断（zipfile "w" 立即截断文件，实测产出 22 字节空 zip）。
    tmp = out.with_suffix(out.suffix + ".tmp")
    with zipfile.ZipFile(tpl) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/document.xml":
                data = LET.tostring(root, xml_declaration=True,
                                    encoding="UTF-8", standalone=True)
            zout.writestr(item, data)
    tmp.replace(out)
    print(f"✓ 已插入样本段 → {out}")

    # 版式：复用公式动作（居中制表位 + 右制表位；Word 真机验证过的那套）
    res = normalize_equation_paragraphs(out, {})
    print(f"  版式：{res}")

    # 证明「取值出自模板」：反编译一遍，看公式规则拿到了什么
    spec = decompile_template(out)
    for rule in getattr(spec, "rules", []) or []:
        if rule.rule_id == "rule:tpl.equation_display":
            exp = dict(rule.expected)
            print("  反编译后公式规则取值：")
            for k in ("jc", "ind_first_line_chars", "ind_first_line",
                      "number_format", "number_paren"):
                if k in exp:
                    print(f"    {k} = {exp[k]!r}")
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
