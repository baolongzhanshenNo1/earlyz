"""测试 LaTeX → DSMT4 OLE 对象写出器（L3 writer）。"""
import pytest
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from earlyz.mathtype import latex_to_equation, equation_to_ole
from earlyz.actions.equation_dsmt4 import set_equation_dsmt4

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


@pytest.fixture
def minimal_docx(tmp_path):
    """创建最小 docx：一个空段落。"""
    docx_path = tmp_path / "test.docx"
    doc_dir = tmp_path / "doc_content"
    doc_dir.mkdir()
    
    word_dir = doc_dir / "word"
    word_dir.mkdir()
    rels_dir = word_dir / "_rels"
    rels_dir.mkdir()
    
    # document.xml：一个空段落
    doc_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="{W[1:-1]}">
  <w:body>
    <w:p>
      <w:r>
        <w:t>E = mc^2</w:t>
      </w:r>
    </w:p>
  </w:body>
</w:document>'''
    (word_dir / "document.xml").write_text(doc_xml, encoding="utf-8")
    
    # document.xml.rels：空关系
    rels_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
</Relationships>'''
    (rels_dir / "document.xml.rels").write_text(rels_xml, encoding="utf-8")
    
    # styles.xml：空样式
    styles_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<w:styles xmlns:w="{W[1:-1]}">
</w:styles>'''
    (word_dir / "styles.xml").write_text(styles_xml, encoding="utf-8")
    
    # [Content_Types].xml
    ct_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>'''
    (doc_dir / "[Content_Types].xml").write_text(ct_xml, encoding="utf-8")
    
    # 打包成 .docx
    with ZipFile(docx_path, "w") as zf:
        for file in doc_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(doc_dir))
    
    return docx_path


def test_write_simple_equation(minimal_docx, tmp_path):
    """测试：写入一个简单公式（E=mc^2）。"""
    # 解压
    extract_dir = tmp_path / "extracted"
    extract_dir.mkdir()
    with ZipFile(minimal_docx, "r") as zf:
        zf.extractall(extract_dir)
    
    # 调用写出器
    result = set_equation_dsmt4(
        extract_dir,
        {
            "latex": "E = mc^2",
            "match_text": "E = mc^2"
        }
    )
    
    assert result["changed"] is True
    assert result["latex"] == "E = mc^2"
    assert result["ole_size"] > 0
    assert result["rel_id"].startswith("rId")
    
    # 验证产物
    # 1. embeddings/oleObject1.bin 存在
    ole_path = extract_dir / "word" / "embeddings" / "oleObject1.bin"
    assert ole_path.exists()
    ole_bin = ole_path.read_bytes()
    assert len(ole_bin) > 0
    
    # 2. document.xml.rels 有新关系（2 个：WMF 图片 + OLE 对象）
    rels_path = extract_dir / "word" / "_rels" / "document.xml.rels"
    rels_root = etree.parse(str(rels_path)).getroot()
    rels = rels_root.findall("{http://schemas.openxmlformats.org/package/2006/relationships}Relationship")
    assert len(rels) == 2
    # WMF 图片关系
    wmf_rel = [r for r in rels if r.get("Type").endswith("/image")][0]
    assert wmf_rel.get("Target") == "media/image1.wmf"
    # OLE 对象关系
    ole_rel = [r for r in rels if r.get("Type").endswith("/oleObject")][0]
    assert ole_rel.get("Target") == "embeddings/oleObject1.bin"
    
    # 3. document.xml 有 <w:object>
    doc_path = extract_dir / "word" / "document.xml"
    doc_root = etree.parse(str(doc_path)).getroot()
    objects = doc_root.findall(f".//{W}object")
    assert len(objects) == 1
    
    # 4. <w:object> 包含 v:shape 和 o:OLEObject
    obj = objects[0]
    V = "{urn:schemas-microsoft-com:vml}"
    O = "{urn:schemas-microsoft-com:office:office}"
    shapes = obj.findall(f"{V}shape")
    ole_objs = obj.findall(f"{O}OLEObject")
    assert len(shapes) == 1
    assert len(ole_objs) == 1
    
    # 5. o:OLEObject 属性正确
    ole_obj = ole_objs[0]
    assert ole_obj.get("ProgID") == "Equation.DSMT4"
    assert ole_obj.get("Type") == "Embed"
    assert ole_obj.get(f"{R}id") == result["rel_id"]


def test_write_fraction(minimal_docx, tmp_path):
    """测试：写入分数公式。"""
    extract_dir = tmp_path / "extracted2"
    extract_dir.mkdir()
    with ZipFile(minimal_docx, "r") as zf:
        zf.extractall(extract_dir)
    
    # 修改文档内容为分数文本
    doc_path = extract_dir / "word" / "document.xml"
    doc_root = etree.parse(str(doc_path)).getroot()
    t_elem = doc_root.find(f".//{W}t")
    t_elem.text = "a/b"
    with open(doc_path, "wb") as f:
        f.write(etree.tostring(doc_root, xml_declaration=True, encoding="UTF-8"))
    
    result = set_equation_dsmt4(
        extract_dir,
        {
            "latex": r"\frac{a}{b}",
            "match_text": "a/b"
        }
    )
    
    assert result["changed"] is True
    assert result["ole_size"] > 0
    
    # 验证 OLE 二进制能往返
    ole_path = extract_dir / "word" / "embeddings" / "oleObject1.bin"
    ole_bin = ole_path.read_bytes()
    
    from earlyz.mathtype.cfb import read_streams
    cfb_data, clsid = read_streams(ole_bin)
    assert "Equation Native" in cfb_data
    
    from earlyz.mathtype.mtef import parse
    native_stream = cfb_data["Equation Native"]
    eq = parse(native_stream[28:])  # 跳过 28 字节 MTEF 头
    assert eq is not None


