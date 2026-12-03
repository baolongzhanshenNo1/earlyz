"""earlyz.latex：工程入口（zip/文件夹/.tex）、主文件识别、编码、cls 定位、缺失清单、前置字段。

规则取自 12 个真实工程的实测（nightB/probe_latex_project.py）；这里用最小工程逐条锁定。
测试不依赖本机 TeX：find_tex_tool 一律打桩为 None（= 用户本机没装 TeX）。
"""
import zipfile

import pytest

import earlyz.latex.project as lp
from earlyz.latex.front_fields import extract_front


@pytest.fixture(autouse=True)
def _no_tex(monkeypatch):
    monkeypatch.setattr(lp, "find_tex_tool", lambda name="kpsewhich": None)


DOC = "\\documentclass{%s}\n\\begin{document}\n%s\n\\end{document}\n"


def _w(p, text, enc="utf-8"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(enc))
    return p


def _zip(path, entries):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


# ── zip 安全 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", ["../evil.tex", "/abs/evil.tex", "C:/win/evil.tex", "a/../../evil.tex"])
def test_zip_rejects_escape(tmp_path, bad):
    zp = _zip(tmp_path / "p.zip", {"main.tex": DOC % ("article", "x"), bad: "x"})
    with pytest.raises(lp.ProjectError, match="工程外"):
        lp.open_project(zp, tmp_path / "work")
    assert not (tmp_path / "evil.tex").exists()


def test_zip_rejects_bomb(tmp_path):
    zp = _zip(tmp_path / "p.zip", {"main.tex": DOC % ("article", "x"), "pad.bin": b"\0" * (4 << 20)})
    with pytest.raises(lp.ProjectError, match="体积异常"):
        lp.open_project(zp, tmp_path / "work")


def test_zip_bad_file(tmp_path):
    bad = _w(tmp_path / "p.zip", "not a zip")
    with pytest.raises(lp.ProjectError, match="损坏"):
        lp.open_project(bad, tmp_path / "work")


def test_zip_single_top_dir_unwrapped(tmp_path):
    zp = _zip(tmp_path / "p.zip", {"proj/main.tex": DOC % ("article", "x"), "__MACOSX/._main.tex": "x"})
    proj = lp.open_project(zp, tmp_path / "work")
    assert proj.kind == "zip" and proj.root.name == "proj"
    assert [c.file for c in proj.candidates] == ["main.tex"]


def test_unsupported_suffix(tmp_path):
    with pytest.raises(lp.ProjectError, match="只支持"):
        lp.open_project(_w(tmp_path / "a.docx", "x"), tmp_path / "w")


# ── 主文件识别 R0–R4 ─────────────────────────────────────────────────


def test_r0_magic_comment(tmp_path):
    _w(tmp_path / "thesis.tex", DOC % ("article", "\\input{chap/a}"))
    _w(tmp_path / "chap" / "a.tex", "% !TEX root = ../thesis.tex\n\\section{A}")
    _w(tmp_path / "other.tex", DOC % ("article", "y"))
    proj = lp.open_project(tmp_path, tmp_path / "w")
    assert proj.unique and proj.candidates[0].file == "thesis.tex" and proj.candidates[0].rule == "R0"


def test_r2_referenced_doc_excluded_but_wrapper_does_not_exclude(tmp_path):
    # AAS 实况：rb_template.tex 只是包装壳（无 \documentclass），不应把 template.tex 排除掉
    _w(tmp_path / "template.tex", DOC % ("aas", "正文"))
    _w(tmp_path / "rb_template.tex", "\\RequirePackage[2006/04/24]{latexrelease}\n\\input{template.tex}\n")
    # 被另一篇文档 \include 的完整文档 → 排除
    _w(tmp_path / "main.tex", DOC % ("article", "\\include{part}"))
    _w(tmp_path / "part.tex", DOC % ("article", "part"))
    proj = lp.open_project(tmp_path, tmp_path / "w")
    files = [c.file for c in proj.candidates]
    assert "template.tex" in files and "part.tex" not in files


def test_r3_r4_ranking_and_ltxdoc(tmp_path):
    _w(tmp_path / "main.tex", DOC % ("article", "a"))
    _w(tmp_path / "zzz.tex", DOC % ("article", "b" * 500))
    _w(tmp_path / "testfiles" / "t1.tex", DOC % ("article", "c"))
    _w(tmp_path / "pkg.tex", DOC % ("ltxdoc", "doc"))
    proj = lp.open_project(tmp_path, tmp_path / "w")
    files = [c.file for c in proj.candidates]
    assert files[0] == "main.tex"
    assert "testfiles/t1.tex" not in files and "pkg.tex" not in files


