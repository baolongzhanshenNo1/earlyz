"""封面构建（A3）测试 —— M3，2026-10-08。

夹具 = 程序化生成的两个最小 docx：
- 模板 tpl：封面示例区（注记段 / 楷体注记 / 加粗题目行 / 槽位段 / 日期段 / 内嵌
  logo 图片） + 学术声明区（标题段"郑 重 声 明"也是加粗大字号 → 回归「非封面区
  不得做题目行替换」）；
- 目标 target：旧封面块（含残留示例文字 + 旧 logo） + 分节段 + 摘要 + 声明段 + 正文。

校验点：块级克隆（结构签名逐段一致）/ 槽位等宽回填 / 注记剥离 / 媒体字节拷贝 /
rels 重映射 / 幂等跳过 / 改值重建 / 学号形态校验 / 保真断言回退。
"""
import base64
import hashlib
import zipfile
from pathlib import Path

import pytest

from earlyz.actions import cover as cv
from earlyz.actions.catalog import AGENT_EXPOSED, build_catalog_registry

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
IMG_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"

# 1×1 透明 PNG（合法最小 PNG，字节稳定）
PNG_TPL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
PNG_OLD = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def _p(text: str, *, bold=None, sz=None, ea=None) -> str:
    rpr = ""
    if bold or sz or ea:
        parts = ""
        if bold:
            parts += "<w:b/>"
        if ea:
            parts += f'<w:rFonts w:eastAsia="{ea}"/>'
        if sz:
            parts += f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
        rpr = f"<w:rPr>{parts}</w:rPr>"
    return (f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


def _p_img(rid: str) -> str:
    return (
        '<w:p><w:r><w:drawing>'
        '<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
        'wordprocessingDrawing">'
        '<wp:extent cx="1905000" cy="793750"/>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:blipFill><a:blip r:embed="' + rid + '"/></pic:blipFill>'
        "</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>")


def _sect_p() -> str:
    return ('<w:p><w:pPr><w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:bottom="1440" w:left="1800" w:right="1800"/>'
            "</w:sectPr></w:pPr></w:p>")


def _doc_xml(body: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>'
            + body
            + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
            "</w:body></w:document>")


def _make_zip(path, doc_body, rels_body, media: dict):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   f'<?xml version="1.0"?><Types xmlns="{CT}">'
                   '<Default Extension="rels" ContentType="application/vnd.'
                   'openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Default Extension="png" ContentType="image/png"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/'
                   'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                   'officeDocument/2006/relationships/officeDocument" '
                   'Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", doc_body)
        z.writestr("word/_rels/document.xml.rels", rels_body)
        for name, data in media.items():
            z.writestr(name, data)


def _tpl_zip() -> str:
    body = (
        _p("封面示例：")
        + _p(" ")
        + _p_img("rId10")
        + _p("毕业设计（论文）", bold=True, sz="52")
        + _p(" ")
        + _p("（1号宋体居中）", ea="楷体_GB2312")
        + _p("XXX管理系统设计与实现", bold=True, sz="44")
        + _p("XXX与实现", bold=True, sz="44")
        + _p(" ")
        + _p("专 业 名 称：XXX XXX")
        + _p("学 生 姓 名：XXX")
        + _p("学 生 学 号：XXX")
        + _p("指 导 教 师：XXX")
        + _p("    （宋体小3）", ea="楷体_GB2312")
        + _p("二○二四年五月")
        + _p("学术声明示例：")
        + _p("郑 重 声 明", bold=True, sz="44")          # 声明区标题：绝不许被题目替换
        + _p("本人呈交的学位论文，是在导师的指导下独立研究取得的成果。")
        + _p("本人签名：            日期：")
        + _p(" ")
        + _sect_p()
    )
    rels = (f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
            f'<Relationship Id="rId10" Type="{IMG_REL}" Target="media/tpl.png"/>'
            "</Relationships>")
    return _doc_xml(body), rels


def _build_tpl(path) -> None:
    doc, rels = _tpl_zip()
    _make_zip(path, doc, rels, {"word/media/tpl.png": PNG_TPL})


_DATE_RAW = ('<w:p><w:r><w:rPr><w:sz w:val="28"/>'
             '<w:rFonts w:ascii="Times New Roman"/></w:rPr>'
             '<w:t xml:space="preserve"> </w:t></w:r>'
             '<w:r><w:rPr><w:sz w:val="36"/>'
             '<w:rFonts w:ascii="Times New Roman"/></w:rPr>'
             '<w:t>二○二</w:t></w:r>'
             '<w:r><w:rPr><w:sz w:val="36"/></w:rPr><w:t>四</w:t></w:r>'
             '<w:r><w:rPr><w:sz w:val="36"/></w:rPr><w:t>年五月</w:t></w:r></w:p>')


def _build_tpl_multirun_date(path) -> None:
    """模板变体：日期段 = [空格 run sz28][文字 run sz36]…（对齐真实模板结构的
    回归夹具——「日期 18pt→14pt」事故，2026-10-07）。"""
    doc, rels = _tpl_zip()
    doc = doc.replace(_p("二○二四年五月"), _DATE_RAW)
    _make_zip(path, doc, rels, {"word/media/tpl.png": PNG_TPL})


def _build_target(path) -> None:
    body = (
        _p("毕业设计（论文）", bold=True, sz="52")
        + _p("Altera DDR IPCore 残留示例标题")
        + _p_img("rId5")
        + _sect_p()
        + _p("摘要")
        + _p("本人郑重声明：所呈交的论文是独立研究成果。")
        + _sect_p()
        + _p("第1章 绪论")
    )
    rels = (f'<?xml version="1.0"?><Relationships xmlns="{RELS}">'
            f'<Relationship Id="rId5" Type="{IMG_REL}" Target="media/old.png"/>'
            "</Relationships>")
    _make_zip(path, _doc_xml(body), rels, {"word/media/old.png": PNG_OLD})


def _sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture()
def tpl(tmp_path):
    p = tmp_path / "tpl.docx"
    _build_tpl(p)
    return str(p)


@pytest.fixture()
def target(tmp_path):
    p = tmp_path / "target.docx"
    _build_target(p)
    return str(p)


SLOTS = {"专业名称": "计算机科学与技术", "学生姓名": "张小明",
         "学生学号": "20260000001", "指导教师": "李老师 讲师",
         "题目": "护肤产品电商管理系统设计与实现分析", "日期": "二○二六年五月"}


# ── 预览 / 分析 ────────────────────────────────────────────────

def test_preview_structure(tpl, target):
    r = cv.build_cover_from_template(target, {"template_path": tpl, "apply": False})
    found = {z["name"] for z in r["zones_found"]}
    assert {"cover", "statement"} <= found
    zs = {z["zone"]: z for z in r["zones"]}
    assert "cover" in zs
    cov = zs["cover"]
    # 注记段被剥掉（楷体注记 ×2）
    assert cov["dropped"] >= 2
    labels = {s["label"].replace(" ", "") for s in cov["slots"]}
    assert {"专业名称", "学生姓名", "学生学号", "指导教师"} <= labels
    # 题目行（加粗 44 半磅）= 2 行
    assert cov["title_lines"] == 2
    # 资产：logo 被识别
    assert any("tpl.png" in a for a in cov["assets"])
    # 声明区标题不得被当题目行（双区选择时才进 plan）
    r2 = cv.build_cover_from_template(target, {"template_path": tpl, "apply": False,
                                               "zones": ["cover", "statement"]})
    st = {z["zone"]: z for z in r2["zones"]}["statement"]
    assert st["title_lines"] == 0


def test_preview_does_not_write(tpl, target):
    before = _sha(target)
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": False})
    assert _sha(target) == before


# ── 落盘 / 回填 ────────────────────────────────────────────────

def test_apply_fills_slots_and_keeps_colon(tpl, target):
    r = cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                              "slots": SLOTS})
    assert r["changed"] and r["applied"] and r["verified"]
    from earlyz.actions.new_actions import _read_part
    root = _read_part(target, "word/document.xml")
    kids = list(root.find(f"{W}body"))
    txts = [cv._para_text(k) for k in kids]
    joined = "\n".join(txts)
    # 冒号保留 + 值替换 + 示例占位消失
    assert "专 业 名 称：计算机科学与技术" in joined
    assert "学 生 学 号：20260000001" in joined
    assert "指 导 教 师：李老师 讲师" in joined
    assert "XXX" not in joined
    # 题目替换第一行、其余题目行清空
    assert "护肤产品电商管理系统设计与实现分析" in joined
    assert "XXX管理系统设计与实现" not in joined
    # 旧封面残留 & 注记全消失
    assert "Altera" not in joined
    assert "（1号宋体居中）" not in joined and "（宋体小3）" not in joined
    assert "二〇二六年五月" in joined  # 日期○已归一为〇


