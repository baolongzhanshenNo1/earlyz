"""题注抽流测试（EZI-0013）——把锚在图对象文本框里的题注抽成流内题注段。

夹具 = 程序化生成的最小 docx：题注写在「画在图上的浮动文本框」里，且 Word 把
同一份内容存成 `mc:AlternateContent` 的 Choice（DrawingML）+ Fallback（VML）两个
副本——真实产物 `output/毕业设计.docx` 里 30 张图 = 60 个文本框题注段就是这么来的。

覆盖：A1 每图一条（副本不吃成两条）、A2 格式继承 + 紧跟图段 + 无分页符、
A3 抽流后图题绑定可判、A5 幂等；另有非题注文本框不误伤、预览不落盘、
后置对象（表题在表上方）与「一段两图两题」形态。
"""
import copy
import re
import zipfile
from pathlib import Path

import pytest
from lxml import etree

from earlyz.actions import captions as cap

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
WPS_NS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
V_NS = "urn:schemas-microsoft-com:vml"
O_NS = "urn:schemas-microsoft-com:office:office"
W = f"{{{W_NS}}}"
MC = f"{{{MC_NS}}}"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = (f'xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:mc="{MC_NS}" xmlns:wp="{WP_NS}" '
      f'xmlns:a="{A_NS}" xmlns:wps="{WPS_NS}" xmlns:v="{V_NS}" xmlns:o="{O_NS}"')


# ── 夹具构件 ────────────────────────────────────────────────────

def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _pic_para() -> str:
    """图片段落（DrawingML 图片 = `a:blip`，抽流时用来认「图对象段」）。"""
    return (
        '<w:p><w:r><w:drawing><wp:inline><wp:extent cx="914400" cy="914400"/>'
        '<wp:docPr id="1" name="图片 1"/><a:graphic><a:graphicData '
        'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<a:blip r:embed="rId9"/></a:graphicData></a:graphic></wp:inline>'
        '</w:drawing></w:r></w:p>'
    )


