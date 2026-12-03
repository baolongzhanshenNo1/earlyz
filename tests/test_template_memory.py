"""会话级规范模板记忆（2026-09-25 need_spec「重试即丢模板」修复）。

remember_template / recall_template 走 local_state 表（Rust init_db 已建），
DATA_DIR 被 monkeypatch 到 tmp_path，不触碰真实 dev-data。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "api"))

import host.audit as audit  # noqa: E402


def test_template_memory_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    assert audit.recall_template(7) is None
    audit.remember_template(7, "D:/x/学校模板.docx", "学校模板.docx")
    got = audit.recall_template(7)
    assert got == {"path": "D:/x/学校模板.docx", "name": "学校模板.docx"}
    # 覆盖更新（同会话再次上传新模板）
    audit.remember_template(7, "D:/y/新模板.docx")
    assert audit.recall_template(7)["path"] == "D:/y/新模板.docx"
    # 不同会话互不串档
    assert audit.recall_template(8) is None


def test_template_memory_tolerates_bad_input(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DATA_DIR", tmp_path)
    audit.remember_template(None, "D:/x.docx")   # conv_id 缺失 → 静默
    audit.remember_template(9, "")               # 空路径 → 静默
    assert audit.recall_template(9) is None