def test_no_main_file(tmp_path):
    _w(tmp_path / "chap.tex", "\\section{A}")
    with pytest.raises(lp.ProjectError, match="没有找到主文件"):
        lp.open_project(tmp_path, tmp_path / "w")


def test_single_tex_entry(tmp_path):
    t = _w(tmp_path / "paper.tex", DOC % ("article", "x"))
    _w(tmp_path / "other.tex", DOC % ("article", "y"))
    proj = lp.open_project(t, tmp_path / "w")
    assert proj.kind == "tex" and [c.file for c in proj.candidates] == ["paper.tex"]


# ── 多候选 → 问答卡 ──────────────────────────────────────────────────


def test_question_recommended_first_and_select(tmp_path):
    _w(tmp_path / "cas-sc-template.tex", DOC % ("cas-sc", "a"))
    _w(tmp_path / "cas-dc-template.tex", DOC % ("cas-dc", "b"))
    proj = lp.open_project(tmp_path, tmp_path / "w")
    q = proj.to_question()
    assert q["id"] == "latex_main" and q["multi_select"] is False
    assert q["options"][0]["label"].endswith("（推荐）")
    assert all(not o["label"].endswith("（推荐）") for o in q["options"][1:])
    # 用户选回传的 label 可能带「（推荐）」后缀
    ana = lp.select_main(proj, q["options"][1]["label"])
    assert ana.main == q["options"][1]["label"]
    ana0 = lp.select_main(proj, q["options"][0]["label"])
    assert ana0.main == proj.candidates[0].file
    with pytest.raises(lp.ProjectError, match="不在候选"):
        lp.select_main(proj, "../../etc/passwd")


def test_unique_has_no_question(tmp_path):
    _w(tmp_path / "main.tex", DOC % ("article", "a"))
    assert lp.open_project(tmp_path, tmp_path / "w").to_question() is None


# ── 编码 ─────────────────────────────────────────────────────────────


def test_gbk_declared_utf8_mismatch(tmp_path):
    # CjC 实况：主文件 GBK 编码却 \usepackage{CJKutf8}
    src = "\\documentclass{article}\n\\usepackage{CJKutf8}\n\\begin{document}\n中文摘要\n\\end{document}\n"
    _w(tmp_path / "CjC.tex", src, enc="gbk")
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.encoding == "gb18030" and ana.declared_encoding == "utf-8" and ana.encoding_mismatch
    assert any("GB18030" in n and "UTF-8" in n for n in ana.notes)


def test_utf8_consistent(tmp_path):
    src = "\\documentclass{article}\n\\usepackage[utf8]{inputenc}\n\\begin{document}\n中文\n\\end{document}\n"
    _w(tmp_path / "main.tex", src)
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.encoding == "utf-8" and not ana.encoding_mismatch


# ── cls 定位与降级说明 ───────────────────────────────────────────────


def test_cls_in_project_subdir(tmp_path):
    _w(tmp_path / "doc" / "main.tex", DOC % ("mycls", "x"))
    _w(tmp_path / "cls" / "mycls.cls", "\\ProvidesClass{mycls}")
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.cls.where == "project" and ana.cls.path == "cls/mycls.cls"


def test_cls_standard(tmp_path):
    _w(tmp_path / "main.tex", DOC % ("ctexart", "x"))
    assert lp.select_main(lp.open_project(tmp_path, tmp_path / "w")).cls.where == "standard"


def test_cls_builtin_map_when_no_tex(tmp_path):
    body = "\\thusetup{title = {清华论文}, author = {张三}}\n\\begin{abstract}摘要内容\\end{abstract}\n"
    _w(tmp_path / "main.tex", DOC % ("thuthesis", body))
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.cls.where == "builtin_map" and not ana.tex_available
    assert ana.front.fields["title"] == "清华论文" and ana.front.fields["author"] == "张三"
    assert "内置的 thuthesis 字段对照表" in ana.notes[0]
    assert any(n.startswith("没读到的封面字段") and "中文关键词" in n for n in ana.notes)


def test_cls_tex_found(tmp_path, monkeypatch):
    monkeypatch.setattr(lp, "_kpsewhich", lambda f: "e:/texlive/2026/texmf-dist/tex/latex/x/" + f)
    _w(tmp_path / "main.tex", DOC % ("sjtuthesis", "x"))
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.cls.where == "tex" and ana.cls.path.endswith("sjtuthesis.cls")


