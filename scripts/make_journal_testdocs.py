"""生成 IEEE / 自动化学报短文 的配套测试文档（2026-10-17）。

目的：给出可复跑的产物级验收素材（此前这两个模板没有测试文档）。
只做「像真论文」的最小结构：题目/作者/摘要/关键词/章节/公式/表格/图注/参考文献。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="png" ContentType="image/png"/>'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
      '</Types>')
RELS = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>')
SECT = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="851" w:footer="992"/></w:sectPr>')


def p(text="", *, style=None, bold=False, size=24, jc=None, ea="宋体", ascii_="Times New Roman",
      ind=True, outline=None):
    ppr = "<w:pPr>"
    if style:
        ppr += f'<w:pStyle w:val="{style}"/>'
    if outline is not None:
        ppr += f'<w:outlineLvl w:val="{outline}"/>'
    if jc:
        ppr += f'<w:jc w:val="{jc}"/>'
    if ind:
        ppr += '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
    ppr += (f'<w:rPr><w:rFonts w:eastAsia="{ea}" w:ascii="{ascii_}" w:hAnsi="{ascii_}"/>'
            f'{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr></w:pPr>')
    run = (f'<w:r><w:rPr><w:rFonts w:eastAsia="{ea}" w:ascii="{ascii_}" w:hAnsi="{ascii_}"/>'
           f'{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr>'
           f'<w:t xml:space="preserve">{text}</w:t></w:r>') if text else ""
    return f"<w:p>{ppr}{run}</w:p>"


def tbl(rows, widths=(2400, 2400, 2400)):
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    body = ""
    for i, row in enumerate(rows):
        cells = ""
        for j, cell in enumerate(row):
            cells += (f'<w:tc><w:tcPr><w:tcW w:w="{widths[j]}" w:type="dxa"/></w:tcPr>'
                      + p(cell, size=20, ind=False) + "</w:tc>")
        trpr = '<w:trPr><w:tblHeader/></w:trPr>' if i == 0 else ""
        body += f"<w:tr>{trpr}{cells}</w:tr>"
    return (f'<w:tbl><w:tblPr><w:tblW w:w="7200" w:type="dxa"/>'
            f'<w:jc w:val="center"/><w:tblBorders>'
            f'<w:top w:val="single" w:sz="8"/><w:bottom w:val="single" w:sz="8"/>'
            f'</w:tblBorders></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>')


def build(path: Path, blocks: list[str]):
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>" + "".join(blocks) + SECT + "</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/_rels/document.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", (
            f'<?xml version="1.0"?><w:styles {NS}>'
            '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
            '<w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
            '<w:rPr><w:b/><w:sz w:val="42"/></w:rPr></w:style></w:styles>'))
    return path


def ieee(out: Path) -> Path:
    b = [
        p("Energy-Efficient Adaptive Task Offloading for Mobile Edge Computing",
          bold=True, size=36, jc="center", ea="Times New Roman", ind=False),
        p("Zhang San, Li Si, and Wang Wu", size=20, jc="center", ea="Times New Roman", ind=False),
        p("Abstract—Mobile edge computing (MEC) enables latency-sensitive applications "
          "by moving computation close to users. This paper proposes an adaptive "
          "offloading policy that jointly considers channel state, queue backlog, and "
          "energy budget. Experiments on a 24-node testbed show a 23% reduction in "
          "energy consumption at comparable latency.", size=20, ea="Times New Roman", ind=False),
        p("Index Terms—Mobile edge computing, task offloading, energy efficiency, Lyapunov optimization.",
          size=20, ea="Times New Roman", ind=False),
        p("I. INTRODUCTION", style="Heading1", bold=True, size=20, ea="Times New Roman", ind=False),
        p("Mobile edge computing has attracted significant attention from both academia "
          "and industry [1], [2]. Offloading decisions must balance latency, energy, and "
          "reliability, which is challenging under stochastic workloads."),
        p("II. SYSTEM MODEL", style="Heading1", bold=True, size=20, ea="Times New Roman", ind=False),
        p("We consider a base station serving N users. The achievable rate is given by"),
        p("$R = B \\log_2(1 + P h / \\sigma^2)$", jc="center", ind=False),
        p("where B is the bandwidth, P the transmit power, h the channel gain, and sigma "
          "the noise power."),
        p("TABLE 1", size=20, jc="center", ea="Times New Roman", ind=False),
        p("SIMULATION PARAMETERS", size=20, jc="center", ea="Times New Roman", ind=False),
        tbl([["Parameter", "Symbol", "Value"],
             ["Bandwidth", "B", "20 MHz"],
             ["Transmit power", "P", "0.2 W"],
             ["Noise power", "sigma", "-174 dBm/Hz"]]),
        p("TABLE 2", size=20, jc="center", ea="Times New Roman", ind=False),
        p("COMPARISON WITH BASELINES", size=20, jc="center", ea="Times New Roman", ind=False),
        tbl([["Scheme", "Energy (J)", "Latency (ms)"],
             ["Proposed", "0.82", "41"],
             ["Greedy", "1.07", "39"]]),
        p("III. PROPOSED POLICY", style="Heading1", bold=True, size=20, ea="Times New Roman", ind=False),
        p("The proposed policy solves a per-slot optimization problem and updates the "
          "dual variables with a subgradient step."),
        p("Fig. 1. Energy consumption versus the number of users.", size=20, jc="center",
          ea="Times New Roman", ind=False),
        p("IV. CONCLUSION", style="Heading1", bold=True, size=20, ea="Times New Roman", ind=False),
        p("We presented an adaptive offloading policy that reduces energy consumption "
          "while preserving latency guarantees."),
        p("REFERENCES", style="Heading1", bold=True, size=20, ea="Times New Roman", ind=False),
        p("[1] M. Satyanarayanan, \"The emergence of edge computing,\" Computer, vol. 50, "
          "no. 1, pp. 30-39, 2017.", size=18, ea="Times New Roman", ind=False),
        p("[2] Y. Mao et al., \"A survey on mobile edge computing,\" IEEE Commun. Surveys "
          "Tuts., vol. 19, no. 4, pp. 2322-2355, 2017.", size=18, ea="Times New Roman", ind=False),
    ]
    return build(out, b)


def auto_brief(out: Path) -> Path:
    b = [
        p("移动边缘计算中能量高效的自适应任务卸载方法", bold=True, size=32, jc="center", ind=False),
        p("张三1  李四2  王五1", size=21, jc="center", ind=False),
        p("（1. 某某大学 计算机学院，北京 100000；2. 某某研究院，上海 200000）",
          size=18, jc="center", ind=False),
        p("摘要：针对移动边缘计算中任务卸载的能量与时延折中问题，提出一种自适应卸载策略，"
          "联合考虑信道状态、队列积压与能量预算。在 24 节点试验床上的实验表明，"
          "在时延相当的情况下能耗降低 23%。", size=18, ind=False),
        p("关键词：移动边缘计算；任务卸载；能量效率；李雅普诺夫优化", size=18, ind=False),
        p("中图分类号：TP393    文献标识码：A", size=18, ind=False),
        p("1  引言", style="Heading1", bold=True, size=21, ind=False),
        p("移动边缘计算将计算能力下沉到网络边缘，可满足时延敏感型应用的需求[1-2]。"
          "卸载决策需要在时延、能量与可靠性之间取得平衡。"),
        p("2  系统模型", style="Heading1", bold=True, size=21, ind=False),
        p("考虑基站服务 N 个用户，可达速率为"),
        p("$R = B \\log_2(1 + P h / \\sigma^2)$", jc="center", ind=False),
        p("式中 B 为带宽，P 为发射功率，h 为信道增益，σ 为噪声功率。"),
        p("3  仿真结果", style="Heading1", bold=True, size=21, ind=False),
        p("仿真参数如表 1 所示。", ind=True),
        tbl([["参数", "符号", "取值"], ["带宽", "B", "20 MHz"],
             ["发射功率", "P", "0.2 W"], ["噪声功率", "σ", "-174 dBm/Hz"]],
            widths=(2400, 2400, 2400)),
        p("4  结论", style="Heading1", bold=True, size=21, ind=False),
        p("本文提出的自适应卸载策略在保证时延的同时降低了能耗。"),
        p("参考文献", style="Heading1", bold=True, size=21, ind=False),
        p("[1] 施巍松, 张星洲, 王一帆, 等. 边缘计算：现状与展望[J]. 计算机研究与发展, "
          "2019, 56(1): 69-89.", size=18, ind=False),
        p("[2] 李四, 王五. 移动边缘计算中的任务卸载综述[J]. 计算机学报, 2021, 44(5): 1001-1020.",
          size=18, ind=False),
    ]
    return build(out, b)


def main():
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"<scratch>/audit1017/testdocs")
    base.mkdir(parents=True, exist_ok=True)
    a = ieee(base / "IEEE测试文档.docx")
    b = auto_brief(base / "自动化学报短文测试文档.docx")
    print("OK", a, b, sep="\n")


if __name__ == "__main__":
    main()
