# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# This suite covers the runner select loop, shutdown order and exit codes.
# Fake processes record stop calls so the tests can assert the same order
# as Runner.pm even when a child already exited. The signal tests install
# a captured handler instead of signalling the test process, and the exit
# code tests write the result JSON files the worker later reads.
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import json
import os
import signal
from pathlib import Path

import pytest
from os_autoinst import vars
from os_autoinst.isotovideo import command_handler, runner


@pytest.fixture(autouse=True)
def clean_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.clear_vars()
    monkeypatch.chdir(tmp_path)


class FakeStream:
    def __init__(self) -> None:
        self.written = b""
        self.closed = False

    def fileno(self) -> int:
        return 3

    def sendall(self, data: bytes) -> None:
        self.written += data

    def close(self) -> None:
        self.closed = True


class FakeHandler:
    def __init__(self) -> None:
        self.cmd_srv_fd = "cmd-fd"
        self.backend_out_fd = "backend-fd"
        self.timeout = None
        self.tags = None
        self.processed: list[tuple[object, object]] = []
        self.backend_replies: list[object] = []
        self.asserted = 0
        self.stopped = 0
        self.emitted: list[tuple[str, tuple[object, ...]]] = []

    def process_command(self, fd: object, command: object) -> None:
        self.processed.append((fd, command))

    def send_to_backend_requester(self, data: object) -> None:
        self.backend_replies.append(data)

    def check_asserted_screen(self) -> None:
        self.asserted += 1

    def stop_command_processing(self) -> None:
        self.stopped += 1

    def emit(self, event: str, *args: object) -> None:
        self.emitted.append((event, args))


class FakeProcess:
    def __init__(self, running: bool = True) -> None:
        self.pid = 42
        self.running = running
        self.stopped = 0
        self.callbacks: dict[str, object] = {}

    def is_running(self) -> bool:
        return self.running

    def stop(self) -> None:
        self.stopped += 1
        self.running = False

    def once(self, event: str, callback: object) -> None:
        self.callbacks[event] = callback


class FallbackProcess:
    def once(self, callback: object) -> None:
        self.callback = callback


class FakeBackend:
    def __init__(self) -> None:
        self.process = FakeProcess()
        self.cmd_fd = "cmd"
        self.rsp_fd = "rsp"
        self.started = 0
        self.stopped = 0

    def start_vm(self) -> int:
        self.started += 1
        return 1

    def stop(self) -> None:
        self.stopped += 1


