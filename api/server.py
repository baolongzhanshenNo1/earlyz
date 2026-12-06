"""早睡 (EarlyZ) HTTP 服务 — 支持 multipart 文件上传与工具调用。"""
import json, sys, os, socket, time, subprocess, shutil, uuid, re, threading, logging, base64, hmac
import ssl
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from email.parser import BytesParser
from email.policy import default as email_default_policy
from io import BytesIO

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # api/ 目录：config_store/providers/llm_client/agent_loop

from earlyz.tools import get_tool, list_tools
import config_store
import providers as llm_providers
from agent_identity import IDENTITY_PROMPT
from llm_client import get_client, get_client_for_mode, LLMNotConfiguredError
from lifecycle_auth import LifecycleChallengeStore
from parent_watchdog import start_parent_watchdog
from auth_sig import verify_flat as _verify_auth_sig, strip_sig as _strip_auth_sig
from auth_telemetry import report_auth_event as _report_auth_event
from secure_http import urlopen_verified as _urlopen_verified

# 产物路径唯一真相源（§20 混合点 #1 修复）：禁止再读 EARLYZ_DATA_DIR。
from host.artifacts import DATA_DIR, UPLOADS, OUTPUT, ensure_dirs  # noqa: E402
from host.origin_guard import origin_allowed, parse_content_length, reject_reason  # noqa: E402
ensure_dirs()

AUTH_BASE = os.environ.get("EARLYZ_AUTH_BASE", "https://baolongzhanshen.cn").rstrip("/")  # earlyz.cn 未迁移禁指向(2026-08-29)
AUTH_TIMEOUT = float(os.environ.get("EARLYZ_AUTH_TIMEOUT", "10"))
LIFECYCLE_CHALLENGES = LifecycleChallengeStore()

# 2026-12-05 EZI-0080：本机 API token（Tauri 壳每会话随机生成、经 env 注入）。
# 本地排版/模型配置/模板管理不再依赖官方账号；token 只证明「请求来自本机官方进程树」，
# 不授予任何云端能力。空值 = 未启用（旧壳 / 浏览器 dev / CLI 直跑），退回只认登录。
LOCAL_API_TOKEN = os.environ.get("EARLYZ_LOCAL_TOKEN", "").strip()



def _membership_is_active(expires_at: str | None) -> bool:
    """thin wrapper → api.host.runtime（§20 混合点 #3）。"""
    from host.runtime import membership_is_active
    return membership_is_active(expires_at)


def parse_multipart(headers: dict, raw: bytes) -> dict[str, bytes | str | dict]:
    """解析 multipart/form-data，返回 {字段名: 值/bytes}。文件字段的值是 bytes。"""
    content_type = headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        return {}
    boundary = None
    for part in content_type.split(";"):
        part = part.strip()
        if part.startswith("boundary="):
            boundary = part.split("=", 1)[1].strip('"')
            break
    if not boundary:
        return {}
    # 用 email 解析 multipart
    full_msg = b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + raw
    msg = BytesParser(policy=email_default_policy).parsebytes(full_msg)
    result: dict[str, bytes | str | dict] = {}
    for part in msg.iter_parts():
        # get_content_disposition() 只返回 type（如 "form-data"），不含参数
        # 用 get_content_disposition() 检查类型，用 get_params() 取参数
        if part.get_content_disposition() != "form-data":
            continue
        params = part.get_params(header="Content-Disposition") or []
        name = None
        filename = None
        for k, v in params:
            if k == "name":
                name = v
            elif k == "filename":
                filename = v
        if not name:
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            payload = part.get_payload()
        # 同名多文件字段（batch 场景 files[]）→ 累积为 list，向后兼容单文件
        if name in result:
            existing = result[name]
            if isinstance(existing, list):
                existing.append(payload)
            else:
                result[name] = [existing, payload]
            fn_key = name + "__filename"
            if filename:
                if fn_key in result and isinstance(result[fn_key], list):
                    result[fn_key].append(filename)
                elif fn_key in result:
                    result[fn_key] = [result[fn_key], filename]
                else:
                    result[fn_key] = filename
        elif isinstance(payload, str):
            result[name] = payload
        else:
            result[name] = payload
            if filename:
                result[name + "__filename"] = filename
    return result


# ── Auth 离线宽限（2026-11-09）──────────────────────────────────────────
# 背景：_verify_token 每次都向 Auth 服务器 /api/auth/me 校验。用户线路到香港
# 抖动时，每个本地端点都返回 401「请先登录」——界面表现为“掉登录/没配 Key/
# 模型列表空”，实测 21:39 那条「尚未配置 LLM API Key」就是这么来的。
# 处理：验证成功时缓存 {token 摘要, user, 时间}；遇到**网络类**失败（连不上/
# 超时/5xx）且缓存不超过 7 天时沿用上次身份，离线仍可本地排版；只要 Auth
# 明确回了 401/403（令牌真失效）就立刻删缓存，不放宽。
AUTH_GRACE_DAYS = 7


def _auth_cache_path():
    return config_store.CONFIG_DIR / "auth_cache.json"


def _token_digest(token: str) -> str:
    import hashlib

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _read_auth_cache(token: str):
    """返回缓存里的 user（令牌一致且未超宽限期），否则 None。"""
    try:
        p = _auth_cache_path()
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("token_sha256") != _token_digest(token):
            return None
        age = time.time() - float(data.get("verified_at") or 0)
        if age > AUTH_GRACE_DAYS * 86400:
            return None
        user = data.get("user") or None
        if not isinstance(user, dict) or not user.get("id"):
            return None
        return user
    except Exception:
        return None


