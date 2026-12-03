"""产物格式探测 + 打包下载回归（2026-10-08）。

产物页下载：Word+PDF 双格式时让用户选（含打包 zip）；单格式直接下载。
同主名配对（导出 PDF 不改名，仅换扩展名）；.render.pdf / .__probe.pdf 等
中间物主名不同、天然不参与匹配。
"""
import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from server import Handler  # noqa: E402


def _patch_dirs(monkeypatch, tmp_path):
    up, out = tmp_path / "uploads", tmp_path / "output"
    up.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(server, "UPLOADS", up)
    monkeypatch.setattr(server, "OUTPUT", out)
    return up, out


def _mk(p: Path, data: bytes = b"x") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def test_variants_both_from_either_name(tmp_path, monkeypatch):
    up, out = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "论文-1007-120000.docx")
    _mk(out / "论文-1007-120000.pdf")
    v = Handler._product_variants("论文-1007-120000.pdf")
    assert v["word"] and v["word"].name == "论文-1007-120000.docx"
    assert v["pdf"] and v["pdf"].name == "论文-1007-120000.pdf"
    v2 = Handler._product_variants("论文-1007-120000.docx")
    assert v2["word"].name == "论文-1007-120000.docx"
    assert v2["pdf"].name == "论文-1007-120000.pdf"


def test_variants_single_and_render_pdf_excluded(tmp_path, monkeypatch):
    up, out = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "a.docx")
    _mk(out / "a.render.pdf")  # 预览中间物：主名 a.render，不算产物变体
    _mk(out / "a.__probe.pdf")
    v = Handler._product_variants("a.docx")
    assert v["word"] and v["pdf"] is None


def test_variants_old_doc(tmp_path, monkeypatch):
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "b.doc")
    v = Handler._product_variants("b.doc")
    assert v["word"] and v["word"].name == "b.doc"


def test_variants_uid_prefixed(tmp_path, monkeypatch):
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "a3b3c3be_论文-suggest-20261007-224352.docx")
    _mk(up / "a3b3c3be_论文-suggest-20261007-224352.pdf")
    v = Handler._product_variants("a3b3c3be_论文-suggest-20261007-224352.docx")
    assert v["word"] and v["pdf"]


def test_package_zip_contains_both(tmp_path, monkeypatch):
    up, out = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "c.docx", b"WORDDATA")
    _mk(out / "c.pdf", b"PDFDATA")
    data, zip_name = Handler._build_product_package("c.pdf")
    assert zip_name == "c-打包.zip"
    z = zipfile.ZipFile(io.BytesIO(data))
    assert sorted(z.namelist()) == ["c.docx", "c.pdf"]
    assert z.read("c.docx") == b"WORDDATA"
    assert z.read("c.pdf") == b"PDFDATA"


def test_package_missing_variant(tmp_path, monkeypatch):
    up, _ = _patch_dirs(monkeypatch, tmp_path)
    _mk(up / "d.docx")
    data, reason = Handler._build_product_package("d.docx")
    assert data is None and "PDF" in reason
