"""M6：脱敏回归——Key 不进日志 / 错误消息 / 导出口 / 磁盘明文。

断言的对象是「真出事会泄露 Key 的路径」：
公开配置、settings.json、.secure 密文、导出文件、HTTP 错误文本、日志。
"""

import json
import logging
import sys
from pathlib import Path

import httpx
import pytest
import respx

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import config_store  # noqa: E402
import llm_client  # noqa: E402

KEY = "sk-" + "REDACT-TEST-1234567890"


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config_store, "LEGACY_LLM_PATH", tmp_path / "llm_config.json")
    monkeypatch.setattr(config_store, "_LAST_GOOD_DISK", None)
    yield tmp_path


def _cfg(**kw) -> dict:
    base = {"provider": "custom", "source": "custom", "protocol": "chat_completions",
            "base_url": "https://api.example.com/v1", "model": "m", "api_key": KEY}
    base.update(kw)
    return base


def _put_provider() -> None:
    config_store.upsert_llm_provider({
        "name": "脱敏样例", "source": "custom",
        "base_url": "https://api.example.com/v1", "models": ["m"],
    }, api_key=KEY)


def test_public_config_never_contains_key(tmp_path):
    _put_provider()
    dump = json.dumps(config_store.public_config(), ensure_ascii=False)
    assert KEY not in dump
    pub = config_store.public_config()
    assert pub["key_hint"].endswith(KEY[-4:])   # 只给尾 4 位提示
    assert len(pub["key_hint"]) < len(KEY)


def test_settings_and_secure_store_never_contain_plaintext(tmp_path):
    _put_provider()
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert KEY.encode() not in p.read_bytes(), f"明文 Key 落入 {p.name}"


def test_export_file_has_no_key(tmp_path):
    _put_provider()
    out = config_store.export_public_config(tmp_path / "exports")
    text = out.read_text(encoding="utf-8")
    assert KEY not in text
    assert "不含任何 API Key" in text
    assert "脱敏样例" in text            # 结构仍在（用户自查有意义）


def test_http_error_text_and_logs_never_contain_key(caplog):
    """401 路径：异常文本与日志都不得回显 Key。"""
    with caplog.at_level(logging.DEBUG):
        with respx.mock(assert_all_called=False) as mock:
            mock.post("https://api.example.com/v1/chat/completions").mock(
                return_value=httpx.Response(401, json={"error": {"message": "Invalid API key"}}))
            client = llm_client.LLMClient(_cfg())
            with pytest.raises(Exception) as ei:
                client.chat([{"role": "user", "content": "hi"}])
    assert KEY not in str(ei.value)
    assert KEY not in repr(ei.value)
    assert KEY not in caplog.text


def test_error_normalizer_keeps_keys_out():
    """_http_error_text 只回状态码 + 服务端 detail，不回请求头/Key。"""
    class _Resp:
        status_code = 403
        def json(self):
            return {"detail": "forbidden"}

    class _Err(Exception):
        response = _Resp()

    _Err.__name__ = "HTTPStatusError"
    txt = llm_client._http_error_text(_Err())
    assert KEY not in txt and "403" in txt and "forbidden" in txt


def test_unconfigured_message_is_plain():
    """未配置 Key 的报错不含任何疑似 Key 片段。"""
    with pytest.raises(llm_client.LLMNotConfiguredError) as ei:
        llm_client.LLMClient(_cfg(api_key="")).chat([{"role": "user", "content": "hi"}])
    assert "sk-" not in str(ei.value)
