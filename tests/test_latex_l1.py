r"""earlyz.latex L1：词法（tokens）与宏展开（expand）。

LaTeX 源码一律用 r 字符串写（反斜杠不转义）；规则出处见各模块头注释（The TeXbook 第 8/20 章、LaTeX2e 内核）。
"""
from earlyz.latex.expand import Expander
from earlyz.latex.macros import detok
from earlyz.latex.tokens import lex


def kinds(src):
    return [(t.k, t.v) for t in lex(src)]


def ex(src, pre=""):
    e = Expander()
    if pre:
        e.expand(lex(pre))
    return detok(e.expand(lex(src))).strip(), e


# ── 词法 ──────────────────────────────────────────────────────────


def test_control_word_eats_following_space_and_one_newline():
    assert kinds("\\foo  bar") == [("cs", "foo"), ("char", "b"), ("char", "a"), ("char", "r")]
    assert kinds("\\foo\nbar")[:2] == [("cs", "foo"), ("char", "b")]


def test_control_symbol_keeps_following_space():
    assert kinds("\\% x") == [("cs", "%"), ("space", " "), ("char", "x")]


def test_control_word_is_ascii_letters_only():
    """pdfTeX 口径：汉字不粘进命令名（\\LaTeX中文 → \\LaTeX + 中文）。"""
    ks = kinds("\\LaTeX中文")
    assert ks[0] == ("cs", "LaTeX") and ks[1] == ("char", "中")


def test_blank_line_is_par_and_comment_swallows_newline():
    assert ("par", "") in kinds("a\n\nb")
    assert kinds("a%注释\nb") == [("char", "a"), ("char", "b")]


def test_makeatletter_switches_at_to_letter():
    ks = kinds("\\makeatletter\\a@b\\makeatother\\a@b")
    assert ("cs", "a@b") in ks
    assert ks[-3:] == [("cs", "a"), ("char", "@"), ("char", "b")]


def test_verbatim_content_is_raw():
    toks = lex("\\verb|%#\\x| \\begin{verbatim}\n% not comment\n\\end{verbatim}")
    raws = [t.v for t in toks if t.k == "raw"]
    assert raws[0] == ("verb", "%#\\x")
    assert raws[1][0] == "env" and "% not comment" in raws[1][2]


def test_lstnewenvironment_defines_raw_env_for_later_files():
    shared = None
    from earlyz.latex.tokens import VERB_ENVS
    shared = set(VERB_ENVS)
    lex("\\lstnewenvironment{codeblock}[1][]{}{}", verb_envs=shared)
    toks = lex("\\begin{codeblock}[language=C]\nprintf(\"a\\n\");\n\\end{codeblock}", verb_envs=shared)
    assert toks[0].k == "raw" and toks[0].v[1] == "codeblock"
    assert "printf(\"a\\n\")" in toks[0].v[2]


def test_url_argument_is_raw():
    toks = lex("\\url{http://a.b/%7E_x#y}")
    assert toks[0].v == "url" and toks[1].v == ("arg", "http://a.b/%7E_x#y")


# ── 宏展开 ────────────────────────────────────────────────────────


def test_newcommand_with_args_and_default():
    out, _ = ex("\\vct{x} \\pair{a}", "\\newcommand{\\vct}[1]{\\mathbf{#1}}\\newcommand\\pair[2][y]{(#1,#2)}")
    assert out == "\\mathbf{x} (y,a)"


def test_def_without_delimiters_and_nested_macro():
    out, _ = ex("\\R", "\\def\\R{\\mathbb{R}}")
    assert out == "\\mathbb{R}"


def test_delimited_def_is_kept_and_reported():
    out, e = ex("\\foo a.", "\\def\\foo#1.{[#1]}")
    assert "\\foo" in out
    assert any("带分隔" in k or "分隔" in k for k in e.t.unsupported)


def test_providecommand_does_not_override():
    out, _ = ex("\\x", "\\newcommand\\x{A}\\providecommand\\x{B}")
    assert out == "A"


def test_newenvironment_expands_begin_and_end():
    out, _ = ex("\\begin{note}T\\end{note}", "\\newenvironment{note}{[}{]}")
    assert out == "[T]"


def test_newif_and_conditionals():
    out, _ = ex("\\iffoo Y\\else N\\fi", "\\newif\\iffoo\\footrue")
    assert out == "Y"
    out, _ = ex("\\ifdefined\\nope A\\else B\\fi")
    assert out == "B"


def test_recursive_macro_hits_expansion_limit_and_notes():
    out, e = ex("\\loop", "\\def\\loop{x\\loop}")
    assert any("上限" in n for n in e.t.notes)


def test_newtheorem_is_recorded():
    _, e = ex("", "\\newtheorem{thm}{定理}[chapter]\\newtheorem{lem}[thm]{引理}\\newtheorem*{rem}{注}")
    th = e.t.theorems
    assert th["thm"]["within"] == "chapter" and th["thm"]["numbered"]
    assert th["lem"]["shared"] == "thm"
    assert th["rem"]["numbered"] is False