def test_title_only_cover_zone(tpl, target):
    """声明区标题段在双区替换后必须原样保留。"""
    import shutil
    r = cv.build_cover_from_template(target, {"template_path": tpl,
                                              "zones": ["cover", "statement"],
                                              "apply": True, "slots": SLOTS})
    assert r["changed"]
    from earlyz.actions.new_actions import _read_part
    root = _read_part(target, "word/document.xml")
    joined = "\n".join(cv._para_text(k) for k in root.find(f"{W}body"))
    assert "郑 重 声 明" in joined
    assert joined.count("护肤产品电商管理系统设计与实现分析") == 1  # 只在封面


# ── 媒体资产 ───────────────────────────────────────────────────

def test_media_copied_byte_identical(tpl, target):
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                          "slots": SLOTS})
    with zipfile.ZipFile(target) as z:
        names = z.namelist()
        cover_parts = [n for n in names if n.startswith("word/media/cover")]
        assert len(cover_parts) == 1
        assert z.read(cover_parts[0]) == PNG_TPL
        doc = z.read("word/document.xml").decode("utf-8")
        rels = z.read("word/_rels/document.xml.rels").decode("utf-8")
    # 克隆的 logo 引用新 rid，且该 rid 指向拷贝部件
    import re
    rid = re.search(r'r:embed="(rId\d+)"', doc)
    assert rid
    target_rel = re.search(r'Id="%s"[^>]*Target="([^"]+)"' % rid.group(1), rels)
    assert target_rel and target_rel.group(1) == "media/cover1.png"