def test_write_stream_and_fileno(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = FakeStream()
    runner._write_stream(stream, b"GO\n")
    assert stream.written == b"GO\n"
    read_fd, write_fd = os.pipe()
    runner._write_stream(write_fd, b"x")
    assert os.read(read_fd, 1) == b"x"
    os.close(read_fd)
    os.close(write_fd)
    assert runner._fileno_of(stream) == 3
    assert runner._fileno_of(7) == 7


def make_runner(monkeypatch: pytest.MonkeyPatch) -> tuple[runner.Runner, FakeHandler, FakeStream]:
    instance = runner.Runner()
    handler = FakeHandler()
    stream = FakeStream()
    instance.command_handler = handler  # type: ignore[assignment]
    instance.testfd = stream
    return instance, handler, stream


def test_run_requires_initialization() -> None:
    with pytest.raises(RuntimeError, match="runner not initialized"):
        runner.Runner().run()


def test_run_empty_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, stream = make_runner(monkeypatch)

    def select_once(read, write, error, timeout):
        instance.loop = 0
        return [], [], []

    monkeypatch.setattr(runner.select, "select", select_once)
    assert instance.run() == 0
    assert stream.written == b"GO\n"
    assert handler.stopped == 1


def test_run_reads_and_checks_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, stream = make_runner(monkeypatch)
    handler.tags = []
    calls = 0

    def select_twice(read, write, error, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            return [stream], [], []
        instance.loop = 0
        return [], [], []

    monkeypatch.setattr(runner.select, "select", select_twice)
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: {"cmd": "status"})
    assert instance.run() == 0
    assert handler.processed == [(stream, {"cmd": "status"})]
    assert handler.asserted >= 1


def test_run_interleaved(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, stream = make_runner(monkeypatch)
    captured: list[list[object]] = []
    monkeypatch.setattr(runner.ipc, "set_interleaved_command_handler", captured.append)
    calls = 0

    def select_interleaved(read, write, error, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            captured[0].append([{"cmd": "interleaved"}, stream])
            return [], [], []
        instance.loop = 0
        return [], [], []

    monkeypatch.setattr(runner.select, "select", select_interleaved)
    instance.run()
    assert handler.processed == [(stream, {"cmd": "interleaved"})]


def test_await_autotest_completion_drains_a_queued_message(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, stream = make_runner(monkeypatch)
    handler.cmd_srv_fd = 2
    instance.eof_before_tests_done = True
    selections = 0

    def select_once(read, write, error, timeout):
        nonlocal selections
        selections += 1
        return ([2], [], []) if selections == 1 else ([], [], [])

    def process_command(fd: object, command: object) -> None:
        handler.processed.append((fd, command))
        instance.testfd = None

    monkeypatch.setattr(runner.select, "select", select_once)
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: {"cmd": "tests_done"})
    monkeypatch.setattr(handler, "process_command", process_command)

    instance._await_autotest_completion()

    assert handler.processed == [(2, {"cmd": "tests_done"})]

    instance.testfd = stream
    monkeypatch.setattr(runner.select, "select", lambda *args: ([], [], []))
    instance._await_autotest_completion()

    times = iter([0.0, 2.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(times))
    instance._await_autotest_completion()

    instance.command_handler = None
    instance._await_autotest_completion()


def test_read_response(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    instance.command_handler = None
    instance._read_response({"cmd": "x"}, "fd")

    handler = FakeHandler()
    handler.cmd_srv_fd = 2
    instance.command_handler = handler  # type: ignore[assignment]
    instance.testfd = FakeStream()
    instance._read_response(None, 1)
    assert instance.loop == 0
    instance.loop = 1
    instance._read_response(None, instance.testfd)
    assert instance.eof_before_tests_done and instance.loop == 0

    instance.loop = 1
    instance._read_response({"rsp": "reply"}, "backend-fd")
    assert handler.backend_replies == [{"ret": "reply"}]
    instance._read_response({"cmd": "status"}, "test-fd")
    assert handler.processed == [("test-fd", {"cmd": "status"})]


def test_backend_response_eof_is_ignored_while_the_backend_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, _stream = make_runner(monkeypatch)
    handler.backend_out_fd = 9
    handler.cmd_srv_fd = 2
    process = type("Process", (), {"poll": lambda self: None})()
    backend = type("Backend", (), {"process": process})()
    instance.backend = backend  # type: ignore[assignment]

    instance._read_response(None, handler.backend_out_fd)
    assert instance.loop == 1
    assert not instance.eof_before_tests_done

    process.poll = lambda: 1
    instance._read_response(None, handler.backend_out_fd)
    assert instance.loop == 0


def test_process_readable_stops_on_none(monkeypatch: pytest.MonkeyPatch) -> None:
    instance, handler, stream = make_runner(monkeypatch)
    handler.cmd_srv_fd = 2
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: None)
    instance._process_readable([stream, handler.cmd_srv_fd], [])
    assert len(handler.processed) == 0
    assert instance.loop == 0


def test_prepare(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    calls: list[str] = []
    monkeypatch.setattr(instance, "checkout_code", lambda: calls.append("checkout"))
    monkeypatch.setattr(runner.autotest, "ensure_perl_host", lambda: calls.append("perl-host"))
    vars.set_var("CASEDIR", "/cases")
    monkeypatch.setattr(instance, "load_schedule", lambda: calls.append("schedule"))
    monkeypatch.setattr(instance, "start_server", lambda: calls.append("server"))
    monkeypatch.setattr(runner.testapi, "init", lambda: calls.append("testapi"))
    monkeypatch.setattr(runner.needle, "init", lambda: calls.append("needle"))
    monkeypatch.setattr(runner.runtime_vars, "save_vars", lambda: calls.append("save"))
    instance.prepare()
    assert calls == ["checkout", "perl-host", "schedule", "server", "testapi", "needle", "save"]

    vars.set_var("CASEDIR", None)
    calls.clear()
    instance.prepare()
    assert "perl-host" not in calls, "no Perl host without a case directory"


def test_load_schedule_and_start_server(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    calls: list[object] = []
    monkeypatch.setattr(runner.autotest, "set_distri", calls.append)
    monkeypatch.setattr(runner.utils, "load_test_schedule", lambda: calls.append("schedule"))
    instance.load_schedule()
    assert len(calls) == 2

    process = type("Process", (), {"port": 1234})()
    monkeypatch.setattr(runner.commands, "start_server", lambda port: (process, "fd"))
    vars.set_var("QEMUPORT", 15222)
    instance.start_server()
    assert instance.cmd_srv_port == 1234
    assert instance.cmd_srv_fd == "fd"


def test_start_autotest_and_create_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    process = FakeProcess()
    monkeypatch.setattr(runner.autotest, "start_process", lambda: (process, "fd"))
    instance.start_autotest()
    assert instance.testprocess is process and instance.testfd == "fd"

    backend = FakeBackend()
    monkeypatch.setattr(runner.driver, "Driver", lambda name: backend)
    monkeypatch.setattr(runner.command_handler, "set_backend", lambda value: None)
    instance.create_backend()
    assert instance.backend is backend
    assert backend.started == 1


def test_handle_commands_and_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    with pytest.raises(RuntimeError, match="backend not created"):
        instance.handle_commands()

    instance.backend = FakeBackend()
    instance.testprocess = FakeProcess()
    instance.cmd_srv_process = FakeProcess()
    instance.setup_signal_handler = lambda: None
    instance.handle_commands()
    assert instance.command_handler is not None
    for process in (instance.testprocess, instance.cmd_srv_process):
        process.callbacks["collected"]()
        assert instance.loop == 0

    instance.loop = 1
    instance._watch(None, lambda: None)
    fallback = FallbackProcess()
    instance._watch(fallback, "cb")
    assert fallback.callback == "cb"
    instance._watch(object(), lambda: None)


def test_eof_before_tests_done_keeps_processing_a_queued_tests_done(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    stream = FakeStream()
    instance.testfd = stream
    handler = FakeHandler()
    handler.cmd_srv_fd = 2
    instance.command_handler = handler  # type: ignore[assignment]
    responses = {stream: None, handler.cmd_srv_fd: {"cmd": "tests_done"}}
    monkeypatch.setattr(runner.ipc, "read_json", lambda fd: responses[fd])

    instance._process_readable([stream, handler.cmd_srv_fd], [])

    assert handler.processed == [(handler.cmd_srv_fd, {"cmd": "tests_done"})]
    assert instance.loop == 0


def test_tests_done_and_signal_event(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    stream = FakeStream()
    instance.testfd = stream
    stopped: list[bool] = []
    monkeypatch.setattr(instance, "stop_autotest", lambda: stopped.append(True))
    instance._on_tests_done()
    assert stream.closed and instance.testfd is None and instance.loop == 0
    assert stopped == [True]
    instance._on_tests_done()

    backend = FakeBackend()
    instance.backend = backend
    calls: list[str] = []
    monkeypatch.setattr(instance, "stop_commands", calls.append)
    with pytest.raises(SystemExit):
        instance._on_signal_event(None, "TERM")
    assert backend.stopped == 1 and calls == ["received signal TERM"]

    instance.backend = None
    with pytest.raises(SystemExit):
        instance._on_signal_event(None, "INT")


def test_signal_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    messages: list[str] = []
    monkeypatch.setattr(runner.state, "serialize_state", lambda *args, **kwargs: messages.append(str(args)))
    instance.loop = 1
    instance._signal_handler(signal.SIGTERM)
    assert instance.loop == 0

    handler = FakeHandler()
    instance.command_handler = handler  # type: ignore[assignment]
    instance._signal_handler(signal.SIGINT)
    assert handler.emitted == [("signal", ("SIGINT",))]
    assert len(messages) == 2

    instance.command_handler = None
    instance._signal_handler(signal.SIGHUP)

    registered: list[object] = []
    monkeypatch.setattr(runner.signal, "signal", lambda sig, callback: registered.append(callback))
    instance.setup_signal_handler()
    instance.loop = 1
    registered[0](signal.SIGTERM, None)  # type: ignore[operator]
    assert instance.loop == 0


class FakeServer:
    def __init__(self, running: bool = True) -> None:
        self.running = running
        self.stopped = 0
        self.pid = 99

    def is_running(self) -> bool:
        return self.running

    def stop(self) -> None:
        self.stopped += 1


def test_stop_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    instance.stop_commands("reason")

    process = FakeServer(running=False)
    instance.cmd_srv_process = process
    instance.stop_commands("reason")

    process = FakeServer()
    instance.cmd_srv_process = process
    instance.cmd_srv_port = 1234
    instance.stop_commands("other")
    assert process.stopped == 1 and instance.cmd_srv_process is None

    process = FakeServer()
    instance.cmd_srv_process = process
    instance.cmd_srv_port = 1234
    vars.set_var("JOBTOKEN", "token")
    urls: list[str] = []
    monkeypatch.setattr(
        runner.urllib.request,
        "urlopen",
        lambda request, timeout: urls.append(request.full_url) or type("R", (), {"close": lambda self: None})(),
    )
    instance.stop_commands("test execution ended")
    assert urls[0].endswith("/token/broadcast")

    process = FakeServer()
    instance.cmd_srv_process = process
    instance.cmd_srv_port = 1234
    monkeypatch.setattr(
        runner.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(OSError("down")),
    )
    instance.stop_commands("test execution ended")


def test_stop_autotest() -> None:
    instance = runner.Runner()
    instance.stop_autotest()
    process = FakeProcess()
    instance.testprocess = process
    instance.stop_autotest()
    assert process.stopped == 1 and instance.testprocess is None
    process = FakeProcess(running=False)
    instance.testprocess = process
    instance.stop_autotest()
    assert process.stopped == 0


def test_checkout_code(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    calls: list[str] = []
    monkeypatch.setattr(runner.utils, "checkout_git_repo_and_branch", lambda variable: calls.append(variable))
    monkeypatch.setattr(runner.utils, "checkout_git_refspec", lambda directory, variable: ("url", "hash"))
    monkeypatch.setattr(runner.utils, "checkout_wheels", lambda case, wheels: calls.append(f"wheels:{case}:{wheels}"))
    vars.set_var("CASEDIR", "/cases")
    vars.set_var("WHEELS_DIR", "/wheels")
    instance.checkout_code()
    assert calls == ["CASEDIR", "NEEDLES_DIR", "wheels:/cases:/wheels"]
    assert vars.get_var("PRODUCTDIR") == "/cases"
    assert vars.get_var("TEST_GIT_HASH") == "hash"

    vars.set_var("PRODUCTDIR", "/product")
    vars.set_var("WHEELS_DIR", None)
    calls.clear()
    instance.checkout_code()
    assert calls == ["CASEDIR", "NEEDLES_DIR", "wheels:/cases:None"]

    vars.set_var("CASEDIR", None)
    with pytest.raises(RuntimeError, match="CASEDIR"):
        instance.checkout_code()


def test_init_bmwqemu_and_init(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    calls: list[str] = []
    monkeypatch.setattr(runner.runtime_vars, "load_vars", lambda: calls.append("load"))
    instance._init_bmwqemu(["foo=bar", "not-an-assignment"])
    assert calls == ["load"]
    assert vars.get_var("FOO") == "bar"

    monkeypatch.setattr(instance, "prepare", lambda: calls.append("prepare"))
    monkeypatch.setattr(instance, "start_autotest", lambda: calls.append("autotest"))
    monkeypatch.setattr(instance, "create_backend", lambda: calls.append("backend"))
    instance.init([])
    assert calls[-3:] == ["prepare", "autotest", "backend"]


def test_exit_code_from_test_results(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    instance = runner.Runner()
    vars.set_var("RESULT_DIR", str(tmp_path / "results"))
    assert instance.exit_code_from_test_results() == runner.EXIT_STATUS_ERR_NO_TESTS
    results = tmp_path / "results"
    results.mkdir()
    (results / "result-1.json").write_text(json.dumps({"result": "fail"}), encoding="utf-8")
    assert instance.exit_code_from_test_results() == runner.EXIT_STATUS_ERR_FROM_TEST_RESULTS
    (results / "result-2.json").write_text(json.dumps({"result": "ok"}), encoding="utf-8")
    assert instance.exit_code_from_test_results() == runner.EXIT_STATUS_ERR_FROM_TEST_RESULTS
    (results / "result-1.json").write_text(json.dumps({"result": "softfail"}), encoding="utf-8")
    assert instance.exit_code_from_test_results() == runner.EXIT_STATUS_OK


def test_handle_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = runner.Runner()
    assert instance.handle_shutdown([1]) is None

    class ReplyBackend:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []
            self.fail_stop = False
            self.fail_state = False

        def send_json(self, data: dict[str, object]) -> object:
            self.calls.append(data)
            if data["cmd"] == "is_shutdown" and self.fail_state:
                raise OSError("no state")
            if data["cmd"] == "stop_vm" and self.fail_stop:
                raise OSError("no stop")
            return "down"

    backend = ReplyBackend()
    monkeypatch.setattr(command_handler, "get_backend", lambda: backend)
    assert instance.handle_shutdown([0]) == "down"

    backend.fail_stop = True
    assert instance.handle_shutdown([0]) == "down"
    assert backend.calls[-1]["cmd"] == "stop_vm"

    backend = ReplyBackend()
    backend.fail_state = True
    monkeypatch.setattr(command_handler, "get_backend", lambda: backend)
    assert instance.handle_shutdown([0]) is None


def test_ensure_valid_vars() -> None:
    with pytest.raises(RuntimeError, match="CASEDIR"):
        runner._ensure_valid_vars()
    vars.set_var("CASEDIR", "/x")
    runner._ensure_valid_vars()


def test_init_defaults_backend_to_qemu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    vars.clear_vars()
    runner.Runner()._init_bmwqemu([])

    assert vars.get_var("BACKEND") == "qemu"
