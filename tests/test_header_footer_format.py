"""verify_template_header_footer 单元测试（2026-08-22 页眉页脚轮）。

覆盖：未落位 False / 落位 True / 目标无页面元素跳过 True / 无模板 parts True。
"""
import zipfile

from earlyz.actions.new_actions import (
    apply_template_header_footer,
    verify_template_header_footer,
)
from earlyz.ir.ooxml_format import extract_extra_bundle
from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _make_docx(path, with_hf=True):
    doc = (
        f'<?xml version="1.0"?><w:document {NS} {RNS}><w:body>'
        '<w:p><w:r><w:t>正文</w:t></w:r></w:p><w:sectPr>'
        '<w:footerReference w:type="default" r:id="rId1"/>'
        '<w:headerReference w:type="default" r:id="rId2"/>'
        "</w:sectPr></w:body></w:document>"
    )
    header = (
        f'<?xml version="1.0"?><w:hdr {NS}><w:p>'
        "<w:r><w:t>刊名 期号</w:t></w:r></w:p></w:hdr>"
    )
    footer = (
        f'<?xml version="1.0"?><w:ftr {NS}><w:p>'
        "<w:r><w:t>收稿日期：年-月-日</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>国家自然科学基金</w:t></w:r></w:p></w:ftr>"
    )
    rels = (
        '<?xml version="1.0"?><Relationships '
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", doc)
        if with_hf:
            z.writestr("word/header1.xml", header)
            z.writestr("word/footer1.xml", footer)
            z.writestr("word/_rels/document.xml.rels", rels)
        else:
            z.writestr("word/_rels/document.xml.rels", "")


def _tpl_parts():
    st = etree.fromstring(f'<w:pPr {NS}><w:spacing w:before="120"/></w:pPr>')
    body = etree.fromstring(
        (f'<w:rPr {NS}><w:rFonts w:eastAsia="宋体"/>'
         '<w:sz w:val="15"/></w:rPr>')
    )
    return [{
        "kind": "footer", "ref_type": "default", "part": "word/footer1.xml",
        "text_core": "收稿日期：年-月-日国家自然科学基金",
        "paragraphs": [{
            "text_core": "收稿日期：年-月-日国家自然科学基金",
            "ppr_extra_xml": extract_extra_bundle(st, "pPr"),
            "rpr_extra_xml": extract_extra_bundle(body, "rPr"),
            "font_east_asia": "宋体", "font_size_pt": 7.5,
            "spacing_before": 120,
        }],
    }]


def test_verify_hf_not_applied_is_false(tmp_path):
    p = tmp_path / "a.docx"
    _make_docx(p, True)
    assert verify_template_header_footer(p, {"template_parts": _tpl_parts()}) is False


def test_verify_hf_applied_is_true(tmp_path):
    p = tmp_path / "b.docx"
    _make_docx(p, True)
    assert apply_template_header_footer(p, {"template_parts": _tpl_parts()})["changed"] is True
    assert verify_template_header_footer(p, {"template_parts": _tpl_parts()}) is True


def test_verify_hf_no_target_parts_skips(tmp_path):
    p = tmp_path / "c.docx"
    _make_docx(p, False)
    assert verify_template_header_footer(p, {"template_parts": _tpl_parts()}) is True


def test_verify_hf_no_tpl_parts_true(tmp_path):
    p = tmp_path / "d.docx"
    _make_docx(p, True)
    assert verify_template_header_footer(p, {"template_parts": []}) is True


def test_verify_hf_no_matching_content_skips(tmp_path):
    """模板 part 在目标无对应内容（内容核不同、非纯页码）→ 配对 None
    → apply/verify 同样跳过，不得误配对（2026-08-22 xian 附录 vs 目录）。
    多非空槽位才做内容核对（唯一非空直配是 CJC 占位符场景的必要机制）。
    文档引用与模板部分槽位一致（无模板未定义的槽位——那属槽位对齐语义，
    2026-08-23 6631fbc 起会删除目标引用，见 _hf_align_slots）。
    """
    p = tmp_path / "e.docx"
    _make_docx(p, True)
    tpl_parts = _tpl_parts()
    tpl_parts[0]["text_core"] = "第二页眉"
    tpl_parts[0]["paragraphs"][0]["text_core"] = "第二页眉"
    # 多非空：footer1 收稿日期 + footer2 结束页脚，与第二页眉无公共子串
    with zipfile.ZipFile(p) as z:
        data = {n: z.read(n) for n in z.namelist()}
    footer2 = etree.fromstring(
        f'<w:ftr {NS} {RNS}><w:p><w:r><w:t>结束页脚</w:t></w:r></w:p></w:ftr>')
    data["word/footer2.xml"] = etree.tostring(footer2)
    rels = data["word/_rels/document.xml.rels"].decode("utf-8")
    rels = rels.replace('xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdF2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/footer" Target="footer2.xml"/>')
    data["word/_rels/document.xml.rels"] = rels.encode("utf-8")
    doc = etree.fromstring(data["word/document.xml"])
    # 文档引用与模板部分槽位一致：模板无 header part → 移除 headerReference
    # （否则槽位对齐会删除它改变文档——本测试聚焦「无匹配内容跳过」）
    for hr in doc.iter(f"{W}headerReference"):
        hr.getparent().remove(hr)
    st = doc.find(f".//{W}sectPr")
    if st is None:
        st = etree.fromstring(f'<w:sectPr {NS} {RNS}/>')
        body = doc.find(f"{W}body")
        body.insert(0, st)
    st.append(etree.fromstring(
        f'<w:footerReference {NS} {RNS} w:type="default" r:id="rIdF2"/>'))
    data["word/document.xml"] = etree.tostring(doc)
    with zipfile.ZipFile(p, "w") as z:
        for n, d in data.items():
            z.writestr(n, d)
    result = apply_template_header_footer(p, {"template_parts": tpl_parts})
    assert result["changed"] is False
    assert verify_template_header_footer(p, {"template_parts": tpl_parts}) is True


def test_verify_hf_single_char_shared_no_false_positive(tmp_path):
    """共享单字符不得配对：'附录' vs '目录'（共享'录'）→ None。
    SequenceMatcher.ratio=0.5、LCS cover=0.5 都恰好贴着阈值。
    多非空槽位（刊名期号 + 目录两 header）时做内容核对。
    """
    p = tmp_path / "f.docx"
    _make_docx(p, True)
    tpl_parts = [{
        "kind": "header", "ref_type": "default", "part": "word/header2.xml",
        "text_core": "附录",
        "paragraphs": [{
            "text_core": "附录",
            "ppr_extra_xml": "",
            "rpr_extra_xml": "",
            "font_east_asia": "宋体",
        }],
    }]
    with zipfile.ZipFile(p) as z:
        data = {n: z.read(n) for n in z.namelist()}
    header2 = etree.fromstring(
        f'<w:hdr {NS} {RNS}><w:p><w:r><w:t>目录</w:t></w:r></w:p></w:hdr>')
    data["word/header2.xml"] = etree.tostring(header2)
    rels = data["word/_rels/document.xml.rels"].decode("utf-8")
    rels = rels.replace('xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdH2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/header" Target="header2.xml"/>')
    data["word/_rels/document.xml.rels"] = rels.encode("utf-8")
    doc = etree.fromstring(data["word/document.xml"])
    # 文档引用与模板部分槽位一致：模板无 footer part → 移除 footerReference
    # （否则槽位对齐会删除它改变文档——本测试聚焦「共享单字符不误配对」）
    for fr in doc.iter(f"{W}footerReference"):
        fr.getparent().remove(fr)
    st = doc.find(f".//{W}sectPr")
    if st is None:
        st = etree.fromstring(f'<w:sectPr {NS} {RNS}/>')
        body = doc.find(f"{W}body")
        body.insert(0, st)
    st.append(etree.fromstring(
        f'<w:headerReference {NS} {RNS} w:type="default" r:id="rIdH2"/>'))
    data["word/document.xml"] = etree.tostring(doc)
    with zipfile.ZipFile(p, "w") as z:
        for n, d in data.items():
            z.writestr(n, d)
    assert apply_template_header_footer(p, {"template_parts": tpl_parts})["changed"] is False
    assert verify_template_header_footer(p, {"template_parts": tpl_parts}) is True


def test_verify_hf_many_to_one_last_applied_wins(tmp_path):
    """多对一（2026-09-25 张鑫佳实锤回归）：两个模板 part 降级配对到同一
    目标 part 时，apply 以「最后应用者」落位（后覆盖前）。旧口径要求每个
    模板 part 都精确命中——数学上不可能，两次全量编译都被误拦。新口径
    按目标 part 归并：命中任一次曾应用于它的模板格式即通过。"""
    p = tmp_path / "g.docx"
    _make_docx(p, True)
    tpl_parts = _tpl_parts()
    # 第二个模板 part：与第一个同内容核（kind 全域降级必落同一目标
    # footer1），但段落格式不同（spacing before 240）→ 覆盖前者。
    st2 = etree.fromstring(f'<w:pPr {NS}><w:spacing w:before="240"/></w:pPr>')
    tpl_parts.append({
        "kind": "footer", "ref_type": "default", "part": "word/footer2.xml",
        "text_core": tpl_parts[0]["text_core"],
        "paragraphs": [{
            "text_core": tpl_parts[0]["text_core"],
            "ppr_extra_xml": extract_extra_bundle(st2, "pPr"),
            "rpr_extra_xml": tpl_parts[0]["paragraphs"][0].get("rpr_extra_xml"),
            "font_east_asia": "宋体", "font_size_pt": 7.5,
            "spacing_before": 240,
        }],
    })

    result = apply_template_header_footer(p, {"template_parts": tpl_parts})

    assert result["changed"] is True
    assert verify_template_header_footer(p, {"template_parts": tpl_parts}) is True