def test_old_media_untouched(tpl, target):
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                          "slots": SLOTS})
    with zipfile.ZipFile(target) as z:
        assert z.read("word/media/old.png") == PNG_OLD


# ── 幂等 / 重建 ────────────────────────────────────────────────

def test_idempotent_rerun(tpl, target):
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                          "slots": SLOTS})
    h1 = _sha(target)
    r2 = cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                               "slots": SLOTS})
    assert r2["changed"] is False and r2.get("reason") == "already_built"
    assert _sha(target) == h1


def test_rerun_with_new_value_rebuilds(tpl, target):
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                          "slots": SLOTS})
    r2 = cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                               "slots": {**SLOTS, "指导教师": "张三 教授"}})
    assert r2["changed"]
    from earlyz.actions.new_actions import _read_part
    root = _read_part(target, "word/document.xml")
    joined = "\n".join(cv._para_text(k) for k in root.find(f"{W}body"))
    assert "指 导 教 师：张三 教授" in joined
    with zipfile.ZipFile(target) as z:
        covers = [n for n in z.namelist() if n.startswith("word/media/cover")]
    assert len(covers) == 1  # 字节复用：不膨胀


# ── 校验 / 错误路径 ────────────────────────────────────────────

def test_xuehao_validation(tpl, target):
    before = _sha(target)
    r = cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                              "slots": {**SLOTS, "学生学号": "二十四级"}})
    assert r["changed"] is False
    assert "学号" in r["error"]
    assert _sha(target) == before


def test_missing_template(target):
    r = cv.build_cover_from_template(target, {"template_path":
                                              "D:/nonexistent/tpl.docx", "apply": True})
    assert r["changed"] is False
    assert "模板" in r["error"]


