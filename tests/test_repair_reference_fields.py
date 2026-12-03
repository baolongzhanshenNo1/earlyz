"""repair_fields 断链引用修复回归（2026-10-08 真机事故）。

根因：11 处 REF 域目标书签丢失 → Word 更新域后「错误!未找到引用源」；
书目列表无编号 → REF 段落编号更新后显示「0」（25 处引用全坏）。修复 =
按域缓存 [N] 在书目第 N 条重建同名书签 + 补建 [%1] 列表编号定义。
"""
import zipfile

from docx import Document
from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _rewrite_zip(path, part, data):
    tmp = path.with_suffix(".tmp.docx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            payload = zin.read(item.filename)
            if item.filename == part:
                payload = data
            zout.writestr(item, payload)
    tmp.replace(path)


def _drop_part(path, part):
    tmp = path.with_suffix(".tmp.docx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == part:
                continue
            zout.writestr(item, zin.read(item.filename))
    tmp.replace(path)


def _ref_runs(name, cached):
    return (
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> REF {name} \\h </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>{cached}</w:t></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    )


def _build(tmp_path, refs, n_entries=3):
    """参考文献节 + N 条条目；refs 注入到最前 len(refs) 个正文段（模拟 1.3.1 节）。"""
    docx = tmp_path / "t.docx"
    d = Document()
    for _ in refs:
        d.add_paragraph("正文引用句。")
    d.add_paragraph("参考文献")
    for i in range(n_entries):
        d.add_paragraph(f"作者{i + 1}. 论文标题{i + 1}[J]. 期刊, 20{20 + i}.")
    d.save(str(docx))
    with zipfile.ZipFile(docx) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    paras = list(root.iter(f"{{{W}}}p"))
    for (name, cached), host in zip(refs, paras[: len(refs)]):
        wrap = etree.fromstring(f'<w:p xmlns:w="{W}">{_ref_runs(name, cached)}</w:p>')
        for ch in list(wrap):
            host.append(ch)
    _rewrite_zip(docx, "word/document.xml",
                 etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True))
    return docx


def _load_doc(docx):
    with zipfile.ZipFile(docx) as z:
        return etree.fromstring(z.read("word/document.xml"))


def _save_doc(docx, root):
    _rewrite_zip(docx, "word/document.xml",
                 etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True))


def _paras(docx):
    return list(_load_doc(docx).iter(f"{{{W}}}p"))


def _bm_names(p):
    return [b.get(f"{{{W}}}name") for b in p.iter(f"{{{W}}}bookmarkStart")]


def test_broken_ref_bookmarks_rebuilt_and_numbered(tmp_path):
    from earlyz.ir.analyzer import _back_heading_role
    from earlyz.actions.new_actions import repair_fields

    assert _back_heading_role("参考文献") == "refs_heading"
    docx = _build(tmp_path, refs=[("_RefAAAA", "[2]"), ("_RefBBBB", "[1]")])
    out = repair_fields(docx, {})
    assert out["changed"] is True
    assert set(out["bookmarks_rebuilt"]) == {"_RefAAAA", "_RefBBBB"}
    assert out["list_numbered"] is True
    assert out["unrepaired"] == []

    paras = _paras(docx)  # 0,1=引用宿主；2=标题；3..=条目
    assert "_RefBBBB" in _bm_names(paras[3]), "缓存[1] → 第1条"
    assert "_RefAAAA" in _bm_names(paras[4]), "缓存[2] → 第2条"
    for ent in paras[3:6]:
        ppr = ent.find(f"{{{W}}}pPr")
        assert ppr is not None and ppr.find(f"{{{W}}}numPr") is not None
    with zipfile.ZipFile(docx) as z:
        nroot = etree.fromstring(z.read("word/numbering.xml"))
    texts = [l.get(f"{{{W}}}val") for l in nroot.iter(f"{{{W}}}lvlText")]
    assert "[%1]" in texts
    # 幂等：书签已在、编号已挂 → 无变化
    assert repair_fields(docx, {})["changed"] is False


def test_unparseable_cached_reported(tmp_path):
    from earlyz.actions.new_actions import repair_fields

    docx = _build(tmp_path, refs=[("_RefCCCC", "见错误")])
    out = repair_fields(docx, {})
    assert out["unrepaired"] == ["_RefCCCC"]
    # 2026-10-12：域指令归一（补 \* CHARFORMAT）算一次修复 → changed=True
    assert out["ref_fields_formatted"] == 1 and out["changed"] is True


