r"""earlyz.latex L2：工程 → Document IR（块结构、编号、标签、cls 语义识别、内容不丢）。

期望编号按 LaTeX 内核 / amsmath / subcaption / longtable 的计数规则写；真实工程对账见末尾
test_real_thesis_labels_match_tex_aux（裁判 = TeX Live 编译出的 .aux，固化在 tests/data/latex_aux_reference.json）。
"""
import json
import shutil
from pathlib import Path

import pytest

from earlyz.latex.document import parse_project
from earlyz.latex.ir import (Bibliography, Code, Equation, Float, Heading, ListBlock, Marker, Para, Raw,
                             Theorem, walk)
from earlyz.latex.parse_text import inline_text


def _doc(tmp_path, body, cls="report", pre="", files=None, cls_src=None):
    for name, text in (files or {}).items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    cls_path = ""
    if cls_src is not None:
        (tmp_path / (cls + ".cls")).write_text(cls_src, encoding="utf-8")
        cls_path = cls + ".cls"
    src = "\\documentclass{" + cls + "}\n" + pre + "\n\\begin{document}\n" + body + "\n\\end{document}\n"
    (tmp_path / "main.tex").write_text(src, encoding="utf-8")
    return parse_project(tmp_path, "main.tex", cls_path)


def _all(doc, kind):
    return [b for b in walk(doc.blocks) if isinstance(b, kind)]


def _num(doc, key):
    return doc.labels[key]["number"]


# ── 章节 / 浮动体 / 公式编号 ─────────────────────────────────────


def test_report_numbers_by_chapter(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter{A}\label{c:a}
\section{S}\label{s:1}
\begin{figure}\caption{F}\label{f:1}\end{figure}
\begin{equation}x\label{e:1}\end{equation}
\chapter{B}
\begin{table}\caption{T}\label{t:1}\end{table}
\begin{figure}\caption{G}\label{f:2}\end{figure}
""")
    assert doc.top_level == "chapter"
    assert [_num(doc, k) for k in ("c:a", "s:1", "f:1", "e:1", "t:1", "f:2")] == \
        ["1", "1.1", "1.1", "1.1", "2.1", "2.1"]


def test_article_numbers_continuously(tmp_path):
    doc = _doc(tmp_path, r"""
\section{A}\begin{figure}\caption{F}\label{f:1}\end{figure}
\section{B}\begin{figure}\caption{G}\label{f:2}\end{figure}
\begin{equation}y\label{e:1}\end{equation}
""", cls="article")
    assert doc.top_level == "section"
    assert (_num(doc, "f:1"), _num(doc, "f:2"), _num(doc, "e:1")) == ("1", "2", "1")


def test_counterwithin_from_preamble(tmp_path):
    doc = _doc(tmp_path, r"""
\section{A}\section{B}\begin{equation}y\label{e:1}\end{equation}
""", cls="article", pre=r"\usepackage{amsmath}\numberwithin{equation}{section}")
    assert _num(doc, "e:1") == "2.1"


def test_starred_and_appendix(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter*{前言}\chapter{A}\appendix\chapter{附}\label{c:x}
\begin{figure}\caption{F}\label{f:x}\end{figure}
""")
    heads = _all(doc, Heading)
    assert heads[0].numbered is False and heads[0].number == ""
    assert _num(doc, "c:x") == "A" and _num(doc, "f:x") == "A.1"


