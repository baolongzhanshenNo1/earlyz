"""ArtifactStore：产物/数据目录路径解析的唯一真相源（§20 混合点 #1 修复）。

历史教训（2026-08-14）：EARLYZ_DATA_DIR 曾由 agent_loop.py 与 server.py 各自解析，
一处传入 MSYS 风格 `/c/...` 路径时 Windows Python 将其解析为 `D:\\c\\...` 错位目录，
导致审计数据静默写入错误库。此后解析只此一处，禁止任何模块再读该环境变量。
"""

import os
from pathlib import Path

# 默认根 = 本包向上三级（api/host/artifacts.py → host/ → api/ → 仓库根 / 打包后 resources 根）。
# 与旧实现（api/agent_loop.py 的 __file__.parent.parent = 仓库根）语义一致。
DATA_DIR = Path(os.environ.get("EARLYZ_DATA_DIR", Path(__file__).resolve().parent.parent.parent))
UPLOADS = DATA_DIR / "uploads"
OUTPUT = DATA_DIR / "output"


def ensure_dirs() -> None:
    """确保产物/上传目录存在（幂等）。"""
    OUTPUT.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