def test_keep_equation_number(tmp_path):
    """测试：保留公式编号 (1)。"""
    docx_path = tmp_path / "numbered.docx"
    doc_dir = tmp_path / "doc_content"
    doc_dir.mkdir()
    
    word_dir = doc_dir / "word"
    word_dir.mkdir()
    rels_dir = word_dir / "_rels"
    rels_dir.mkdir()
    
    # document.xml：带编号的公式
    doc_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="{W[1:-1]}">
  <w:body>
    <w:p>
      <w:r>
        <w:t>x^2 + y^2 = z^2</w:t>
      </w:r>
      <w:r>
        <w:t xml:space="preserve"> (1)</w:t>
      </w:r>
    </w:p>
  </w:body>
</w:document>'''
    (word_dir / "document.xml").write_text(doc_xml, encoding="utf-8")
    
    rels_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
</Relationships>'''
    (rels_dir / "document.xml.rels").write_text(rels_xml, encoding="utf-8")
    
    styles_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<w:styles xmlns:w="{W[1:-1]}">
</w:styles>'''
    (word_dir / "styles.xml").write_text(styles_xml, encoding="utf-8")
    
    ct_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>'''
    (doc_dir / "[Content_Types].xml").write_text(ct_xml, encoding="utf-8")
    
    with ZipFile(docx_path, "w") as zf:
        for file in doc_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(doc_dir))
    
    # 解压并写入
    extract_dir = tmp_path / "extracted3"
    extract_dir.mkdir()
    with ZipFile(docx_path, "r") as zf:
        zf.extractall(extract_dir)
    
    result = set_equation_dsmt4(
        extract_dir,
        {
            "latex": r"x^2 + y^2 = z^2",
            "match_text": "x^2 + y^2 = z^2"
        }
    )
    
    assert result["changed"] is True
    assert result["number_kept"] == "(1)"
    
    # 验证段落中仍有编号 run
    doc_path = extract_dir / "word" / "document.xml"
    doc_root = etree.parse(str(doc_path)).getroot()
    para = doc_root.find(f".//{W}p")
    runs = para.findall(f"{W}r")
    
    # 应该有 2 个 run：OLE 对象 + 编号
    assert len(runs) >= 2
    
    # 最后一个 run 应该是编号
    last_run_text = "".join(t.text or "" for t in runs[-1].findall(f"{W}t"))
    assert "(1)" in last_run_text


# ── 2026-10-08：章编号「(3-1)」保留回归（真机样本 7 条公式编号全丢事故）──

def test_eq_num_tail_regex_accepts_chapter_numbers():
    from earlyz.actions.new_actions import _EQ_NUM_TAIL_RE
    assert _EQ_NUM_TAIL_RE.match("Tnoff = Dn / Rn + Cn / fe　　(3-2)").group("num") == "(3-2)"
    assert _EQ_NUM_TAIL_RE.match("x = y (2.1)").group("num") == "(2.1)"
    assert _EQ_NUM_TAIL_RE.match("公式 (7)").group("num") == "(7)"
    assert _EQ_NUM_TAIL_RE.match("Rn = B log₂(1 + pn hn / (N₀ B))　　(3-1)").group("num") == "(3-1)"
    assert _EQ_NUM_TAIL_RE.match("普通正文，没有编号") is None
    assert _EQ_NUM_TAIL_RE.match("句末括号（这是注记）") is None


def test_keep_equation_number_chapter_style(tmp_path):
    """章编号「(3-1)」在 DSMT4 转换后保留为文本（不得被当公式文本删除）。"""
    docx_path = tmp_path / "numbered31.docx"
    doc_dir = tmp_path / "doc_content31"
    word_dir = doc_dir / "word"
    rels_dir = word_dir / "_rels"
    rels_dir.mkdir(parents=True)

    doc_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="{W[1:-1]}">
  <w:body>
    <w:p>
      <w:r><w:t>Rn = B log2(1 + pn hn / (N0 B))</w:t></w:r>
      <w:r><w:t xml:space="preserve">　　(3-1)</w:t></w:r>
    </w:p>
  </w:body>
</w:document>'''
    (word_dir / "document.xml").write_text(doc_xml, encoding="utf-8")
    (rels_dir / "document.xml.rels").write_text(
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>',
        encoding="utf-8")
    (word_dir / "styles.xml").write_text(
        f'<w:styles xmlns:w="{W[1:-1]}"></w:styles>', encoding="utf-8")
    ct_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>'''
    (doc_dir / "[Content_Types].xml").write_text(ct_xml, encoding="utf-8")
    with ZipFile(docx_path, "w") as zf:
        for file in doc_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(doc_dir))

    extract = tmp_path / "ext31"
    extract.mkdir()
    with ZipFile(docx_path) as zf:
        zf.extractall(extract)

    result = set_equation_dsmt4(extract, {
                "latex": r"R_n = B\log_2\left(1+\frac{p_n h_n}{N_0 B}\right)",
        "match_text": "Rn = B log2(1 + pn hn / (N0 B))",
    })
    assert result["changed"] is True
    assert result["number_kept"] == "(3-1)"
    root = etree.parse(str(extract / "word" / "document.xml")).getroot()
    para = root.find(f".//{W}p")
    texts = "".join(x.text or "" for x in para.iter(f"{W}t"))
    assert "(3-1)" in texts, texts