def test_align_rows_nonumber_tag_and_subequations(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter{A}
\begin{align}a&=1\label{r1}\\b&=2\nonumber\\c&=3\tag{*}\label{r3}\\d&=4\label{r4}\end{align}
\begin{subequations}\label{grp}
\begin{equation}x\label{sa}\end{equation}
\begin{equation}y\label{sb}\end{equation}
\end{subequations}
\begin{equation*}z\end{equation*}
\begin{equation}w\label{after}\end{equation}
""", pre=r"\usepackage{amsmath}")
    assert [_num(doc, k) for k in ("r1", "r3", "r4")] == ["1.1", "*", "1.2"]
    assert (_num(doc, "sa"), _num(doc, "sb")) == ("1.3a", "1.3b")
    assert _num(doc, "after") == "1.4"
    eq = _all(doc, Equation)[0]
    assert eq.rows == 4 and eq.number == ["1.1", "", "*", "1.2"]


def test_subfigure_labels_follow_thesubfigure(tmp_path):
    body = r"""
\chapter{A}
\begin{figure}
\subcaptionbox{左\label{s:a}}{\includegraphics{a.png}}
\subcaptionbox{右\label{s:b}}{\includegraphics{b.png}}
\caption{两图}\label{f:ab}
\end{figure}
"""
    doc = _doc(tmp_path, body, pre=r"\usepackage{subcaption}")
    assert (_num(doc, "f:ab"), _num(doc, "s:a"), _num(doc, "s:b")) == ("1.1", "1.1a", "1.1b")
    fl = _all(doc, Float)[0]
    assert [inline_text(s.caption) for s in fl.subfloats] == ["左", "右"]
    assert [s.images[0]["path"] for s in fl.subfloats] == ["a.png", "b.png"]
    doc2 = _doc(tmp_path, body, pre=r"\usepackage{subcaption}\renewcommand{\thesubfigure}{(\alph{subfigure})}")
    assert _num(doc2, "s:a") == "1.1(a)"


def test_caption_star_before_caption_becomes_note(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter{A}
\begin{figure}\caption*{说明文字}\caption{图题}\label{f:1}\end{figure}
\begin{figure}\caption*{无编号}\end{figure}
\begin{figure}\caption{第二}\label{f:2}\end{figure}
""")
    figs = _all(doc, Float)
    assert inline_text(figs[0].caption) == "图题" and figs[0].numbered
    assert any(isinstance(b, Para) and inline_text(b.inlines) == "说明文字" for b in figs[0].extra)
    assert figs[1].numbered is False
    assert (_num(doc, "f:1"), _num(doc, "f:2")) == ("1.1", "1.2")
    assert not doc.unsupported