def _textbox_p(text: str, *, jc: str = "center", sz: str = "24",
               bold: bool = False, page_break: bool = False) -> str:
    """文本框内的一个段落（题注承载段，带可继承的段落/字符格式）。"""
    # rPr 子元素按 CT_RPr 序：rFonts → b → sz → szCs（写盘会按 schema 重排）
    rpr = (f'<w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:hint="eastAsia"/>'
           f'{"<w:b/>" if bold else ""}'
           f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr>')
    runs = ('<w:r><w:br w:type="page"/></w:r>' if page_break else "")
    runs += f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'
    return (f'<w:p><w:pPr><w:jc w:val="{jc}"/><w:rPr>'
            f'<w:rFonts w:ascii="宋体" w:hAnsi="宋体"/></w:rPr></w:pPr>{runs}</w:p>')


def _shape(inner: str, *, fallback: bool = True, pos: str | None = "center",
           offset: int | None = None, v: int = 0) -> str:
    """`mc:AlternateContent` 形状：Choice(DrawingML) + Fallback(VML) 同一份内容两份。

    pos / offset 控制 `wp:positionH`：给了 offset 用 `<wp:posOffset>`，否则用
    `<wp:align>`——浮动文本框的「对齐」就写在锚点位置上（不是段落 `w:jc`）。
    """
    if offset is None:
        pos_h = (f'<wp:positionH relativeFrom="margin">'
                 f'<wp:align>{pos}</wp:align></wp:positionH>')
    else:
        pos_h = (f'<wp:positionH relativeFrom="margin">'
                 f'<wp:posOffset>{offset}</wp:posOffset></wp:positionH>')
    choice = (
        '<mc:Choice Requires="wps"><w:drawing><wp:anchor>'
        '<wp:simplePos x="0" y="0"/>'
        f'{pos_h}'
        f'<wp:positionV relativeFrom="paragraph"><wp:posOffset>{v}</wp:posOffset></wp:positionV>'
        '<wp:extent cx="1828800" cy="457200"/><wp:wrapNone/>'
        '<wp:docPr id="7" name="文本框 7"/>'
        '<a:graphic><a:graphicData '
        'uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        '<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr/><wps:txbx>'
        f'<w:txbxContent>{inner}</w:txbxContent>'
        '</wps:txbx></wps:wsp></a:graphicData></a:graphic>'
        '</wp:anchor></w:drawing></mc:Choice>'
    )
    fb = ('<mc:Fallback><w:pict><v:shape id="文本框 7">'
          f'<v:textbox><w:txbxContent>{inner}</w:txbxContent></v:textbox>'
          '</v:shape></w:pict></mc:Fallback>') if fallback else ""
    return f'<mc:AlternateContent>{choice}{fb}</mc:AlternateContent>'


def _textbox_p_nojc(text: str, *, sz: str = "21") -> str:
    """不带 `w:jc` 的文本框段落（对齐只能从形状位置推——真机 30/30 都是这种）。"""
    rpr = (f'<w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体" w:hint="eastAsia"/>'
           f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr>')
    return (f'<w:p><w:pPr><w:rPr><w:rFonts w:ascii="宋体" w:hAnsi="宋体"/>'
            f'</w:rPr></w:pPr><w:r>{rpr}<w:t xml:space="preserve">{text}</w:t>'
            f'</w:r></w:p>')


def _textbox_para(inner: str, *, fallback: bool = True) -> str:
    """只装题注文本框的段落（锚段自身没有图：真实产物里 15/30 是这种形态）。"""
    return f'<w:p><w:r>{_shape(inner, fallback=fallback)}</w:r></w:p>'


def _textbox_para_at(inner: str, *, pos: str = "center",
                     offset: int | None = None) -> str:
    """只装题注文本框的段落，可指定锚点水平位置（对齐继承的输入）。"""
    return f'<w:p><w:r>{_shape(inner, pos=pos, offset=offset)}</w:r></w:p>'


def _pic_with_caption(caption: str, **fmt) -> str:
    """图与题注文本框**同一个段落**（真实产物里另外 15/30 是这种形态）。"""
    return (f'<w:p><w:r>{_shape(_textbox_p(caption, **fmt))}</w:r>'
            '<w:r><w:drawing><wp:inline><wp:extent cx="914400" cy="914400"/>'
            '<wp:docPr id="2" name="图片 2"/><a:graphic><a:graphicData '
            'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<a:blip r:embed="rId9"/></a:graphicData></a:graphic></wp:inline>'
            '</w:drawing></w:r></w:p>')


def _two_pics_two_captions(*, v_first: int = 0, v_second: int = 0) -> str:
    """一段两图两题（真实产物 图5.3/图5.4 就是这种缺陷形态：XML 顺序与上下顺序相反）。"""
    pics = "".join(
        '<w:r><w:drawing><wp:inline><wp:extent cx="914400" cy="914400"/>'
        f'<wp:docPr id="{n}" name="图片 {n}"/><a:graphic><a:graphicData '
        'uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<a:blip r:embed="rId9"/></a:graphicData></a:graphic></wp:inline>'
        '</w:drawing></w:r>' for n in (3, 4))
    return (f'<w:p><w:r>{_shape(_textbox_p("图2.3 流程图"), v=v_first)}</w:r>'
            f'<w:r>{_shape(_textbox_p("图2.4 时序图"), v=v_second)}</w:r>'
            f'{pics}</w:p>')


_TBL = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/></w:tblGrid>'
        '<w:tr><w:tc><w:tcPr/><w:p><w:r><w:t>单元格</w:t></w:r></w:p></w:tc>'
        '</w:tr></w:tbl>')


def _empty_para() -> str:
    """只有 pPr + 空 rPr run 的段（可安全拆掉的空壳）。"""
    return '<w:p><w:pPr/><w:r><w:rPr><w:sz w:val="21"/></w:rPr></w:r></w:p>'


def _write_docx(path, body: str) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.document.main+xml"/>'
                   '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-'
                   'officedocument.wordprocessingml.styles+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                   '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr("word/styles.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   f'<w:styles {NS}></w:styles>')


#: 版心 11906 - 1701×2 = 8504 twips = 5,400,040 EMU（判「文本框居中」的尺子）
_SECT = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
         '<w:pgMar w:left="1701" w:right="1701"/></w:sectPr>')


def _make_docx(path) -> None:
    """主夹具：一图一题，共 3 图 1 表；另有 2 个非题注文本框不许动。"""
    body = (
        # 0) 章标题打头：封面区判定以「章锚点」为界，夹具不能让它把首段当封面
        _p("第1章 绪论")
        # ① 题在对象上方：文本框在表之前（表题的常态，后置对象块兜底）
        + _textbox_para(_textbox_p("表2.1 数据表"))
        + _TBL
        # ② 原本就在流内的题注（对照基线：抽流不该碰它，也不该给它凭空找图）
        + _p("第3章 系统测试")
        + _p("图3-1 正文流里的题注")
        # ③ 图与题注同段（锚段自身有真图）
        + _pic_with_caption("图2.1 系统架构图", jc="center", sz="21", bold=True)
        # ④ 图段 → 空段 → 只装题注的段（锚段没有图，找最近的前一个图段）
        + _pic_para()
        + _empty_para()
        + _textbox_para(_textbox_p("图2.2 用例图", jc="center", sz="21",
                                   page_break=True))
        # ④b 又一个「图与题注同段」的图（凑够 3 张图，一图一题）
        + _pic_with_caption("图2.5 部署图", jc="right", sz="24")
        # ⑤ 非题注文本框：一个字都不许动（笔记 / 说明）
        + _textbox_para(_textbox_p("注：本图仅为示意，实物以现场为准", jc="left"))
        # ⑥ 正文引用式的文本框文字：不是题注（引用段守卫）
        + _textbox_para(_textbox_p("图3-1为示意图，参见[1]。"))
        + _SECT
    )
    _write_docx(path, body)


def _make_pair_docx(path, *, v_first: int = 0, v_second: int = 0) -> None:
    """边界夹具：一个段落里两张图 + 两条题注。"""
    _write_docx(path, _two_pics_two_captions(v_first=v_first, v_second=v_second))


@pytest.fixture()
def docx(tmp_path):
    p = tmp_path / "captions_in_textbox.docx"
    _make_docx(p)
    return p


@pytest.fixture()
def pair_docx(tmp_path):
    p = tmp_path / "two_pics_one_para.docx"
    _make_pair_docx(p)
    return p


# ── 读取辅助 ────────────────────────────────────────────────────

def _read(path):
    return cap._read_part(path, "word/document.xml")


def _blocks(path):
    return cap._flow_blocks(_read(path).find(f"{W}body"))


def _flow_captions(path) -> list:
    return [el for el in _blocks(path)
            if el.tag == f"{W}p" and cap._is_caption_para2(cap._caption_flow_text(el))]


def _norm_xml(el, *, drop_page_breaks: bool = False) -> str:
    """序列化比较：剔掉命名空间声明与 w14 修订标记（Word 每次保存都会变）。

    drop_page_breaks=True 用于「格式继承」比对：A2 要求抽出来的题注段不带分页符，
    而夹具的对照样本里故意塞了一个 `w:br type=page`，两侧归一后再比其余格式。
    """
    if drop_page_breaks:
        el = copy.deepcopy(el)
        for br in list(el.iter(f"{W}br")):
            if (br.get(f"{W}type") or "") == "page":
                br.getparent().remove(br)
    s = etree.tostring(el, encoding="unicode")
    s = re.sub(r' xmlns:[A-Za-z0-9]+="[^"]*"', "", s)
    s = re.sub(r' w14:(paraId|textId)="[^"]*"', "", s)
    s = re.sub(r' w:rsid[A-Za-z]*="[^"]*"', "", s)
    return s


def _all_txbx_captions(path) -> list:
    """文档里所有「文本框内的题注段」（Choice/Fallback 副本都在，用于校验只取一份）。"""
    root = _read(path)
    return [p for p in root.iter(f"{W}p")
            if cap._in_textbox(p) and cap._is_caption_para2(cap._visible_txt(p))]


def _txbx_texts(path) -> list:
    root = _read(path)
    return ["".join(t.text or "" for t in p.iter(f"{W}t")).strip()
            for p in root.iter(f"{W}p") if cap._in_textbox(p)]


# ── A1：每图一条、副本不吃成两条 ───────────────────────────────

class TestExtractionCounts:
    def test_one_caption_per_figure_not_two(self, docx):
        # 抽流前：文本框里的题注段 = 4 条 × (Choice+Fallback) = 8 个 w:p
        assert len(_all_txbx_captions(docx)) == 8
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        assert stat["captions_found"] == 4
        assert stat["extracted"] == 4
        assert stat["figure"] == 3 and stat["table"] == 1
        # Choice + Fallback 是同一份内容 → 每条只取一份，副本数上报（A1 禁成对重复）
        assert stat["duplicate_branches_ignored"] == 4
        assert len(_all_txbx_captions(docx)) == 0
        assert cap.verify_no_embedded_captions(docx) is True

    def test_flow_caption_count_equals_figure_count(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        figs = [el for el in _blocks(docx) if cap._block_has_picture(el)]
        caps = [el for el in _flow_captions(docx)
                if cap._caption_flow_text(el).startswith("图")]
        # 3 个图段 + 1 条天生没有图的流内题注（夹具基线，不属本动作）
        assert len(figs) == 3
        assert len(caps) == 4
        assert stat["flow_figure_captions_before"] == 1
        assert stat["flow_figure_captions_after"] == 4

    def test_fallback_branch_not_duplicated(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        root = _read(docx)
        # 只剩两个非题注文本框（笔记 + 引用段），各有 Choice/Fallback 两份
        assert len(list(root.iter(f"{MC}AlternateContent"))) == 2
        assert len(list(root.iter(f"{W}txbxContent"))) == 4
        assert stat["shapes_removed"] == 4
        assert stat["runs_removed"] == 4

    def test_non_caption_textbox_untouched(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        texts = _txbx_texts(docx)
        assert "注：本图仅为示意，实物以现场为准" in texts
        assert "图3-1为示意图，参见[1]。" in texts
        assert stat["skipped_non_caption"] == 2


# ── A2：格式继承 + 紧跟图段 + 无分页符 ─────────────────────────

class TestInheritedFormat:
    def test_format_is_inherited_verbatim(self, docx):
        src_by_text = {}
        for p in _all_txbx_captions(docx):           # Choice + Fallback 各一份
            src_by_text.setdefault(cap._visible_txt(p).strip(), p)
        assert set(src_by_text) == {"表2.1 数据表", "图2.1 系统架构图",
                                    "图2.2 用例图", "图2.5 部署图"}
        cap.extract_caption_textboxes(docx, {"apply": True})
        out_by_text = {cap._caption_flow_text(p): p for p in _flow_captions(docx)}
        for text, src_p in src_by_text.items():
            out_p = out_by_text[text]
            # 深拷贝后 pPr / rPr 一致 = 字号、中英文字体、对齐、加粗全部继承
            assert (_norm_xml(src_p, drop_page_breaks=True)
                    == _norm_xml(out_p, drop_page_breaks=True)), text

    def test_bold_and_size_survive(self, docx):
        cap.extract_caption_textboxes(docx, {"apply": True})
        p = next(p for p in _flow_captions(docx)
                 if cap._caption_flow_text(p) == "图2.1 系统架构图")
        rpr = p.find(f".//{W}r/{W}rPr")
        assert rpr.find(f"{W}b") is not None                      # 加粗继承
        assert rpr.find(f"{W}sz").get(f"{W}val") == "21"           # 字号继承
        assert rpr.find(f"{W}rFonts").get(f"{W}ascii") == "宋体"     # 字体继承
        jc = p.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "center"      # 对齐继承

    def test_caption_is_right_after_figure_paragraph(self, docx):
        cap.extract_caption_textboxes(docx, {"apply": True})
        blocks = _blocks(docx)
        checked = 0
        for i, el in enumerate(blocks):
            if el.tag != f"{W}p":
                continue
            text = cap._caption_flow_text(el)
            if not cap._is_caption_para2(text) or not text.startswith("图"):
                continue
            if text == "图3-1 正文流里的题注":
                continue      # 夹具基线：它本来就没有图
            assert cap._block_has_picture(blocks[i - 1]), f"{text} 前一段不是图对象段"
            checked += 1
        assert checked == 3

    def test_table_caption_goes_above_table(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        assert stat["attached_before_object"] == 1
        blocks = _blocks(docx)
        idx = next(i for i, el in enumerate(blocks)
                   if el.tag == f"{W}p"
                   and cap._caption_flow_text(el) == "表2.1 数据表")
        assert blocks[idx + 1].tag == f"{W}tbl"

    def test_no_page_break_between_figure_and_caption(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        # 夹具里「图2.2 用例图」的文本框自带 w:br type=page → 必须剥掉
        assert stat["page_breaks_stripped"] == 1
        assert stat["page_break_between"] == 0
        for el in _flow_captions(docx):
            for br in el.iter(f"{W}br"):
                assert (br.get(f"{W}type") or "") != "page"
            ppr = el.find(f"{W}pPr")
            assert ppr is None or ppr.find(f"{W}pageBreakBefore") is None


class TestShapeAlignmentInherited:
    """文本框的「对齐」在锚点位置上，不在段落 pPr 里（真机 30/30 都缺 w:jc）。"""

    def _one(self, tmp_path, *, pos="center", offset=None):
        p = tmp_path / f"jc-{pos}-{offset}.docx"
        body = (_p("第1章 绪论")
                + _pic_para()
                + _textbox_para_at(_textbox_p_nojc("图1.1 对齐图"),
                                   pos=pos, offset=offset)
                + _SECT)
        _write_docx(p, body)
        cap.extract_caption_textboxes(p, {"apply": True})
        return next(el for el in _flow_captions(p)
                    if cap._caption_flow_text(el) == "图1.1 对齐图")

    def test_centered_shape_becomes_centered_caption(self, tmp_path):
        el = self._one(tmp_path, pos="center")
        jc = el.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "center"

    def test_left_shape_stays_left(self, tmp_path):
        el = self._one(tmp_path, pos="left")
        jc = el.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "left"

    def test_centered_by_posoffset(self, tmp_path):
        # 版心 5,400,040 EMU，框宽 1,828,800 → 居中 offset = 1,785,620
        el = self._one(tmp_path, offset=1785620)
        jc = el.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "center"

    def test_off_center_offset_stays_inherited(self, tmp_path):
        el = self._one(tmp_path, offset=0)     # 贴版心左缘 → 不猜成居中
        assert el.find(f"{W}pPr/{W}jc") is None

    def test_explicit_jc_wins(self, docx):
        # 夹具里的题注段落自带 w:jc，抽流后不许被形状位置覆盖
        cap.extract_caption_textboxes(docx, {"apply": True})
        el = next(p for p in _flow_captions(docx)
                  if cap._caption_flow_text(p) == "图2.5 部署图")
        jc = el.find(f"{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "right"


# ── A3：抽流后图题绑定可判 ─────────────────────────────────────
class TestBindingBecomesJudgeable:
    def test_figure_binding_not_na_after_extraction(self, docx):
        before = cap._caption_binding_counts(_read(docx))["figure"]
        assert before["total"] == 1          # 抽流前只有夹具里那条流内题注
        assert before["not_adjacent"] == 1   # 且它前面是文字段 → N-A
        stat = cap.extract_caption_textboxes(docx, {"apply": True})
        after = stat["binding_after"]["figure"]
        assert after["total"] == 4
        assert after["not_adjacent"] == 1    # 只剩那条天生没有图的基线题注
        assert after["unbound"] == 3         # 抽流后即可判（等 5.65 绑 keepNext）

    def test_bind_then_verify_passes(self, docx):
        cap.extract_caption_textboxes(docx, {"apply": True})
        bind = cap.bind_caption_objects(docx, {"apply": True})
        assert bind["figures"] == 4
        assert bind["figures_bound"] == 3     # 基线那条没有图 → skipped
        assert bind["binding_after"]["figure"] == {
            "total": 4, "bound": 3, "unbound": 0, "not_adjacent": 1}
        assert cap.verify_caption_binding(docx) is True

    def test_two_figures_one_paragraph_second_caption_not_guessed(self, pair_docx):
        stat = cap.extract_caption_textboxes(pair_docx, {"apply": True})
        assert stat["extracted"] == 2
        # 两图一段：第二条题注前面是题注（不是图段）→ 不猜，如实 N-A
        assert stat["binding_after"]["figure"]["not_adjacent"] == 1
        bind = cap.bind_caption_objects(pair_docx, {"apply": True})
        assert bind["figures_bound"] == 1

    def test_caption_order_follows_vertical_position(self, tmp_path):
        """XML 先「图2.3（在下 v=5e6）」后「图2.4（在上 v=0）」→ 抽流按上下顺序排。"""
        p = tmp_path / "pair-reversed.docx"
        _make_pair_docx(p, v_first=5000000, v_second=0)
        stat = cap.extract_caption_textboxes(p, {"apply": True})
        assert stat["reordered_by_position"] == 1
        caps = [cap._caption_flow_text(el) for el in _flow_captions(p)]
        assert caps == ["图2.4 时序图", "图2.3 流程图"]


# ── A5：幂等 / 预览 ───────────────────────────────────────────

class TestIdempotent:
    def test_second_run_is_noop(self, docx):
        first = cap.extract_caption_textboxes(docx, {"apply": True})
        assert first["changed"] is True
        snap = Path(docx).read_bytes()
        second = cap.extract_caption_textboxes(docx, {"apply": True})
        assert second["captions_found"] == 0
        assert second["extracted"] == 0
        assert second["changed"] is False
        assert Path(docx).read_bytes() == snap
        assert len(_flow_captions(docx)) == 5      # 4 条抽流 + 1 条基线

    def test_preview_does_not_touch_file(self, docx):
        snap = Path(docx).read_bytes()
        stat = cap.extract_caption_textboxes(docx, {"apply": False})
        assert stat["extracted"] == 4
        assert stat["changed"] is False
        assert Path(docx).read_bytes() == snap
        assert len(_all_txbx_captions(docx)) == 8    # 4 条 × Choice+Fallback

    def test_kinds_filter(self, docx):
        stat = cap.extract_caption_textboxes(docx, {"apply": True, "kinds": "figure"})
        assert stat["figure"] == 3 and stat["table"] == 0
        assert [cap._visible_txt(p).strip() for p in _all_txbx_captions(docx)] == [
            "表2.1 数据表", "表2.1 数据表"]