def _write_auth_cache(token: str, user: dict) -> None:
    try:
        p = _auth_cache_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(
                {"token_sha256": _token_digest(token), "verified_at": time.time(), "user": user},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass


def _clear_auth_cache() -> None:
    try:
        _auth_cache_path().unlink(missing_ok=True)
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):
    def _cors_headers(self):
        """CORS 只回显白名单来源（桌面壳 webview / 开发态 vite），不再 *。"""
        origin = self.headers.get("Origin")
        if origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _reject_foreign(self) -> bool:
        """来源闸门（host/origin_guard.py）：外部网页/DNS rebinding 一律 403。"""
        from urllib.parse import urlsplit
        reason = reject_reason(self.command, urlsplit(self.path).path, self.headers,
                               self.server.server_address[1])
        if reason is None:
            return False
        logging.warning("rejected %s %s (%s) origin=%r host=%r", self.command,
                        self.path[:80], reason, self.headers.get("Origin"),
                        self.headers.get("Host"))
        body = json.dumps({"error": "forbidden"}).encode()
        self.send_response(403)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def _json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode())

    def _sse_start(self):
        """开启 SSE 流式响应头。用 fetch+ReadableStream 消费（非 EventSource），
        故流完后主动关连接（见 _handle_agent_stream 末尾 close_connection=True）。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self._cors_headers()
        self.send_header("X-Accel-Buffering", "no")  # 禁用中间层缓冲
        self.end_headers()

    def _sse_send(self, event: dict):
        """发一个 SSE data 事件并 flush（逐块推送）。"""
        try:
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            raise

    # ── Auth 验证 ────────────────────────────────────────────
    def _verify_token(self) -> dict | None:
        """从 Authorization header 提取 Bearer token，调 Auth 服务器验证。
        成功返回 user dict {id, email, status, membership_expires_at, plan}，失败返回 None。

        plan 从 JWT payload 解码（base64url，不解签）——/api/auth/me 有序列化过滤问题
        拿不到 plan，但引擎选择（cloud/byok）必须知道会员类型。
        """
        auth_header = self.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return None
        token = auth_header[7:]
        # 网络类瞬断重试 3 次（T 机器→香港链路不稳，避免误判"未登录"）
        from llm_client import _is_cloud_retryable
        import time as _t
        user = None
        transient = False   # True = 认证服务器够不着（网络/5xx），不是令牌失效
        denied = False      # True = 认证服务器明确拒绝（401/403）
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    f"{AUTH_BASE}/api/auth/me",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with _urlopen_verified(req, timeout=AUTH_TIMEOUT) as resp:
                    user = json.loads(resp.read())
                # P0（2026-10-09）：响应必须带有效 Ed25519 签名（假服务器/重定向攻击在此被拒）
                _sig_ok, _sig_why = _verify_auth_sig(user)
                if not _sig_ok:
                    logging.warning("auth/me 响应签名校验失败（%s）——拒绝该凭证", _sig_why)
                    _report_auth_event("auth_me_sig_fail", _sig_why, token)
                    user = None
                    denied = True
                    break
                user = _strip_auth_sig(user)
                break
            except urllib.error.HTTPError as e:
                # 认证服务器在，但说这个令牌不行 → 真失效，不放宽
                if e.code in (401, 403):
                    user = None
                    denied = True
                    break
                if attempt < 2 and _is_cloud_retryable(e):
                    _t.sleep(2 ** attempt + 1)
                    continue
                user = None
                transient = True
                break
            except Exception as e:
                if "官方域名必须 https" in str(e):
                    _report_auth_event("auth_tls_downgrade", str(e)[:180], token)
                if attempt < 2 and _is_cloud_retryable(e):
                    _t.sleep(2 ** attempt + 1)
                    continue
                user = None
                transient = True
                break

        if denied:
            _clear_auth_cache()
        elif user:
            _write_auth_cache(token, user)
        elif transient:
            # 2026-11-09：够不着认证服务器 ≠ 未登录。用上次成功验证的身份兜底，
            # 否则每个本地端点都 401「请先登录」，界面表现为掉登录/没配 Key。
            cached = _read_auth_cache(token)
            if cached:
                exp = cached.get("membership_expires_at")
                if not exp or _membership_is_active(exp):
                    logging.warning("auth/me 不可达，沿用 %s 的本地缓存身份（宽限 %d 天）",
                                    cached.get("email", "?"), AUTH_GRACE_DAYS)
                    user = cached
                else:
                    _clear_auth_cache()
        if not user:
            return None
        # JWT payload：base64url → json（仅解码读取，不验签）。只在 /api/auth/me
        # 没给 plan 时兜底——claim 是签发时刻的快照，激活卡之前签发的旧令牌没有
        # 它，用旧值会误判引擎（2026-10-12 事故）。
        try:
            payload_b64 = token.split(".")[1]
            padding = "=" * (-len(payload_b64) % 4)
            payload = json.loads(
                base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
            )
            if payload.get("plan") and not user.get("plan"):
                user["plan"] = payload["plan"]
        except Exception:
            pass
        return user

    def _local_token_ok(self) -> bool:
        """本机 token 校验：证明请求来自本机官方进程树（Tauri 壳每会话注入的随机值）。

        常数时间比较；token 不落盘、不进日志、不授予任何云端能力。未配置 → 恒 False。
        """
        if not LOCAL_API_TOKEN:
            return False
        got = (self.headers.get("X-Local-Token") or "").strip()
        return bool(got) and hmac.compare_digest(got, LOCAL_API_TOKEN)

    def _check_access(self) -> tuple:
        """本地端点闸门：本机 token 或登录态任一放行。

        2026-12-05（EZI-0080）：本地排版能力不再依赖官方账号。
        2026-12-05（EZI-0079）：这里**不消耗免费次数**——免费次数是云端 token 的试用
        漏斗，由 auth 任务账本在 plan=free 时判定（llm_tasks.start）。
        token-only 请求的 `_access_user` 为 None，引擎模式解析落到 local
        （resolve_engine_mode 的 auto→local）。
        """
        if self._local_token_ok():
            self._access_user = None
            return True, ""
        user = self._verify_token()
        self._access_user = user
        if not user:
            return False, "请先登录"
        return True, ""

    def _check_agent_access(self) -> tuple:
        """Agent/扫描闸门：同 _check_access；云端额度与并发由 auth 账本按 plan 判定。"""
        return self._check_access()

    def _deny_unless_authorized(self) -> bool:
        """本地敏感端点闸门：本机 token 或登录态任一即可。

        背景（2026-10-13）：Windows 回环 TCP 全机可达——同机其他用户/低权进程可直连
        127.0.0.1:8765，读配置/写模板/聊 LLM/任务事件流会构成跨用户攻击面。
        2026-12-05 起 Tauri 壳每会话生成随机 token 经 env 注入引擎、经 IPC 交给 webview，
        前端随请求带 X-Local-Token；没带 token 的调用方仍需登录。
        拒绝时返回与 /api/format 同形的 401；返回 True = 已拒绝（调用方直接 return）。
        """
        allowed, reason = self._check_access()
        if not allowed:
            self._json({"error": reason, "need_login": True}, 401)
            return True
        return False

    @staticmethod
    def _llm_task_request(path: str, auth_token: str, body: dict) -> dict:
        """调 Auth 任务账本接口。网络类瞬断自动重试 3 次（退避）——T 机器→香港链路不稳。"""
        from llm_client import _is_cloud_retryable
        import time as _t
        last_err = None
        for attempt in range(3):
            req = urllib.request.Request(
                f"{AUTH_BASE}/api/llm-tasks/{path}",
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {auth_token}",
                    "Content-Type": "application/json",
                },
            )
            try:
                with _urlopen_verified(req, timeout=AUTH_TIMEOUT) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                try:
                    detail = json.loads(detail).get("detail", detail)
                except json.JSONDecodeError:
                    pass
                raise RuntimeError(str(detail)) from exc
            except Exception as e:
                last_err = e
                if attempt < 2 and _is_cloud_retryable(e):
                    _t.sleep(2 ** attempt + 1)  # 2, 3 秒
                    continue
                raise
        raise last_err  # type: ignore[misc]（不可达）

    def _start_llm_task(self, auth_token: str, task_id: str, device_fp: str) -> dict:
        return self._llm_task_request(
            "start", auth_token, {"task_id": task_id, "device_fp": device_fp}
        )

    def _finish_llm_task(self, auth_token: str, task_id: str, success: bool) -> dict:
        try:
            return self._llm_task_request(
                "finish", auth_token, {"task_id": task_id, "success": success}
            )
        except Exception as e:
            # 账本无此任务（start 未成功 / 任务已被收尾）= 幂等已关闭，不是瞬断：
            # 不许走退避重试（2026-10-12 实测：404「任务不存在」被当网络异常，
            # 5 次重试刷了 4 分钟日志，且永远不会成功）。其余异常照旧后台补重试。
            _msg = str(e)
            if "任务不存在" in _msg or "Not Found" in _msg:
                return {"task_id": task_id, "status": "not_found", "idempotent": True}
            threading.Thread(
                target=self._retry_llm_task_finish,
                args=(auth_token, task_id, success),
                daemon=True,
                name=f"llm-finish-{task_id[:8]}",
            ).start()
            raise

    def _retry_llm_task_finish(self, auth_token: str, task_id: str, success: bool) -> None:
        """同步 finish 耗尽后后台补偿；Auth finish 幂等，重复到达安全。"""
        last_err = None
        for delay in (5, 15, 30, 60, 120):
            time.sleep(delay)
            try:
                self._llm_task_request(
                    "finish", auth_token, {"task_id": task_id, "success": success}
                )
                logging.info("LLM task background finish recovered: %s", task_id)
                return
            except Exception as exc:
                last_err = exc
        logging.error("LLM task background finish exhausted: %s: %s", task_id, last_err)

    def do_OPTIONS(self):
        if self._reject_foreign():
            return
        self.send_response(200)
        self._cors_headers()
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Local-Token, X-Device-FP, X-Engine-Mode, X-Task-ID, X-Conv-ID, X-Spec-Pack, X-EarlyZ-Lifecycle-Challenge, X-EarlyZ-Lifecycle-Proof")
        self.end_headers()

    def do_GET(self):
        from urllib.parse import parse_qs, urlsplit

        parsed = urlsplit(self.path)
        if self._reject_foreign():
            return
        if parsed.path == "/api/lifecycle":
            token = os.environ.get("EARLYZ_LIFECYCLE_TOKEN", "")
            purpose = parse_qs(parsed.query).get("purpose", [""])[0]
            if not token or purpose not in {"health", "shutdown"}:
                self._json({"error": "invalid lifecycle purpose"}, 400)
                return
            if purpose == "shutdown":
                request_challenge = self.headers.get(
                    "X-EarlyZ-Lifecycle-Request-Challenge", ""
                )
                request_proof = self.headers.get(
                    "X-EarlyZ-Lifecycle-Request-Proof", ""
                )
                issued = LIFECYCLE_CHALLENGES.issue(
                    token, request_challenge, request_proof
                )
                if issued is None:
                    self._json({"error": "forbidden"}, 403)
                    return
            else:
                issued = LIFECYCLE_CHALLENGES.attest(token)
            self._json({"status": "ok", "pid": os.getpid(), **issued})

        elif self.path == "/api/health":
            tools = [{"name": t.tool_name, "desc": t.description} for t in list_tools()]
            self._json({"status": "ok", "tools": len(tools), "available": tools})

        elif parsed.path == "/api/tasks/state":
            # 任务状态回放（2026-11-06 P1）：断线重连后取权威状态与结果指针。
            # 只读，需登录态；task_id 不存在 → state=None（不猜、不编默认值）。
            if self._deny_unless_authorized():
                return
            from urllib.parse import parse_qs as _pq
            task_id = (_pq(parsed.query).get("task_id") or [""])[0].strip()
            if not task_id:
                self._json({"success": False, "error": "缺少 task_id"}, 400)
                return
            try:
                from host import tasks as _tasks_state
                row = _tasks_state.get(task_id)
            except Exception as e:  # noqa: BLE001
                self._json({"success": False, "error": str(e)}, 500)
                return
            if row is None:
                self._json({"success": True, "state": None, "task_id": task_id})
                return
            self._json({"success": True, **row})

        elif self.path == "/api/tools":
            self._json([{"name": t.tool_name, "description": t.description} for t in list_tools()])

        elif self.path == "/api/scan-form/models":
            # OCR 模型就绪状态（前端上传图片时检查，未就绪触发下载）
            from scan_form import models_ready, missing_models
            self._json({"ready": models_ready(), "missing": missing_models()})

        elif self.path == "/api/llm-config":
            if self._deny_unless_authorized():
                return
            # 密文损坏必须返回明确 JSON 错误，不能让请求断连接或回退明文。
            try:
                self._json(config_store.public_config())
            except Exception:
                self._json({"error": "无法读取模型密钥，已保留原记录。请在设置页重新保存密钥。"}, 500)

        elif self.path.startswith("/api/task-events"):
            if self._deny_unless_authorized():
                return
            # ADR-020：任务事件流重放（轨迹 Tab / 统计投影——可重建）
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            task_id = (qs.get("task_id") or [""])[0]
            try:
                limit = int((qs.get("limit") or ["500"])[0])
            except ValueError:
                limit = 500
            from host.audit import query_task_events
            self._json({"events": query_task_events(task_id, limit=limit)})

        elif self.path == "/api/llm-providers":
            # 预置厂商列表，供设置页下拉自动填 base_url/model
            # 附带 «跟随 cc-switch» 两个槽位的可用状态（M7；不含任何 Key）
            try:
                import follow_cc
                follow_state = follow_cc.slot_state()
            except Exception as e:  # noqa: BLE001 — 状态获取失败不拖垮预置列表
                follow_state = {"installed": False, "path": "", "slots": {}, "error": str(e)}
            self._json({"providers": llm_providers.public_providers(),
                        "default": llm_providers.DEFAULT_PROVIDER_ID,
                        "follow_cc": follow_state})

        elif self.path == "/api/llm-import-scan":
            if self._deny_unless_authorized():
                return
            # M5b：本机既有配置导入——只读扫描（候选列表绝不含明文 Key）
            try:
                import import_cc
                self._json(import_cc.scan())
            except Exception as e:  # noqa: BLE001
                self._json({"ok": False, "error": str(e), "sources": [], "candidates": []}, 500)

        elif self.path == "/api/llm-config-export":
            if self._deny_unless_authorized():
                return
            # M6：导出「不含 Key」的模型配置（用户自查/备份用；Key 密文不随行）
            try:
                out = config_store.export_public_config(Path(DATA_DIR) / "exports")
                self._json({"ok": True, "path": str(out)})
            except Exception as e:  # noqa: BLE001
                self._json({"ok": False, "error": str(e)}, 500)

        elif self.path == "/api/llm-models":
            if self._deny_unless_authorized():
                return
            # 拉取厂商/中转站的模型列表（OpenAI 兼容 /v1/models；Anthropic 原生无此端点 → 返回提示）
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) or {}
            except Exception:
                body = {}
            try:
                from llm_client import fetch_models_for
                result = fetch_models_for(body)
                self._json(result)
            except Exception as e:
                self._json({"ok": False, "error": str(e)})

        elif self.path.startswith("/api/download/"):
            # 统一走 _handle_download（含 diagnose-latest 别名，2026-08-23）
            self._handle_download()
        elif self.path.startswith("/api/product-variants/"):
            # 产物格式探测（2026-10-08：产物页下载格式选择——Word/PDF/打包）
            self._handle_product_variants()
        elif self.path.startswith("/api/download-package/"):
            # 打包下载：同一产物 Word + PDF → zip（2026-10-08）
            self._handle_download_package()
        elif parsed.path == "/api/render-pages":
            # 页面预览渲染（2026-09-23 轨迹→预览改版）：Word bulk 优先（一次导出
            # 全册 PDF→PDFium），无 Word 回退 officecli，禁 LibreOffice（双栏失真）；
            # 缓存按源文件 sha1 复用
            from urllib.parse import parse_qs as _pq
            doc = (_pq(parsed.query).get("doc") or [""])[0]
            if doc and ("/" not in doc and "\\" not in doc):
                # 文件名解析（2026-09-23 建立；2026-10-07 扩展）→ 见 _resolve_render_doc
                doc_path = Handler._resolve_render_doc(doc)
            else:
                # 完整路径只认本应用数据目录内的文件（uploads/output 等，预览「改前/改后」
                # 指针都在这里）；任意盘符路径一律拒绝（安全审查 H2：防读本机任意 Word 文档）
                doc_path = Path(doc) if doc else None
                if doc_path is not None:
                    try:
                        doc_path.resolve().relative_to(DATA_DIR.resolve())
                    except (ValueError, OSError):
                        doc_path = None
            if (not doc_path or not doc_path.is_file()
                    or doc_path.suffix.lower() not in (".docx", ".doc", ".pdf")):
                # .pdf 为导出 PDF 产物（2026-10-08：预览支持 PDF 直出图）
                self._json({"success": False, "error": "文档不存在或格式不支持"}, 400)
                return
            try:
                self._wait_readable(doc_path)
            except PermissionError:
                self._json({"success": False,
                            "error": "文件正被占用（可能刚排版完成或已被 Word 打开），请稍后重试"}, 409)
                return
            try:
                from earlyz.validation.preview import render_pages_cached
                r = render_pages_cached(str(doc_path))
                self._json({
                    "success": True,
                    "page_count": r["page_count"],
                    "renderer": r["renderer"],
                    "pages": [f"/api/render-page/{r['cache_key']}/{i}"
                              for i in range(1, r["page_count"] + 1)],
                })
            except Exception as e:  # noqa: BLE001 — 渲染失败回 JSON 错误
                self._json({"success": False, "error": str(e)})
        elif parsed.path.startswith("/api/render-page/"):
            # 页面图静态服务：<16hex>/<n> → preview_cache/<key>/page_<n>.png
            m = re.match(r"^([0-9a-f]{16})/(\d+)$",
                         parsed.path[len("/api/render-page/"):])
            if not m:
                self._json({"error": "not found"}, 404)
                return
            from earlyz.validation.preview import _default_cache_root
            img = _default_cache_root() / m.group(1) / f"page_{int(m.group(2))}.png"
            if not img.is_file():
                self._json({"error": "not found"}, 404)
                return
            data = img.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/templates":
            from pipeline.template_loader import list_templates
            from earlyz.spec.packs import list_user_packs
            from dataclasses import asdict
            # 内置规范包已下架（2026-09-21 用户拍板：内置模板规则太泛，
            # 实测等于没排）：packs 段恒空，前端不再展示内置模板入口；
            # 用户上传模板与「我的模板」（user packs）不受影响。
            self._json({
                "templates": list_templates(),
                "packs": [],
                "user_packs": [asdict(p) for p in list_user_packs()],
            })
        elif self.path.startswith("/api/templates/rules/"):
            # §19.5 P1 模板详情页：规则清单（人话+溯源）+ 用户层覆盖数
            from urllib.parse import unquote
            from earlyz.spec.describe import describe_pack_rules
            pack_id = unquote(self.path.rsplit("/", 1)[1])
            self._json(describe_pack_rules(pack_id))
        elif self.path == "/api/components":
            # 组件运行形态统一清单（§20 混合点 #4 / B2）：Splash 与设置页共用
            from host.components import inventory
            self._json({"components": inventory()})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        # Authenticate lifecycle shutdown before reading any request body. The
        # secret itself never crosses HTTP; callers prove possession with HMAC.
        if self._reject_foreign():
            return
        _cl = parse_content_length(self.headers.get("Content-Length"))
        if _cl is None:
            self._json({"error": "请求体过大或长度非法"}, 413)
            return
        if self.path == "/api/llm-models":
            if self._deny_unless_authorized():
                return
            # 拉取厂商/中转站的模型列表（前端输入框模型选择 + 设置页共用；POST）
            # 云端引擎（带 Bearer token）→ 转发 auth server /api/llm-models（代理模型列表）
            # 2026-08-29 修复：raw 须在本块内先读（原引用了下方才定义的变量 → body 恒空）
            raw = self.rfile.read(_cl) if _cl > 0 else b"{}"
            auth_header = self.headers.get("Authorization", "")
            token = auth_header[7:] if auth_header.startswith("Bearer ") else ""
            # 云端列表：会员且引擎模式 = cloud → 转发 auth server 模型列表；
            # 本地引擎/未登录 → 拉本地 /v1/models。引擎判定单一真相源 = _effective_engine_mode()。
            if token:
                try:
                    ok, _ = self._check_agent_access()
                except Exception:
                    ok = False
                try:
                    if ok and self._effective_engine_mode() == "cloud":
                        import urllib.request
                        req = urllib.request.Request(
                            f"{AUTH_BASE}/api/llm-models",
                            headers={"Authorization": f"Bearer {token}"},
                        )
                        with _urlopen_verified(req, timeout=10) as resp:
                            data = json.loads(resp.read().decode("utf-8", errors="replace"))
                        if data.get("ok") and data.get("models"):
                            self._json({"ok": True, "models": data["models"], "count": len(data["models"])})
                            return
                except Exception:
                    pass  # 云端列表失败 → 回退本地列表
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) or {}
            except Exception:
                body = {}
            pid = str(body.get("profile_id") or "").strip()
            slot_req = str(body.get("follow_slot") or "").strip()
            if slot_req and not pid and not body.get("base_url"):
                # M7：未保存的跟随草稿拉模型（Anthropic 槽会自动改试该供应商的 OpenAI 兼容端点）
                draft = self._follow_draft(slot_req)
                if draft.get("error"):
                    self._json({"ok": False, "error": draft["error"]})
                    return
                body = {**body,
                        "provider": draft["provider"], "base_url": draft["base_url"],
                        "api_key": draft["api_key"], "api_mode": draft["api_mode"]}
            elif pid and not body.get("base_url"):
                # v2：按已存供应商拉模型（含 Key 归属校验 / 无 Key 端点占位）
                draft = self._profile_draft(pid)
                if draft.get("error"):
                    self._json({"ok": False, "error": draft["error"]})
                    return
                body = {**body,
                        "provider": draft["provider"], "base_url": draft["base_url"],
                        "api_key": draft["api_key"], "api_mode": draft["api_mode"]}
            try:
                from llm_client import fetch_models_for
                result = fetch_models_for(body)
                self._json(result)
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return  # 2026-08-29 修复：原漏 return → 落到 404 兜底，同连接双响应（前端 JSON position 34 报错）
        elif self.path == "/api/shutdown":
            token = os.environ.get("EARLYZ_LIFECYCLE_TOKEN", "")
            challenge = self.headers.get("X-EarlyZ-Lifecycle-Challenge", "")
            provided = self.headers.get("X-EarlyZ-Lifecycle-Proof", "")
            if not token or not re.fullmatch(r"[0-9a-f]{64}", challenge):
                self._json({"error": "forbidden"}, 403)
                return
            if not LIFECYCLE_CHALLENGES.consume(token, challenge, provided):
                self._json({"error": "forbidden"}, 403)
                return
            self._json({"status": "shutting_down"})
            threading.Thread(
                target=lambda: (time.sleep(0.05), os._exit(0)),
                name="earlyz-shutdown",
                daemon=True,
            ).start()
            return

        content_len = _cl
        raw = self.rfile.read(content_len) if content_len > 0 else b"{}"
        content_type = self.headers.get("Content-Type", "")

        if self.path == "/api/tasks/cancel":
            if self._deny_unless_authorized():
                return
            # 用户主动中断（停止按钮 abort SSE）：立即 finish 当前任务——
            # 服务器端锁立即释放，不等 compile 完成后 finally 兜底。
            try:
                body = json.loads(raw.decode("utf-8", errors="replace"))
                task_id = str(body.get("task_id") or self.headers.get("X-Task-ID") or "")
                auth_token = self.headers.get("Authorization", "")
                if auth_token.startswith("Bearer "):
                    auth_token = auth_token[7:]
                killed = 0
                if task_id:
                    # 2026-11-06：真取消——先杀 job 进程树，再释放 LLM 锁。
                    # 反序会让新任务抢进同一文档（Word COM 串行会被打破）。
                    try:
                        from host import jobs as _jobs
                        from host import tasks as _tasks
                        killed = _jobs.cancel_task(task_id, "用户取消")
                        _tasks.transition(task_id, _tasks.STATE_CANCELLED,
                                          reason="用户取消")
                    except Exception:  # noqa: BLE001 — 取消失败不能挡住解锁
                        pass
                if task_id and auth_token:
                    self._finish_llm_task(auth_token, task_id, False)
                self._json({"success": True, "cancelled": bool(task_id),
                            "jobs": killed})
            except Exception as e:
                self._json({"success": False, "error": str(e)}, 500)
            return

        if self.path == "/api/chat":
            if self._deny_unless_authorized():
                return
            body = json.loads(raw.decode("utf-8", errors="replace"))
            messages = body.get("messages", [])
            result = self._chat(messages)
            self._json(result)

        elif self.path == "/api/templates/save":
            if self._deny_unless_authorized():
                return
            fields = parse_multipart(dict(self.headers), raw)
            data = fields.get("spec")
            filename = fields.get("spec__filename", "template.docx")
            if isinstance(filename, bytes):
                filename = filename.decode("utf-8", errors="replace")
            filename = Path(str(filename)).name
            if not isinstance(data, (bytes, bytearray)) or not data:
                self._json({"success": False, "error": "未收到模板文件"}, 400)
                return
            if Path(filename).suffix.lower() == ".doc":
                # 旧版 .doc 模板（2026-10-17 期刊模板实测）：转成 .docx 再资产化，
                # 否则「我的模板」里躺着引擎读不了的 .doc，编译才炸 BadZipFile。
                _tmp = UPLOADS / f"tplconv_{uuid.uuid4().hex[:8]}_{filename}"
                try:
                    _tmp.write_bytes(bytes(data))
                except OSError as e:
                    self._json({"success": False, "error": f"模板暂存失败：{e}"}, 500)
                    return
                _conv, _err = self._convert_doc_to_docx(_tmp)
                if _err:
                    _tmp.unlink(missing_ok=True)
                    self._json({"success": False, "error": _err}, 400)
                    return
                try:
                    data = _conv.read_bytes()
                    filename = _conv.name
                finally:
                    _tmp.unlink(missing_ok=True)
                    if _conv is not None:
                        _conv.unlink(missing_ok=True)
            if Path(filename).suffix.lower() != ".docx":
                self._json({"success": False,
                            "error": "模板文件必须是 Word 文档（.docx；旧版 .doc 会自动转换）"}, 400)
                return
            try:
                import zipfile
                with zipfile.ZipFile(BytesIO(bytes(data))) as z:
                    if "word/document.xml" not in z.namelist():
                        raise ValueError("缺少 Word 文档主体")
            except (zipfile.BadZipFile, ValueError) as e:
                self._json({"success": False, "error": f"模板文件无效：{e}"}, 400)
                return
            from earlyz.spec.packs import save_user_pack
            pack = save_user_pack(bytes(data), filename)
            if not pack:
                self._json({"success": False, "error": "模板保存失败"}, 500)
                return
            self._json({"success": True, "created": bool(pack.get("created")), "pack": pack})

        elif self.path.startswith("/api/templates/delete/"):
            if self._deny_unless_authorized():
                return
            # 删除用户模板（C3；system 模板拒绝删除——ADR-017）。改为 POST：
            # 改状态的操作不走 GET（安全审查 M1，防 <img src> 一类跨站触发）
            from earlyz.spec.packs import delete_user_pack
            from urllib.parse import unquote
            pack_id = unquote(self.path.rsplit("/", 1)[1])
            ok = delete_user_pack(pack_id)
            self._json({"success": ok, "deleted": pack_id if ok else None})

        elif self.path == "/api/reports/detect":
            # 检测报告识别（2026-10-07 事故）：拖拽/上传时给文件归位（报告 ≠ 模板）。
            # 仅识别：临时落盘后即删，不写 uploads、不入 packs_user（报告不是模板资产）。
            fields = parse_multipart(dict(self.headers), raw)
            data = fields.get("file")
            if not isinstance(data, (bytes, bytearray)) or not data:
                self._json({"ok": False, "is_report": False, "error": "未收到文件"}, 400)
                return
            import tempfile
            tmp = None
            try:
                raw_name = fields.get("file__filename", "f.docx")
                if isinstance(raw_name, bytes):
                    raw_name = raw_name.decode("utf-8", errors="replace")
                suffix = Path(str(raw_name)).suffix or ".docx"
                fd, tmp = tempfile.mkstemp(suffix=suffix)
                os.close(fd)
                Path(tmp).write_bytes(bytes(data))
                from earlyz.reports import detect_format_report
                hit = detect_format_report(tmp)
                if hit:
                    self._json({"ok": True, "is_report": True,
                                "platform": hit.get("platform"),
                                "platform_label": hit.get("platform_label"),
                                "issue_count": hit.get("issue_comment_count")})
                else:
                    self._json({"ok": True, "is_report": False})
            except Exception as e:  # noqa: BLE001 — 识别失败 = 按非报告处理，不阻断
                self._json({"ok": False, "is_report": False, "error": str(e)})
            finally:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

        elif self.path == "/api/roles/probe":
            # 角色探测（2026-10-10 发送时角色判定方案）：判断 docx 更像「排版规范(模板)」
            # 还是「待排版文档」，给前端发送时综合判定用（文件名无信号时的兜底）。
            # 仅探测：临时落盘后即删，不写 uploads、不入 packs_user；fail-open（失败=无信号）。
            fields = parse_multipart(dict(self.headers), raw)
            data = fields.get("file")
            if not isinstance(data, (bytes, bytearray)) or not data:
                self._json({"ok": False, "role_hint": "unknown", "strength": "none",
                            "error": "未收到文件"}, 400)
                return
            import tempfile
            tmp = None
            try:
                raw_name = fields.get("file__filename", "f.docx")
                if isinstance(raw_name, bytes):
                    raw_name = raw_name.decode("utf-8", errors="replace")
                suffix = Path(str(raw_name)).suffix or ".docx"
                fd, tmp = tempfile.mkstemp(suffix=suffix)
                os.close(fd)
                Path(tmp).write_bytes(bytes(data))
                from earlyz.roles import probe_role
                self._json(probe_role(tmp))
            except Exception as e:  # noqa: BLE001 — 探测失败 = 无信号，不阻断
                self._json({"ok": False, "role_hint": "unknown", "strength": "none",
                            "error": str(e)})
            finally:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

        elif self.path == "/api/llm-config":
            if self._deny_unless_authorized():
                return
            # 保存配置：v2 动作式（action=upsert/delete/activate 多供应商）/
            # 旧单槽直写（无 action——兼容旧 UI 与聊天页模型切换）
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) or {}
            except Exception:
                body = {}
            action = str(body.get("action") or "").strip()
            try:
                if action == "upsert":
                    saved = config_store.upsert_llm_provider(
                        body.get("provider") or {}, api_key=body.get("api_key")
                    )
                    get_client(refresh=True)  # 立即让新配置生效
                    self._json({"success": True, "provider": saved,
                                "config": config_store.public_config()})
                elif action == "delete":
                    config_store.delete_llm_provider(str(body.get("id") or ""))
                    get_client(refresh=True)
                    self._json({"success": True, "config": config_store.public_config()})
                elif action == "activate":
                    config_store.activate_llm_provider(str(body.get("id") or ""))
                    get_client(refresh=True)
                    self._json({"success": True, "config": config_store.public_config()})
                else:
                    config_store.save_config(body)
                    get_client(refresh=True)  # 立即让新配置生效
                    self._json({"success": True, "config": config_store.public_config()})
            except config_store.LLMConfigError as e:
                self._json({"success": False, "error": str(e)}, 400)
            except Exception as e:
                self._json({"success": False, "error": str(e)}, 500)

        elif self.path == "/api/llm-test":
            if self._deny_unless_authorized():
                return
            # 测试连接：draft 直传（旧 UI）或 {profile_id} 引用已存供应商（v2）
            # 跟随 cc-switch（M7）：未保存时用 {follow_slot} 现场解析（同样只在内存里用 Key）
            body = json.loads(raw.decode("utf-8", errors="replace"))
            pid = str(body.get("profile_id") or "").strip()
            slot = str(body.get("follow_slot") or "").strip()
            if slot and not pid and not body.get("base_url"):
                self._json(self._test_follow(slot, str(body.get("model") or "").strip()))
            elif pid and not body.get("base_url"):
                draft = self._profile_draft(pid)
                if draft.get("error"):
                    self._json({"ok": False, "error": draft["error"]})
                else:
                    if body.get("model"):
                        draft["model"] = str(body["model"]).strip()
                    self._json(self._test_llm(draft))
            else:
                self._json(self._test_llm(body))

        elif self.path == "/api/llm-import-apply":
            if self._deny_unless_authorized():
                return
            # M5b：导入所选候选（Key 落 DPAPI 分槽；单条失败不影响其余）
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) or {}
                import import_cc
                result = import_cc.apply(body.get("ids") or [])
                if result.get("ok") and result.get("added"):
                    get_client(refresh=True)  # 新供应商立即可用
                self._json({"success": bool(result.get("ok")), **result,
                            "config": config_store.public_config() if result.get("ok") else None})
            except Exception as e:  # noqa: BLE001
                self._json({"success": False, "ok": False, "error": str(e)}, 500)

        elif self.path == "/api/format":
            allowed, reason = self._check_access()
            if not allowed:
                self._json({"error": reason, "need_login": not self._verify_token()}, 401)
                return
            if "multipart/form-data" in content_type:
                result = self._handle_format_multipart(raw)
            else:
                body = json.loads(raw.decode("utf-8", errors="replace"))
                result = self._handle_format_json(body)
            self._json(result)

        elif self.path == "/api/word-format":
            allowed, reason = self._check_access()
            if not allowed:
                self._json({"error": reason, "need_login": not self._verify_token()}, 401)
                return
            body = json.loads(raw.decode("utf-8", errors="replace"))
            result = self._handle_word_format(body)
            self._json(result)

        elif self.path == "/api/agent":
            allowed, reason = self._check_agent_access()
            if not allowed:
                self._sse_start()
                self._sse_send({"type": "error", "message": reason})
                self._sse_send({"type": "done", "reply": reason, "changes": []})
                return
            # 对话式 Agent：SSE 流式（打字机 + 工具状态）
            self._handle_agent_stream(raw, content_type)

        elif self.path == "/api/scan-form":
            allowed, reason = self._check_agent_access()
            if not allowed:
                self._json({"success": False, "error": reason}, 401)
                return
            # 扫描表单提取：图片 → OCR → DeepSeek 结构化 → 字段列表
            result = self._handle_scan_form(raw, content_type)
            self._json(result)

        elif self.path == "/api/scan-form/generate":
            allowed, reason = self._check_agent_access()
            if not allowed:
                self._json({"success": False, "error": reason}, 401)
                return
            # 校对后的字段 → 生成填好的 .docx
            body = json.loads(raw.decode("utf-8", errors="replace"))
            result = self._handle_scan_form_generate(body)
            self._json(result)

        elif self.path == "/api/preview":
            allowed, reason = self._check_access()
            if not allowed:
                self._json({"error": reason, "need_login": not self._verify_token()}, 401)
                return
            # 排版预览：dry-run——生成 fix_plan 摘要，不执行 Writer
            if "multipart/form-data" in content_type:
                result = self._handle_preview(raw)
            else:
                body = json.loads(raw.decode("utf-8", errors="replace"))
                result = self._handle_preview_json(body)
            self._json(result)

        elif self.path == "/api/batch-format":
            allowed, reason = self._check_access()
            if not allowed:
                self._json({"error": reason, "need_login": not self._verify_token()}, 401)
                return
            # 企业批量排版：多文档 + 同一规范来源 → 独立事务 → batch certificate
            if "multipart/form-data" in content_type:
                result = self._handle_batch_format(raw)
            else:
                body = json.loads(raw.decode("utf-8", errors="replace"))
                result = self._handle_batch_format_json(body)
            self._json(result)

        elif self.path.startswith("/api/download/"):
            self._handle_download()
        elif self.path.startswith("/api/product-variants/"):
            self._handle_product_variants()
        elif self.path.startswith("/api/download-package/"):
            self._handle_download_package()

        else:
            self._json({"error": "not found"}, 404)

    # ── 企业批量排版 ──────────────────────────────────────
    def _handle_batch_format(self, raw: bytes) -> dict:
        """multipart 模式：多文件（files[]）+ 规范模板（spec）→ 批量排版。"""
        fields = parse_multipart(self.headers, raw)
        files = fields.get("files")
        if files is None:
            return {"success": False, "error": "未提供文件字段 files"}
        if not isinstance(files, list):
            files = [files]
        names = fields.get("files__filename")
        if not isinstance(names, list):
            names = [names] * len(files)

        spec_bytes = fields.get("spec")
        spec_path = None
        if isinstance(spec_bytes, bytes):
            spec_path = UPLOADS / f"batch_spec_{uuid.uuid4().hex[:8]}.docx"
            spec_path.write_bytes(spec_bytes)

        doc_paths: list[Path] = []
        for i, payload in enumerate(files):
            if not isinstance(payload, bytes) or not payload:
                continue
            suffix = ".docx"
            if isinstance(names, list) and i < len(names) and names[i]:
                suffix = Path(str(names[i])).suffix or ".docx"
            p = UPLOADS / f"batch_{uuid.uuid4().hex[:8]}_{i}{suffix}"
            p.write_bytes(payload)
            doc_paths.append(p)
        if not doc_paths:
            return {"success": False, "error": "未收到有效 docx 文件"}

        try:
            result = self._run_batch(doc_paths, spec_path)
        except Exception as e:
            return {"success": False, "error": f"批量排版异常: {e}"}
        return result

    def _handle_batch_format_json(self, body: dict) -> dict:
        """JSON 模式：{uploads: [文件名], spec: 文件名}（文件已在 UPLOADS）。"""
        upload_names = body.get("uploads") or []
        spec_name = body.get("spec")
        if not upload_names:
            return {"success": False, "error": "未提供 uploads 文件列表"}
        doc_paths = [UPLOADS / Path(n).name for n in upload_names]
        missing = [str(p) for p in doc_paths if not p.exists()]
        if missing:
            return {"success": False, "error": f"文件不存在: {missing[:3]}"}
        spec_path = None
        if spec_name:
            spec_path = UPLOADS / Path(spec_name).name
            if not spec_path.exists():
                return {"success": False, "error": f"规范模板不存在: {spec_name}"}
        try:
            result = self._run_batch(doc_paths, spec_path)
        except Exception as e:
            return {"success": False, "error": f"批量排版异常: {e}"}
        return result

    def _run_batch(self, doc_paths: list[Path], spec_path: Path | None) -> dict:
        """执行批量排版，产物复制到 OUTPUT 顶层（可经 /api/download 下载）。"""
        from earlyz.pipeline.batch import run_batch_format

        if spec_path is None:
            return {"success": False, "need_spec": True,
                    "error": "批量排版需要规范模板（同批文档使用同一规范）"}
        work = OUTPUT / "_batch_work"
        res = run_batch_format(
            doc_paths,
            "uploaded_template_docx",
            str(spec_path),
            domain="thesis",
            workdir=str(work),
        )
        items = []
        for item in res.items:
            out_name = None
            if item.output_path:
                src = Path(item.output_path)
                # 产物命名 v3（2026-10-08）：批量产物同样走统一命名
                from earlyz.tools.naming import deliver_name, unique_in
                dst = unique_in(OUTPUT, deliver_name(src.name, ".docx"))
                out_name = dst.name
                shutil.copy2(src, dst)
                # 诊断指纹自动落盘（2026-08-23）：每个产物带 diagnose.json，
                # 经 /api/download/<name> 浏览器下载（与产物下载同机制）。
                try:
                    from earlyz.tools.diagnose import build_diagnose

                    tpl = None
                    if spec_path and str(spec_path).lower().endswith(".docx"):
                        tpl = str(spec_path)
                    diag = build_diagnose(src, template_path=tpl)
                    diag_name = f"{Path(out_name).stem}-diagnose.json"
                    (OUTPUT / diag_name).write_text(
                        json.dumps(diag, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
                except Exception:
                    pass  # 诊断包失败不阻断交付（测试阶段稳定优先）
            items.append({
                "input": Path(item.input_path).name,
                "status": item.status,
                "output": out_name,
                "lint_total": item.lint_total,
                "plan_actions": item.plan_actions,
                "validation_level": item.validation_level,
                "error": item.error,
            })
        return {
            "success": res.failed == 0,
            "total": res.total,
            "applied": res.applied,
            "failed": res.failed,
            "report_path": res.report_path,
            "items": items,
        }

    # ── 扫描表单提取 ──────────────────────────────────────
    def _handle_scan_form(self, raw: bytes, content_type: str) -> dict:
        """图片上传 → OCR（PP-OCRv6 onnx）→ DeepSeek 结构化 → 字段列表。"""
        from scan_form import scan_form as run_scan, models_ready, missing_models
        auth_header = self.headers.get("Authorization", "")
        auth_token = auth_header[7:] if auth_header.startswith("Bearer ") else ""
        task_id = self.headers.get("X-Task-ID", "").strip() or uuid.uuid4().hex
        device_fp = self.headers.get("X-Device-FP", "unknown")
        task_started = False
        try:
            if not models_ready():
                return {"success": False,
                        "error": "OCR 组件未安装",
                        "need_models": missing_models()}
            body = parse_multipart(self.headers, raw)
            data = body.get("file")
            fname = str(body.get("file__filename", "scan.png"))
            if not isinstance(data, (bytes, bytearray)) or not data:
                return {"success": False, "error": "缺少图片文件"}
            # 引擎模式决定是否进账本：本地 BYOK 用自己的 Key，不烧云端额度（EZI-0079）。
            engine_mode = self._effective_engine_mode()
            # 云端能力仍归属账号（EZI-0080）：本机 token 不放行云端。
            if engine_mode == "cloud" and not getattr(self, "_access_user", None):
                return {"success": False, "need_login": True,
                        "error": "云端引擎需要先登录早睡账号；本地引擎不需要登录。"}
            # 任务额度（Auth task ledger 原子处理）。start 响应若在回程丢失，服务器可能已创建
            # active 任务；失败时用同 task_id 尽力 finish，避免永久占住并发槽。
            if engine_mode == "cloud":
                try:
                    self._start_llm_task(auth_token, task_id, device_fp)
                except Exception:
                    try:
                        self._finish_llm_task(auth_token, task_id, False)
                    except Exception:
                        pass
                    raise
                task_started = True
            # 保存图片
            safe_name = re.sub(r"[^\w.\-]", "_", Path(fname).name) or "scan.png"
            img_path = UPLOADS / f"scan_{int(time.time())}_{safe_name}"
            img_path.write_bytes(bytes(data))
            # 引擎模式 → LLM 客户端
            client = get_client_for_mode(engine_mode, auth_token,
                                         task_id=task_id, device_fp=device_fp)
            result = run_scan(img_path, client)
            if task_started:
                try:
                    self._finish_llm_task(auth_token, task_id, bool(result.get("success")))
                except Exception:
                    # 业务结果已确定；_finish_llm_task 已安排同一终态后台补偿，
                    # 账本瞬断不能把成功 OCR 反转为失败，也不能再提交相反终态。
                    pass
            return result
        except Exception as e:
            if task_started:
                try:
                    self._finish_llm_task(auth_token, task_id, False)
                except Exception:
                    pass
            return {"success": False, "error": str(e)}

    def _handle_scan_form_generate(self, body: dict) -> dict:
        """校对后的字段 → 生成填好的 .docx（标准新表，不动原表）。"""
        try:
            from scan_form_v3 import generate_docx
            fields = body.get("fields") or []
            sections = body.get("sections")
            title = str(body.get("title") or "扫描表单提取")
            if not fields or not isinstance(fields, list):
                return {"success": False, "error": "字段列表为空"}
            # 产物命名 v3（2026-10-08）：扫描表单产物同样走统一命名
            from earlyz.tools.naming import deliver_name, unique_in
            out = unique_in(OUTPUT, deliver_name(title, ".docx"))
            generate_docx(sections, fields, out, title)
            return {"success": True, "download": f"/api/download/{out.name}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ── 文件下载 ────────────────────────────────────────────
    @staticmethod
    def _resolve_render_doc(doc: str) -> Path | None:
        """预览文件名解析（2026-09-23 建立；2026-10-07 扩展同名分支）。

        优先 OUTPUT/<doc> 精确命中；否则在 uploads/ output/ 内按「同名 或
        <uid>_<doc> 后缀」匹配取最新副本。同名分支覆盖工作副本类产物
        （_work_copy 与原文件同目录落盘、名含 <uid>_ 前缀，如
        uploads/986b1f7c_论文-suggest-*.docx）——旧实现只查「_+doc」后缀，
        前缀名匹配不上 → 预览 400「文档不存在或格式不支持」（下载不受影响：
        _handle_download 直查 UPLOADS 同名）。与 Rust
        backfill_message_file_paths 的 endswith||== 口径一致。
        """
        dp = OUTPUT / doc
        if not dp.is_file():
            cands = []
            for d in (UPLOADS, OUTPUT):
                if not d.is_dir():
                    continue
                cands += [p for p in d.iterdir()
                          if p.is_file() and (p.name == doc or p.name.endswith("_" + doc))]
            if cands:
                dp = max(cands, key=lambda p: p.stat().st_mtime)
        return dp if dp.is_file() else None

    @staticmethod
    def _latest_diagnose_path() -> Path | None:
        """诊断包别名解析：OUTPUT 内按 mtime 取最新一份（2026-08-23 设计）。

        2026-10-07：产物侧已保证「产物在盘即有诊断包随生成落盘」（封面/
        建议层/报告修复各生成点，见 agent_loop._write_product_diagnose），
        因此 mtime 最新 = 当前会话产物，不再取到别会话旧文件。
        """
        cands = sorted(
            OUTPUT.glob("*-diagnose.json"),
            key=lambda p: p.stat().st_mtime,
        )
        return cands[-1] if cands else None

    def _handle_download(self):
        """下载排版结果文件/诊断包。"""
        raw_name = urllib.parse.unquote(self.path[len("/api/download/"):])
        filename = Path(raw_name).name
        # 诊断包别名：下载最新一份（2026-08-23「导出诊断包」浏览器下载）
        if filename == "diagnose-latest.json":
            file_path = self._latest_diagnose_path()
            if file_path is None:
                self._json({"error": "暂无诊断包：请先完成一次排版"}, 404)
                return
            filename = file_path.name
            out_file = file_path
            ul_file = None
        else:
            out_file = OUTPUT / filename
            ul_file = UPLOADS / filename
        if out_file.exists():
            file_path = out_file
        elif ul_file is not None and ul_file.exists():
            file_path = ul_file
        else:
            self._json({"error": "文件不存在"}, 404)
            return
        data = file_path.read_bytes()
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if filename.lower().endswith(".pdf"):
            ct = "application/pdf"
        self.send_response(200)
        # CORS：前端（http://tauri.localhost）用 fetch 取诊断包/产物时必须给，
        # 否则浏览器丢弃响应 → 前端只见 "Failed to fetch"（2026-09-26 实测）
        self._cors_headers()
        self.send_header("Content-Type", ct)
        self.send_header("Content-Disposition",
                         f'attachment; filename="{filename.encode("ascii", "replace").decode()}"; '
                         f"filename*=UTF-8''{urllib.parse.quote(filename)}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def _product_variants(name: str) -> dict:
        """产物格式探测：按主名在 OUTPUT/UPLOADS 找 Word/PDF 变体（2026-10-08）。

        同一轮产物 Word 与 PDF 主名相同、仅扩展名不同（导出 PDF 不改名、
        只在会话指针里换后缀）；.render.pdf / .__probe.pdf 等中间物主名不同
        （X.render.pdf 的主名是「X.render」），天然不参与匹配。
        返回 {"word": Path|None, "pdf": Path|None}。
        """
        stem = Path(name).stem
        found: dict = {"word": None, "pdf": None}
        for d in (OUTPUT, UPLOADS):
            if not d.is_dir():
                continue
            for ext, key in ((".docx", "word"), (".doc", "word"), (".pdf", "pdf")):
                if found[key] is not None:
                    continue
                cand = d / (stem + ext)
                if cand.is_file():
                    found[key] = cand
        return found

    @staticmethod
    def _build_product_package(name: str):
        """同一产物的 Word+PDF 打包为 zip 字节。

        返回 (zip_bytes, zip_name)；缺任一份返回 (None, 中文原因)。
        """
        import io
        import zipfile

        v = Handler._product_variants(name)
        missing = []
        if v["word"] is None:
            missing.append("Word")
        if v["pdf"] is None:
            missing.append("PDF")
        if missing:
            return None, "该产物缺少 %s 版本，无法打包" % " 与 ".join(missing)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(v["word"], arcname=v["word"].name)
            z.write(v["pdf"], arcname=v["pdf"].name)
        zip_name = f"{Path(name).stem}-打包.zip"
        return buf.getvalue(), zip_name

    def _handle_product_variants(self):
        """GET /api/product-variants/<name> → {"word":名|null,"pdf":名|null}。

        产物页下载按钮先探测可用格式，再决定「直接下载」还是弹出格式菜单。
        """
        raw = urllib.parse.unquote(self.path[len("/api/product-variants/"):])
        name = Path(raw).name
        v = Handler._product_variants(name)
        self._json({"word": v["word"].name if v["word"] else None,
                    "pdf": v["pdf"].name if v["pdf"] else None})

    def _handle_download_package(self):
        """GET /api/download-package/<name> → 同一产物 Word+PDF 打包 zip。"""
        raw = urllib.parse.unquote(self.path[len("/api/download-package/"):])
        name = Path(raw).name
        data, info = Handler._build_product_package(name)
        if data is None:
            self._json({"error": info}, 404)
            return
        zip_name = info
        self.send_response(200)
        # CORS：前端（http://tauri.localhost）fetch 取产物时必须给（同 _handle_download）
        self._cors_headers()
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition",
                         f'attachment; filename="{zip_name.encode("ascii", "replace").decode()}"; '
                         f"filename*=UTF-8''{urllib.parse.quote(zip_name)}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def _find_libreoffice() -> Path | None:
        """thin wrapper → api.host.components.find_libreoffice（§20 混合点 #4）。"""
        from host.components import find_libreoffice
        return find_libreoffice()

    @staticmethod
    def _validate_spec_file(path: Path) -> str | None:
        """模板文件硬校验：必须是可读的 .docx（OOXML）。

        返回 None = 通过；否则返回面向用户的中文原因（2026-10-17：.doc 模板
        直接进编译 → decompiler 抛 BadZipFile，用户只看到技术异常）。
        """
        if path.suffix.lower() != ".docx":
            return "模板文件必须是 .docx（旧版 .doc 会自动转换；其他格式请先另存为 .docx 后重新上传）。"
        try:
            import zipfile
            with zipfile.ZipFile(path) as z:
                if "word/document.xml" not in z.namelist():
                    raise ValueError("缺少 word/document.xml")
        except Exception:  # noqa: BLE001
            return "模板文件无效（不是可读的 Word .docx），请用 Word/WPS 另存为 .docx 后重新上传。"
        return None

    @staticmethod
    def _convert_doc_to_docx(file_path: Path) -> tuple[Path | None, str | None]:
        """把旧版 .doc 转为 .docx：优先 LibreOffice，缺失则 Word COM 兜底。"""
        if file_path.suffix.lower() != ".doc":
            return None, None
        if os.sep in file_path.stem or ".." in file_path.stem:
            return None, "文件路径异常，无法处理。"
        out_dir = file_path.parent
        converted = out_dir / f"{file_path.stem}.docx"
        soffice = Handler._find_libreoffice()
        if soffice is None:
            # 2026-10-17 实测：真实用户机常没有 LibreOffice（本机即无），但 Word 在
            # （渲染验证用的就是 Word COM）→ 退回 Word 转换，避免「.doc 一律不可用」。
            return Handler._convert_doc_to_docx_word(file_path, converted)
        try:
            subprocess.run(
                [str(soffice), "--headless", "--convert-to", "docx",
                 "--outdir", str(out_dir), str(file_path)],
                timeout=120, check=True,
                capture_output=True,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
        except subprocess.CalledProcessError:
            return None, "旧版 .doc 文件转换失败，请用 Word 或 WPS 另存为 .docx 后重新上传。"
        except subprocess.TimeoutExpired:
            for lock in out_dir.glob(".~lock.*"):
                lock.unlink(missing_ok=True)
            return None, "旧版 .doc 文件转换超时（文件较大），请用 Word 或 WPS 另存为 .docx 后重新上传。"
        return (converted, None) if converted.is_file() else (None, "转换后的 .docx 文件未生成，请用 Word 或 WPS 另存为 .docx 后重新上传。")

    @staticmethod
    def _convert_doc_to_docx_word(src: Path, dst: Path) -> tuple[Path | None, str | None]:
        """Word COM 兜底转换（PowerShell + UTF-8 BOM 脚本）。

        与渲染验证同源（PowerShell COM）。PS5.1 按 ANSI 读脚本，中文路径必须
        写 UTF-8 BOM，否则路径乱码/截断（历史实锤）。
        """
        if sys.platform != "win32":
            return None, "旧版 .doc 需要在 Windows + Word 环境下转换，请另存为 .docx 后重新上传。"

        def _q(p: Path) -> str:
            return str(p).replace("'", "''")

        script = (
            "$ErrorActionPreference='Stop'\n"
            "$w = New-Object -ComObject Word.Application\n"
            "$w.Visible = $false\n"
            "$w.DisplayAlerts = 0\n"
            "try {\n"
            f"  $d = $w.Documents.Open('{_q(src)}', $false, $true)\n"
            f"  $d.SaveAs2('{_q(dst)}', 16)\n"
            "  $d.Close($false)\n"
            "} finally { $w.Quit() }\n"
        )
        ps1 = src.with_name(src.stem + ".conv.ps1")
        try:
            ps1.write_text("\ufeff" + script, encoding="utf-8")
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(ps1)],
                timeout=180, check=True, capture_output=True,
                creationflags=0x08000000,
            )
        except subprocess.CalledProcessError as e:
            _msg = (e.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            _tail = _msg[-1][:160] if _msg else "Word 无法打开该文件"
            return None, f"旧版 .doc 转换失败（{_tail}），请用 Word/WPS 另存为 .docx 后重新上传。"
        except subprocess.TimeoutExpired:
            return None, "旧版 .doc 转换超时，请用 Word/WPS 另存为 .docx 后重新上传。"
        finally:
            ps1.unlink(missing_ok=True)
        return (dst, None) if dst.is_file() else (
            None, "转换后的 .docx 未生成，请用 Word/WPS 另存为 .docx 后重新上传。")

    # ── 排版预览 ────────────────────────────────────────────
    def _handle_preview(self, raw: bytes) -> dict:
        """Dry-run：解析文件→生成 fix_plan→返回摘要，不执行 Writer。"""
        fields = parse_multipart(dict(self.headers), raw)

        def _s(key):
            v = fields.get(key)
            if isinstance(v, bytes):
                return v.decode("utf-8", errors="replace")
            return v

        # 保存上传的文件
        file_data = fields.get("file")
        if file_data is None:
            return {"success": False, "error": "缺少文件"}

        fn = _s("file__filename") or "document.docx"
        fn = Path(fn).name  # 防止路径穿越
        uid = uuid.uuid4().hex[:8]
        file_path = UPLOADS / f"{uid}_{fn}"
        file_path.write_bytes(file_data if isinstance(file_data, bytes) else file_data.encode())

        # 自动将旧版 .doc 转为 .docx
        converted, conv_error = self._convert_doc_to_docx(file_path)
        if conv_error:
            return {"success": False, "error": conv_error}
        if converted is not None:
            file_path = converted

        spec_data = fields.get("spec")
        spec_path = None
        if spec_data is not None:
            sfn = Path(_s("spec__filename") or "spec.docx").name or "spec.docx"
            spec_path = UPLOADS / f"{uid}_spec_{sfn}"
            spec_path.write_bytes(spec_data if isinstance(spec_data, bytes) else spec_data.encode())

        template_name = _s("template") or None
        return self._generate_preview(file_path, spec_path, template_name)

    def _handle_preview_json(self, body: dict) -> dict:
        """JSON 版预览：接收已上传的文件路径。"""
        file_path_str = body.get("file_path") or body.get("path")
        if not file_path_str:
            return {"success": False, "error": "缺少文件路径"}

        file_path = Path(file_path_str)
        if not file_path.exists():
            return {"success": False, "error": f"文件不存在: {file_path_str}"}

        # 排版刚完成时 candidate 可能仍被 Writer 解锁延迟/瞬态锁定：重试等待
        try:
            self._wait_readable(file_path)
        except PermissionError:
            return {
                "success": False,
                "error": "文件正被占用（可能刚排版完成或已被 Word 打开），请稍后重试",
            }

        spec_path_str = body.get("spec_path") or body.get("spec")
        spec_path = Path(spec_path_str) if spec_path_str and Path(spec_path_str).exists() else None
        template_name = body.get("template") or None
        return self._generate_preview(file_path, spec_path, template_name)

    @staticmethod
    def _wait_readable(path: Path, retries: int = 6, delay: float = 0.3) -> None:
        """Windows 瞬态共享锁（Writer 收尾/Word 打开）：指数退避重试读取。"""
        last: Exception | None = None
        for i in range(retries):
            try:
                with open(path, "rb"):
                    return
            except PermissionError as e:
                last = e
                time.sleep(delay * (i + 1))
        if last:
            raise last

    def _generate_preview(self, file_path: Path, spec_path: Path | None, template_name: str | None) -> dict:
        """核心：走 reconciler → 生成 fix_plan 摘要 → 返回预览卡片数据。"""
        try:
            from pipeline.agent import EarlyZAgent

            agent = EarlyZAgent()

            # 只执行 Step 1-3（SpecReader → DocDiscover → Reconciler），不执行 Writer
            if template_name:
                from pipeline.template_loader import load_template
                agent._spec_rules = load_template(template_name)
            elif spec_path and spec_path.exists():
                from pipeline.spec_reader_v2 import read_spec_v2 as read_spec
                agent._spec_rules = read_spec(spec_path)
            else:
                from pipeline.template_loader import load_template
                agent._spec_rules = load_template("thesis")

            agent._target_path = file_path
            agent._discover_doc()
            agent._fix_plan = agent._reconcile()

            # ── 生成预览摘要 ──
            preview_items = []
            for i, action in enumerate(agent._fix_plan):
                action_type = action.get("action", "?")
                params = action.get("params", {})
                summary = self._summarize_action(action_type, params)
                if summary:
                    preview_items.append({
                        "index": i,
                        "action": action_type,
                        "summary": summary,
                        "params": {k: str(v)[:60] for k, v in params.items()},
                    })

            # 生成 summary 文本列表
            summary_lines = [item["summary"] for item in preview_items if item.get("summary")]

            return {
                "success": True,
                "file_path": str(file_path),
                "plan": agent._fix_plan,
                "summary": summary_lines,
                "count": len(agent._fix_plan),
                "preview_items": preview_items,
                "note": "以上为排版预览摘要，实际修改将在确认后执行。",
            }
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}

    @staticmethod
    def _summarize_action(action_type: str, params: dict) -> str:
        """将单个 action 翻译为人可读的中文摘要。"""
        if action_type == "set_style":
            sid = params.get("style_id", "?")
            fe = params.get("font_eastAsia", "")
            fa = params.get("font_ascii", "")
            sz = params.get("font_size_pt", "")
            parts = []
            if fe and fa:
                parts.append(f"字体: {fe} / {fa}")
            elif fe:
                parts.append(f"中文字体: {fe}")
            elif fa:
                parts.append(f"西文字体: {fa}")
            if sz:
                parts.append(f"字号: {sz}pt")
            return f"样式 {sid}: {'，'.join(parts)}" if parts else f"修改样式 {sid}"

        if action_type == "set_sectpr_type":
            si = params.get("section_index", "?")
            val = params.get("val", "?")
            return f"第 {int(si)+1} 节类型: → {val}"

        if action_type == "set_header_font":
            hp = params.get("header_path", "?")
            fe = params.get("font_eastAsia", "")
            fa = params.get("font_ascii", "")
            return f"页眉字体 {hp}: {fe} / {fa}"

        if action_type == "add_page_number":
            fmt = params.get("format", "?")
            return f"添加页码: 格式「{fmt}」"

        if action_type == "set_body_font_ascii":
            fa = params.get("font_ascii", "?")
            return f"正文西文字体: → {fa}"

        if action_type == "set_page_number_type":
            si = params.get("section_index", "?")
            fmt = params.get("fmt", "?")
            return f"第 {int(si)+1} 节页码格式: → {fmt}"

        if action_type == "remove_extra_sectpr":
            return "清理多余分节符"

        if action_type == "insert_section_break":
            ht = params.get("heading_text", "?")
            return f"在「{ht[:20]}」前插入分节符"

        if action_type == "set_page_margins":
            top = params.get("top", "?")
            bottom = params.get("bottom", "?")
            return f"页边距: 上={top} 下={bottom}"

        if action_type == "create_section_headers":
            return "创建节页眉"

        if action_type == "clear_section_headers":
            return "清除节页眉"

        if action_type == "set_images_inline":
            return "浮动图片 → 嵌入型"

        if action_type == "set_paragraph_alignment":
            idx_ = params.get("para_index", "?")
            val = params.get("val", "?")
            return f"段落 {idx_} 对齐: → {val}"

        if action_type == "protect_image_para":
            idx_ = params.get("para_index", "?")
            return f"保护图片段落 {idx_} 不跨页"

        if action_type == "set_tbl_header_repeat":
            ti = params.get("tbl_index", "?")
            return f"表格 {int(ti)+1}: 表头跨页重复"

        if action_type == "set_tbl_borders":
            ti = params.get("tbl_index", "?")
            st = params.get("style", "?")
            return f"表格 {int(ti)+1}: 边框 → {st}"

        if action_type == "set_tbl_header_font":
            ti = params.get("tbl_index", "?")
            fe = params.get("font_eastAsia", "")
            return f"表格 {int(ti)+1} 表头字体: {fe}"

        if action_type == "set_tbl_body_font":
            ti = params.get("tbl_index", "?")
            fe = params.get("font_eastAsia", "")
            return f"表格 {int(ti)+1} 表体字体: {fe}"

        if action_type == "set_tbl_font":
            ti = params.get("tbl_index", "?")
            fe = params.get("font_eastAsia", "")
            return f"表格 {int(ti)+1} 字体: {fe}"

        if action_type == "set_tr_cant_split":
            ti = params.get("tbl_index", "?")
            return f"表格 {int(ti)+1}: 行禁止跨页截断"

        if action_type == "normalize_cjk_spacing":
            return "清除中英混排多余空格"

        if action_type == "extract_textbox_captions":
            return "文本框图标题 → 正文段落"

        if action_type == "add_footer_reference":
            return "添加页脚引用"

        if action_type == "set_header_text":
            ht_ = params.get("text", "?")
            return f"设置页眉文字: 「{ht_[:20]}…」"

        if action_type == "set_footer_link_previous":
            return "断开页脚与前一节链接"

        return None  # 未匹配的 action 返回 None，不展示

    def _effective_engine_mode(self) -> str:
        """引擎解析单一真相源在 api.host.runtime（§20 混合点 #3 修复）。

        - 早睡 (EarlyZ) LLM 会员（plan 非 -byok）→ cloud
        - BYOK 会员（plan 以 -byok 结尾）→ local（用自己的 Key）
        - 非会员 → 按请求头（cloud 需免费额度，local 用自己 Key）
        """
        from host.runtime import resolve_engine_mode

        requested = self.headers.get("X-Engine-Mode", "auto").strip().lower()
        user = getattr(self, "_access_user", None) or {}
        return resolve_engine_mode(requested, user)

    def _parse_agent_request(self, raw: bytes, content_type: str):
        """解析 /api/agent 请求 → (message, history, file_path, spec_path, template_name, model, reasoning_effort, report_path)。

        首轮 multipart 传 file（保存到 uploads 并返回其路径）；后续轮 JSON 传 file_path 免重复上传。
        report（检测报告，2026-10-07）独立槽位：存 uploads、绝不入 packs_user；
        spec 误传报告时自动纠偏进 report 通道（旧行为：报告被静默存成「我的模板」）。
        """
        message = ""
        history = []
        file_path = None
        spec_path = None
        report_path = None
        template_name = None
        model = ""
        reasoning_effort = ""
        # LaTeX 工程入口（2026-10-01）：问答回传 + 本机文件夹（Tauri 原生对话框选的绝对路径）
        self._agent_answers = None
        self._agent_folder = None
        self._agent_spec_error = None

        if "multipart/form-data" in content_type:
            fields = parse_multipart(dict(self.headers), raw)

            def _s(key):
                v = fields.get(key)
                if isinstance(v, bytes):
                    return v.decode("utf-8", errors="replace")
                return v

            message = _s("message") or ""
            hist_raw = _s("history")
            if hist_raw:
                try:
                    history = json.loads(hist_raw)
                except json.JSONDecodeError:
                    history = []
            fp = _s("file_path")
            if fp:
                file_path = fp
            tp = _s("template")
            if tp:
                template_name = tp
            model = _s("model") or ""
            reasoning_effort = _s("reasoning_effort") or ""
            self._agent_answers = _s("answers") or None
            self._agent_folder = _s("folder_path") or None

            file_data = fields.get("file")
            if file_data is not None:
                fn = _s("file__filename") or "document.docx"
                fn = Path(fn).name  # 防止路径穿越
                uid = uuid.uuid4().hex[:8]
                p = UPLOADS / f"{uid}_{fn}"
                p.write_bytes(file_data if isinstance(file_data, bytes) else file_data.encode())
                # 自动将旧版 .doc 转为 .docx（Agent 管道只处理 OOXML）
                converted_agent, conv_err = self._convert_doc_to_docx(p)
                if conv_err:
                    logging.warning(f"Agent .doc conversion failed: {conv_err}")
                elif converted_agent is not None:
                    p = converted_agent
                file_path = str(p)

            # 检测报告（2026-10-07）：独立字段 report → 存 UPLOADS，绝不入 packs_user
            report_data = fields.get("report")
            if report_data is not None:
                fn = _s("report__filename") or "report.docx"
                fn = Path(fn).name  # 防止路径穿越
                uid = uuid.uuid4().hex[:8]
                rp = UPLOADS / f"{uid}_{fn}"
                rp.write_bytes(report_data if isinstance(report_data, bytes) else report_data.encode())
                report_path = str(rp)

            spec_data = fields.get("spec")
            if spec_data is not None:
                fn = _s("spec__filename") or "spec.docx"
                uid = uuid.uuid4().hex[:8]
                sp = UPLOADS / f"{uid}_{fn}"
                _spec_bytes = spec_data if isinstance(spec_data, bytes) else spec_data.encode()
                sp.write_bytes(_spec_bytes)
                # 旧版 .doc 模板（2026-10-17 期刊模板实测）：引擎只吃 OOXML →
                # 先转 .docx 再进模板位（复用主文档同一转换器）。转换失败/仍非
                # .docx → 记请求级错误，由 _handle_agent_stream 明确报给用户，
                # 绝不把坏文件送进编译内核（否则用户只看到 BadZipFile）。
                _conv_spec, _conv_err = self._convert_doc_to_docx(sp)
                if _conv_err:
                    self._agent_spec_error = _conv_err
                elif _conv_spec is not None:
                    sp = _conv_spec
                if not getattr(self, "_agent_spec_error", None):
                    self._agent_spec_error = self._validate_spec_file(sp)
                if sp != UPLOADS / f"{uid}_{fn}":
                    # 转换后路径变了：资产化要存转换后的 OOXML 字节与真实文件名
                    try:
                        _spec_bytes = sp.read_bytes()
                        fn = sp.name
                    except OSError:
                        pass
                # 检测报告误入模板位（2026-10-07 事故）→ 自动纠偏进「检测报告」通道。
                # 旧行为：报告被静默存成「我的模板」并被当成排版模板 → 整篇改乱。
                _spec_is_report = False
                try:
                    from earlyz.reports import detect_format_report
                    _spec_is_report = bool(detect_format_report(sp))
                except Exception:  # noqa: BLE001 — 检测失败按普通模板处理
                    _spec_is_report = False
                if _spec_is_report:
                    report_path = str(sp)
                    spec_path = None
                    logging.info("agent spec upload detected as format report → report slot (%s)", fn)
                else:
                    spec_path = str(sp)
                    # 上传模板资产化（C3）：按 sha1 去重存 packs_user，下次可直接选"我的模板"。
                    # 失败静默（不阻断排版主流程），仅记日志。
                    try:
                        from earlyz.spec.packs import save_user_pack
                        save_user_pack(_spec_bytes, fn)
                    except Exception as e:  # noqa: BLE001
                        logging.warning(f"user pack save failed: {e}")
        else:
            body = json.loads(raw.decode("utf-8", errors="replace"))
            message = body.get("message", "")
            history = body.get("history", [])
            file_path = body.get("file_path")
            spec_path = body.get("spec_path")
            report_path = body.get("report_path")
            template_name = body.get("template")
            model = body.get("model", "")
            reasoning_effort = body.get("reasoning_effort", "")
            # 报告误入模板位纠偏（与 multipart 同规则）：spec_path 实为报告 → 改走报告通道
            if spec_path and not report_path:
                try:
                    from earlyz.reports import detect_format_report
                    if detect_format_report(spec_path):
                        report_path, spec_path = spec_path, None
                except Exception:  # noqa: BLE001
                    pass
            self._agent_answers = json.dumps(body["answers"]) if isinstance(body.get("answers"), dict) else None
            self._agent_folder = body.get("folder_path") or None

        return message, history, file_path, spec_path, template_name, model, reasoning_effort, report_path

    def _handle_agent_stream(self, raw: bytes, content_type: str):
        """对话式 Agent SSE 流式入口。逐块推送 status/delta/done 事件。"""
        self._sse_start()
        self.close_connection = True
        file_path = None
        task_id = self.headers.get("X-Task-ID", "").strip() or uuid.uuid4().hex
        device_fp = self.headers.get("X-Device-FP", "unknown")
        # 会话关联（tool_calls 审计用）：前端传 activeConversationId，非法/空 → None
        conv_raw = self.headers.get("X-Conv-ID", "").strip()
        try:
            conv_id = int(conv_raw) if conv_raw else None
        except ValueError:
            conv_id = None
        if conv_id is not None and conv_id <= 0:
            conv_id = None
        # 前端选择的模板（Template Pack 资产化，ADR-016/017）：白名单校验防注入。
        # 内置规范包已下架（2026-09-21 用户拍板）——system pack id 一律拒绝，
        # 只接受 user:<sha>（packs_user 内文件精确匹配）。
        spec_pack_raw = self.headers.get("X-Spec-Pack", "").strip()
        try:
            from earlyz.spec.packs import find_user_pack_file
        except Exception:  # noqa: BLE001 — 模块缺失时拒绝透传（fail closed）
            find_user_pack_file = lambda _: None  # noqa: E731
        spec_pack = None
        if spec_pack_raw.startswith("user:"):
            spec_pack = spec_pack_raw if find_user_pack_file(spec_pack_raw) else None
        auth_token = ""
        task_started = False
        task_success = False
        try:
            message, history, file_path, spec_path, template_name, model, reasoning_effort, report_path = self._parse_agent_request(raw, content_type)

            # 模板文件不合格（旧版 .doc 转换失败 / 不是可读 .docx）：在启动任务
            # 之前就明确报错——不扣额度、不把坏文件送进编译内核（2026-10-17）。
            _spec_err = getattr(self, "_agent_spec_error", None)
            if _spec_err:
                self._sse_send({"type": "error", "message": _spec_err})
                self._sse_send({"type": "done", "reply": _spec_err, "changes": [],
                                "success": False, "need_upload": True,
                                "file_path": file_path})
                return

            # LaTeX 工程入口（.zip / .tex / 本机文件夹）：确定性识别，不调 LLM、不启 Auth 任务。
            from host.latex_intake import intake_events, is_latex_source, validate_folder
            folder = getattr(self, "_agent_folder", None) or (
                file_path if file_path and Path(file_path).is_dir() else None)
            if folder:
                # 首轮 folder_path 与续答轮 file_path 指回文件夹，同走一道校验（绝对路径/存在/条目上限）
                from earlyz.latex.project import ProjectError
                try:
                    file_path = str(validate_folder(folder))
                except ProjectError as e:
                    self._sse_send({"type": "error", "message": str(e)})
                    self._sse_send({"type": "done", "reply": str(e), "changes": [], "success": False})
                    return
            if is_latex_source(file_path):
                for ev in intake_events(file_path, uploads=UPLOADS,
                                        answers_raw=getattr(self, "_agent_answers", None)):
                    self._sse_send(ev)
                return

            # 会员态由本地服务向 Auth 验证后自动选云端；不能依赖前端手工选引擎。
            engine_mode = self._effective_engine_mode()
            # 2026-12-05（EZI-0080）：云端能力仍归属账号——本机 token 只解锁本地，
            # 不许借它烧云端额度；无登录态请求云端 → 明确要求登录，不进账本。
            if engine_mode == "cloud" and not getattr(self, "_access_user", None):
                _msg = "云端引擎需要先登录早睡账号；本地引擎不需要登录。"
                self._sse_send({"type": "error", "message": _msg})
                self._sse_send({"type": "done", "reply": _msg, "changes": [],
                                "file_path": file_path, "success": False, "need_login": True})
                return
            auth_header = self.headers.get("Authorization", "")
            auth_token = auth_header[7:] if auth_header.startswith("Bearer ") else ""
            # 2026-12-05 付费面收敛（EZI-0079）：账本只给云端任务开单。
            # 本地引擎/BYOK 用自己的 Key，不烧云端额度，也就不该进 auth 的免费次数与
            # 并发账本——否则非会员的本地任务会被服务端 plan=free 的每月 3 次拦住。
            if engine_mode == "cloud":
                try:
                    self._start_llm_task(auth_token, task_id, device_fp)
                except Exception:
                    # 兜底：start 可能已在服务器注册成功但响应超时/断连 → 尝试 finish 清残留，
                    # 否则任务永远 active 会阻塞该账号后续请求（"已有排版任务正在运行"）
                    try:
                        self._finish_llm_task(auth_token, task_id, False)
                    except Exception:
                        pass
                    raise
                task_started = True

            # ── 宿主服务层（P0 分层重构）：SSE 事件循环已抽出（架构文档 §20.6）──
            _expert = bool(config_store.load_raw().get("expert_mode", False))

            def _on_success(ok: bool) -> None:
                nonlocal task_success
                task_success = ok

            from host.runtime import stream_agent_events
            for ev in stream_agent_events(
                message, file_path, history, spec_path, template_name,
                engine_mode=engine_mode, auth_token=auth_token,
                task_id=task_id, device_fp=device_fp,
                expert_mode=_expert, conv_id=conv_id, spec_pack=spec_pack,
                on_success=_on_success,
                model=model, reasoning_effort=reasoning_effort,
                report_path=report_path,
            ):
                self._sse_send(ev)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端断开，静默结束
            return
        except Exception as e:
            import traceback
            traceback.print_exc()
            try:
                self._sse_send({"type": "error", "message": str(e)})
                self._sse_send({
                    "type": "done", "reply": "", "changes": [],
                    "file_path": file_path, "success": False,
                })
            except (BrokenPipeError, ConnectionResetError):
                pass
        finally:
            if task_started:
                try:
                    self._finish_llm_task(auth_token, task_id, task_success)
                except Exception:
                    import traceback
                    traceback.print_exc()

    def _handle_format_multipart(self, raw: bytes) -> dict:
        """处理 multipart 文件上传并调用工具。"""
        fields = parse_multipart(dict(self.headers), raw)

        tool_name = fields.get("tool", "thesis")
        if isinstance(tool_name, bytes):
            tool_name = tool_name.decode("utf-8")

        file_data = fields.get("file")
        spec_data = fields.get("spec")
        spec_path: Path | None = None

        if file_data is None:
            return {"success": False, "error": "缺少文件"}

        # 保存上传的文件
        file_filename = fields.get("file__filename", "document.docx")
        if isinstance(file_filename, bytes):
            file_filename = file_filename.decode("utf-8", errors="replace")
        file_filename = Path(file_filename).name  # 防止路径穿越

        uid = uuid.uuid4().hex[:8]
        file_path = UPLOADS / f"{uid}_{file_filename}"
        file_path.write_bytes(file_data if isinstance(file_data, bytes) else file_data.encode())

        # 自动将旧版 .doc 转为 .docx
        converted, conv_error = self._convert_doc_to_docx(file_path)
        if conv_error:
            return {"success": False, "error": conv_error}
        if converted is not None:
            file_path = converted

        if spec_data is not None:
            spec_filename = fields.get("spec__filename", "spec.docx")
            if isinstance(spec_filename, bytes):
                spec_filename = spec_filename.decode("utf-8", errors="replace")
            spec_filename = Path(str(spec_filename)).name or "spec.docx"
            spec_path = UPLOADS / f"{uid}_spec_{spec_filename}"
            spec_path.write_bytes(spec_data if isinstance(spec_data, bytes) else spec_data.encode())

        # 调用工具
        tool = get_tool(tool_name)
        if tool is None:
            return {"success": False, "error": f"未知工具: {tool_name}"}

        try:
            if tool_name == "thesis":
                output_path = OUTPUT / f"{uid}_formatted.docx"
                # 打印版渲染兜底：解析本机 LibreOffice（Word COM 不可用时仍可出 PDF）。
                # 2026-08-27 Nuitka 迁移修复：此前直连路径不解析 LO 路径 → print_mode
                # 恒走 _render_pdf 兜底报错；旧代码 `from api.host.components` 在
                # exe 下 ImportError（无 api 顶层包）被吞 → LO 解析静默失效。
                lo_path = None
                try:
                    try:
                        from host.components import find_libreoffice
                    except ImportError:  # python 源码布局回退
                        from api.host.components import find_libreoffice
                    _lo = find_libreoffice()
                    if _lo:
                        lo_path = str(_lo)
                except Exception:  # noqa: BLE001
                    lo_path = None
                # 支持无 spec：fallback 到 YAML 模板
                if spec_path is None:
                    result = tool.run(
                        target_docx=str(file_path),
                        output_docx=str(output_path),
                        template_name=fields.get("template", "thesis"),
                    )
                else:
                    result = tool.run(
                        spec_docx=str(spec_path),
                        target_docx=str(file_path),
                        output_docx=str(output_path),
                        print_mode=True,
                        libreoffice_path=lo_path,
                    )
            else:
                output_path = OUTPUT / f"{uid}_formatted.docx"
                kwargs = {"target_docx": str(file_path), "output_docx": str(output_path)}
                if spec_path:
                    kwargs["spec_docx"] = str(spec_path)
                result = tool.run(**kwargs)

            selected_output = output_path
            if tool_name == "thesis" and result.report_path:
                candidate = Path(result.report_path)
                if candidate.suffix.lower() == ".docx" and candidate.exists():
                    selected_output = candidate
            # 产物命名 v3（2026-10-08）：交付到干净名（uid_formatted 不进交付位）；
            # 下方诊断包名取 selected_output.stem → 自动跟随交付名
            try:
                from earlyz.tools.naming import deliver_name, unique_in
                _hint = file_filename or selected_output.name
                _dst = unique_in(OUTPUT, deliver_name(_hint, ".docx"))
                if _dst.resolve() != Path(selected_output).resolve():
                    shutil.copy2(selected_output, _dst)
                selected_output = _dst
            except Exception:  # noqa: BLE001 — 命名失败不阻断交付
                pass
            # 诊断包落盘（2026-08-23 CJC v9 实锤）：单文档 /api/format 路径此前
            # 不落盘 diagnose.json →「导出诊断包」只能取到旧 batch 文件（用户
            # 下载到很早之前排版的诊断包）。每个产物随生成落盘，diagnose-latest
            # 按 mtime 取最新即与当前产物一致。
            if selected_output.exists():
                try:
                    from earlyz.tools.diagnose import build_diagnose
                    _tpl = Path(spec_path) if (spec_path is not None and Path(spec_path).exists()) else None
                    diag = build_diagnose(
                        Path(selected_output),
                        template_path=_tpl,
                    )
                    diag_name = f"{Path(selected_output).stem}-diagnose.json"
                    (OUTPUT / diag_name).write_text(
                        json.dumps(diag, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
            return {
                "success": result.success,
                "tool": tool_name,
                "filename": selected_output.name if selected_output.exists() else None,
                "fixed_count": result.metadata.get("fixed_count", 0),
                "remaining": result.metadata.get("remaining", 0),
                "issues": result.issues,
                "logs": result.logs,
                "output": str(selected_output) if selected_output.exists() else None,
            }
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}

    def _handle_format_json(self, body: dict) -> dict:
        """兼容旧的 JSON 格式（暂不实现，提示用 multipart）。"""
        return {"success": False, "error": "请使用 multipart/form-data 上传文件"}

    def _handle_word_format(self, body: dict) -> dict:
        """Word 插件排版入口 — 支持全部 5 种工具。

        接收 JSON:
            {"path": "D:/.../doc.docx", "tool": "thesis|gov_doc|tech_doc|contract|translate",
             "spec_path": "D:/.../spec.docx",  // thesis 必填
             "doc_type": "notice|api|...",       // gov_doc/tech_doc 可选
             "target_lang": "en|zh",             // translate 必填
             "mode": "target_only"}              // translate 可选

        thesis/gov_doc/tech_doc: 原地修改文档 → 返回 fixed_count
        contract: 生成审查报告 → 返回 report 文本
        translate: 生成译文文档 → 返回 output 路径
        """
        target_path = body.get("path", "")
        tool_name = body.get("tool", "thesis")
        spec_path = body.get("spec_path") or body.get("spec")
        doc_type = body.get("doc_type")
        target_lang = body.get("target_lang", "en")
        mode = body.get("mode", "target_only")

        if not target_path or not Path(target_path).exists():
            return {"success": False, "error": f"文件不存在: {target_path}"}

        tool = get_tool(tool_name)
        if tool is None:
            return {"success": False, "error": f"未知工具: {tool_name}"}

        try:
            # ── 格式化工具：原地修改 ──
            if tool_name in ("thesis", "gov_doc", "tech_doc"):
                kwargs = {"target_docx": str(Path(target_path)),
                          "output_docx": str(Path(target_path))}
                if spec_path and Path(spec_path).exists():
                    kwargs["spec_docx"] = str(Path(spec_path))
                if tool_name == "thesis" and "spec_docx" not in kwargs:
                    return {"success": False, "error": "论文排版需要规范模板 (spec_path)"}
                if doc_type and tool_name in ("gov_doc", "tech_doc"):
                    kwargs["doc_type"] = doc_type

                result = tool.run(**kwargs)
                return {
                    "success": result.success,
                    "tool": tool_name,
                    "type": "format",
                    "fixed_count": result.metadata.get("fixed_count", 0),
                    "remaining": result.metadata.get("remaining", 0),
                    "issues": [{"code": i.get("code",""), "detail": i.get("detail","")}
                              for i in (result.issues or [])],
                }

            # ── 合同审查：返回报告 ──
            elif tool_name == "contract":
                kwargs = {"contract_docx": str(Path(target_path))}
                if spec_path and Path(spec_path).exists():
                    kwargs["clause_library"] = str(Path(spec_path))

                result = tool.run(**kwargs)
                report_text = ""
                if result.report_path and Path(result.report_path).exists():
                    report_text = Path(result.report_path).read_text(encoding="utf-8")

                return {
                    "success": result.success,
                    "tool": tool_name,
                    "type": "report",
                    "report": report_text,
                    "issues": result.issues,
                    "metadata": result.metadata,
                }

            # ── 翻译：输出新文件 ──
            elif tool_name == "translate":
                out = Path(target_path).parent / f"{Path(target_path).stem}_{target_lang}.docx"
                kwargs = {"source_docx": str(Path(target_path)),
                          "output_docx": str(out),
                          "target_lang": target_lang,
                          "mode": mode}
                if spec_path and Path(spec_path).exists():
                    kwargs["glossary"] = str(Path(spec_path))

                result = tool.run(**kwargs)
                return {
                    "success": result.success,
                    "tool": tool_name,
                    "type": "translate",
                    "output": str(out) if result.output_path else None,
                    "paragraphs": result.metadata.get("paragraphs", 0),
                }

            else:
                return {"success": False, "error": f"不支持的工具: {tool_name}"}

        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}

    def _follow_draft(self, slot: str) -> dict:
        """跟随 cc-switch（M7）：现场解析目标供应商（Key 仅内存，随请求发往其自身地址）。"""
        import follow_cc
        res = follow_cc.resolve(slot)
        if not res.get("ok"):
            msg = res.get("error") or "cc-switch 不可用"
            hint = res.get("hint") or ""
            return {"error": f"{msg}（{hint}）" if hint else msg}
        models = res.get("models") or []
        return {
            "provider": f"cc-switch:{slot}",
            "base_url": res["base_url"],
            "model": res.get("model") or (models[0] if models else ""),
            "api_mode": res.get("protocol") or "chat_completions",
            "api_key": res.get("key") or "no-key-local",
            "source_key": "follow",
        }

    def _test_follow(self, slot: str, model: str = "") -> dict:
        """未保存的跟随草稿做一次连通性测试。"""
        draft = self._follow_draft(slot)
        if draft.get("error"):
            return {"ok": False, "error": draft["error"]}
        if model:
            draft["model"] = model
        if not draft.get("model"):
            return {"ok": False, "error": "该槽位没有可用的模型名：请在 cc-switch 里配置默认模型，或在此手动填写"}
        return self._test_llm(draft)

    def _profile_draft(self, profile_id: str) -> dict:
        """按供应商 id 组装「测试连接 / 拉模型」草稿（Key 归属校验 + 无 Key 端点占位 + 跟随解析）。"""
        prof = config_store.get_llm_provider(profile_id)
        if not prof:
            return {"error": "供应商不存在"}
        if prof.get("source") == "follow":
            draft = self._follow_draft(prof.get("follow_slot") or "claude")
            if draft.get("error"):
                return draft
            if prof.get("model") or prof.get("models"):
                draft["model"] = prof.get("model") or prof["models"][0]
            return draft
        models = prof.get("models") or []
        cfg = {
            "provider": prof.get("provider") or prof.get("id") or "",
            "base_url": prof.get("base_url") or "",
            "model": prof.get("model") or (models[0] if models else ""),
            "api_mode": prof.get("protocol") or "chat_completions",
            "api_key": config_store.stored_key_for_profile(prof.get("base_url") or "", profile_id),
            "source_key": "config",
        }
        if not cfg["api_key"] and (
            prof.get("source") in ("local", "route")
            or config_store.is_local_base_url(prof.get("base_url") or "")
        ):
            # 无 Key 端点（本机模型 / cc-switch 路由 / http本机地址的自定义条目）：
            # 占位值满足 SDK，端点自行鉴权（M3 端到端口径对齐 validate_base_url）
            cfg["api_key"] = "no-key-local"
        return cfg

    def _test_llm(self, cfg: dict) -> dict:
        """用传入配置（不落盘）发一次最小请求验证连通性。未传 key 则回退当前生效 key。"""
        from llm_client import LLMClient, AnthropicMessagesClient

        provider = cfg.get("provider") or ""
        prov = llm_providers.get_provider(provider) or {}
        api_mode = cfg.get("api_mode") or prov.get("api_mode", "chat_completions")
        test_cfg = {
            "provider": provider,
            "base_url": cfg.get("base_url") or prov.get("base_url", ""),
            "model": cfg.get("model") or prov.get("default_model", ""),
            "api_key": (cfg.get("api_key") or "").strip(),
            "api_mode": api_mode,
            "source_key": "config",
        }
        if not test_cfg["api_key"]:
            # 允许"用已存 key 测新 model"：仅当接口地址与已存配置一致才回退已存 key——
            # 绝不把已存 key 发往请求方指定的其它地址（安全审查 C1）
            test_cfg["api_key"] = config_store.stored_key_for(test_cfg["base_url"])
        if not test_cfg["api_key"]:
            return {"ok": False, "error": "未提供 API key"}
        if not test_cfg["base_url"] or not test_cfg["model"]:
            return {"ok": False, "error": "缺少 base_url 或 model"}
        try:
            client_cls = AnthropicMessagesClient if api_mode == "anthropic_messages" else LLMClient
            client = client_cls(config=test_cfg, max_retries=1, timeout=20)
            msg = client.chat([{"role": "user", "content": "ping"}], temperature=0)
            api_mode_name = "Anthropic Messages" if api_mode == "anthropic_messages" else "OpenAI 兼容"
            return {"ok": True, "model": test_cfg["model"],
                    "api_mode": api_mode, "api_mode_name": api_mode_name,
                    "sample": (msg.get("content") or "")[:40]}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _chat(self, messages):
        """简单 LLM 对话（无工具）—— 收敛到统一 llm_client。"""
        client = get_client()
        if not client.configured:
            return {"reply": client.not_configured_message(), "tool_calls": None}

        system = IDENTITY_PROMPT + """

当前入口为纯文本对话，没有提供文档处理工具。
可以说明身份、理解排版需求和回答相关问题；需要实际处理文档时，引导用户在排版对话中提交文件与要求。
禁止宣称已修改文档、已验证产物或生成下载文件。消息含 [已上传: ...] 时不要重复索要该文件。
用简洁中文回复，仅在内容需要时使用 Markdown 分段；普通问候不使用标题或功能列表。"""

        api_messages = [{"role": "system", "content": system}] + [
            {"role": m["role"].replace("agent", "assistant"), "content": m["content"]}
            for m in messages[-10:] if m.get("content")
        ]

        try:
            msg = client.chat(api_messages, temperature=0.3)
            return {"reply": msg.get("content", ""), "tool_calls": None}
        except LLMNotConfiguredError as e:
            return {"reply": str(e), "tool_calls": None}
        except Exception as e:
            return {"reply": f"LLM 调用失败: {e}", "tool_calls": None}


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """多线程 HTTP Server — 可并发处理多个请求。"""
    daemon_threads = True  # 主线程退出时自动清理工作线程

    def handle_error(self, request, client_address):
        """全局异常处理——不崩溃。"""
        import traceback
        print(f"[ERROR] {client_address}:")
        traceback.print_exc()