def test_longtable_caption_label_and_sections(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter{A}
\begin{table}\caption{前表}\end{table}
\begin{longtable}{cc}
\caption{长表}\label{t:long}\\
\toprule 甲 & 乙 \\ \midrule
\endfirsthead
\caption*{续表}\\ \toprule 甲 & 乙 \\ \midrule
\endhead
\bottomrule \multicolumn{2}{r}{续下页}
\endfoot
\bottomrule
\endlastfoot
1 & 2 \\
3 & 4 \\
\end{longtable}
""", pre=r"\usepackage{longtable,booktabs}")
    assert _num(doc, "t:long") == "1.2"
    fl = [f for f in _all(doc, Float) if f.env == "longtable"][0]
    g = fl.grids[0]
    texts = [[inline_text(c.inlines) for c in r.cells] for r in g.rows]
    assert texts == [["甲", "乙"], ["1", "2"], ["3", "4"]]      # 续页表头 / 每页表尾不进 IR
    assert g.header_rows == 1
    assert g.rows[0].rule_above == "toprule" and g.rows[-1].rule_below == "bottomrule"
    assert not doc.unsupported


def test_theorem_counters_shared_and_within(tmp_path):
    doc = _doc(tmp_path, r"""
\chapter{A}
\begin{thm}[名]\label{t1}x\end{thm}
\begin{lem}\label{l1}y\end{lem}
\begin{rem}z\end{rem}
\chapter{B}
\begin{thm}\label{t2}w\end{thm}
""", pre=r"\usepackage{amsthm}\newtheorem{thm}{定理}[chapter]\newtheorem{lem}[thm]{引理}\newtheorem*{rem}{注}")
    assert [_num(doc, k) for k in ("t1", "l1", "t2")] == ["1.1", "1.2", "2.1"]
    th = _all(doc, Theorem)
    assert th[0].name == "定理" and inline_text(th[0].title) == "名"
    assert th[2].numbered is False


def test_enumerate_item_labels(tmp_path):
    doc = _doc(tmp_path, r"\begin{enumerate}\item a\item b\label{i:b}\end{enumerate}", cls="article")
    assert _num(doc, "i:b") == "2"
    assert isinstance(_all(doc, ListBlock)[0], ListBlock)


# ── cls 语义识别（只看 cls 代码，不按学校名猜） ─────────────────


_CLS = r"""
\LoadClass{report}
\newenvironment{acknowledgements}{\chapter*{致谢}}{}
\NewDocumentEnvironment{denotation}{O{2.5cm}}{\chapter*{符号说明}\begin{description}}{\end{description}}
\newcommand\copyrightpage{\begin{titlepage}版权\end{titlepage}}
\newlist{achievements}{enumerate}{1}
"""


def test_cls_chapter_env_list_env_and_page_command(tmp_path):
    doc = _doc(tmp_path, r"""
\copyrightpage
\chapter{正文}
\begin{denotation}[3cm]\item[$x$] 变量\end{denotation}
\begin{acknowledgements}感谢\label{ack}\end{acknowledgements}
\begin{achievements}\item 论文一\end{achievements}
""", cls="mythesis", cls_src=_CLS)
    marks = [b.name for b in _all(doc, Marker)]
    assert "make:copyrightpage" in marks                     # 整页命令 → Marker，cls 写死的文字不进正文
    heads = [(inline_text(h.title), h.role, h.numbered) for h in _all(doc, Heading)]
    assert heads == [("正文", "", True), ("符号说明", "denotation", False), ("致谢", "acknowledgements", False)]
    lists = _all(doc, ListBlock)
    assert [l.style for l in lists] == ["description", "enumerate"]
    assert doc.labels["ack"] == {"kind": "heading", "number": ""}
    assert not doc.unsupported, doc.unsupported


# ── 工程拼接 / 内容不丢 ──────────────────────────────────────────


def test_input_include_and_missing_file_note(tmp_path):
    doc = _doc(tmp_path, r"\input{chap/a}\include{chap/b}\input{nope}",
               files={"chap/a.tex": r"\chapter{A}", "chap/b.tex": r"\chapter{B}"})
    assert [inline_text(h.title) for h in _all(doc, Heading)] == ["A", "B"]
    assert any("nope" in n for n in doc.notes)
    assert doc.stats["files"] == ["main.tex", "chap/a.tex", "chap/b.tex"]


def test_include_cannot_escape_project_root(tmp_path):
    outside = tmp_path.parent / "outside_secret.tex"
    outside.write_text(r"\chapter{泄露}", encoding="utf-8")
    proj = tmp_path / "p"
    proj.mkdir()
    doc = _doc(proj, r"\input{../outside_secret}")
    assert not _all(doc, Heading)


def test_raw_blocks_keep_source(tmp_path):
    doc = _doc(tmp_path, r"""
\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}
\begin{algorithm}\caption{算法}\label{alg:1}\KwData{x}\While{c}{d}\end{algorithm}
\begin{lstlisting}[language=Python]
print("%s" % 1)
\end{lstlisting}
""", cls="article", pre=r"\usepackage{tikz,algorithm2e,listings}")
    raws = _all(doc, Raw)
    # 控制词后的空格按 TeX 规则吞掉：\\draw(0,0) 与 \\draw (0,0) 等价（Raw 存 TeX 等价源码）
    assert raws[0].env == "tikzpicture" and "\\draw(0,0)--(1,1);" in raws[0].latex
    assert raws[1].reason == "算法伪代码" and "\\While{c}{d}" in raws[1].latex
    alg = [f for f in _all(doc, Float) if f.type == "algorithm"][0]
    assert inline_text(alg.caption) == "算法" and _num(doc, "alg:1") == "1"
    code = _all(doc, Code)[0]
    assert code.lang == "Python" and code.text == 'print("%s" % 1)'
    assert not doc.unsupported, doc.unsupported


def test_unknown_command_counted_not_dropped(tmp_path):
    doc = _doc(tmp_path, r"前\mystery{内容}后", cls="article")
    assert doc.unsupported.get("\\mystery") == 1
    text = inline_text(_all(doc, Para)[0].inlines)
    assert "前" in text and "后" in text


def test_user_macros_expanded_inside_math(tmp_path):
    doc = _doc(tmp_path, r"\begin{equation}\vct{v}=\R\end{equation}", cls="article",
               pre=r"\newcommand{\vct}[1]{\boldsymbol{#1}}\def\R{\mathbb{R}}")
    assert _all(doc, Equation)[0].latex == "\\boldsymbol{v}=\\mathbb{R}"


# ── 行内 ─────────────────────────────────────────────────────────


def test_inline_char_symbol_string_siunitx(tmp_path):
    src = r'''\texttt{\char`\\cite} \symbol{"4E00} \string\ref{} \SI{3.5}{\kilo\meter\per\second} \SIrange{1}{2}{\celsius}'''
    doc = _doc(tmp_path, src, cls="article", pre=r"\usepackage{siunitx}")
    text = inline_text(_all(doc, Para)[0].inlines)
    assert "\\cite" in text and "一" in text and "\\ref" in text
    # siunitx 默认：数值与单位、单位与单位之间是细空格（quantity-product / inter-unit-product = \\,），\\per → 负指数
    assert "3.5\u2009km\u2009s⁻¹" in text
    assert "1\u2009°C to 2\u2009°C" in text
    assert not doc.unsupported, doc.unsupported


def test_cite_ref_footnote(tmp_path):
    doc = _doc(tmp_path, r"见\cite[p.~3]{a,b}与图\ref{f}\footnote{注}。", cls="article")
    inl = _all(doc, Para)[0].inlines
    cite = [i for i in inl if i.t == "cite"][0]
    assert cite.data["keys"] == ["a", "b"] and cite.data["post"].replace("\u00a0", " ") == "p. 3"
    assert [i.v for i in inl if i.t == "ref"] == ["f"]
    fn = [i for i in inl if i.t == "footnote"][0]
    assert inline_text(fn.data["blocks"][0].inlines) == "注"
    assert doc.stats["unresolved_refs"] == ["f"]


def test_thebibliography_items(tmp_path):
    doc = _doc(tmp_path, r"\begin{thebibliography}{9}\bibitem{k1} 张三. 书\newblock 出版社.\end{thebibliography}",
               cls="article")
    bib = _all(doc, Bibliography)[0]
    assert bib.style == "thebibliography" and bib.items[0].key == "k1"
    assert "出版社" in inline_text(bib.items[0].inlines)


# ── 真实工程对账：TeX Live .aux = 裁判（本机有素材才跑） ─────────────

_REF = json.loads((Path(__file__).parent / "data" / "latex_aux_reference.json").read_text(encoding="utf-8"))
_THESES = Path("<journal-corpus-root>/Latex/学位论文")


@pytest.mark.skipif(not _THESES.is_dir() or shutil.which("kpsewhich") is None and
                    not Path("<texlive>/bin/windows/kpsewhich.exe").exists(),
                    reason="本机无学位论文素材或 TeX Live（cls 要 kpsewhich 定位）")
@pytest.mark.parametrize("name", sorted(_REF["projects"]))
def test_real_thesis_labels_match_tex_aux(name, tmp_path):
    from earlyz.latex.project import open_project, select_main
    case = _REF["projects"][name]
    proj = open_project(_THESES / name, tmp_path)
    ana = select_main(proj, case["main"])
    cls = ana.cls.path if ana.cls.where in ("project", "tex") else ""
    doc = parse_project(proj.root, case["main"], cls)
    mine = {k: v.get("number", "") for k, v in doc.labels.items()}
    diff = {k: (want, mine.get(k)) for k, want in case["labels"].items() if mine.get(k) != want}
    assert not diff, diff
