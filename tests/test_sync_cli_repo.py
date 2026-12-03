# -*- coding: utf-8 -*-
"""EZI-0077 同步器功能守卫（g1.5 摆回即红的真断言）。

对临时假仓真跑 ``scripts/sync_cli_repo.py``，断言开源切面的五个关键产物。
摆回本脚本后本套全红——守卫有效。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

MAIN = Path(__file__).resolve().parent.parent
SYNC = MAIN / "scripts" / "sync_cli_repo.py"


@pytest.fixture()
def fake_cli_repo(tmp_path: Path) -> Path:
    """干净的假 git 仓（模拟 earlyz-cli 的落点）。"""
    repo = tmp_path / "fake-cli"
    (repo / "earlyz").mkdir(parents=True)
    (repo / "earlyz" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[project]\ndependencies = [\n    "pymupdf",\n]\n',
        encoding="utf-8")
    for args in (("init", "-q", "-b", "main"),):
        subprocess.run(["git", "-C", str(repo), *args], check=True,
                       capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t",
                    "-c", "user.name=t", "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-qm", "init"], check=True,
                   capture_output=True)
    return repo


def _run(repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SYNC), "--cli-repo", str(repo), *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600)


def test_sync_real_run_produces_open_source_face(fake_cli_repo: Path) -> None:
    """真跑：引擎整包+适配入口+守卫子集+依赖替换+示例生成器全部落盘。"""
    r = _run(fake_cli_repo)
    assert r.returncode == 0, (r.stdout or "")[-400:] + (r.stderr or "")[-400:]
    # 1) 引擎整包（含 0063~0076 的判定层真身文件）
    assert (fake_cli_repo / "earlyz" / "validation" / "layout_fidelity.py").is_file()
    assert (fake_cli_repo / "earlyz" / "actions" / "section_geometry.py").is_file()
    # 2) 入口锚点已改包父级
    assert (fake_cli_repo / "earlyz" / "cli.py").is_file()
    entry = (fake_cli_repo / "earlyz" / "cli.py").read_text(encoding="utf-8")
    assert "_project = Path(__file__).resolve().parent.parent" in entry
    # 3) 守卫子集
    assert (fake_cli_repo / "tests" / "test_na_triage.py").is_file()
    assert (fake_cli_repo / "tests" / "test_layout_fidelity_score.py").is_file()
    # 4) pyproject 依赖换成 PDFium（pymupdf 出局）
    pp = (fake_cli_repo / "pyproject.toml").read_text(encoding="utf-8")
    assert "pypdfium2==5.13.0" in pp
    # 5) 示例生成器（自制合成对）
    assert (fake_cli_repo / "examples" / "make_examples.py").is_file()


def test_sync_dry_run_touches_nothing(fake_cli_repo: Path) -> None:
    """--dry-run 只出计划不落盘（假仓 earlyz/ 保持一个空 __init__）。"""
    r = _run(fake_cli_repo, "--dry-run")
    assert r.returncode == 0, r.stderr[-300:]
    assert "[dry]" in r.stdout
    assert "validation" not in [p.name for p in (fake_cli_repo / "earlyz").iterdir()]