def test_verify_false_before_true_after(tpl, target):
    assert cv.verify_cover_built(target, {"template_path": tpl, "apply": True}) is False
    cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                          "slots": SLOTS})
    assert cv.verify_cover_built(target, {"template_path": tpl, "apply": True}) is True


def test_verify_preview_always_true(tpl, target):
    assert cv.verify_cover_built(target, {"template_path": tpl, "apply": False}) is True


def test_custom_replace_range(tpl, target):
    """显式 replace 范围（不要 auto 检测）。"""
    r = cv.build_cover_from_template(target, {"template_path": tpl, "apply": True,
                                              "replace": {"cover": [0, 3]},
                                              "slots": SLOTS})
    assert r["changed"]
    from earlyz.actions.new_actions import _read_part
    root = _read_part(target, "word/document.xml")
    kids = list(root.find(f"{W}body"))
    # [0..3）被克隆块替换：第一段应是模板克隆的开头（空段）
    assert cv._para_text(kids[0]).strip() == ""
    # 后面摘要仍在
    joined = "\n".join(cv._para_text(k) for k in kids)
    assert "摘要" in joined


# ── 接线 ───────────────────────────────────────────────────────

def test_wired_in_catalog():
    reg = build_catalog_registry()
    names = [s.name for s in reg.all()]
    assert "build_cover_from_template" in names
    assert "build_cover_from_template" in AGENT_EXPOSED
    assert reg.verifier("build_cover_from_template") is cv.verify_cover_built


def test_template_bare_name_resolution(tmp_path):
    """接线（2026-10-07）：会话内上传的模板裸文件名按目标同目录自动定位——
    <uid>_<名>.docx 原样可用、用户原标题名走后缀匹配；verify 同一口径。"""
    _build_tpl(tmp_path / "ab12cd34_学校模板.docx")
    tgt = tmp_path / "target.docx"
    _build_target(tgt)

    r = cv.build_cover_from_template(str(tgt), {
        "template_path": "ab12cd34_学校模板.docx", "apply": False})
    assert {z["name"] for z in r["zones_found"]} >= {"cover"}

    r2 = cv.build_cover_from_template(str(tgt), {
        "template_path": "学校模板.docx", "apply": True, "slots": SLOTS})
    assert r2["changed"] and r2["applied"] and r2["verified"]
    assert cv.verify_cover_built(str(tgt), {
        "template_path": "学校模板.docx", "apply": True, "slots": SLOTS}) is True


def test_suggest_layer_carries_preview_payload(tmp_path):
    """接线（2026-10-07 事故回归）：经建议层执行时预览载荷必须到达调用方
    （applied[].result）——旧实现丢弃 handler 返回值，封面前置确认拿不到
    zones_found/suggested_map，整条流程盲飞。"""
    from earlyz.tools.suggest_fixes import execute_suggested_fixes

    _build_tpl(tmp_path / "ab12cd34_学校模板.docx")
    tgt = tmp_path / "target.docx"
    _build_target(tgt)
    reg = build_catalog_registry()
    out = execute_suggested_fixes(str(tgt), [{
        "action": "build_cover_from_template",
        "params": {"template_path": "ab12cd34_学校模板.docx", "apply": False},
    }], reg)
    entry = out["applied"][0]
    assert entry["status"] == "ok"
    res = entry.get("result") or {}
    assert res.get("zones_found"), entry
    assert res.get("suggested_map") is not None
    assert out.get("changed") is False


# ── 日期 run 格式保留（2026-10-07 18pt→14pt 事故回归）────────────

