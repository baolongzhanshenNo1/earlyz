"""M2：无 Key 端点（local/route）与代理豁免——LLMClient 行为测试。"""

import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[1] / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from config_store import is_local_base_url
from llm_client import LLMClient, LLMNotConfiguredError


def _cfg(**over):
    cfg = {"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1",
           "model": "qwen2.5:7b", "api_key": "", "source_key": "none", "source": "local"}
    cfg.update(over)
    return cfg


def test_is_local_base_url_rules():
    assert is_local_base_url("http://127.0.0.1:11434/v1")
    assert is_local_base_url("http://localhost:1234/v1")
    assert is_local_base_url("http://192.168.1.50:8000/v1")
    assert is_local_base_url("http://10.0.0.9/v1")
    assert is_local_base_url("http://172.16.5.5/v1")
    assert is_local_base_url("http://172.31.255.1/v1")
    assert not is_local_base_url("http://172.32.0.1/v1")  # 172.32 不在私网段
    assert not is_local_base_url("https://api.deepseek.com/v1")
    assert not is_local_base_url("")
    assert not is_local_base_url("garbage")


def test_keyless_local_client_configured_without_key():
    client = LLMClient(_cfg())
    assert client.keyless is True
    assert client.configured is True
    client._ensure()  # 不抛（无 Key 端点放行）


def test_keyless_route_client_localhost_trust_env_off():
    client = LLMClient(_cfg(source="route", base_url="http://127.0.0.1:15721/v1", model="m"))
    assert client.keyless is True and client.configured is True
    # 本机端点：SDK 内层 httpx 不读环境代理
    hc = getattr(client._client, "_client", None)
    assert hc is not None and getattr(hc, "trust_env", True) is False


def test_cloud_client_without_key_still_raises():
    client = LLMClient(_cfg(source="custom", api_key="", base_url="https://api.example.com/v1"))
    assert client.keyless is False
    assert client.configured is False
    with pytest.raises(LLMNotConfiguredError):
        client._ensure()


def test_custom_source_local_url_is_keyless():
    """M3 端到端发现：自定义来源 + http本机地址同样免 Key（与 validate_base_url 同口径）。"""
    client = LLMClient(_cfg(source="custom", base_url="http://127.0.0.1:28901/v1", model="mock-small"))
    assert client.keyless is True
    assert client.configured is True
    client._ensure()  # 不抛
    # 超时同样放宽（本机端点）
    assert LLMClient(
        _cfg(source="custom", base_url="http://127.0.0.1:28901/v1"), timeout=60.0
    )._timeout == 180.0


def test_local_timeout_bumped_but_explicit_kept():
    assert LLMClient(_cfg(), timeout=60.0)._timeout == 180.0   # 本地默认放宽
    assert LLMClient(_cfg(), timeout=30.0)._timeout == 30.0    # 显式传入不被改写
