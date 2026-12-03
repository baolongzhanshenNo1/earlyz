"""排版 Agent 身份的模型请求回归；不调用真实模型、不读凭据、不写用户数据库。"""
from copy import deepcopy
import importlib

import pytest


IDENTITY_HEADER = "你是「早睡」（EarlyZ），AI 排版 Agent。"
OLD_REPLY = "你好！我是早睡，文档智能排版助手。"


@pytest.fixture
def agent_modules(monkeypatch, tmp_path):
    data_dir = tmp_path / "identity-data"
    monkeypatch.setenv("EARLYZ_DATA_DIR", str(data_dir))
    ag = importlib.import_module("api.agent_loop")
    server = importlib.import_module("api.server")

    # 包导入/脚本导入可能产生两个模块身份，两边都隔离，禁止落进真实数据目录。
    for name in ("host.artifacts", "api.host.artifacts"):
        module = importlib.import_module(name)
        monkeypatch.setattr(module, "DATA_DIR", data_dir)
        monkeypatch.setattr(module, "OUTPUT", data_dir / "output")
        monkeypatch.setattr(module, "UPLOADS", data_dir / "uploads")
    for name in ("host.audit", "api.host.audit"):
        module = importlib.import_module(name)
        monkeypatch.setattr(module, "DATA_DIR", data_dir)
        monkeypatch.setattr(module, "prune_prompt_snapshots", lambda **kw: None)
        monkeypatch.setattr(module, "record_prompt_snapshot", lambda *a, **kw: None)
    for name in ("config_store", "api.config_store"):
        module = importlib.import_module(name)
        monkeypatch.setattr(module, "get_settings", lambda namespace: {})

    monkeypatch.setattr(ag, "_DATA_DIR", data_dir)
    monkeypatch.setattr(ag, "OUTPUT", data_dir / "output")
    monkeypatch.setattr(ag, "_record_task_event", lambda *a, **kw: None)
    monkeypatch.setattr(ag, "_record_tool_call", lambda *a, **kw: None)

    # 测试只截取送往模型的请求；任何真实网络调用都应立即失败。
    def no_network(*args, **kwargs):
        raise AssertionError("identity regression must not call the network")

    import httpx
    import urllib.request
    import time

    monkeypatch.setattr(httpx.Client, "send", no_network)
    monkeypatch.setattr(httpx.AsyncClient, "send", no_network)
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return ag, server


class CapturingClient:
    """纯请求捕获器，空响应不是生成质量证据。"""
    configured = True

    def __init__(self):
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((deepcopy(messages), kwargs))
        return {"role": "assistant", "content": "", "tool_calls": []}

    def chat_stream(self, messages, **kwargs):
        self.calls.append((deepcopy(messages), kwargs))
        yield {"type": "message", "message": {
            "role": "assistant", "content": "", "tool_calls": [],
        }}

    def get_task_stats(self, task_id):
        return None


def assert_identity(prompt):
    assert prompt.startswith(IDENTITY_HEADER)
    assert "不要自称「排版助手」" in prompt
    assert "历史回复" in prompt
    assert "执行格式修改" in prompt
    assert "实际提供的工具" in prompt
    assert "未执行" in prompt
    assert "1—2句" in prompt
    assert "内部工具名" in prompt


@pytest.mark.parametrize("expert_mode", [False, True])
def test_mode_prompts_share_identity(agent_modules, expert_mode):
    ag, _ = agent_modules
    prompt = ag.SYSTEM_PROMPT_EXPERT if expert_mode else ag.SYSTEM_PROMPT
    assert_identity(prompt)
    assert "compile_format" in prompt
    assert "apply_suggested_fixes" in ag.SYSTEM_PROMPT
    assert "apply_operations" in ag.SYSTEM_PROMPT_EXPERT


@pytest.mark.parametrize("entry", ["sync", "stream"])
@pytest.mark.parametrize("engine_mode", ["local", "cloud"])
@pytest.mark.parametrize("expert_mode", [False, True])
def test_real_agent_entries_send_identity(
    agent_modules, monkeypatch, entry, engine_mode, expert_mode,
):
    ag, _ = agent_modules
    client = CapturingClient()
    monkeypatch.setattr(ag, "create_client", lambda *args, **kwargs: client)
    history = [{"role": "agent", "content": OLD_REPLY}]
    kwargs = {
        "history": history, "engine_mode": engine_mode,
        "expert_mode": expert_mode, "task_id": "identity-offline-test",
        "max_iters": 1,
    }
    if entry == "sync":
        ag.run_agent("你好", None, **kwargs)
    else:
        events = list(ag.run_agent_stream("你好", None, **kwargs))
        assert events[-1]["type"] == "done"
    assert len(client.calls) == 1
    messages, options = client.calls[0]
    assert_identity(messages[0]["content"])
    assert messages[-1] == {"role": "user", "content": "你好"}
    # 历史原文不篡改，API role 仍用 assistant；产品身份只在系统约束中纠正。
    assert {"role": "assistant", "content": OLD_REPLY} in messages
    assert history == [{"role": "agent", "content": OLD_REPLY}]
    tool_names = {tool["function"]["name"] for tool in options["tools"]}
    assert ("apply_operations" in tool_names) is expert_mode


@pytest.mark.parametrize("expert_mode", [False, True])
def test_identity_does_not_drop_uploaded_context(agent_modules, tmp_path, expert_mode):
    ag, _ = agent_modules
    messages = ag._build_msgs(
        "按模板排版", tmp_path / "论文.docx", None,
        tmp_path / "规范模板.docx", expert_mode=expert_mode,
    )
    assert_identity(messages[0]["content"])
    notices = "\n".join(m["content"] for m in messages if m["role"] == "system")
    assert "[已上传: 论文.docx]" in notices
    assert "[模板已就绪]" in notices
    assert "必须调用 compile_format" in notices
    assert messages[-1]["content"].endswith("按模板排版")


def test_legacy_chat_uses_same_identity_without_false_execution(agent_modules, monkeypatch):
    _, server = agent_modules
    client = CapturingClient()
    monkeypatch.setattr(server, "get_client", lambda: client)
    history = [
        {"role": "agent", "content": OLD_REPLY},
        {"role": "user", "content": "你好"},
    ]
    result = server.Handler._chat(None, history)
    assert result["tool_calls"] is None
    assert len(client.calls) == 1
    messages, _ = client.calls[0]
    assert_identity(messages[0]["content"])
    assert "当前入口为纯文本对话" in messages[0]["content"]
    assert "禁止宣称已修改文档" in messages[0]["content"]
    assert "- 翻译文档" not in messages[0]["content"]
    assert "- 审查合同" not in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "你好"}