def test_date_replacement_carries_text_run_format(tmp_path):
    """日期整段替换必须落在「原来是文字」的 run 上：值写入 sz36 run、
    sz28（前导空格）run 上不得出现值——修复前值写进首 run(空格 sz28)，
    日期从 18pt 缩成 14pt（真机事故）。"""
    from lxml import etree

    tpl = tmp_path / "tpl_date.docx"
    _build_tpl_multirun_date(tpl)
    target = tmp_path / "target.docx"
    _build_target(target)
    r = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": dict(SLOTS)})
    assert r["changed"] and r["verified"], r
    root = cv._read_part(Path(str(target)), "word/document.xml")
    date_p = None
    for p in root.find(f"{cv.W}body").iter(f"{cv.W}p"):
        if "二〇二六" in cv._drtext(p):
            date_p = p
            break
    assert date_p is not None
    runs = []
    for rr in date_p:
        if etree.QName(rr).localname != "r":
            continue
        rpr = rr.find(f"{cv.W}rPr")
        sz = None
        if rpr is not None:
            s = rpr.find(f"{cv.W}sz")
            sz = s.get(f"{cv.W}val") if s is not None else None
        for t in rr.iter(f"{cv.W}t"):
            runs.append((sz, t.text or ""))
    assert any(sz == "36" and "二〇二六" in txt for sz, txt in runs)
    assert not any(sz == "28" and "二〇二六" in txt for sz, txt in runs)
    assert any(sz == "28" and txt.strip() == "" for sz, txt in runs)


def test_en_title_fills_second_line_and_rebuilds(tmp_path):
    """英文题目（可选槽）：值写入标题区第二行（紧邻中文题目）；已建封面缺
    英文行时重建补上而非跳过；值一致后幂等跳过。"""
    tpl = tmp_path / "tpl.docx"
    _build_tpl(tpl)
    target = tmp_path / "target.docx"
    _build_target(target)

    r1 = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": dict(SLOTS)})
    assert r1["changed"] and r1["verified"], r1

    en = "Design and Implementation of XXX Management System"
    slots2 = dict(SLOTS)
    slots2["英文题目"] = en
    r2 = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": slots2})
    assert r2["changed"] and r2["verified"], r2
    assert r2["slots_filled"].get("英文题目") == en

    body = cv._read_part(Path(str(target)), "word/document.xml").find(f"{cv.W}body")
    kids = [k for k in body if k.tag == f"{cv.W}p"]
    title_pos = next(i for i, p in enumerate(kids)
                     if cv._drtext(p).strip() == slots2["题目"])
    en_pos = next(i for i, p in enumerate(kids) if en in cv._drtext(p))
    assert en_pos == title_pos + 1, (title_pos, en_pos)

    r3 = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": slots2})
    assert r3.get("reason") == "already_built" and r3["skipped"], r3


def test_date_symbol_circle_normalized(tmp_path):
    """日期值里的符号 ○(U+25CB) 归一为汉字 〇(U+3007)——○ 会走西文字体取形。"""
    tpl = tmp_path / "tpl.docx"
    _build_tpl(tpl)
    target = tmp_path / "target.docx"
    _build_target(target)
    slots = dict(SLOTS)
    slots["日期"] = "\u4e8c\u25cb\u4e8c\u516d\u5e74\u4e94\u6708"  # 二○二六年五月
    r = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": slots})
    assert r["changed"] and r["verified"], r
    txts = [cv._drtext(p) for p in
            cv._read_part(Path(str(target)), "word/document.xml").find(
                f"{cv.W}body").iter(f"{cv.W}p")]
    assert any("\u4e8c\u3007\u4e8c\u516d\u5e74\u4e94\u6708" in t for t in txts)
    assert not any("\u4e8c\u25cb\u4e8c\u516d\u5e74\u4e94\u6708" in t for t in txts)


def test_slot_keys_normalized_and_unknown_reported(tmp_path):
    """槽位键含空格（原样复制模板标签「专 业 名 称」）也能命中——键归一化；
    不匹配的键进 slots_not_filled（不静默丢值）。"""
    tpl = tmp_path / "tpl.docx"
    _build_tpl(tpl)
    target = tmp_path / "target.docx"
    _build_target(target)
    spaced = {"专 业 名 称": "计算机科学与技术", "学 生 姓 名": "张小明",
              "学 生 学 号": "20260000001", "指 导 教 师": "李老师 讲师",
              "题目": "某某管理系统", "日期": "二○二六年五月",
              "乱七八糟键": "x"}
    r = cv.build_cover_from_template(str(target), {
        "template_path": str(tpl), "apply": True, "slots": spaced})
    assert r["changed"] and r["verified"], r
    vals = set(r["slots_filled"].values())
    assert "计算机科学与技术" in vals and "张小明" in vals
    assert any(x.get("label") == "乱七八糟键" for x in r["slots_not_filled"])


