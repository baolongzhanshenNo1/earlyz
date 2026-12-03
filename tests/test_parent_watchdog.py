from __future__ import annotations


def test_wait_for_parent_uses_verified_kernel_handle_and_exits_after_signal():
    from api.parent_watchdog import INFINITE, _wait_for_windows_parent

    calls: list[tuple] = []


    def wait_for_single_object(handle: int, timeout: int) -> int:
        calls.append(("wait", handle, timeout))
        return 0

    def close_handle(handle: int) -> bool:
        calls.append(("close", handle))
        return True

    def exit_process(code: int) -> None:
        calls.append(("exit", code))

    assert _wait_for_windows_parent(
        123,
        wait_for_single_object=wait_for_single_object,
        close_handle=close_handle,
        exit_process=exit_process,
    )
    assert calls == [
        ("wait", 123, INFINITE),
        ("close", 123),
        ("exit", 0),
    ]


def test_start_watchdog_opens_and_validates_parent_synchronously_before_thread():
    from api.parent_watchdog import start_parent_watchdog

    calls: list[tuple] = []

    class FakeThread:
        def __init__(self, *, target, args, name, daemon):
            calls.append(("thread", target.__name__, args, name, daemon))

        def start(self):
            calls.append(("start",))

    assert start_parent_watchdog(
        parent_pid=42,
        expected_creation_time=999,
        open_parent=lambda pid: calls.append(("open", pid)) or 123,
        process_creation_time=lambda handle: calls.append(("created", handle)) or 999,
        close_handle=lambda handle: calls.append(("close", handle)) or True,
        thread_factory=FakeThread,
    )
    assert calls[:2] == [("open", 42), ("created", 123)]
    assert calls[2][0] == "thread"
    assert calls[2][2] == (123,)
    assert calls[3] == ("start",)


def test_start_watchdog_fails_closed_and_closes_handle_on_creation_mismatch():
    from api.parent_watchdog import start_parent_watchdog

    closed: list[int] = []
    assert not start_parent_watchdog(
        parent_pid=42,
        expected_creation_time=999,
        open_parent=lambda _pid: 123,
        process_creation_time=lambda _handle: 1000,
        close_handle=lambda handle: closed.append(handle) or True,
        thread_factory=lambda **_: (_ for _ in ()).throw(AssertionError("must not start thread")),
    )
    assert closed == [123]
