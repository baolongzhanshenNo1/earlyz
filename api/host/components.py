"""ComponentInventory：组件运行形态统一清单（§20 混合点 #4 修复，B2）。

原则（Harness plugin-inventory 借鉴）：
- 只读投影，探测幂等、惰性、带超时保护；
- 每项返回统一结构 {name, label, status, version, detail}；
- status ∈ {ok, missing, broken, unchecked}；
- 探测失败不抛异常（返回 broken + detail）。
"""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from .artifacts import OUTPUT, DATA_DIR

_PORT = 8765


def _compiled_engine_mode() -> bool:
    """Nuitka 编译产物模式判定（2026-08-27 打包迁移；2026-09-20 修复）。

    server 以 server.exe（standalone）运行或仓库存在编译产物目录时，
    托管 python/venv 组件已无意义——内置引擎即全部运行时。
    判定（2026-09-20 freeze_probe.exe 实测定案——前两版判定在真实 exe 里全挂：
      a) sys.frozen 是 PyInstaller 语义，Nuitka 不置位（frozen=None 实测）；
      b) sys.__compiled__ 不存在（__compiled__ 是编译期注入**模块级 globals**
         的标志，不在 sys 上）；sys.executable 在 Nuitka standalone 下是
         通用 runtime 名 python.exe（≠ server.exe），不能用；
      c) 原 marker parents[2] 从 earlyz/server/host/ 下算出双重 earlyz 路径
         永不存在
    → 正确判定（本文件即被编译模块，模块级 __compiled__ 直接可用）：
      1. globals() 含 __compiled__（Nuitka 编译期注入，官方判定方式）；
      2. sys.argv[0] 文件名 == server.exe（运行形态兜底强证）。
    """
    if "__compiled__" in globals():
        return True
    try:
        return Path(sys.argv[0]).name.lower() == "server.exe"
    except Exception:  # noqa: BLE001
        return False


def _run(cmd: list[str], timeout: float = 8.0) -> tuple[str, str]:
    """跑一个探测命令，返回 (stdout, stderr)，失败返回 ("", 错误信息)。"""
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return (p.stdout or "").strip(), (p.stderr or "").strip()
    except FileNotFoundError:
        return "", "not found"
    except subprocess.TimeoutExpired:
        return "", "timeout"
    except Exception as e:  # noqa: BLE001
        return "", str(e)


def probe_python() -> dict:
    """编译引擎模式：Python 运行时已内置 server.exe，不再是独立组件。"""
    if _compiled_engine_mode():
        return {"name": "python", "label": "排版引擎", "status": "ok",
                "version": "内置（编译版）",
                "detail": "排版服务以内置编译引擎运行，无需独立 Python"}
    exe = DATA_DIR / "python" / "python.exe"
    if not exe.is_file():
        exe = Path(os.environ.get("APPDATA", "")) / "EarlyZ" / "python" / "python.exe"
        # 2026-09-20 客户实锤：不卸载旧版直接装新版本 → C 盘残留
        # %APPDATA%\早睡 (EarlyZ)（改名后、英文化前的旧数据目录）。探测保留
        # 该兜底，避免旧组件在场却被误报 missing（Rust 侧迁移逻辑同步覆盖）。
        if not exe.is_file():
            exe = Path(os.environ.get("APPDATA", "")) / "早睡 (EarlyZ)" / "python" / "python.exe"
    if not exe.exists():
        return {"name": "python", "label": "Python 运行时", "status": "missing",
                "version": None, "detail": str(exe)}
    out, err = _run([str(exe), "--version"])
    if out:
        return {"name": "python", "label": "Python 运行时", "status": "ok",
                "version": out, "detail": str(exe)}
    return {"name": "python", "label": "Python 运行时", "status": "broken",
            "version": None, "detail": f"{exe}: {err or '启动失败'}"}