def test_no_refs_heading_noop(tmp_path):
    from earlyz.actions.new_actions import repair_fields

    docx = tmp_path / "n.docx"
    d = Document()
    d.add_paragraph("正文甲")
    d.add_paragraph("正文乙")
    d.save(str(docx))
    out = repair_fields(docx, {})
    assert out == {"changed": False, "fields_fixed": 0, "bookmarks_rebuilt": [],
                   "list_numbered": False, "ref_fields_formatted": 0,
                   "unrepaired": []}


def test_existing_numbering_kept(tmp_path):
    from earlyz.actions.new_actions import repair_fields

    docx = _build(tmp_path, refs=[("_RefDDDD", "[1]")])
    root = _load_doc(docx)
    paras = list(root.iter(f"{{{W}}}p"))
    for ent in paras[2:5]:  # 0=引用宿主；1=标题；2..=条目
        ppr = ent.find(f"{{{W}}}pPr")
        if ppr is None:
            ppr = etree.Element(f"{{{W}}}pPr")
            ent.insert(0, ppr)
        wrap = etree.fromstring(
            f'<w:pPr xmlns:w="{W}"><w:numPr><w:ilvl w:val="0"/>'
            f'<w:numId w:val="7"/></w:numPr></w:pPr>')
        ppr.append(wrap[0])
    _save_doc(docx, root)

    out = repair_fields(docx, {})
    assert out["list_numbered"] is False, "已有自动编号不得再建新定义"
    assert out["bookmarks_rebuilt"] == ["_RefDDDD"]
    paras = _paras(docx)
    nid = paras[2].find(f"{{{W}}}pPr/{{{W}}}numPr/{{{W}}}numId")
    assert nid is not None and nid.get(f"{{{W}}}val") == "7"


def test_missing_numbering_part_skips_numbering(tmp_path):
    from earlyz.actions.new_actions import repair_fields

    docx = _build(tmp_path, refs=[("_RefEEEE", "[3]")])
    _drop_part(docx, "word/numbering.xml")
    out = repair_fields(docx, {})
    assert out["bookmarks_rebuilt"] == ["_RefEEEE"]
    assert out["list_numbered"] is False


def test_repair_adds_charformat_to_legacy_ref_fields(tmp_path):
    """2026-10-12 用户报缺陷回归：历史产物的 REF 域缺 \* CHARFORMAT →
    Word 用被引文本的字符格式渲染域结果（正文「第 X 章」被渲染成标题的黑体
    加粗字号）。repair_fields 顺带归一，旧产物也能救。"""
    from earlyz.actions.new_actions import repair_fields

    docx = _build(tmp_path, refs=[("_RefAAAA", "[1]")])
    instrs_before = _load_doc(docx).findall(f".//{{{W}}}instrText")
    assert instrs_before and all("CHARFORMAT" not in (t.text or "") for t in instrs_before)

    out = repair_fields(docx, {})
    assert out["changed"] is True
    assert out["ref_fields_formatted"] == 1, out

    instrs = [t.text or "" for t in _load_doc(docx).findall(f".//{{{W}}}instrText")]
    assert all("CHARFORMAT" in t for t in instrs if "REF _" in t), instrs

    # 幂等：已带开关 → 不再改
    again = repair_fields(docx, {})
    assert again["ref_fields_formatted"] == 0 and again["changed"] is False


def test_repair_leaves_pageref_and_foreign_fields_alone(tmp_path):
    """只动指向 `_Ref*` 书签的 REF 域：PAGEREF / 用户自己的域不碰。"""
    from earlyz.actions.new_actions import repair_fields

    docx = _build(tmp_path, refs=[("_RefAAAA", "[1]")])
    with zipfile.ZipFile(docx) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    paras = list(root.iter(f"{{{W}}}p"))
    wrap = etree.fromstring(
        f'<w:p xmlns:w="{W}">'
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> PAGEREF _Tof0001 \h </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>3</w:t></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> REF _用户自己 \h </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        f'</w:p>')
    for ch in list(wrap):
        paras[-1].append(ch)
    _save_doc(docx, root)

    repair_fields(docx, {})
    instrs = [t.text or "" for t in _load_doc(docx).findall(f".//{{{W}}}instrText")]
    pageref = [t for t in instrs if "PAGEREF" in t]
    foreign = [t for t in instrs if "用户自己" in t]
    assert pageref and "CHARFORMAT" not in pageref[0], pageref
    assert foreign and "CHARFORMAT" not in foreign[0], foreign
