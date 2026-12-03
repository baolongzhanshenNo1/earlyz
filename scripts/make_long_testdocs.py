"""生成长文测试文档（2026-10-17）：多页 / 跨页表格 / 图片 / 公式 / 多条参考文献。

用途：产物级验收。此前的期刊测试文档只有 1 页，跨页表格、双栏图片、公式连续
编号、长参考文献这些链路没被真实跑过。

用法：
  env -u PYTHONPATH .venv/Scripts/python.exe scripts/make_long_testdocs.py <输出目录>

产出：
  长文测试文档-英文.docx（配 IEEE 模板，双栏）
  长文测试文档-中文.docx（配自动化学报论文模板，双栏）
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

NS_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS_R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
NS_WP = 'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
NS_A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
NS_PIC = 'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'


def _p(text: str, style: str | None = None, bold=False, size=None,
       jc=None, ea="宋体", asc="Times New Roman", ind=True) -> str:
    ppr = []
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    if jc:
        ppr.append(f'<w:jc w:val="{jc}"/>')
    if ind:
        ppr.append('<w:ind w:firstLine="480"/>')
    ppr_xml = f"<w:pPr>{''.join(ppr)}</w:pPr>" if ppr else ""
    rpr = []
    if bold:
        rpr.append("<w:b/>")
    if size:
        rpr.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    rpr.append(f'<w:rFonts w:ascii="{asc}" w:hAnsi="{asc}" w:eastAsia="{ea}"/>')
    rpr_xml = f"<w:rPr>{''.join(rpr)}</w:rPr>"
    return (f'<w:p>{ppr_xml}<w:r>{rpr_xml}'
            f'<w:t xml:space="preserve">{_esc(text)}</w:t></w:r></w:p>')


def _esc(t: str) -> str:
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _table(rows, header=True, widths=None) -> str:
    out = ['<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/>'
           '<w:tblBorders>'
           + "".join(f'<w:{b} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                     for b in ("top", "left", "bottom", "right", "insideH", "insideV"))
           + "</w:tblBorders></w:tblPr>"]
    if widths:
        out.append("<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>")
    for i, row in enumerate(rows):
        trpr = "<w:trPr><w:cantSplit/></w:trPr>"
        if header and i == 0:
            trpr = "<w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>"
        cells = "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/></w:tcPr>'
            f'{_p(str(c), size=18, jc="center", ind=False)}</w:tc>' for c in row)
        out.append(f"<w:tr>{trpr}{cells}</w:tr>")
    out.append("</w:tbl>")
    # 表格后留一个空段，避免两表粘连
    out.append(_p("", ind=False))
    return "".join(out)


def _image(rid: str, name: str, w_pt: int, h_pt: int) -> str:
    cx, cy = int(w_pt * 12700), int(h_pt * 12700)
    return f'''<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>
<wp:inline distT="0" distB="0" distL="0" distR="0" {NS_WP}>
<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="1" name="{name}"/>
<a:graphic {NS_A}><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
<pic:pic {NS_PIC}><pic:nvPicPr><pic:cNvPr id="1" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>
</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'''


def _make_png(path: Path, w=600, h=300) -> Path:
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    for x in range(0, w, 40):
        d.line([(x, 0), (x, h)], fill=(210, 210, 210))
    for y in range(0, h, 40):
        d.line([(0, y), (w, y)], fill=(210, 210, 210))
    d.rectangle([40, 40, 200, 120], outline="black", width=3)
    d.rectangle([260, 60, 420, 160], outline="black", width=3)
    d.rectangle([440, 100, 560, 200], outline="black", width=3)
    d.line([(200, 80), (260, 110)], fill="black", width=3)
    d.line([(420, 130), (440, 150)], fill="black", width=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


def _pack(path: Path, body: str, images: list[tuple[str, Path]]) -> Path:
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, (rid, src) in enumerate(images, start=1):
        rels.append(f'<Relationship Id="{rid}" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                    f'Target="media/image{i}.png"/>')
    rels.append("</Relationships>")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS_W} {NS_R} {NS_WP} {NS_A} {NS_PIC}><w:body>{body}"
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
           'w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>'
           "</w:body></w:document>")
    styles = (f'<?xml version="1.0"?><w:styles {NS_W}>'
              '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
              '<w:pPr><w:outlineLvl w:val="0"/><w:spacing w:before="240" w:after="120"/></w:pPr>'
              '<w:rPr><w:b/><w:sz w:val="28"/></w:rPr></w:style>'
              '<w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
              "</w:styles>")
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Default Extension="png" ContentType="image/png"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
          "</Types>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   "</Relationships>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", "".join(rels))
        for i, (_rid, src) in enumerate(images, start=1):
            z.writestr(f"word/media/image{i}.png", src.read_bytes())
    return path


_EN_BODY = [
    "Mobile edge computing pushes computation to the network edge so that latency-sensitive "
    "applications can be served close to the end devices. The offloading decision couples "
    "radio scheduling with computation scheduling, which makes the problem combinatorial.",
    "We model the system as a set of users, each with a task described by input size, "
    "computation density and deadline. The edge server executes tasks in parallel with a "
    "bounded number of cores, and the wireless channel follows a block fading model.",
    "Energy consumption is dominated by the transmit power when the task is offloaded and by "
    "the local CPU when the task is executed on the device. Both terms are monotone in the "
    "task size, so the trade-off is governed by the channel state and the deadline slack.",
    "The proposed policy solves a relaxed problem and rounds the fractional solution. The "
    "relaxation is tight when the number of tasks per slot is large, which is the regime we "
    "target in dense deployments with many short tasks.",
    "We evaluate the policy on synthetic traces and on a measured trace from a campus network. "
    "The synthetic traces sweep the task arrival rate, the deadline slack and the channel "
    "quality, while the measured trace captures bursty arrivals during class breaks.",
    "Results show that the policy reduces energy by up to nineteen percent at the same deadline "
    "violation rate, and the gain grows with the number of users because the rounding loss "
    "amortises over a larger set of tasks.",
]

_ZH_BODY = [
    "移动边缘计算把算力下沉到网络边缘，使时延敏感的业务可以在靠近终端的位置完成，"
    "从而降低回传压力。卸载决策同时牵涉无线调度与计算调度，是一个组合优化问题。",
    "本文将系统建模为用户集合，每个用户的任务由输入规模、计算密度和截止时间描述。"
    "边缘服务器以有限的核心数并行执行任务，无线信道服从块衰落模型。",
    "能耗主要由两部分构成：卸载时的发射功耗与本地执行时的处理器功耗。两项都随任务规模"
    "单调增加，因此权衡取决于信道状态与截止时间的余量。",
    "所提策略先求解松弛问题再对分数解取整。当每个时隙的任务数较大时松弛是紧的，"
    "这正是密集部署、任务短小的场景。",
    "我们在合成轨迹与实测轨迹上评估策略。合成轨迹扫描任务到达率、截止时间余量与信道质量，"
    "实测轨迹取自校园网，包含课间突发到达。",
    "实验表明，在相同的超时率下该策略最多可降低百分之十九的能耗，且用户数越多增益越明显，"
    "因为取整损失被更多任务摊薄。",
]


def _build(path: Path, lang: str) -> Path:
    images = [("rId10", _make_png(path.parent / f"_fig1_{lang}.png")),
              ("rId11", _make_png(path.parent / f"_fig2_{lang}.png"))]
    body = []
    if lang == "en":
        body.append(_p("Energy-Efficient Adaptive Task Offloading for Dense Edge Networks",
                       bold=True, size=36, jc="center", ea="Times New Roman", ind=False))
        body.append(_p("First A. Author, Second B. Author", jc="center", ea="Times New Roman", ind=False))
        body.append(_p("Abstract—This paper studies adaptive task offloading in dense edge networks "
                       "and proposes a rounding-based policy that trades energy for deadline slack.",
                       size=18, ea="Times New Roman", jc="both"))
        body.append(_p("Index Terms—mobile edge computing, task offloading, energy efficiency",
                       size=18, ea="Times New Roman"))
        heads = ["I. INTRODUCTION", "II. SYSTEM MODEL", "III. PROPOSED POLICY",
                 "IV. EVALUATION", "V. CONCLUSION"]
        body_text = _EN_BODY
        cap1, cap2 = "TABLE 1", "TABLE 2"
        figcap1, figcap2 = "Fig. 1. System architecture.", "Fig. 2. Energy versus users."
    else:
        body.append(_p("面向密集边缘网络的自适应任务卸载方法", bold=True, size=36,
                       jc="center", ind=False))
        body.append(_p("张三　李四", jc="center", ind=False))
        body.append(_p("摘要：本文研究密集边缘网络中的自适应任务卸载，提出一种基于取整的策略，"
                       "在截止时间余量约束下换取能耗下降。", size=18, jc="both"))
        body.append(_p("关键词：移动边缘计算；任务卸载；能效", size=18))
        heads = ["1 引言", "2 系统模型", "3 卸载策略", "4 实验评估", "5 结论"]
        body_text = _ZH_BODY
        cap1, cap2 = "表 1", "表 2"
        figcap1, figcap2 = "图 1 系统结构", "图 2 能耗随用户数变化"

    body.append(_p(heads[0], style="Heading1", bold=True, size=28, ind=False))
    for t in body_text[:3]:
        body.append(_p(t, jc="both"))
    body.append(_p("$E=mc^{2}$ 与 $\\alpha+\\beta=\\gamma$ 是本文用到的两个基本关系。", jc="both"))
    body.append(_p(heads[1], style="Heading1", bold=True, size=28, ind=False))
    for t in body_text[3:]:
        body.append(_p(t, jc="both"))
    body.append(_p(cap1, jc="center", size=18, ind=False))
    rows = [["User", "Task (KB)", "Deadline (ms)", "Channel"]]
    rows += [[f"U{i}", str(120 + 7 * i), str(80 + 3 * i), f"{-95 - (i % 7)} dBm"] for i in range(1, 111)]
    body.append(_table(rows, widths=[1200, 1200, 1200, 1200]))
    body.append(_p(heads[2], style="Heading1", bold=True, size=28, ind=False))
    for t in body_text[4:]:
        body.append(_p(t, jc="both"))
    body.append(_p(cap2, jc="center", size=18, ind=False))
    body.append(_table([["Scheme", "Energy (J)", "Latency (ms)"],
                        ["Proposed", "0.82", "41"],
                        ["Greedy", "1.07", "39"],
                        ["Local", "1.64", "12"]], widths=[1400, 1400, 1400]))
    body.append(_image("rId10", "fig1", 160, 80))
    body.append(_p(figcap1, jc="center", size=18, ind=False))
    body.append(_image("rId11", "fig2", 160, 80))
    body.append(_p(figcap2, jc="center", size=18, ind=False))
    body.append(_p(heads[3], style="Heading1", bold=True, size=28, ind=False))
    body.append(_p("$\\eta=\\frac{E_{base}-E_{ours}}{E_{base}}$ 用于衡量节能比例，"
                   "其中 $E_{base}$ 为贪心策略的能耗。", jc="both"))
    body.append(_p(heads[4], style="Heading1", bold=True, size=28, ind=False))
    body.append(_p("本文提出的策略在密集场景下兼顾能耗与截止时间，后续将考虑多跳协同。", jc="both"))
    body.append(_p("参考文献" if lang != "en" else "REFERENCES",
                   style="Heading1", bold=True, size=28, ind=False))
    for i in range(1, 23):
        if lang == "en":
            body.append(_p(f"[{i}] A. Author, “A representative paper title number {i},” "
                           f"IEEE Trans. Mobile Comput., vol. {10 + i % 5}, no. {i % 9 + 1}, "
                           f"pp. {100 + i}–{110 + i}, 20{10 + i % 12}.", size=18, ind=False))
        else:
            body.append(_p(f"[{i}] 作者{i}. 一篇用于测试的参考文献标题：第 {i} 条[J]. "
                           f"计算机学报, 20{10 + i % 12}, {40 + i % 6}({i % 12 + 1}): {100 + i}-{110 + i}.",
                           size=18, ind=False))
    return _pack(path, "".join(body), images)


def main(argv) -> int:
    out = Path(argv[1] if len(argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    for lang, name in (("en", "长文测试文档-英文.docx"), ("zh", "长文测试文档-中文.docx")):
        p = _build(out / name, lang)
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