def test_cls_unknown_lists_unresolved(tmp_path):
    body = "\\title{T}\n\\author{A}\n\\schoolcode{10001}\n\\maketitle\n\\section{Intro}\n"
    _w(tmp_path / "main.tex", DOC % ("nosuchthesis", body))
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert ana.cls.where == "unknown" and ana.front.source == "generic"
    assert ana.front.unresolved == ["schoolcode"]
    assert any("schoolcode" in n for n in ana.notes)
    assert any("中文摘要" in n for n in ana.notes)


# ── 缺失清单 ─────────────────────────────────────────────────────────


def test_missing_files_listed(tmp_path):
    body = ("\\graphicspath{{figs/}}\n\\input{chap/missing}\n\\input{chap/ok}\n"
            "\\includegraphics[width=3cm]{here}\n\\includegraphics{gone}\n"
            "\\psfig{file=old.eps,width=5cm}\n\\bibliography{refs,nobib}\n")
    _w(tmp_path / "main.tex", DOC % ("article", body))
    _w(tmp_path / "chap" / "ok.tex", "\\section{OK}\n\\includegraphics{#1}\n")
    _w(tmp_path / "figs" / "here.png", "png")
    _w(tmp_path / "refs.bib", "@article{a,}")
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    got = {(m["kind"], m["name"]) for m in ana.missing}
    assert got == {("tex", "chap/missing"), ("image", "gone"), ("image", "old.eps"), ("bib", "nobib")}
    assert ana.included == ["chap/ok.tex"]
    assert any(n.startswith("工程里缺这些文件") for n in ana.notes)


def test_input_cycle_terminates(tmp_path):
    _w(tmp_path / "main.tex", DOC % ("article", "\\input{a}"))
    _w(tmp_path / "a.tex", "\\input{b}")
    _w(tmp_path / "b.tex", "\\input{a}")
    ana = lp.select_main(lp.open_project(tmp_path, tmp_path / "w"))
    assert sorted(ana.included) == ["a.tex", "b.tex"]


# ── 前置字段抽取（各 cls 实测写法）────────────────────────────────────


def test_front_sjtu_nested_info_and_lang_abstract():
    t = ("\\sjtusetup{info = {zh / title = {交大论文}, en / title = {SJTU Thesis}, id = {001},"
         " zh / keywords = {甲, 乙}}}\n\\begin{document}\n"
         "\\begin{abstract}[zh]中文摘要\\end{abstract}\n\\begin{abstract}[en]English\\end{abstract}\n")
    f = extract_front(t, "sjtuthesis").fields
    assert f["title"] == "交大论文" and f["title_en"] == "SJTU Thesis" and f["student_id"] == "001"
    assert f["keywords"] == "甲, 乙" and f["abstract"] == "中文摘要" and f["abstract_en"] == "English"


def test_front_aas_title_drops_thanks():
    t = ("\\begin{document}\n\\cntitle{{\\hei 稿件样本}\\thanks{收稿日期 2011}\\thanks{基金}}\n"
         "\\cnauthor{尚书林}\n\\cnabstract{摘要}\n\\cnkeyword{甲,乙}\n\\cnaddress{尚书林. 样本. 自动化学报}\n")
    f = extract_front(t, "aas").fields
    assert f["title"] == "稿件样本" and f["keywords"] == "甲,乙"
    assert "affiliation" not in f and f["citation"].startswith("尚书林")


def test_front_cjc_typeset_labels():
    t = ("\\begin{document}\n\\zihao{5-}{\\noindent\\begin{CJK*}{GBK}{hei}摘\\quad 要\\end{CJK*} "
         "\\begin{CJK*}{GBK}{song}本文提出方法\\end{CJK*}}\\\\\n"
         "\\zihao{5-}{\\begin{CJK*}{GBK}{hei}关键词\\end{CJK*} \\quad \\begin{CJK*}{GBK}{song}{排版；公式}\\end{CJK*}}\\\\\n"
         "\\zihao{5-}{\\begin{CJK*}{GBK}{hei}中图法分类号\\end{CJK*}\\begin{CJK*}{GBK}{song}TP\\end{CJK*}}\n"
         "\\section{引言}\n")
    f = extract_front(t, "CjC").fields
    assert f["abstract"] == "本文提出方法" and f["keywords"] == "排版；公式" and f["clc"] == "TP"


def test_front_unresolved_skips_math_and_user_macros():
    t = ("\\newcommand{\\mymark}[1]{#1}\n\\NewDocumentCommand \\decl { O{} }{}\n\\begin{document}\n"
         "\\title{T}\n\\mymark{x}\n\\decl[a]\n$\\ket{\\psi}$ 与 \\(\\bra{x}\\)\n\\oddfield{v}\n\\section{A}\n")
    assert extract_front(t, "article").unresolved == ["oddfield"]