def _port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """探测端口是否已被监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


if __name__ == "__main__":
    import socketserver

    # 文件启动日志：app 用 CREATE_NO_WINDOW spawn，stdout 不可见；写文件才能诊断
    _LOG = Path(__file__).resolve().parent.parent / "startup.log"

    def _slog(msg):
        try:
            with open(_LOG, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}][pid={os.getpid()}] {msg}\n")
        except Exception:
            pass

    _slog("=== server.py __main__ entered ===")

    # 启动清扫（2026-11-06）：上次进程遗留的 working/waiting/blocked 一律打成
    # failed/interrupted。不清扫，崩溃重启后 UI 会永远显示"正在处理"。
    try:
        from host import tasks as _tasks
        _n = _tasks.sweep_stale()
        if _n:
            _slog(f"启动清扫：{_n} 个遗留任务标记为 failed/interrupted")
    except Exception as _e:  # noqa: BLE001 — 清扫失败不阻断启动
        _slog(f"启动清扫失败（忽略）：{_e!r}")

    class ThreadedServer(socketserver.ThreadingMixIn, HTTPServer):
        daemon_threads = True
        # 独占绑定：未知端口占用一律 fail-closed，绝不按端口杀进程。
        allow_reuse_address = False

    HOST, PORT = "127.0.0.1", int(os.environ.get("EARLYZ_PORT", "8765"))

    try:
        allow_unmanaged = os.environ.get("EARLYZ_ALLOW_UNMANAGED") == "1"
        parent_watchdog_required = os.name == "nt" and not allow_unmanaged
        if parent_watchdog_required and not all(
            os.environ.get(name)
            for name in (
                "EARLYZ_PARENT_PID",
                "EARLYZ_PARENT_CREATED",
                "EARLYZ_LIFECYCLE_TOKEN",
            )
        ):
            _slog("FATAL: managed lifecycle environment is incomplete")
            print("[startup] FATAL: 缺少父 App 生命周期凭据，拒绝启动本地服务")
            sys.exit(1)
        watchdog_started = start_parent_watchdog() if parent_watchdog_required else False
        _slog(f"parent watchdog started={watchdog_started}")
        if parent_watchdog_required and not watchdog_started:
            _slog("FATAL: parent watchdog verification failed; refusing to bind")
            print("[startup] FATAL: 父 App 身份校验失败，拒绝启动本地服务")
            sys.exit(1)
        if _port_in_use(PORT, HOST):
            _slog(f"FATAL: :{PORT} already in use; refusing to terminate unknown owner")
            print(f"[startup] FATAL: :{PORT} 已被占用，拒绝终止未知进程")
            sys.exit(1)

        server = None
        for attempt in range(10):
            try:
                server = ThreadedServer((HOST, PORT), Handler)
                break
            except OSError as e:
                _slog(f"bind :{PORT} failed ({attempt + 1}/10): {e}")
                print(f"[startup] bind :{PORT} failed ({attempt + 1}/10): {e}")
                time.sleep(0.5)
        if server is None:
            _slog(f"FATAL: 无法绑定 :{PORT}")
            print(f"[startup] FATAL: 无法绑定 :{PORT}，仍被其他进程占用")
            sys.exit(1)

        _slog(f"bound :{PORT}, serving now")
        print(f"早睡 (EarlyZ) running on http://{HOST}:{PORT}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down...")
            server.shutdown()
        _slog("serve_forever returned (shutdown)")
    except SystemExit:
        raise
    except BaseException as e:
        import traceback
        _slog(f"CRASH: {e!r}\n{traceback.format_exc()}")
        raise