def probe_venv() -> dict:
    """编译引擎模式：依赖已随内置引擎分发，不再探测组件虚拟环境。"""
    if _compiled_engine_mode():
        return {"name": "venv", "label": "引擎依赖", "status": "ok",
                "version": "内置（编译版）",
                "detail": "排版依赖已随编译引擎内置"}
    root = DATA_DIR / "earlyz-venv"
    if not (root / "pyvenv.cfg").exists():
        root = Path(os.environ.get("APPDATA", "")) / "EarlyZ" / "earlyz-venv"
        if not (root / "pyvenv.cfg").exists():
            root = Path(os.environ.get("APPDATA", "")) / "早睡 (EarlyZ)" / "earlyz-venv"
    cfg = root / "pyvenv.cfg"
    py = root / "Scripts" / "python.exe"
    if not cfg.exists():
        return {"name": "venv", "label": "组件环境", "status": "missing",
                "version": None, "detail": str(root)}
    ver = None
    if py.exists():
        out, _ = _run([str(py), "--version"], timeout=15.0)
        ver = out or None
    return {"name": "venv", "label": "组件环境", "status": "ok",
            "version": ver, "detail": str(root)}


def find_libreoffice() -> Path | None:
    """定位 soffice 可执行文件：优先 .com（控制台入口），其次 .exe。

    与 server.py Handler._find_libreoffice 原实现语义一致（迁移后的唯一实现）。
    """
    candidates = [
        DATA_DIR / "libreoffice",
        Path(os.environ.get("APPDATA", "")) / "EarlyZ" / "libreoffice",
        Path("C:/Program Files/LibreOffice"),
        Path("C:/Program Files (x86)/LibreOffice"),
    ]
    for root in candidates:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath.replace(str(root), "").count(os.sep)
            if depth > 8:
                dirnames.clear()  # 停止深入
                continue
            if "soffice.com" in filenames:
                return Path(dirpath) / "soffice.com"
            if "soffice.exe" in filenames:
                return Path(dirpath) / "soffice.exe"
    return None


def probe_libreoffice() -> dict:
    """LibreOffice（.doc → .docx 转换组件）。"""
    try:
        soffice = find_libreoffice()
    except Exception as e:  # noqa: BLE001
        return {"name": "libreoffice", "label": "LibreOffice", "status": "broken",
                "version": None, "detail": f"探测失败: {e}"}
    if not soffice:
        return {"name": "libreoffice", "label": "LibreOffice", "status": "missing",
                "version": None, "detail": "未安装（.doc 旧格式转换不可用）"}
    out, _ = _run([str(soffice), "--version"], timeout=15.0)
    return {"name": "libreoffice", "label": "LibreOffice", "status": "ok",
            "version": out or None, "detail": str(soffice)}


def probe_word() -> dict:
    """Word COM 渲染可用性（earlyz.validation.renderers，自带 120s 缓存）。"""
    try:
        from earlyz.validation.renderers import word_render_available
        ok = bool(word_render_available())
    except Exception as e:  # noqa: BLE001
        return {"name": "word", "label": "Word 渲染验证", "status": "unchecked",
                "version": None, "detail": f"探测失败: {e}"}
    return {"name": "word", "label": "Word 渲染验证", "status": "ok" if ok else "missing",
            "version": "Word COM" if ok else None,
            "detail": "Word COM 可用" if ok else "未安装 Word 或 COM 不可用（验证降级为静态门禁）"}


def probe_port() -> dict:
    """本地服务端口 8765 占用情况。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        busy = s.connect_ex(("127.0.0.1", _PORT)) == 0
    if busy:
        return {"name": "port", "label": "本地服务端口", "status": "ok",
                "version": str(_PORT), "detail": f"127.0.0.1:{_PORT} 已被监听"}
    return {"name": "port", "label": "本地服务端口", "status": "unchecked",
            "version": str(_PORT), "detail": f"127.0.0.1:{_PORT} 当前无监听（服务未启动）"}


def probe_disk() -> dict:
    """产物盘剩余空间。"""
    try:
        total, used, free = shutil.disk_usage(OUTPUT)
        free_gb = free / (1024 ** 3)
        status = "ok" if free_gb >= 1.0 else "broken"
        return {"name": "disk", "label": "产物盘空间", "status": status,
                "version": f"{free_gb:.1f} GB 可用",
                "detail": str(OUTPUT)}
    except Exception as e:  # noqa: BLE001
        return {"name": "disk", "label": "产物盘空间", "status": "unchecked",
                "version": None, "detail": f"探测失败: {e}"}


def inventory() -> list[dict]:
    """全量组件清单（惰性逐项探测，单项失败不影响整体）。"""
    return [
        probe_python(),
        probe_venv(),
        probe_libreoffice(),
        probe_word(),
        probe_port(),
        probe_disk(),
    ]
