# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

"""Runner EOF handling regressions from the shutdown race."""
# ruff: file-ignore[private-member-access, unused-lambda-argument, undocumented-public-class, undocumented-public-method, undocumented-public-init, no-self-use, typing-only-third-party-import]

from __future__ import annotations

import pytest

from os_autoinst import log
from os_autoinst.isotovideo import cli, runner, utils


class FakeStream:
    def __init__(self) -> None:
        self.closed = False

    def fileno(self) -> int:
        return 3

    def close(self) -> None:
        self.closed = True


class FakeHandler:
    def __init__(self) -> None:
        self.cmd_srv_fd = 2
        self.backend_out_fd = 9
        self.processed: list[tuple[object, object]] = []

    def process_command(self, fd: object, command: object) -> None:
        self.processed.append((fd, command))


def make_runner() -> tuple[runner.Runner, FakeHandler]:
    instance = runner.Runner()
    instance.testfd = FakeStream()
    handler = FakeHandler()
    instance.command_handler = handler  # type: ignore[assignment]
    return instance, handler


def test_autotest_eof_keeps_processing_a_queued_tests_done(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler = make_runner()
    responses = {instance.testfd: None, handler.cmd_srv_fd: {"cmd": "tests_done"}}
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: responses[fd])

    instance._process_readable([instance.testfd, handler.cmd_srv_fd], [])

    assert handler.processed == [(handler.cmd_srv_fd, {"cmd": "tests_done"})]
    assert instance.loop == 0


def test_await_autotest_completion_drains_a_queued_message(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler = make_runner()
    instance.eof_before_tests_done = True
    selections = iter([[handler.cmd_srv_fd], [], []])

    def process_command(fd: object, command: object) -> None:
        handler.processed.append((fd, command))
        instance.testfd = None

    monkeypatch.setattr(runner.select, "select", lambda *args: (next(selections), [], []))
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: {"cmd": "tests_done"})
    monkeypatch.setattr(handler, "process_command", process_command)

    instance._await_autotest_completion()

    assert handler.processed == [(handler.cmd_srv_fd, {"cmd": "tests_done"})]

    instance.testfd = FakeStream()
    monkeypatch.setattr(runner.select, "select", lambda *args: ([], [], []))
    instance._await_autotest_completion()

    times = iter([0.0, 2.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(times))
    instance._await_autotest_completion()

    instance.command_handler = None
    instance._await_autotest_completion()


def test_await_autotest_completion_returns_when_all_readers_reached_eof() -> None:
    instance, handler = make_runner()
    instance.eof_before_tests_done = True
    instance.eof_fds.add(3)
    handler.cmd_srv_fd = None
    instance._await_autotest_completion()
    assert instance.testfd is not None


def test_backend_response_eof_is_ignored_while_the_backend_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler = make_runner()
    process = type("Process", (), {"poll": lambda self: None})()
    instance.backend = type("Backend", (), {"process": process})()  # type: ignore[assignment]

    instance._read_response(None, handler.backend_out_fd)
    assert instance.loop == 1
    assert not instance.eof_before_tests_done

    process.poll = lambda: 1
    instance._read_response(None, handler.backend_out_fd)
    assert instance.loop == 0


def test_autotest_eof_skips_the_shutdown_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class CliRunner:
        def __init__(self) -> None:
            self.testfd: object = FakeStream()
            self.eof_before_tests_done = True
            self.command_handler = object()
            self.calls: list[object] = []

        def stop_commands(self, reason: str) -> None:
            self.calls.append(f"stop-commands:{reason}")

        def stop_autotest(self) -> None:
            self.calls.append("stop-autotest")

        def handle_shutdown(self, return_code: list[int]) -> None:
            self.calls.append(("shutdown", return_code[0]))

    monkeypatch.setattr(cli.runtime_vars, "load_vars", lambda: None)
    monkeypatch.setattr(utils, "handle_generated_assets", lambda _handler, _clean: 0)
    monkeypatch.setattr(log, "diag", lambda *_args: None)
    instance = CliRunner()

    assert cli._handle_shutdown(instance, 0) == 0
    assert instance.calls == ["stop-commands:test execution ended", "stop-autotest", ("shutdown", 0)]
