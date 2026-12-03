"""Word 渲染路径的进程钩子回归（2026-11-06）。

为什么不用真 PowerShell：真调用会触发 `_cleanup_orphan_word()`，可能碰到用户
自己开着的 Word。这里只验证**替换 subprocess.run → Popen 后语义不变**：
  1) 输出/返回码与原来一致；
  2) 钩子拿到 PID（取消时按 PID 树杀的依据）；
  3) 未挂钩子时行为不变（默认 None）。
"""
from __future__ import annotations

import contextlib

import pytest

from earlyz.validation import proc_track, renderers


class _FakeProc:
    pid = 4321

    def __init__(self, out: bytes = b"OK", err: bytes = b"", rc: int = 0):
        self.args = ["powershell"]
        self.returncode = rc
        self._out, self._err = out, err

    def communicate(self, timeout=None):
        return self._out, self._err


@pytest.fixture(autouse=True)
def _no_word_side_effects(monkeypatch):
    monkeypatch.setattr(renderers, "_cleanup_orphan_word", lambda *a, **k: None)
    monkeypatch.setattr(renderers, "_word_com_serialized",
                        lambda *a, **k: contextlib.nullcontext())
    yield
    proc_track.set_process_hook(None)


def test_popen_path_returns_output_and_reports_pid(monkeypatch):
    seen: list[int] = []
    monkeypatch.setattr(proc_track.subprocess, "Popen",
                        lambda *a, **k: _FakeProc(b"OK\n", b"", 0))
    renderers.set_process_hook(seen.append)
    try:
        out = renderers._run_powershell("Write-Output 'OK'", 30)
    finally:
        renderers.set_process_hook(None)
    assert "OK" in out
    assert seen == [4321]


def test_no_hook_keeps_old_behavior(monkeypatch):
    monkeypatch.setattr(proc_track.subprocess, "Popen",
                        lambda *a, **k: _FakeProc(b"OK\n", b"", 0))
    renderers.set_process_hook(None)
    assert "OK" in renderers._run_powershell("x", 30)


def test_nonzero_exit_with_ok_output_is_not_failure(monkeypatch):
    """既有语义：退出码非零但输出含 OK（Quit/RPC 噪声）不否掉已完成导出。"""
    monkeypatch.setattr(proc_track.subprocess, "Popen",
                        lambda *a, **k: _FakeProc(b"OK\n", b"boom", 1))
    renderers.set_process_hook(None)
    assert "OK" in renderers._run_powershell("x", 30)
