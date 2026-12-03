# -*- coding: utf-8 -*-
"""封面边界锚点回归（2026-09-25 真机案）。

真机案：输入文档第 0 段是空段却残留 heading 1 样式（作者痕迹）→
封面边界探测在索引 0 就命中「heading 锚点」→ 边界 = 0 = 「无封面区」→
role 批量动作（body/heading*/figure_para）按模板取值把封面大标题刷成
正文缩进/字号（校名 楷体 36pt 居中 → 宋体 12pt 偏左）。

红线：锚点必须有文字；空段（即使带 heading 样式 / outlineLvl）不算锚点。
"""
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "api"))

from lxml import etree as LET  # noqa: E402
from earlyz.actions import new_actions as NA  # noqa: E402
from earlyz.spec.decompiler import find_cover_end  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 封面区（4 段）+ 空段残留 heading 样式（作者痕迹）→ 目录锚点
DOC = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
  <w:p><w:pPr><w:pStyle w:val="2"/></w:pPr></w:p>
  <w:p><w:pPr><w:jc w:val="center"/></w:pPr>
    <w:r><w:rPr><w:rFonts w:eastAsia="楷体"/><w:sz w:val="72"/></w:rPr>
    <w:t>广东司法警官职业学院</w:t></w:r></w:p>
  <w:p><w:pPr><w:jc w:val="center"/></w:pPr>
    <w:r><w:rPr><w:sz w:val="44"/></w:rPr><w:t>关于社区法律咨询服务现状调查报告</w:t></w:r></w:p>
  <w:p><w:r><w:t>专    业：       法律事务</w:t></w:r></w:p>
  <w:p><w:pPr><w:jc w:val="center"/></w:pPr>
    <w:r><w:rPr><w:sz w:val="32"/></w:rPr><w:t>目录</w:t></w:r></w:p>
  <w:p><w:r><w:t>一、导言</w:t></w:r></w:p>
  <w:p><w:r><w:t>本次调查走访了若干社区。</w:t></w:r></w:p>
  <w:sectPr/>
