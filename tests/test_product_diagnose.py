"""产物随生成落盘诊断包（2026-10-07）：「导出诊断包」不得取到别会话旧文件。

真机实证：封面会话里点「导出诊断包」，拿到的是别的会话（期刊文档）的旧诊断
包——建议层/工作副本类产物此前不落诊断包，diagnose-latest.json 按 mtime 取
最新时命中了更早的旧文件。修复：各产物生成点统一调
agent_loop._write_product_diagnose（skip_pagination，不阻断交付）。
"""

import json
import os
import sys
import time
from pathlib import Path

import pytest
from docx import Document

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import server  # noqa: E402
from api import agent_loop  # noqa: E402
from api.agent_loop import _AgentCtx, _dispatch_tool  # noqa: E402


@pytest.fixture()
def out_dir(tmp_path, monkeypatch):
    d = tmp_path / "out"
    d.mkdir()
    monkeypatch.setattr(agent_loop, "OUTPUT", d)
    monkeypatch.setattr(server, "OUTPUT", d)
    return d


def _make_doc(path: Path, texts):
    doc = Document()
    for t in texts:
        doc.add_paragraph(t)
    doc.save(str(path))


def _ctx(tmp_path) -> _AgentCtx:
    base = tmp_path / "product.docx"
    _make_doc(base, ["正文"])
    return _AgentCtx(input_path=base, spec=None, template_name=None,
                     conv_id=1, task_id="task-diag-1")


def test_apply_suggested_fixes_writes_product_diagnose_and_latest_picks_it(
        tmp_path, out_dir):
    """建议层产物（封面构建同一通路）落盘诊断包 → 按 mtime 取到的是它，不是旧文件。"""
    # 别会话旧诊断包（模拟真机：期刊诊断 00:27 恒为「最新」）
    old = out_dir / "tx_old-candidate-diagnose.json"
    old.write_text("{}", encoding="utf-8")
    past = time.time() - 600
    os.utime(old, (past, past))

    ctx = _ctx(tmp_path)
    res = _dispatch_tool("apply_suggested_fixes", {
        "actions": [{
            "action": "set_paragraph_format",
            "params": {"selector": {"semantic_role": "body"},
                       "properties": {"font_size_pt": 14.0}},
        }],
    }, ctx)
    assert res.get("result_path"), res

    stem = Path(res["result_path"]).stem
    diag = out_dir / f"{stem}-diagnose.json"
    assert diag.is_file(), sorted(p.name for p in out_dir.iterdir())
    data = json.loads(diag.read_text(encoding="utf-8"))
    assert str(data.get("schema", "")).startswith("earlyz-diagnose-")

    # 「导出诊断包」别名解析取到它（server.Handler._latest_diagnose_path）
    assert server.Handler._latest_diagnose_path() == diag


def test_write_product_diagnose_guards_non_docx_and_missing(out_dir, tmp_path):
    """空/不存在/非 docx → 静默返回 None（不阻断交付）。"""
    assert agent_loop._write_product_diagnose(None) is None
    assert agent_loop._write_product_diagnose(tmp_path / "nope.docx") is None
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert agent_loop._write_product_diagnose(pdf) is None


def test_latest_diagnose_path_empty_dir_returns_none(out_dir):
    assert server.Handler._latest_diagnose_path() is None
