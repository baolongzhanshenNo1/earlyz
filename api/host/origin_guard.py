"""本地引擎（127.0.0.1）请求来源闸门。

威胁：用户电脑上任何网页都能向 127.0.0.1:8765 发请求（CSRF / DNS rebinding），
借本地引擎读文件、改 LLM 配置、外发用户自己的 API KEY。

规则（浏览器侧行为依据 Fetch 标准：跨源 CORS 请求必带 Origin；
Fetch Metadata 的 Sec-Fetch-Site 由浏览器写入、网页无法伪造）：
1. Host 必须是 127.0.0.1:<端口> 或 localhost:<端口>（挡 DNS rebinding）。
2. 带 Origin 的请求：Origin 必须在白名单（桌面壳 webview + 开发态 vite）。
3. 不带 Origin：Sec-Fetch-Site 缺省/none/same-origin 放行（非浏览器客户端、
   系统浏览器直接打开下载链接）；跨站且无 Origin 的只放行两类只读 GET：
   a) 页面预览图 /api/render-page/<缓存键>/<页>（<img> 不带 Origin；缓存键由文件内容
      哈希得出，外部猜不到）；
   b) 顶层导航下载 /api/download/（Sec-Fetch-Mode=navigate：文件落到用户磁盘，
      发起页读不到内容；开发态浏览器回退 window.open 即走这条）。
4. 不再回 Access-Control-Allow-Origin: *，只回显白名单 Origin → 外部网页读不到任何响应。
"""
from __future__ import annotations

import os

# Tauri 2 Windows 默认 http://tauri.localhost；开发态 vite = tauri.conf.json devUrl
_DEFAULT_ORIGINS = (
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
    "http://127.0.0.1:1421",
    "http://localhost:1421",
)

# 本地引擎单次请求体上限：LaTeX 工程 zip 上限 512 MB（earlyz/latex/project.py）+ multipart 余量
MAX_BODY_BYTES = 768 * 1024 * 1024


def allowed_origins() -> frozenset[str]:
    extra = os.environ.get("EARLYZ_ALLOWED_ORIGINS", "")
    items = [o.strip().rstrip("/") for o in extra.split(",") if o.strip()]
    return frozenset(_DEFAULT_ORIGINS) | frozenset(items)


def origin_allowed(origin: str | None) -> bool:
    return bool(origin) and origin.rstrip("/") in allowed_origins()


def reject_reason(method: str, path: str, headers, port: int) -> str | None:
    """返回拒绝原因；None = 放行。headers 需支持 .get(name)（大小写不敏感）。"""
    host = (headers.get("Host") or "").strip().lower()
    if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
        return "host"
    origin = headers.get("Origin")
    if origin:
        return None if origin_allowed(origin) else "origin"
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site in ("", "none", "same-origin"):
        return None
    if method == "GET" and path.startswith("/api/render-page/"):
        return None
    if (method == "GET" and path.startswith("/api/download/")
            and (headers.get("Sec-Fetch-Mode") or "").strip().lower() == "navigate"):
        return None
    return "cross-site"


def parse_content_length(raw: str | None) -> int | None:
    """Content-Length → 字节数；非法/负数/超上限返回 None。"""
    try:
        n = int((raw or "0").strip())
    except ValueError:
        return None
    if n < 0 or n > MAX_BODY_BYTES:
        return None
    return n
