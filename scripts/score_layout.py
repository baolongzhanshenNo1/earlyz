#!/usr/bin/env python3
"""版式正确率评分器（独立实现，不依赖排版引擎的判断）。

为什么独立：如果评分复用引擎自己的识别/校验逻辑，引擎看错的地方评分也会看错，
测出来永远是高分。这里直接读 OOXML，按「模板要求的版式」逐项核对产物。

用法：
    python scripts/score_layout.py --template <模板.docx> --output <产物.docx> [--source <源.docx>] [--json]

评分口径（每项 1 分，N/A 不计入分母）：
  page        纸张尺寸 + 四边页边距与模板一致
  body_indent 正文首行缩进 = 模板正文缩进（通常是 2 字符）
  body_spacing 正文行距 / 段后与模板一致
  body_font   正文字号 / 中英字体与模板一致
  heading     各级标题的字号、加粗、对齐与模板同级标题一致
  toc         模板有目录域 → 产物必须有真 TOC 域（不是纯文本条目）
  header      模板有页眉 → 产物有页眉且非空
  footer      模板有页脚/页码 → 产物有页脚且含页码域
  table       所有表格宽度不超过版心
  image       图片全部为嵌入式（无浮动锚定）
  content     产物文字与源文档一致（给 --source 时）

输出：每项 PASS/FAIL + 证据；末尾给「通过 x/y (zz%)」。
退出码：0 = 关键项全过；1 = 有失败项。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree

# 脚本按 `python scripts/xxx.py` 跑时 sys.path[0] 是 scripts/，仓库根不在路径上
import sys as _sys
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_ROOT))

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"

CRITICAL = {"page", "body_indent", "heading", "toc", "content"}

# 模板说明文字：模板里用来讲“应该排成什么样”的句子，不是正文也不是标题。
# 不过滤会让期望值被它们带偏（实测：交大模板正文被算成 9pt/无缩进）。
INSTR_RE = re.compile(
    r"号(宋体|黑体|仿宋|楷体|隶书)|空一行|首行缩进|单倍行距|固定值|行距|页边距"
    r"|Times New Roman[，,]|加粗|居中，|上下各空|字号|逗号分开|中英文|小四|五号|三号|四号|小二|小五"
    r"|下页接写|表头应重复|续表\s*[xX]{1,2}"
)


NOISE_RE = re.compile(
    r"^(\[\d+\]|［\d+］|关键词|关键字|Key\s*words?|Key\s*Words?|表\s*\d|图\s*\d"
    r"|目\s*录|目\s*次|第\s*[一二三四五六七八九十]+\s*[章节]"
    r"|[Ff]ig\.?\s*\d|[Ff]igure\s*\d|[Tt]able\s*\d)"
)


def is_noise(text: str) -> bool:
    """不是正文段：参考文献条目、关键词行、题注、目录条目、章标题。"""
    t = (text or "").strip()
    if not t:
        return True
    if NOISE_RE.match(t):
        return True
    if re.search(r"(\.{4,}|…{3,}|-{6,})\s*\d+\s*$", t):
        return True
    # 目录条目：标题 + 制表符/空格 + 页码（模板里的目录示例就是这种纯文本行，
    # 会被误当成真标题，导致标题对齐/字号全判错）
    if len(t) < 60 and re.search(r"[	　 ]+\d+\s*$", t):
        return True
    return False


def is_instruction(text: str) -> bool:
    return bool(INSTR_RE.search(text.strip()))


def read_part(z: zipfile.ZipFile, name: str):
    try:
        return etree.fromstring(z.read(name))
    except KeyError:
        return None


def body_paras(root):
    body = root.find(f"{W}body")
    return list(body.iter(f"{W}p")) if body is not None else []


def ptext(p) -> str:
    return "".join(t.text or "" for t in p.iter(f"{W}t"))


def first_sz(p):
    for r in p.iter(f"{W}r"):
        rpr = r.find(f"{W}rPr")
        if rpr is None:
            continue
        sz = rpr.find(f"{W}sz")
        if sz is not None and sz.get(f"{W}val"):
            try:
                return float(sz.get(f"{W}val")) / 2.0
            except ValueError:
                pass
    return None


def pstyle_of(p) -> str | None:
    ppr = ppr_of(p)
    if ppr is None:
        return None
    st = ppr.find(f"{W}pStyle")
    return st.get(f"{W}val") if st is not None else None


def styles_of(z) -> dict:
    """styleId → 解析后的段落/字符属性（沿 basedOn 链合并）。

    Word 里大量正文段不写直接格式，行距和字号来自段落样式。
    只看段落自身会把「样式继承」当成「没设置」，把产物判成错。
    """
    try:
        root = read_part(z, "word/styles.xml")
    except Exception:  # noqa: BLE001
        return {}
    raw = {}
    default_sid = None
    for st in root.iter(f"{W}style"):
        sid = st.get(f"{W}styleId")
        if not sid:
            continue
        if st.get(f"{W}type") == "paragraph" and st.get(f"{W}default") in ("1", "true"):
            default_sid = sid
        d = {}
        sp = st.find(f"{W}pPr/{W}spacing")
        if sp is not None:
            for k in ("line", "before", "after"):
                v = sp.get(f"{W}{k}")
                if v and v.lstrip("-").isdigit():
                    d[k] = int(v)
        ind = st.find(f"{W}pPr/{W}ind")
        if ind is not None:
            for k, key in (("firstLine", "ind_first"), ("firstLineChars", "ind_chars")):
                v = ind.get(f"{W}{k}")
                if v and v.lstrip("-").isdigit():
                    d[key] = int(v)
        # 对齐/加粗也要沿样式链解析：合同附件里的条款段常只靠样式给 jc，
        # 段落上没有 w:jc —— 直接读会把「继承两端对齐」判成「左对齐」（
        # 建设工程施工合同 24/24 个标题就是这么被误判的）。
        jc = st.find(f"{W}pPr/{W}jc")
        if jc is not None and jc.get(f"{W}val"):
            d["jc"] = jc.get(f"{W}val")
        rpr = st.find(f"{W}rPr")
        if rpr is not None:
            b = rpr.find(f"{W}b")
            if b is not None:
                d["bold"] = (b.get(f"{W}val") or "1") not in ("0", "false")
            sz = rpr.find(f"{W}sz")
            val = sz.get(f"{W}val") if sz is not None else None
            if val and val.isdigit():
                d["sz"] = int(val) / 2.0
        base = st.find(f"{W}basedOn")
        raw[sid] = (d, base.get(f"{W}val") if base is not None else None)
    out = {}
    for sid in raw:
        chain, cur, seen = [], sid, set()
        while cur and cur in raw and cur not in seen:
            seen.add(cur)
            chain.append(raw[cur][0])
            cur = raw[cur][1]
        merged = {}
        for d2 in reversed(chain):
            merged.update(d2)
        out[sid] = merged
    # 段落没写 pStyle 时走默认段落样式（Word 的 docDefaults 之上、样式表里
    # w:default="1" 那条）。保管合同 172 段无直接行距、默认样式 line=560，
    # 不认这一层就会把正确的 560 判成「模板无行距」。
    if default_sid and default_sid in out:
        out["__default__"] = out[default_sid]
    return out


def spacing_eff(p, st: dict):
    line, rule, after = spacing_of(p)
    d = st.get(pstyle_of(p) or "__default__", {})
    if line is None:
        line = d.get("line")
    if after is None:
        after = d.get("after")
    return (line, rule, after)


def indent_eff(p, st: dict):
    """首行缩进（twips, chars）：段落没写就直接格式时回退段落样式。

    Word 文档里「正文首行缩进 2 字符」常常写在样式里，段落上不写。
    只看段落自身会把这类模板判成「无缩进」，产物按样式缩进反而被判错。
    """
    fl, ch = indent_of(p)
    if fl is None and ch is None:
        d = st.get(pstyle_of(p) or "__default__", {})
        fl, ch = d.get("ind_first"), d.get("ind_chars")
    return fl, ch


def sz_eff(p, st: dict):
    s = first_sz(p)
    if s is not None:
        return s
    return st.get(pstyle_of(p) or "__default__", {}).get("sz")


def jc_eff(p, st: dict):
    """对齐：段落直接格式 > 样式链 > """ 
    j = jc_of(p)
    if j is not None:
        return j
    return st.get(pstyle_of(p) or "__default__", {}).get("jc")


def is_unbold(p) -> bool:
    """段落里是否有 run **显式**写了 b=0/val=false（Word 里它覆盖样式加粗）。"""
    for r in p.iter(f"{W}r"):
        rpr = r.find(f"{W}rPr")
        if rpr is None:
            continue
        b = rpr.find(f"{W}b")
        if b is not None and (b.get(f"{W}val") or "1") in ("0", "false"):
            return True
    return False


def bold_eff(p, st: dict) -> bool:
    """加粗：run 显式加粗 > run 显式取消加粗 > 样式链。

    2026-11-07：Word 语义里 `w:b w:val="0"` 覆盖样式加粗；旧口径只看
    「任一 run 加粗或样式加粗」，把「样式粗 + run 显式取消」的段判成加粗，
    于是产物按真值不加粗反而判错（北京大学 摘要/参考文献/致谢、自动化学报
    参考文献、重庆 第一篇 共 5 份）。
    """
    if is_bold(p):
        return True
    if is_unbold(p):
        return False
    return bool(st.get(pstyle_of(p) or "__default__", {}).get("bold"))


def ppr_of(p):
    return p.find(f"{W}pPr")


def jc_of(p):
    ppr = ppr_of(p)
    if ppr is None:
        return None
    j = ppr.find(f"{W}jc")
    return j.get(f"{W}val") if j is not None else None


def outline_of(p):
    ppr = ppr_of(p)
    if ppr is None:
        return None
    o = ppr.find(f"{W}outlineLvl")
    if o is None:
        return None
    try:
        return int(o.get(f"{W}val"))
    except (TypeError, ValueError):
        return None


def style_of(p) -> str:
    ppr = ppr_of(p)
    if ppr is None:
        return ""
    st = ppr.find(f"{W}pStyle")
    return st.get(f"{W}val") if st is not None else ""


def left_of(p):
    """左缩进（twips）：w:ind/@w:start 或 @w:left。"""
    ppr = p.find(f"{W}pPr")
    if ppr is None:
        return None
    ind = ppr.find(f"{W}ind")
    if ind is None:
        return None
    for k in ("start", "left"):
        v = ind.get(f"{W}{k}")
        if v is not None:
            try:
                return int(float(v))
            except Exception:
                return None
    return None


def indent_of(p):
    """首行缩进 → (firstLine_twips, firstLineChars)。

    Word 语义：同一 w:ind 里 firstLineChars 优先于 firstLine（Chars 变体是
    首选表示）。两者并存时只认 chars，否则可把"chars=200 + 遗留 firstLine=552"
    读成两套缩进（2026-10-29 中介合同实测误判）。
    """
    ppr = p.find(f"{W}pPr")
    if ppr is None:
        return None, None
    ind = ppr.find(f"{W}ind")
    if ind is None:
        return None, None

    def _i(k):
        v = ind.get(f"{W}{k}")
        if v is None:
            return None
        try:
            return int(float(v))
        except Exception:
            return None

    ch = _i("firstLineChars")
    fl = _i("firstLine")
    if ch is not None:
        return None, ch
    return fl, None


def spacing_of(p):
    ppr = ppr_of(p)
    if ppr is None:
        return (None, None, None)
    sp = ppr.find(f"{W}spacing")
    if sp is None:
        return (None, None, None)

    def i(attr):
        v = sp.get(f"{W}{attr}")
        return int(v) if v and v.lstrip("-").isdigit() else None

    return (i("line"), sp.get(f"{W}lineRule"), i("after"))


def sect_props(root):
    out = []
    for sp in root.iter(f"{W}sectPr"):
        pg = sp.find(f"{W}pgSz")
        mar = sp.find(f"{W}pgMar")
        out.append({
            "w": pg.get(f"{W}w") if pg is not None else None,
            "h": pg.get(f"{W}h") if pg is not None else None,
            "margins": tuple(mar.get(f"{W}{k}") if mar is not None else None
                             for k in ("top", "right", "bottom", "left")),
        })
    return out


def has_field(root, keyword: str) -> bool:
    for it in root.iter(f"{W}instrText"):
        if keyword in (it.text or ""):
            return True
    for fs in root.iter(f"{W}fldSimple"):
        if keyword in (fs.get(f"{W}instr") or ""):
            return True
    return False


def part_has_pages(root) -> bool:
    if root is None:
        return False
    return has_field(root, "PAGE")


def mode(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return Counter(vals).most_common(1)[0][0]


def font_of(p):
    for r in p.iter(f"{W}r"):
        rpr = r.find(f"{W}rPr")
        if rpr is None:
            continue
        f = rpr.find(f"{W}rFonts")
        if f is not None:
            ea = f.get(f"{W}eastAsia")
            asc = f.get(f"{W}ascii")
            if ea or asc:
                return (ea, asc)
    return (None, None)


def is_bold(p) -> bool:
    for r in p.iter(f"{W}r"):
        rpr = r.find(f"{W}rPr")
        if rpr is None:
            continue
        b = rpr.find(f"{W}b")
        if b is not None and (b.get(f"{W}val") or "1") not in ("0", "false"):
            return True
    return False


def load(path: Path):
    z = zipfile.ZipFile(path)
    return z, read_part(z, "word/document.xml")


# 编号标题：第X章 / 1.1 / 一、 / （一） / 1、 / 1)
# 中文合同与公文几乎只用「一、」「（一）」这类，只认 第X章/1.1 会让这些文档的
# 标题检查全部落到「模板里没有可识别的标题段」的盲区（199 份里 171 份）。
NUM_HEAD_RE = re.compile(
    r"^(第\s*[一二三四五六七八九十百\d]+\s*[章节篇]"
    r"|[一二三四五六七八九十]+\s*[、．.]"
    r"|[（(]\s*[一二三四五六七八九十]+\s*[）)]"
    r"|\d+(?:\.\d+)*\s+\S"
    r"|\d+\s*[、)）]\s*\S)")


# ── 标题形态判据（2026-10-31 手标 126 段校准） ─────────────────────────
# 「同一个『一、』形态，哪些是标题、哪些是正文条款」不能靠单一点判——校准结果：
#   现行口径（≤40 字 + 无 。；，、：）      P=0.72 R=0.83
#   + 允许「、」与尾冒号                    P=0.71 R=0.99
#   + 排除目录条目（页码尾/点线）            P=0.93 R=0.99
#   + 排除字段行「标签：值」                 P=0.96 R=0.99
#   + 再加「比相邻正文短 60% / 短簇」        无增益（0.96/0.97）——不采用
# 真正把标题与条款分开的是**标点形态 + 目录条目 + 字段行**，不是长度比。
_HEAD_TAIL_PAGE_RE = re.compile(r"[\s\u3000]*[\d０-９]{1,4}\s*$")       # 目录条目：页码尾
_HEAD_LEADER_RE = re.compile(r"([.…·]{3,}|[－—]{3,})")                    # 目录条目：点线/引导符
_HEAD_FIELD_RE = re.compile(r"^[^：:\s]{1,20}[：:]\s*\S")                 # 字段行：标签：值
_HEAD_NUMBERED_RE = re.compile(
    r"^(第\s*[一二三四五六七八九十百\d]+\s*[章节篇]|[一二三四五六七八九十]+\s*[、．.])")
_HEAD_SENTENCE_CHARS = "。；，"

# 语义标题词表（去空白后整段匹配）：模板里常只有样式没有编号。
# 只认这一小撮——把「所有带 Heading 样式的段」都收进来会把封面样例标题
# （「酒店会员管理系统」「Title」「First Section」）也当标题比（实测 19 份假失败）。
_SEMANTIC_HEADINGS = {
    "摘要", "ABSTRACT", "目录", "目次", "参考文献", "致谢", "结论", "结语",
    "引言", "前言", "绪论", "附录", "CONTENTS", "REFERENCES", "ACKNOWLEDGMENTS",
    "KEYWORDS", "关键词",
}


def heading_text_ok(text: str) -> bool:
    """编号段的文本形态是否够格当标题（与引擎 `_looks_like_numbered_heading` 同口径）。

    拒：>40 字、目录条目（页码尾/点线）、句子形态（含 。；， 或以之结尾）、
    字段行（「标签：值」——冒号后还有内容）。
    允：段内「、」与**尾冒号**（「三、获取招标文件：」是真标题，不是字段行）。
    """
    t = (text or "").strip()
    if not t or len(t) > 40:
        return False
    if _HEAD_TAIL_PAGE_RE.search(t) or _HEAD_LEADER_RE.search(t):
        return False
    core = _HEAD_NUMBERED_RE.sub("", t).strip()
    core = re.sub(r"[（(][^（()）]{0,40}[）)]\s*$", "", core).strip()
    if not core:
        return True
    if any(ch in core for ch in _HEAD_SENTENCE_CHARS):
        return False
    if _HEAD_FIELD_RE.match(core):
        return False
    # 尾冒号与引擎同口径拒（合同「七、名词解释：」是条款标签，不是标题）
    return core[-1] not in tuple(_HEAD_SENTENCE_CHARS + "：:")


def _body_reference(root) -> dict:
    """模板正文参考格式（字号/加粗/对齐）——判「编号段有没有被视觉标记成标题」。"""
    ps = body_like(root)
    if len(ps) < 3:
        ps = [p for p in body_paras(root)
              if outline_of(p) is None
              and not re.search(r"heading", style_of(p).lower())
              and not any(_a.tag == f"{W}tbl" for _a in p.iterancestors())
              and len(ptext(p).strip()) >= 20]
    if not ps:
        return {"sz": None, "bold": None, "jc": None}
    return {"sz": mode([first_sz(p) for p in ps]),
            "bold": mode([is_bold(p) for p in ps]),
            "jc": mode([jc_of(p) for p in ps])}


def _visually_marked(p, ref: dict | None) -> bool:
    """标题的视觉标记：加粗 / 居中 / 字号大于正文。

    故意不把「字号小于正文」算标记——目录条目（10.5pt 小字）就是这么混进
    标题池的（深圳范本 353 个编号段里 20 个是目录条目，把 heading1 期望
    算成 10.5pt）。
    """
    if is_bold(p):
        return True
    if jc_of(p) in ("center", "right"):
        return True
    sz = first_sz(p)
    r = (ref or {}).get("sz")
    if sz is not None and r is not None:
        return sz > r + 0.6
    return sz is not None


def headings(root, numbered_only: bool = False, body_ref: dict | None = None,
             require_marked: bool = True):
    """模板侧的标题期望：(level, p) 列表。

    层级来源三段：outlineLvl ／ Heading 样式 ／ 编号形态（第X章 / 一、）。
    编号形态必须过两道闸：`heading_text_ok`（文本）＋ `_visually_marked`（模板
    自己把它排成了标题的样子）——只靠「一、」开头会把正文条款、字段行、纯文本
    目录条目一起收进标题池，`mode()` 随后算出一个模板里根本不存在的期望值。
    """
    out = []
    for p in body_paras(root):
        # 表格内的「标题」不是标题：单元格文本常带 outline 残留/编号形态
        # （石油大学样本表格里「1 tex=1g/km」被当成一级标题比对字号）。
        if any(_a.tag == f"{W}tbl" for _a in p.iterancestors()):
            continue
        lvl = outline_of(p)
        st = style_of(p).lower()
        if lvl is None:
            m = re.search(r"heading\s*([1-3])", st)
            if m:
                lvl = int(m.group(1)) - 1
        if lvl is None:
            # 中文公文/合同不用 Heading 样式也不设 outline，标题只靠编号形态区分。
            # 只认「第X章」「一、」；（一）/1、 在合同公文里是**条款编号**，
            # 归正文口径，当标题比会把条款段的正常对齐判成标题错误。
            _t = ptext(p).strip()
            if (_HEAD_NUMBERED_RE.match(_t) and heading_text_ok(_t)
                    and (not require_marked or _visually_marked(p, body_ref))):
                lvl = 0
        if lvl is not None and 0 <= lvl <= 2:
            t = ptext(p).strip()
            if t and not is_instruction(t) and not is_noise(t):
                if numbered_only and not NUM_HEAD_RE.match(t):
                    continue
                out.append((lvl + 1, p))
    return out


def _head_key(t: str) -> str:
    """标题配对键：去空白/全角空格/□（模板与产物同名标题的空格写法常不同）。"""
    return re.sub(r"[\s\u3000\u25a1]+", "", (t or "").strip())


def _is_semantic_heading(t: str) -> bool:
    k = _head_key(t)
    if k in _SEMANTIC_HEADINGS:
        return True
    return k.isascii() and k.upper() in _SEMANTIC_HEADINGS


def _para_index(root) -> dict:
    idx = {}
    for p in body_paras(root):
        if any(_a.tag == f"{W}tbl" for _a in p.iterancestors()):
            continue
        t = ptext(p).strip()
        if not t:
            continue
        idx.setdefault(_head_key(t), []).append(p)
    return idx


# 纯文本公式行：「LRI=11+μRμs2δRδS2 （1-1）」这类用文字排出来的公式，
# 有自己的段式（居中/编号靠右/通常无首行缩进），不是正文段。
_FORMULA_LINE_RE = re.compile(r"[=＝≈≤≥<>].*[（(]\s*\d+(?:[.\-－—]\d+)*\s*[）)]\s*$")


def is_formula_line(t: str) -> bool:
    return bool(_FORMULA_LINE_RE.search((t or "").strip()))


_ANNOT_PATH = Path(__file__).resolve().parent.parent / "earlyz" / "spec" / "body_font_annotations.json"
_ANNOT_CACHE: dict | None = None


def body_font_annotation(template_path) -> dict:
    """人工标注：该模板是否有可采信的正文示例（见 earlyz/spec/body_font_annotations.json）。"""
    global _ANNOT_CACHE
    if _ANNOT_CACHE is None:
        try:
            _ANNOT_CACHE = json.loads(_ANNOT_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _ANNOT_CACHE = {}
    try:
        return _ANNOT_CACHE.get(Path(template_path).name, {}) or {}
    except Exception:  # noqa: BLE001
        return {}



# 目录点线行（「中文摘要．．．．．3」「1 Chapter I ----------」）与文献条目不是正文示例：
# 它们的字号常与正文不同（目录 12pt / 文献 7-8pt），混进正文字号池会把期望值带偏。
_TOC_LEADER_RE = re.compile(r"(?:[.．·]{3,}|-{4,}|_{4,}|…{2,})")
_REF_ITEM_RE = re.compile(r"^\s*\[\d+\]")


def is_prose_para(t: str) -> bool:
    """像不像真实正文示例：排除目录点线行、文献条目、声明/字段行、版式说明。"""
    raw = (t or "").strip()
    if len(raw) < 40:
        return False
    if _TOC_LEADER_RE.search(raw):
        return False
    if _REF_ITEM_RE.match(raw):
        return False
    if is_instruction(raw):
        return False
    # 版式要求句（「参考文献用中括号上标，Times New Roman 小4」「三级标题黑体4号，
    # 段前0.5行」）——中文模板里这类句子常长成正文，但不是正文示例。
    _kw = ("黑体", "宋体", "楷体", "仿宋", "小四", "四号", "五号", "小三", "三号",
           "小二", "二号", "行距", "段前", "段后", "缩进", "加粗", "上标", "居中",
           "字号", "磅", "Times New Roman", "Arial", "单倍行距", "空一行")
    _hits = sum(1 for k in _kw if k in raw)
    if _hits >= 2:
        return False
    # 声明/承诺类整段（跨校模板里几乎每份都有，字号常比正文大一号）
    if re.search(r"(本人|郑重声明|授权使用|同意如下各项内容)", raw[:20]):
        return False
    # 大面积占位符（XXXX、----）不是示例
    if len(re.findall(r"[X×]", raw)) >= 10:
        return False
    return True



def body_like(root, min_len=40):
    """正文段落：无 outline 级别、非标题样式、文本够长。

    从**第一个标题之后**开始取：封面/声明/授权书/摘要属前置区，字号行距与
    正文不同（大连民族实测：声明 14pt、正文 12pt，混在一起取多数会判错）。
    """
    out = []
    _paras = body_paras(root)
    _start = 0
    for _i, _p in enumerate(_paras):
        _t = ptext(_p).strip()
        if NUM_HEAD_RE.match(_t):     # 第一个编号标题（第X章 / 1.1）之后才是正文
            _start = _i
            break
    if _start == 0:
        for _i, _p in enumerate(_paras):
            if outline_of(_p) is not None or re.search(r"heading", style_of(_p).lower()):
                _start = _i
                break
    for p in _paras[_start:]:
        # 表格内段落不算正文：表单/申请表类文档的「正文」就在表格里，由表格动作
        # 负责版式；按正文要求它们缩进会整份判失败（项目立项申请表 15/15 实测）。
        if any(_a.tag == f"{W}tbl" for _a in p.iterancestors()):
            continue
        if outline_of(p) is not None:
            continue
        if re.search(r"heading", style_of(p).lower()):
            continue
        t = ptext(p).strip()
        # 声明/承诺段、脚注/基金行不是正文：它们有自己的排版（常顶格或居中），
        # 按正文缩进要求它们是错的（湖南大学 2 段声明、电网技术 PACS/基金行）。
        if re.match(r"^\s*(本人|本论文|本毕业|兹|特此)", t) and re.search(
                r"(声明|承诺|授权|同意|保留|使用)", t):
            continue
        # 目录样式段不是正文（2026-11-07）：残留的 TOC2 条目（「36.1 …33」）长度过 40、
        # 不居中，会混进正文池并把缩进项判失败（上海黄浦招标 297/298）。
        if style_of(p).upper().startswith("TOC"):
            continue
        if re.match(r"^\s*(PACS|Project Supported|收稿日期|基金项目|通信作者|作者简介)", t):
            continue
        # 居中段不是正文（2026-11-07）：封面题目行、图题/表题、居中大标题都居中排，
        # 按正文缩进量它们必然判错（矿大 3 份学位论文：位于摘要前的居中长题目被
        # 当成正文，57/58 段合规却整项判失败）。
        if jc_of(p) == "center":
            continue
        # 版记 / 封面字段行：多段大空白对齐（"中共XX市委办公室……2018年X月25日印发"、
        # "中  文  题  目      姓  名"）。它们靠空格排版，不是正文段落。
        if re.search(r"印发\s*$", t):
            continue
        if len(re.findall(r"[ \u3000]{3,}", t)) >= 2:
            continue
        # 参考文献条目不是正文（2026-11-07）：`[1] 作者. 题目[J]. 期刊, 2019.` 这类段
        # 长度过 40、不居中，会混进正文池并把行距/字号众数带偏（计算机学报投稿模板
        # 正文池 6 段参考文献行距 280，真实正文是单倍 240）。
        if re.match(r"^\s*[\[［]\s*\d{1,3}\s*[\]］]", t):
            continue
        if len(t) >= min_len and not is_instruction(t) and not is_noise(t)                 and not is_formula_line(t):
            out.append(p)
    return out


def annotation_expectations(template: Path) -> dict:
    """从模板注解里取「作者明写的」期望值（高置信度才用）。

    这是评分器的参照系升级：模板样例可能是说明文字/封面字段，按多数投票会
    得出「正文 9pt 无缩进」这类错误期望；作者写在文本框里的要求更可靠。
    """
    try:
        from earlyz.spec.annotations import extract_annotations
    except Exception:  # noqa: BLE001
        return {}
    groups: dict[str, list] = {}
    try:
        for a in extract_annotations(template):
            if a.role and a.role_pos <= 3 and a.role_hits <= 1:
                groups.setdefault(a.role, []).append(a)
    except Exception:  # noqa: BLE001
        return {}

    def mode(vals):
        vals = [v for v in vals if v is not None]
        if not vals:
            return None
        c = {}
        for v in vals:
            c[v] = c.get(v, 0) + 1
        return max(c.items(), key=lambda kv: kv[1])[0]

    out = {}
    for role, items in groups.items():
        out[role] = {
            "size_pt": mode([a.size_pt for a in items]),
            "line": mode([a.line for a in items]),
            "ea": mode([a.font_ea for a in items]),
            "jc": mode([a.jc for a in items]),
            "bold": mode([a.bold for a in items]),
            "indent_chars": 200 if sum(1 for a in items if a.indent2) > len(items) / 2 else None,
        }
    return out


def _heading_number_check(z, root) -> tuple:
    """标题编号是否可信：样式引用闭合 + 有编号的标题文本不再自带序号。

    返回 (ok, detail)；ok=None 表示不可判定（缺 styles.xml）。
    目录条目不是标题：它带 tab+页码 / PAGEREF 域 / 点线，必须排除，
    否则「5.1 服务开始和完成	18」这类条目会被当成重复编号。
    """
    from lxml import etree as _et

    names = set(z.namelist())
    if "word/styles.xml" not in names:
        return None, "无 styles.xml，不可判定"
    styles = _et.fromstring(z.read("word/styles.xml"))

    refs = set()
    for np in styles.iter(f"{W}numPr"):
        nid = np.find(f"{W}numId")
        if nid is not None:
            val = nid.get(f"{W}val")
            if val and val != "0":
                refs.add(val)
    nums = set()
    if "word/numbering.xml" in names:
        nb = _et.fromstring(z.read("word/numbering.xml"))
        nums = {n.get(f"{W}numId") for n in nb.findall(f"{W}num")}
    missing = sorted(refs - nums)
    if missing:
        return False, f"样式引用的编号定义缺失 {missing[:4]}（Word 会按默认列表补画编号并加缩进）"

    style_num: dict = {}
    style_name: dict = {}
    for st in styles.findall(f"{W}style"):
        sid = st.get(f"{W}styleId")
        nm = st.find(f"{W}name")
        style_name[sid] = ((nm.get(f"{W}val") if nm is not None else "") or "")
        np = st.find(f"{W}pPr/{W}numPr")
        if np is not None and np.find(f"{W}numId") is not None:
            style_num[sid] = np.find(f"{W}numId").get(f"{W}val")

    dup = []
    body = root.find(f"{W}body")
    if body is not None:
        for p in body.iter(f"{W}p"):
            if p.getparent() is not body:
                continue
            ppr = p.find(f"{W}pPr")
            if ppr is None:
                continue
            txt = "".join(t.text or "" for t in p.iter(f"{W}t")).strip()
            if ("	" in txt
                    or p.find(f".//{W}fldSimple") is not None
                    or p.find(f".//{W}instrText") is not None
                    or re.search(r"[.…·]{4,}\s*\d*$", txt)):
                continue
            np = ppr.find(f"{W}numPr")
            if np is not None and np.find(f"{W}numId") is not None:
                nid = np.find(f"{W}numId").get(f"{W}val")
            else:
                pst = ppr.find(f"{W}pStyle")
                sid = pst.get(f"{W}val") if pst is not None else None
                if sid and style_name.get(sid, "").upper().startswith("TOC"):
                    continue
                nid = style_num.get(sid)
            if nid in (None, "0"):
                continue
            if re.match(r"^(?:\d+(?:\s*[.．]\s*\d+)+|\d+\s*[.．、]|\d+\s)\s*", txt):
                dup.append(txt[:20])

    if dup:
        return False, f"标题既有自动编号又自带序号 {len(dup)} 处（如 {dup[0]}）"
    return True, f"样式引用 {len(refs)} 个编号定义全部闭合；无重复编号"


def score(template: Path, output: Path, source: Path | None):
    checks = []

    def add(key, ok, detail):
        checks.append({"key": key, "ok": ok, "detail": detail})

    tz, troot = load(template)
    oz, oroot = load(output)
    ann = annotation_expectations(template)

    # 1) 页面
    t_sec = sect_props(troot)
    o_sec = sect_props(oroot)
    if not t_sec or not o_sec:
        add("page", None, "无法读取节属性")
    else:
        # 模板各节边距本来就可能不同（封面 1826 / 正文 1800）。节数一致按索引配对；
        # 不一致时只比最后一节（正文节）——按索引硬配会把封面节和正文节对上。
        if len(t_sec) == len(o_sec):
            pairs = list(zip(t_sec, o_sec))
        else:
            pairs = [(t_sec[-1], o_sec[-1])]
        page_bad = [i for i, (t, o) in enumerate(pairs)
                    if (str(o["w"]), str(o["h"])) != (str(t["w"]), str(t["h"]))]
        mar_bad = [i for i, (t, o) in enumerate(pairs)
                   if tuple(str(x) for x in o["margins"]) != tuple(str(x) for x in t["margins"])]
        detail = (f"模板 {len(t_sec)} 节 / 产物 {len(o_sec)} 节；比对 {len(pairs)} 对，"
                  f"纸张不符 {page_bad}、页边距不符 {mar_bad}")
        if mar_bad:
            i = mar_bad[0]
            detail += f"；例 节{i}: 产物 {pairs[i][1]['margins']} vs 模板 {pairs[i][0]['margins']}"
        add("page", not page_bad and not mar_bad, detail)

    # 2) 正文缩进 / 3) 行距 / 4) 字体
    t_body = body_like(troot)
    o_body = body_like(oroot)
    if not t_body or not o_body:
        add("body_indent", None, "模板或产物没有可判定的正文段")
        add("body_spacing", None, "-")
        add("body_font", None, "-")
    else:
        # 缩进期望：三种来源可能打架——注解（文字规范）、模板段落直接格式（视觉事实）、
        # 样式继承（本函数看不到）。规则：
        #   ① 样本高度一致且非零 → 以样本为准（注解常描述另一类段落）
        #   ② 注解非零、样本一致为 0 → 不可判定（可能是样式继承，判失败会冤枉产物）
        #   ③ 其余 → 用注解，再退样本众数
        t_st_i = styles_of(tz)
        o_st_i = styles_of(oz)
        _pairs = [indent_eff(p, t_st_i) for p in t_body]
        _cnt = Counter(_pairs)
        _total = max(1, len(_pairs))
        _top, _n = _cnt.most_common(1)[0]
        _ratio = _n / _total
        _top_has = bool(_top[0] or _top[1])
        _ann_ch = (ann.get("body") or {}).get("indent_chars")
        _indet = False
        # 模板自身双峰（两种缩进各占 ≥25%）：示范文本类「使用说明 + 合同条款」
        # 两套版式并存，产物命中任一种都算合规，不能只认一种。
        _variants = [v for v, n in _cnt.most_common() if n / _total >= 0.25]
        if len(_variants) >= 2:
            t_fl, t_flc = _variants[0]
        elif _ratio >= 0.5 and _top_has:
            t_fl, t_flc = _top
        elif _ann_ch and not _top_has and _ratio >= 0.85:
            _indet = True
            t_fl, t_flc = _top
        else:
            t_flc = _ann_ch or mode([p[1] for p in _pairs])
            t_fl = mode([p[0] for p in _pairs])
        t_sz_hint = mode([first_sz(p) for p in t_body])
        # 缩进比较：同单位优先直接比；单位不同才换算，且用**产物自身**字号
        # （模板正文字号众数可能被参考文献小字带偏——计算机学报实测 7.5pt）。
        # 期望缩进若只来自极少数样本（<20%），不足以代表正文：自动化学报
        # 35 段里只有 2 段带 150 字符缩进、浙江外国语 7 段里只有 1 段带 168，
        # 据此判整篇产物失败属误判（2026-10-31 逐份核对）。
        if not _indet and (t_flc is not None or t_fl is not None):
            _share = _cnt.get((t_fl, t_flc), 0) / _total
            if _share < 0.2:
                _indet = True
                add("body_indent", None,
                    f"模板正文仅 {_cnt.get((t_fl, t_flc), 0)}/{_total} 段带该缩进"
                    f"（{t_flc or t_fl}），不可判定（产物 {len(o_body)} 段）")
        if _indet:
            add("body_indent", None,
                f"模板段落无直接缩进、但注解写 {_ann_ch}（可能来自样式继承），不可判定")
        elif t_flc is None and t_fl is None:
            add("body_indent", None, f"模板正文未写首行缩进（产物 {len(o_body)} 段）")
        else:
            o_ok_ind = 0
            o_missing = 0
            # 模板缩进变体集合（≥20%），以及用于换算的模板正文字号
            _ind_variants = [v for v, n in _cnt.most_common()
                             if n / _total >= 0.2 and (v[0] or v[1])]
            _ind_variants.sort(key=lambda v: (v[1] is not None, v[0] or 0))
            _isz = mode([first_sz(p) for p in t_body]) or 12.0
            _vs = "chars" if (t_flc or any(v[1] for v in _ind_variants)) else "twips"
            for p in o_body:
                got_fl, got_ch = indent_eff(p, o_st_i)   # firstLine, chars（含样式继承）
                _sz = first_sz(p) or t_sz_hint or 10.5
                if t_flc:
                    if got_ch is not None:
                        ok = abs(got_ch - t_flc) <= max(10.0, t_flc * 0.15)
                    else:
                        _want = t_flc / 100.0 * _sz * 20.0
                        ok = abs(float(got_fl or 0) - _want) <= max(24.0, _want * 0.15)
                elif t_fl:
                    if got_ch is None and got_fl is None:
                        ok = False
                    elif got_fl is not None:
                        ok = abs(got_fl - t_fl) <= max(24.0, t_fl * 0.15)
                    else:
                        ok = abs(got_ch / 100.0 * _sz * 20.0 - t_fl) <= max(24.0, t_fl * 0.15)
                else:
                    ok = not got_fl and not got_ch
                # 模板正文的缩进本身可能并存多套（湖南大学 480×11 与 200 字符×11、
                # 详细设计 420×19 与 200 字符×16）——模板自己就不统一，判产物必须
                # 按同一套口径认。这里把 ≥20% 的缩进值都算合法，与字号/行距同规则。
                if not ok:
                    for _vf, _vc in _ind_variants:
                        if _vs == "chars":
                            if got_ch is not None and _vc and abs(got_ch - _vc) <= max(10.0, _vc * 0.15):
                                ok = True; break
                            if got_fl is not None and _vc and abs(got_fl - _vc / 100.0 * _isz * 20.0) <= max(24.0, _vc * _isz * 0.3):
                                ok = True; break
                        else:
                            if got_fl is not None and _vf and abs(got_fl - _vf) <= max(24.0, _vf * 0.15):
                                ok = True; break
                            if got_ch is not None and _vf and abs(got_ch / 100.0 * _isz * 20.0 - _vf) <= max(24.0, _vf * 0.3):
                                ok = True; break
                if not ok and _variants:
                    for _vf, _vc in _variants:
                        if _vf is None and _vc is None and got_fl is None and got_ch is None:
                            ok = True; break
                        if _vc is not None and got_ch is not None and abs(got_ch - _vc) <= max(10.0, _vc * 0.15):
                            ok = True; break
                        if _vc is None and _vf is not None and got_fl is not None and abs(got_fl - _vf) <= max(24.0, _vf * 0.15):
                            ok = True; break
                if ok:
                    o_ok_ind += 1
                else:
                    o_missing += 1
            add("body_indent", o_missing == 0 and o_ok_ind == len(o_body),
                f"模板首行缩进 chars={t_flc} firstLine={t_fl}；"
                f"产物 {len(o_body)} 段中合规 {o_ok_ind}、缺失 {o_missing}")

        t_st = styles_of(tz)
        o_st = styles_of(oz)
        # 未写 w:line = 单倍行距（Word 语义里等价 240 twips）。模板大量正文不写行距、
        # 产物按规则显式写 240 时，旧口径把 None 与 240 当成两回事直接判错
        # （计算机学报投稿/CJC：模板池 None×11 + 280×6，产物 240 被判不符）。
        def _ln(v):
            return 240 if v is None else v

        sample_line = mode([spacing_eff(p, t_st)[0] for p in t_body])
        ann_line = (ann.get("body") or {}).get("line")
        t_after = mode([spacing_eff(p, t_st)[2] for p in t_body])
        o_line = mode([spacing_eff(p, o_st)[0] for p in o_body])
        o_after = mode([spacing_eff(p, o_st)[2] for p in o_body])
        if ann_line and sample_line and ann_line != sample_line:
            # 模板自己矛盾（注解说单倍、样例是 1.5 倍）：拿任一侧判分都是主观，
            # 记为不可判定并说明，不冒充通过/失败。
            add("body_spacing", None,
                f"模板内部冲突：注解行距 {ann_line} / 样例行距 {sample_line}；产物 {o_line}（按样例执行）")
        else:
            t_line = ann_line or sample_line
            # 正文样本过少（≤5 段）时众数不可靠：表格式模板（评审表/开题报告）
            # 全文只有 2-3 段长正文，取到的「众数」可能只是某一段的特例。
            # 这类记不可判定并写明样本数，不冒充失败。
            if t_line is not None and len(t_body) <= 5 and not ann_line:
                add("body_spacing", None,
                    f"正文样本仅 {len(t_body)} 段，行距不可判定（产物 {o_line}）")
            elif t_line is None:
                add("body_spacing", None, f"模板未写行距（产物 {o_line}），不可判定")
            else:
                # 模板正文本身可能并存两套行距（南京航空航天 240×80 / 360×62，
                # 招标范本 240×77 / 440×68）——按模板另一种行距排的产物不该判错。
                # 与字号同口径：占比 ≥20% 的行距值都算合法。
                _raw = [spacing_eff(p, t_st)[0] for p in t_body]
                _n_none = sum(1 for v in _raw if v is None)
                # 分母保持「写了的段」——把 None 计入分母会压低真实取值的占比，
                # 反而让原本合法的变体掉出集合（中南民族 360 从 20% 掉到 16.7%）。
                _lv = Counter([v for v in _raw if v is not None])
                _lt = sum(_lv.values())
                _line_variants = {v for v, n in _lv.items() if _lt and n / _lt >= 0.2}
                _line_variants.add(t_line)
                # 「模板没写行距」与「显式单倍 240」在 Word 里是同一效果：模板池里
                # 有 ≥20% 的段未写行距时，产物写 240 也算合法（计算机学报投稿/CJC
                # 模板池 None×11 + 280×6，旧口径判产物 240 不符）。
                _ln_variants = {_ln(v) for v in _line_variants}
                if _n_none and _n_none / len(_raw) >= 0.2:
                    _ln_variants.add(240)
                # 产物侧「没写行距」同样是单倍——不写与写 240 等价，否则模板多半
                # 数不写行距时（大摘要类模板 None×6）产物不写反而判错。
                _ok_line = (o_line in _line_variants) or (_ln(o_line) in _ln_variants)
                add("body_spacing", _ok_line,
                    f"行距 模板 {'/'.join(str(v) for v in sorted(_line_variants, key=lambda x: (x is None, x)))}"
                    f" / 产物 {o_line}；段后 模板 {t_after} / 产物 {o_after}")

        _szs = [sz_eff(p, t_st) for p in t_body if sz_eff(p, t_st) is not None]
        _cnt = Counter(_szs)
        _tot = sum(_cnt.values())
        # 模板正文常常本身就有两套字号（正文 12pt + 表格/图表说明 10.5pt，各占两成以上）。
        # 只认单一众数会把「按模板另一种字号排的产物」判错；占比 ≥20% 的都算合法取值。
        _variants = [s for s, n in _cnt.most_common() if _tot and n / _tot >= 0.2]
        t_sz = (ann.get("body") or {}).get("size_pt") or mode(_szs)
        o_sz = mode([sz_eff(p, o_st) for p in o_body])
        t_font = mode([font_of(p) for p in t_body])
        o_font = mode([font_of(p) for p in o_body])
        if t_sz is None:
            add("body_font", None, f"模板未写正文字号（产物 {o_sz}pt），不可判定")
        elif body_font_annotation(template).get("verdict") == "no_prose":
            # 人工逐份标注为「模板无真实正文示例」（见 body_font_annotations.json）
            add("body_font", None,
                f"人工标注：模板正文池无真实示例（目录/文献/声明/版式要求句），"
                f"字号不可判定（产物 {o_sz}pt）")
        elif not any(is_prose_para(ptext(p)) for p in t_body) or                 sum(1 for p in t_body if is_prose_para(ptext(p))) / max(1, len(t_body)) < 0.5:
            # 模板正文池里真实正文示例不足一半（其余是目录点线、文献条目、声明、
            # 占位符）→ 字号期望不可靠。2026-10-31 逐份人工标注 9 份 body_font
            # 失败：同济/本科论文有真实正文（12pt，产物确实错），其余 7 份的池子
            # 全是目录/文献/声明，据此判产物失败属误判。
            _prose = sum(1 for p in t_body if is_prose_para(ptext(p)))
            add("body_font", None,
                f"正文示例仅 {_prose}/{len(t_body)} 段（其余为目录/文献/声明），字号不可判定（产物 {o_sz}pt）")
        elif len(t_body) <= 5 and not (ann.get("body") or {}).get("size_pt"):
            # 正文样本 ≤5 段时字号期望不可靠：表格式模板（测试计划/开题报告/
            # 中期检查）全文只有 1-3 段长正文，取到的「众数」只是某一段的特例。
            # 与行距同规则：记不可判定并写明样本数，不冒充失败。
            add("body_font", None,
                f"正文样本仅 {len(t_body)} 段，字号不可判定（产物 {o_sz}pt）")
        else:
            # 注解是作者明写的期望，必须进合法集合：否则「注解 12pt / 样例 14pt」
            # 的模板会把按注解排出的产物判成错（天津大学、东南大学、浙江理工实测）。
            _want = sorted({*( _variants or []), t_sz})
            add("body_font", o_sz is not None and any(abs(o_sz - v) <= 0.6 for v in _want),
                f"字号 模板 {'/'.join(f'{v:g}' for v in _want)}pt / 产物 {o_sz}pt"
                f"；字体 模板 {t_font} / 产物 {o_font}")

    # 5) 标题 —— 以「模板的标题证据」为锚，按文本逐段配对（2026-10-31 重写）
    # 旧口径：两端各自把「一、」开头的段落数成标题再比格式。模板的目录条目、
    # 要求句、字段行与产物的正文条款全被算成标题，mode() 算出的期望值模板里
    # 根本不存在（57 份失败里 198 处产物与模板同名段格式完全一致 = 假失败）。
    # 新口径：模板侧只取「文本形态 + 模板自己排成标题样子」的段；产物侧按
    # 同名文本配对（缺同名段只计 missing，不判失败——内容门管内容）。
    t_body_ref = _body_reference(troot)
    t_h = headings(troot, numbered_only=True, body_ref=t_body_ref)
    if not t_h:
        # 模板用纯文本编号标题、没做任何视觉标记时退一步只按形态取
        t_h = headings(troot, numbered_only=True, body_ref=t_body_ref, require_marked=False)
    # 语义标题（摘要/目录/参考文献/致谢…）在模板里常常没有编号只有样式：
    # 只认编号会让 94/199 份模板的标题检查整块落到「不可判定」。它们不进
    # 编号池（格式与章标题不同），但产物里同名段必须同字号/加粗/对齐。
    _sem_keys = {(lvl, _head_key(ptext(p))) for lvl, p in t_h}
    for lvl, p in headings(troot, numbered_only=False, body_ref=t_body_ref):
        _k = _head_key(ptext(p))
        if (lvl, _k) in _sem_keys or not _is_semantic_heading(ptext(p)):
            continue
        _sem_keys.add((lvl, _k))
        t_h.append((lvl, p))
    if not t_h:
        add("heading", None, "模板里没有可识别的标题段（无法判）")
    else:
        t_st_h = styles_of(tz)
        o_st_h = styles_of(oz)
        by_lvl_t = {}
        for lvl, p in t_h:
            by_lvl_t.setdefault(lvl, []).append(p)
        t_spec = {}
        for lvl, ps in by_lvl_t.items():
            a = ann.get(f"heading{lvl}") or {}
            t_spec[lvl] = (a.get("size_pt") or mode([sz_eff(p, t_st_h) for p in ps]),
                           a.get("bold") if a.get("bold") is not None
                           else mode([bold_eff(p, t_st_h) for p in ps]),
                           a.get("jc") or mode([jc_eff(p, t_st_h) for p in ps]))
        o_idx = _para_index(oroot)

        # 对齐只比「视觉类」：LTR 文档里 无写/start/left/both(两端对齐) 对单行标题
        # 是同一个视觉效果（都靠左）。把 both 与 left 当差异会造大量假失败——
        # 合同附件靠样式继承 both、产物直接写 start 就整篇报错（实测 18 份）。
        def _jc(x):
            return "left" if (x in (None, "start", "left", "both", "both_left",
                                    "justify", "distribute")) else x

        # 模板自身多值时按「合法集合」判（2026-10-31 实测）：招标/合同模板的同级标题
        # 常常两套字号并存（员工保密协议 16pt×3 + 15pt×3；浙江政采 12pt 与 16pt 分属
        # 公告段与格式段），产物的任一取值都不可能同时等于两者——按单值判就是纯假失败
        # （字号不符 73 项里 41% 的产物值本来就在模板取值集合内）。口径同 body 的双峰
        # 规则：某值占该级非空样本 ≥25% 即进合法集合；占比不足的离群值不放过。
        _lvl_sets: dict[int, dict[str, set]] = {}
        for lvl, ps in by_lvl_t.items():
            _szs = Counter(sz_eff(x, t_st_h) for x in ps if sz_eff(x, t_st_h) is not None)
            _n = sum(_szs.values()) or 1
            _ok_sz = {v for v, c in _szs.items() if c / _n >= 0.25}
            _bolds = {bold_eff(x, t_st_h) for x in ps}
            _jcs = Counter(_jc(jc_eff(x, t_st_h)) for x in ps)
            _jn = sum(_jcs.values()) or 1
            _ok_jc = {v for v, c in _jcs.items() if c / _jn >= 0.25}
            _lvl_sets[lvl] = {"sz": _ok_sz, "bold": _bolds, "jc": _ok_jc}

        bad = []
        checked = 0
        missing = 0
        for lvl, p in t_h:
            key = _head_key(ptext(p))
            cands = o_idx.get(key) or []
            if not cands:
                missing += 1
                continue
            op = cands[0]
            o_idx[key] = cands[1:]        # 同名标题出现多次时按顺序配对
            checked += 1
            # 逐段取值：模板这一段自己写了就用它，没写才退到同级众数
            w_sz = sz_eff(p, t_st_h)
            want_sz = w_sz if w_sz is not None else t_spec[lvl][0]
            want_bold = bold_eff(p, t_st_h) or bool(t_spec[lvl][1])
            w_jc = jc_eff(p, t_st_h)
            want_jc = w_jc if w_jc is not None else t_spec[lvl][2]
            got_sz, got_bold, got_jc = sz_eff(op, o_st_h), bold_eff(op, o_st_h), jc_eff(op, o_st_h)
            _ok = _lvl_sets.get(lvl) or {}
            problems = []
            _sz_ok = (want_sz is None or got_sz is None
                      or abs(got_sz - want_sz) <= 0.6
                      or any(abs(got_sz - v) <= 0.6 for v in _ok.get("sz", ())))
            if not _sz_ok:
                problems.append(f"字号 {got_sz}≠{want_sz}")
            # 同级标题加粗不一致（模板自己就有粗有不粗）时不把「未加粗」当差异
            if want_bold and not got_bold and len(_ok.get("bold") or ()) <= 1:
                problems.append("未加粗")
            if want_jc is not None and _jc(want_jc) != _jc(got_jc):
                problems.append(f"对齐 {got_jc}≠{want_jc}")
            if problems:
                bad.append(f"L{lvl}「{ptext(op)[:14]}」" + "/".join(problems))
        if checked < 1:
            add("heading", None,
                f"模板 {len(t_h)} 个标题段；产物里没有同名段可对位（缺 {missing}），不足以判定")
        else:
            add("heading", not bad,
                f"模板 {len(t_h)} 个标题段；按同名文本配到 {checked} 个（缺 {missing}），"
                f"不符 {len(bad)}" + ("；例：" + "；".join(bad[:3]) if bad else ""))

    # 6) 目录
    t_toc = has_field(troot, "TOC")
    o_toc = has_field(oroot, "TOC")
    plain_toc = sum(1 for p in body_paras(oroot)
                    if re.search(r"(\.{4,}|-{6,}|…{3,})\s*\d+\s*$", ptext(p).strip()))
    if not t_toc:
        add("toc", None, "模板里没有 TOC 域（不要求）")
    else:
        add("toc", o_toc, f"模板有 TOC 域；产物 TOC 域={'有' if o_toc else '无'}"
                          f"，纯文本条目 {plain_toc} 段")

    # 7) 页眉 / 8) 页脚
    def parts(z):
        # 部件名不一定是 header1.xml：引擎继承的模板页眉叫 headerFurn1.xml
        return [n for n in z.namelist()
                if re.match(r"word/(header|footer)[^/]*\.xml$", n)]

    t_hdr = [n for n in parts(tz) if "header" in n]
    o_hdr = [n for n in parts(oz) if "header" in n]
    t_ftr = [n for n in parts(tz) if "footer" in n]
    o_ftr = [n for n in parts(oz) if "footer" in n]
    t_hdr_text = any(ptext(p).strip() for n in t_hdr for p in body_paras(read_part(tz, n)))
    o_hdr_text = any(ptext(p).strip() for n in o_hdr for p in body_paras(read_part(oz, n)))
    # 模板页眉若既无文字、也无域、也无图 → 视觉上就是空白，产物没有页眉不算缺陷
    def _part_has_visual(root) -> bool:
        return bool(list(root.iter(f"{W}drawing")) or list(root.iter(f"{W}pict"))
                    or list(root.iter(f"{W}fldSimple"))
                    or any(x.text for x in root.iter(f"{W}instrText")))

    t_hdr_visual = any(_part_has_visual(read_part(tz, n)) for n in t_hdr)
    if not t_hdr:
        add("header", None, "模板无页眉")
    elif not t_hdr_text and not t_hdr_visual:
        add("header", None, f"模板页眉 {len(t_hdr)} 个但为空（无文字/域/图），不要求产物带页眉")
    else:
        add("header", (bool(o_hdr) and (o_hdr_text or any(_part_has_visual(read_part(oz, n)) for n in o_hdr))) if t_hdr_text else bool(o_hdr),
            f"模板页眉 {len(t_hdr)} 个（有文字={t_hdr_text}）；产物 {len(o_hdr)} 个（有文字={o_hdr_text}）")
    t_pages = sum(1 for n in t_ftr if part_has_pages(read_part(tz, n)))
    o_pages = sum(1 for n in o_ftr if part_has_pages(read_part(oz, n)))
    if not t_ftr:
        add("footer", None, "模板无页脚")
    else:
        add("footer", o_pages > 0 if t_pages else bool(o_ftr),
            f"模板页脚 {len(t_ftr)} 个（含页码域 {t_pages}）；产物 {len(o_ftr)} 个（含页码域 {o_pages}）")

    # 9) 表格宽度
    def usable_width(sec):
        try:
            return int(sec["w"]) - int(sec["margins"][1]) - int(sec["margins"][3])
        except (TypeError, ValueError):
            return None

    cap0 = usable_width(o_sec[0]) if o_sec else None

    def _cap_of_el(sp):
        """某个 sectPr 的版心宽（纸张宽 − 左右页边距）。"""
        if sp is None:
            return cap0
        sz = sp.find(f"{W}pgSz")
        mar = sp.find(f"{W}pgMar")
        if sz is None or mar is None:
            return cap0
        try:
            return int(sz.get(f"{W}w")) - int(mar.get(f"{W}left") or 0) - int(mar.get(f"{W}right") or 0)
        except (TypeError, ValueError):
            return cap0

    def _tbl_cap(tbl):
        """表所属节的版心宽：表之后第一个 sectPr（含段落 pPr 内的），否则末节。

        2026-11-07：旧口径一律拿**首节**版心比——多节文档里横排/窄边距节里的表
        本来就不该受首节宽度约束（学位论文(word) 7 节、表 2/3 在 9070 宽节里，
        按首节 8306 判就永远失败）。
        """
        body_el = oroot.find(f"{W}body")
        if body_el is None:
            return cap0
        kids = list(body_el)
        try:
            idx = kids.index(tbl)
        except ValueError:
            idx = -1
        for el in kids[idx + 1:]:
            if el.tag == f"{W}sectPr":
                return _cap_of_el(el)
            if el.tag == f"{W}p":
                ppr = el.find(f"{W}pPr")
                sp = ppr.find(f"{W}sectPr") if ppr is not None else None
                if sp is not None:
                    return _cap_of_el(sp)
        return _cap_of_el(body_el.find(f"{W}sectPr"))

    over = []
    for i, tbl in enumerate(oroot.iter(f"{W}tbl")):
        cap = _tbl_cap(tbl)
        tp = tbl.find(f"{W}tblPr")
        tw = tp.find(f"{W}tblW") if tp is not None else None
        w = tw.get(f"{W}w") if tw is not None else None
        typ = tw.get(f"{W}type") if tw is not None else None
        if cap and w and w.isdigit() and typ != "auto" and int(w) > cap:
            over.append(f"#{i} {w}>{cap}")
    add("table", not over, f"版心 {cap0} twips；超宽表格 {len(over)}" + ("：" + ",".join(over[:3]) if over else ""))

    # 10) 图片
    inline = len(list(oroot.iter(f"{WP}inline")))
    anchor = len(list(oroot.iter(f"{WP}anchor")))
    add("image", anchor == 0, f"嵌入式 {inline} / 浮动 {anchor}")

    # 11) 内容
    if source is None:
        add("content", None, "未提供源文档")
    else:
        sz, sroot = load(source)

        def content_text(root) -> str:
            """正文文字，排除目录条目。

            生成的目录会把标题再写一遍（大连民族：+270 字），不排除就会把
            「目录已生成」误判成「内容被改动」。
            """
            buf = []
            in_toc = False

            def _tocish(txt: str, style: str) -> bool:
                """目录区里的条目（含罗马页码、页码粘连条目）。"""
                if style.lower().startswith("toc"):
                    return True
                if not txt:
                    return True
                if len(txt) <= 80 and re.search(
                        r"(\t|\.{3,}| {2,}|\s)\s*(?:\d{1,4}|[ivxlcⅠ-Ⅻ]{1,6})\s*$", txt, re.I):
                    return True
                # 「附录A57附录B58」：两个页码粘连且无句读——只在这种形态才当条目，
                # 否则会把真实短段落（以数字结尾）一起吞掉（湖南师大 2 份回归）。
                return (len(txt) <= 24 and not re.search(r"[，。；：！？,.;:!?]", txt)
                        and bool(re.search(r"\d{1,4}[^\d]{1,24}\d{1,4}$", txt)))

            for _p in body_paras(root):
                _st = style_of(_p)
                _txt = ptext(_p)
                _norm = re.sub(r"\s+", "", _txt)
                if _norm in ("目录", "目次", "Contents", "CONTENTS") or _norm.startswith("目次页"):
                    in_toc = True
                    continue
                if in_toc:
                    if _tocish(_txt.strip(), _st):
                        continue
                    in_toc = False
                if _st.lower().startswith("toc"):
                    continue
                # 「目录」标题段本身不是正文内容：引擎按模板补目录时新插一个标题，
                # 内容比对会把它算成 +2 字（东北师大/华东政法英文版实测）。
                if re.sub(r"\s+", "", ptext(_p)) in ("目录", "目次", "Contents", "CONTENTS"):
                    continue
                if any("PAGEREF" in (x.text or "").upper() for x in _p.iter(f"{W}instrText")):
                    continue
                _t = ptext(_p)
                # 纯文本目录条目（标题 + 制表/点线/多空格 + 页码）：源文档常把目录
                # 压成纯文本，引擎按模板转成域目录后这些行会被替换——两侧都不该
                # 计入内容比对，否则「目录域化」会被判成丢内容（海南大学实测）。
                if len(_t) <= 80 and re.search(r"(	|\.{3,}| {2,})\s*\d+\s*$", _t):
                    continue
                # 参考文献序号是排版项：源文档常留着 [23]/[220] 这类断号，引擎会按
                # 模板要求重排成 [1..n]（矿业大学实测 23→9、220→10）。比对时去掉前缀。
                _t = re.sub(r"^\s*[\[［]\s*\d+\s*[\]］]\s*", "", _t)
                buf.append(_t)
            return "".join(buf)

        st = content_text(sroot)
        ot = content_text(oroot)
        def canon(x: str) -> str:
            """内容比对口径：只比文字，不比标点。

            产物会把中文里的半角标点归一成全角（`.`→`。`、`,`→`，`、`()`→`（）`），
            这是排版行为不是内容增删；把标点整体去掉再比，才看得出「有没有丢字」。
            """
            x = re.sub(r"[\s　]", "", x)
            # `_ ^ $` 是上下标/公式的**记法**，不是文字：引擎把 H_2O 排成真下标后
            # 字符本身消失，按字面比会误判丢内容（5 份测试文档实测）。
            x = re.sub(r"[，。、；：？！“”‘’（）《》〈〉【】—…·,.\-;:?!()\"'\[\]{}<>/\|~`_^$]", "", x)
            return x

        same = hashlib.sha256(canon(st).encode()).hexdigest() == hashlib.sha256(canon(ot).encode()).hexdigest()
        add("content", same,
            f"源 {len(st)} 字 / 产物 {len(ot)} 字；文本{'一致' if same else '不一致'}")

    # ── 标题编号（2026-11-08 新增；用户实锤「1. 1. 引言」「二三级 1.27cm」）──
    # 为什么现在才加：此前 199 份基线里 scoring 一次都没碰过 numbering.xml
    # （`numbering` / `numPr` 在旧版里出现 0 次），所以
    # 「样式引用了不存在的 numId → Word 按默认列表补画编号并加 720twips 缩进」
    # 这类错误在 199 份产物上全绿，直到用户打开文档才看见。
    try:
        add("heading_number", *_heading_number_check(oz, oroot))
    except Exception as _e:  # noqa: BLE001 —— 新维度自身故障不改变历史分
        add("heading_number", None, f"编号维度不可判定：{type(_e).__name__}")

    judged = [c for c in checks if c["ok"] is not None]
    passed = [c for c in judged if c["ok"]]
    failed_critical = [c["key"] for c in judged if not c["ok"] and c["key"] in CRITICAL]
    return {
        "template": str(template),
        "output": str(output),
        "score": f"{len(passed)}/{len(judged)}",
        "percent": round(100.0 * len(passed) / len(judged), 1) if judged else 0.0,
        "critical_ok": not failed_critical,
        "failed_critical": failed_critical,
        "checks": checks,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--source", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    res = score(args.template, args.output, args.source)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for c in res["checks"]:
            mark = "N/A " if c["ok"] is None else ("PASS" if c["ok"] else "FAIL")
            star = "*" if c["key"] in CRITICAL else " "
            print(f"[{mark}]{star} {c['key']:<12} {c['detail']}")
        print(f"\n版式正确率 {res['score']} = {res['percent']}%  "
              f"关键项{'全过' if res['critical_ok'] else '未过: ' + ','.join(res['failed_critical'])}")
    return 0 if res["critical_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