</w:body></w:document>
"""

STYLES = {"2": "heading 1", "7": "toc 1"}


def _body():
    return LET.fromstring(DOC.encode("utf-8")).find(f"{W}body")


def test_empty_heading_styled_para_is_not_cover_anchor():
    """空段带 heading 样式不得把封面边界压成 0。"""
    b = _body()
    assert NA._compute_cover_boundary(b, STYLES) == 4


def test_cover_boundary_without_styles_map_still_detects_cover():
    """无样式表时（styleId 退化为 '2'）边界同样成立。"""
    assert NA._compute_cover_boundary(_body(), {}) == 4


def test_cover_paragraphs_not_targeted_by_role_selectors():
    """role 批量动作不得命中封面段（否则封面被正文化）。"""
    root = LET.fromstring(DOC.encode("utf-8"))
    body = root.find(f"{W}body")
    for sel in ({"semantic_role": "body"}, {"semantic_role": "heading1"},
                {"semantic_role": "figure_para"}, {"semantic_role": "heading2"}):
        texts = [NA._text_of(p).strip() for p in NA._locate_paragraphs(root, sel, STYLES)]
        for cover_text in ("广东司法警官职业学院", "关于社区法律咨询服务现状调查报告",
                           "专    业：       法律事务"):
            assert cover_text not in texts, f"{sel} 命中了封面段：{cover_text}"


def _mk_cover_docx(path, doc=DOC):
    """真 docx：styles.xml 里 styleId=2 → heading 1（真机案的作者残留样式）。"""
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="2"><w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="7"><w:name w:val="toc 1"/></w:style>'
        "</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return path


def test_cover_title_keeps_own_format_after_role_apply(tmp_path):
    """按模板正文取值批量套用时，封面校名/标题的字号与居中不被改写。"""
    path = _mk_cover_docx(tmp_path / "cover.docx")
    NA.set_paragraph_format(path, {
        "selector": {"semantic_role": "body"},
        "properties": {"jc": "both", "ind_first_line_chars": 200,
                       "ind_first_line": 480, "line": 460, "line_rule": "exact"},
    })
    root = LET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(f"{W}body")
    paras = [p for p in body.iter(f"{W}p") if NA._text_of(p).strip()]
    cover_title = paras[0]
    csz = cover_title.find(f".//{W}r/{W}rPr/{W}sz")
    cjc = cover_title.find(f"{W}pPr/{W}jc")
    assert csz.get(f"{W}val") == "72", "封面校名字号被正文取值覆盖"
    assert cjc.get(f"{W}val") == "center", "封面校名居中被打掉"
    assert cover_title.find(f"{W}pPr/{W}ind") is None, "封面被加上了正文缩进"
    # 正文段仍应吃到模板取值（保护不能误伤正文）
    body_para = [p for p in paras if NA._text_of(p).strip() == "本次调查走访了若干社区。"][0]
    ind = body_para.find(f"{W}pPr/{W}ind")
    assert ind is not None and ind.get(f"{W}firstLine") == "480"
    # 「一、导言」是中文序号标题 → 归 heading1（2026-09-25 批3），body 规则不再命中
    cn_head = [p for p in paras if NA._text_of(p).strip() == "一、导言"][0]
    assert cn_head.find(f"{W}pPr/{W}ind") is None, "中文序号标题被正文规则刷了缩进"


def test_nonempty_heading_still_anchors_cover_end():
    """正向对照：有文字的标题段依旧是锚点（边界行为不变）。"""
    doc = DOC.replace('<w:p><w:pPr><w:pStyle w:val="2"/></w:pPr></w:p>',
                      '<w:p><w:pPr><w:pStyle w:val="2"/></w:pPr>'
                      '<w:r><w:t>摘要</w:t></w:r></w:p>')
    b = LET.fromstring(doc.encode("utf-8")).find(f"{W}body")
    assert NA._compute_cover_boundary(b, STYLES) == 0


def _ir(paras):
    return SimpleNamespace(paragraphs=[SimpleNamespace(**p) for p in paras])


def _p(text, role="body", jc=None):
    return {"text": text, "semantic_role": role,
            "direct_format": SimpleNamespace(**({"jc": jc} if jc else {}))}


def test_find_cover_end_ignores_empty_heading_paragraph():
    """IR 侧同条件：空段 heading 不作锚点（lint/writer 共用）。"""
    ir = _ir([_p("", role="heading1"), _p("广东司法警官职业学院"),
              _p("专    业：       法律事务"), _p("目录", role="heading1"),
              _p("一、导言")])
    assert find_cover_end(ir) == 3


def test_find_cover_end_positive_control():
    """IR 侧正向对照：有文字标题段即锚点。"""
    ir = _ir([_p("", role="heading1"), _p("广东司法警官职业学院"),
              _p("摘要", role="heading1"), _p("一、导言")])
    assert find_cover_end(ir) == 2


# ── B. 图片类动作（无 role selector）同样不得动封面 ──
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"


def _draw(cx=20000000, cy=10000000):
    return ('<w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/'
            'drawingml/2006/wordprocessingDrawing">'
            f'<wp:extent cx="{cx}" cy="{cy}"/></wp:inline></w:drawing></w:r>')


DOC_MEDIA = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
    '<w:r><w:rPr><w:sz w:val="72"/></w:rPr><w:t>广东司法警官职业学院</w:t></w:r></w:p>'
    f'<w:p>{_draw()}<w:r><w:t>姓    名：       张鑫佳</w:t></w:r></w:p>'   # 封面图段（校徽锚定）
    '<w:p><w:r><w:t>目录</w:t></w:r></w:p>'
    f'<w:p>{_draw()}</w:p>'                                              # 正文图段
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
    '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
    "</w:body></w:document>"
)


def _mk_media_docx(tmp_path, name="media.docx"):
    path = tmp_path / name
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="2"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", DOC_MEDIA)
        z.writestr("word/styles.xml", styles)
    return path


def _read_root(path):
    return LET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))


def test_figure_normalization_skips_cover(tmp_path):
    """封面图段（校徽锚在信息行）不得被居中/加 keepLines。"""
    path = _mk_media_docx(tmp_path)
    import earlyz.actions.new_actions as NA2
    NA2.normalize_figure_block(path, {})
    body = _read_root(path).find(f"{W}body")
    paras = list(body.iter(f"{W}p"))
    cover = [p for p in paras if "张鑫佳" in NA2._text_of(p)][0]
    assert cover.find(f"{W}pPr/{W}jc") is None, "封面信息行被图片动作强制居中"
    assert cover.find(f"{W}pPr/{W}keepLines") is None
    body_img = [p for p in paras if p.find(f".//{W}drawing") is not None and p is not cover][0]
    assert body_img.find(f"{W}pPr/{W}jc") is not None, "正文图段应照常被规范化"


def test_media_fit_skips_cover(tmp_path):
    """封面图不缩放；正文超宽图照常缩到页宽。"""
    path = _mk_media_docx(tmp_path, "media2.docx")
    import earlyz.actions.new_actions as NA2
    NA2.fit_media_to_page(path, {})
    root = _read_root(path)
    exts = [int(e.get("cx")) for e in root.iter(f"{WP}extent")]
    assert exts[0] == 20000000, "封面图被缩放"
    assert exts[1] < 20000000, "正文超宽图未被缩放"


def test_verifiers_share_cover_skip(tmp_path):
    """verifier 必须与动作同条件：封面图段不参与「必须居中/必须不超页宽」判定。

    否则动作跳过封面、verifier 仍按全量判定 → 硬错误
    「normalize_figure_block failed: verifier returned False」（真机复现）。
    """
    path = _mk_media_docx(tmp_path, "media3.docx")
    import earlyz.actions.new_actions as NA2
    NA2.normalize_figure_block(path, {})
    assert NA2.verify_figure_block(path, {}) is True
    NA2.fit_media_to_page(path, {})
    assert NA2.verify_media_fit(path, {}) is True