# ── 槽位键语义匹配（2026-10-17 真机：短键→模板标签） ──────────────────

def test_match_slot_values_exact_and_containment():
    matched, left = cv._match_slot_values(
        {"专业": "软件工程", "姓名": "李雷", "学号": "20260000001",
         "指导教师": "韩梅梅 教授", "学院": "计算机学院", "题目": "T"},
        ["专业名称", "学生姓名", "学生学号", "指导教师", "日期"])
    assert matched["专业名称"] == "软件工程"
    assert matched["学生姓名"] == "李雷"
    assert matched["学生学号"] == "20260000001"
    assert matched["指导教师"] == "韩梅梅 教授"
    assert [x["label"] for x in left] == ["学院", "题目"]


def test_short_slot_keys_fill_template_labels(tpl, target):
    """LLM/提示常用短键（专业/姓名/学号）也必须回填到模板标签。

    旧行为：按模板标签精确匹配 → 三个字段静默留 XXX，用户看到「重建了但信息没填」。
    """
    r = cv.build_cover_from_template(target, {
        "template_path": tpl, "apply": True,
        "slots": {"题目": "短键回填测试题目", "专业": "软件工程",
                  "姓名": "李雷", "学号": "20260000001",
                  "指导教师": "韩梅梅 教授", "日期": "二○二六年五月"},
    })
    assert r["changed"] and r["applied"], r
    from earlyz.actions.new_actions import _read_part
    root = _read_part(target, "word/document.xml")
    joined = "\n".join(cv._para_text(k) for k in list(root.find(f"{W}body")))
    assert "专 业 名 称：软件工程" in joined
    assert "学 生 姓 名：李雷" in joined
    assert "学 生 学 号：20260000001" in joined
    assert "指 导 教 师：韩梅梅 教授" in joined
    assert "XXX" not in joined


def test_cover_carries_target_values_when_slots_partial(tmp_path):
    """LLM 只给部分槽位时，其余值沿用目标封面（不得把模板占位符留在交付件里）。

    2026-10-17 真机：模板槽是「指 导 教 师/日期」，LLM 只给了专业/姓名/学号 →
    重建出的封面顶着 XXX 和模板示例日期（比不重建更糟）。
    """
    tpl = tmp_path / "t.docx"
    tgt = tmp_path / "g.docx"
    _build_tpl(tpl)
    body = (
        _p("毕业设计（论文）", bold=True, sz="52")
        + _p("某论文题目", bold=True, sz="44")
        + _p("专 业 名 称：软件工程")
        + _p("学 生 姓 名：李雷")
        + _p("学 生 学 号：20260000001")
        + _p("指 导 教 师：王 五 教授")
        + _p("2025 年 6 月")
        + _sect_p()
        + _p("摘要")
        + _p("正文内容。")
    )
    _make_zip(tgt, _doc_xml(body), f'<?xml version="1.0"?><Relationships xmlns="{RELS}"/>', {})
    r = cv.build_cover_from_template(tgt, {
        "template_path": tpl, "apply": True, "zones": ["cover"],
        "slots": {"专业": "软件工程", "姓名": "李雷", "学号": "20260000001"},
    })
    assert r["changed"] and r["applied"], r
    from earlyz.actions.new_actions import _read_part
    root = _read_part(tgt, "word/document.xml")
    joined = "\n".join(cv._para_text(k) for k in list(root.find(f"{W}body")))
    assert "指 导 教 师：王 五 教授" in joined
    assert "2025 年 6 月" in joined
    assert "XXX" not in joined
    assert "某论文题目" in joined
