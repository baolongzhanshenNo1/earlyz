"""目录 F9 更新后参考文献等章节消失 + 截图不该顶掉文档位（2026-11-08 用户实锤）。

一、目录更新域后参考文献/致谢/附录整条消失
   Word 的 TOC 域（目录级别 1-3）只收**带大纲级别**的段落。章标题有 outlineLvl=0
   所以留得住，参考文献/致谢/附录只有视觉格式（黑体小二居中）没有 outlineLvl，
   F9 一按就没了。修：后置章节按章级给 outlineLvl=0；同时前置章节（声明/摘要/
   Abstract/目录）必须剥掉——否则更新后又冒出声明和摘要，与交付时目录两套口径。

二、截图顶掉文档位
   用户先发截图再问文档问题，前端把图片路径当文档指针传上来 → 排版工具被
   「当前附件是图片」拦住，明明上一轮刚交付过 docx。

三、产物落在 uploads/ 而不是 output/
   只查 output/ 的回溯会退到更早的上传副本，等于「没有记忆」。
"""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _p(text: str, style: str | None = None, pbb: bool = False) -> str:
    ppr = ""
    if style:
        ppr += f'<w:pStyle w:val="{style}"/>'
    if pbb:
        ppr += "<w:pageBreakBefore/>"
    run = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>' if text else ""
    return f"<w:p>{('<w:pPr>' + ppr + '</w:pPr>') if ppr else ''}{run}</w:p>"


def _docx(path: Path, body: str) -> Path:
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", f'<?xml version="1.0"?><w:styles {NS}/>')
    return path


def _outline(path: Path) -> dict[str, str | None]:
    from lxml import etree
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    body = root.find(W + "body")
    out: dict[str, str | None] = {}
    for p in body.iter(W + "p"):
        if p.getparent() is not body:
            continue
        t = "".join(x.text or "" for x in p.iter(W + "t")).strip()
        pr = p.find(W + "pPr")
        ol = pr.find(W + "outlineLvl") if pr is not None else None
        out[t] = ol.get(W + "val") if ol is not None else None
    return out


@pytest.fixture()
def thesis_doc(tmp_path: Path) -> Path:
    body = (
        _p("摘 要") + _p("Abstract") + _p("目  录")
        + _p("第 1 章 引言") + _p("1.1 研究背景") + _p("第 2 章 方法")
        + _p("参考文献") + _p("致谢") + _p("附录 A")
    )
    return _docx(tmp_path / "t.docx", body)


class TestBackMatterGetsOutline:
    def test_back_matter_is_level_1(self, thesis_doc: Path):
        from earlyz.actions.new_actions import ensure_heading_outline
        ensure_heading_outline(thesis_doc, {})
        lv = _outline(thesis_doc)
        assert lv["参考文献"] == "0"
        assert lv["致谢"] == "0"
        assert lv["附录 A"] == "0"
        assert lv["第 1 章 引言"] == "0"

    def test_front_matter_outline_left_alone(self, thesis_doc: Path):
        """前置章节的大纲级别不剥（2026-11-08 实证）。

        试过剥掉声明/摘要/Abstract 的大纲级别来把它们挡在 F9 目录之外，但
        角色分类依赖 outlineLvl —— 剥完 `学位论文原创性声明` 从 center 变 left
        （tests/test_front_title_rules.py 直接红），标题规则也被带偏。
        真正要修的是「F9 后丢后置章节」，前置章节进目录属源文档自身结构，
        要彻底隔开得用书签范围（）方案，单独做。
        """
        from earlyz.actions.new_actions import ensure_heading_outline
        ensure_heading_outline(thesis_doc, {})
        after = _outline(thesis_doc)
        # 不剥：源文档给了就保留，没有就按标题补（两者都不制造「角色分类翻转」）
        assert after["摘 要"] is not None
        assert after["Abstract"] is not None


class TestImageDoesNotTakeDocSlot:
    def test_image_plus_conversation_product(self, tmp_path: Path, monkeypatch):
        import api.agent_loop as A
        data = tmp_path / "data"; (data / "output").mkdir(parents=True)
        up = data / "uploads"; up.mkdir()
        prod = up / "本科论文-175204.docx"; prod.write_bytes(b"PK")
        img = up / "shot.png"; img.write_bytes(b"\x89PNG")
        db = data / "zaoshu.db"
        conn = sqlite3.connect(db)
        conn.execute("create table messages (id integer primary key autoincrement,"
                     " conv_id int, role text, content text, file_name text,"
                     " file_path text, result_filename text, timestamp int)")
        conn.execute("insert into messages (conv_id,role,content,file_name,file_path,"
                     "result_filename,timestamp) values (8,'agent','','','',?,0)",
                     (prod.name,))
        conn.commit(); conn.close()
        monkeypatch.setattr(A, "_DATA_DIR", data)
        monkeypatch.setattr(A, "OUTPUT", data / "output")

        doc, recalled, image = A._resolve_input_path(str(img), 8)
        assert doc == prod and recalled is True and image == img

    def test_image_only_stays_image(self, tmp_path: Path, monkeypatch):
        import api.agent_loop as A
        data = tmp_path / "data"; (data / "output").mkdir(parents=True)
        (data / "uploads").mkdir()
        img = data / "uploads" / "shot.png"; img.write_bytes(b"\x89PNG")
        monkeypatch.setattr(A, "_DATA_DIR", data)
        monkeypatch.setattr(A, "OUTPUT", data / "output")
        doc, recalled, image = A._resolve_input_path(str(img), 999)
        assert doc is None and recalled is False and image == img

    def test_doc_tools_allowed_when_doc_and_image(self, tmp_path: Path):
        from api.agent_loop import _attachment_is_image, _AgentCtx
        doc = tmp_path / "a.docx"; doc.write_bytes(b"PK")
        img = tmp_path / "a.png"; img.write_bytes(b"\x89PNG")
        ctx = _AgentCtx(doc, None)
        ctx.image_path = img
        assert _attachment_is_image(ctx) is False, "截图+文档时排版工具必须可用"
        ctx2 = _AgentCtx(None, None)
        ctx2.image_path = img
        assert _attachment_is_image(ctx2) is True
