# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, magic-value-comparison, too-many-arguments, unused-function-argument, unused-lambda-argument, unused-method-argument]
from __future__ import annotations

import re
from collections import deque

import pytest
from s3270_helpers import (
    Clock,
    ConsoleRecorder,
    ExpectResponder,
    FakeBackend,
    FakeProcess,
    install_expect,
    make_console,
    make_login_console,
)

from os_autoinst.console import local_xvnc, s3270
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.s3270 import (
    EMULATOR_ARGS,
    LOGIN_PROMPT,
    LOGIN_READY,
    S3270,
    STATUS_NAMES,
)


def test_send_3270_parses_status_lines_and_strips_data_prefix():
    console = make_console()
    process = FakeProcess("success\ndata: output\nterminal status\nok")
    console.connection = process  # type: ignore[assignment]

    result = console.send_3270("Connect(localhost)")

    assert console.in_buffer == "Connect(localhost)\n"
    assert process.stdin.written == "Connect(localhost)\n"
    assert process.stdin.flushes == 1
    assert result == {
        "command_status": "ok",
        "terminal_status": "terminal status",
        "command_output": ["success", "output"],
    }
    assert not console.out


def test_send_3270_flushes_trailing_newlines_and_accepts_any_status():
    console = make_console()
    console.connection = FakeProcess("")  # type: ignore[assignment]
    console.out = "line\n\nterminal status\nok\n"

    result = console.send_3270("Snap", command_status="any")

    assert result["command_status"] == "ok"
    assert result["command_output"] == ["line", ""]


def test_send_3270_rejects_an_unknown_expected_status():
    console = make_console()

    with pytest.raises(RuntimeError, match=re.escape("command_status must be 'ok' or 'error' or 'any', got other.")):
        console.send_3270("Snap", command_status="other")


def test_send_3270_rejects_a_mismatched_command_status():
    console = make_console()
    console.connection = FakeProcess("output\nterminal status\nerror")  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="expected command exit status ok, got error"):
        console.send_3270("Snap")


def test_send_3270_requires_a_running_process():
    console = make_console()
    with pytest.raises(RuntimeError, match="s3270 is not running"):
        console.send_3270("Snap")

    console.connection = FakeProcess("ok", stdin=False)  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="s3270 is not running"):
        console.send_3270("Snap")

    console.connection = FakeProcess("", stdout=False)  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="s3270 is not running"):
        console.send_3270("Snap")


def test_pump_uses_already_captured_output_and_stops_at_end_of_file():
    console = make_console()
    console.connection = FakeProcess("")  # type: ignore[assignment]
    console.out = "terminal status\nok"

    console._pump_until_status()
    assert console.out == "terminal status\nok"

    console.out = ""
    console._pump_until_status()
    assert not console.out


def test_start_clears_the_buffers_and_starts_the_emulator(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    console.s3270 = ["x3270", "-display", ":7"]
    console.in_buffer = "stale"
    console.out = "stale"
    console.err = "stale"
    console.raw_expect_queue.append("stale")
    process = FakeProcess("")
    starts: list[tuple[list[str], dict[str, object]]] = []

    def fake_popen(arguments: list[str], **kwargs: object) -> FakeProcess:
        starts.append((arguments, kwargs))
        return process

    monkeypatch.setattr(s3270.subprocess, "Popen", fake_popen)

    console.start()

    assert console.connection is process
    assert not console.in_buffer
    assert not console.out
    assert not console.err
    assert list(console.raw_expect_queue) == []
    assert starts[0][0] == ["x3270", "-display", ":7"]
    assert starts[0][1]["text"] is True
    assert starts[0][1]["bufsize"] == 1


def test_finish_closes_the_input_and_waits():
    console = make_console()
    process = FakeProcess("")
    console.connection = process  # type: ignore[assignment]

    console.finish()

    assert process.stdin.closed is True
    assert process.waits == 1


def test_finish_without_process_or_input_is_a_noop():
    console = make_console()
    console.finish()

    process = FakeProcess("", stdin=False)
    console.connection = process  # type: ignore[assignment]
    console.finish()

    assert process.waits == 1


def test_del_finishes_the_running_process():
    process = FakeProcess("")
    running = make_console()
    running.connection = process  # type: ignore[assignment]
    del running
    assert process.waits == 1

    idle = make_console()
    del idle


def test_nice_3270_status_maps_the_status_fields():
    status = "U F U C(host) I 4 24 80 0 12 0x0 0.001"

    assert S3270.nice_3270_status(status) == {
        "keyboard_state": "U",
        "screen_formatting": "F",
        "field_protection": "U",
        "connection_state": "C(host)",
        "emulator_mode": "I",
        "model_number": "4",
        "number_of_rows": "24",
        "number_of_columns": "80",
        "cursor_row": "0",
        "cursor_column": "12",
        "window_id": "0x0",
        "command_execution_time": "0.001",
    }
    assert len(STATUS_NAMES) == 12
    assert S3270.nice_3270_status("U") == {"keyboard_state": "U"}


def test_ensure_screen_update_captures_before_clearing(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    backend = FakeBackend()
    console.backend = backend  # type: ignore[assignment]
    recorder = ConsoleRecorder()
    sleeps: list[float] = []
    monkeypatch.setattr(console, "send_3270", recorder)
    monkeypatch.setattr(s3270, "_sleep", sleeps.append)

    console.ensure_screen_update()

    assert backend.calls == ["request_screen_update", "capture_screenshot"]
    assert recorder.commands == ["Clear"]
    assert sleeps == [0.005]


def test_ensure_screen_update_without_backend_only_clears(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)
    monkeypatch.setattr(s3270, "_sleep", lambda _seconds: None)

    console.ensure_screen_update()

    assert recorder.commands == ["Clear"]


def test_sequence_3270_sends_each_command(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)

    console.sequence_3270('String("root")', "ENTER")

    assert recorder.commands == ['String("root")', "ENTER"]


def test_wait_output_reports_ok_timeouts_and_changed_responses(monkeypatch: pytest.MonkeyPatch):
    console = make_console()

    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command, command_status: {"command_output": [], "command_status": "ok"},
    )
    assert console.wait_output() is True

    for message in ("Wait: Timed out", "Wait(): Timed out", "Wait(3.5,Output): Timed out"):
        monkeypatch.setattr(
            console,
            "send_3270",
            lambda command, command_status, message=message: {"command_output": [message], "command_status": "any"},
        )
        assert console.wait_output(3.5) is False

    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command, command_status: {"command_output": ["None"], "command_status": "any"},
    )
    with pytest.raises(RuntimeError, match=re.escape("has the s3270 wait timeout failure response changed?")):
        console.wait_output()

    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command, command_status: {"command_output": [], "command_status": "any"},
    )
    with pytest.raises(RuntimeError, match=re.escape("has the s3270 wait timeout failure response changed?")):
        console.wait_output()


def test_wait_output_rejects_a_timed_out_wait_reported_with_an_ok_status(monkeypatch: pytest.MonkeyPatch):
    console = make_console()

    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command, command_status: {
            "command_output": ["Wait(3.5,Output): Timed out"],
            "command_status": "ok",
        },
    )

    assert console.wait_output(3.5) is False


def test_cp_commands_send_the_expected_sequence(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)

    console.cp_logoff_disconnect()
    console.cp_disconnect()

    assert recorder.commands == [
        'String("#cp logoff")',
        "ENTER",
        "Wait(Disconnect)",
        'String("#cp disconnect")',
        "ENTER",
        "Wait(Disconnect)",
    ]


def test_disable_logs_off_and_disconnects(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)

    console.disable()

    assert recorder.commands == ['String("#cp logoff")', "ENTER", "Wait(Disconnect)"]


def test_new_3270_console_builds_the_emulator_arguments(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    console.DISPLAY = ":9"  # type: ignore[attr-defined]
    started: list[bool] = []
    monkeypatch.setattr(console, "start", lambda: started.append(True))
    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command="", command_status="ok": {"terminal_status": "U F U C(host) I 4 24 80 0 0 0x1f -"},
    )

    console.new_3270_console()

    assert started == [True]
    assert console.s3270 == ["x3270", "-display", ":9", *EMULATOR_ARGS]
    assert console.window_id == "0x1f"


def test_activate_reads_the_guest_credentials_and_logs_in(monkeypatch: pytest.MonkeyPatch):
    console = make_console(ZVM_HOST="zvm.example", ZVM_GUEST="guest.user", ZVM_PASSWORD="secret")
    calls: list[str] = []
    monkeypatch.setattr(local_xvnc.LocalXvnc, "activate", lambda self: setattr(self, "DISPLAY", ":5"))
    monkeypatch.setattr(console, "new_3270_console", lambda: calls.append("new_3270_console"))
    monkeypatch.setattr(console, "connect_and_login", lambda: calls.append("connect_and_login"))

    console.activate()

    assert console.zvm_host == "zvm.example"
    assert console.guest_user == "guest.user"
    assert console.guest_login == "secret"
    assert calls == ["new_3270_console", "connect_and_login"]


@pytest.mark.parametrize(
    ("variables", "missing"),
    [
        ({"ZVM_GUEST": "guest", "ZVM_PASSWORD": "secret"}, "ZVM_HOST"),
        ({"ZVM_HOST": "host", "ZVM_PASSWORD": "secret"}, "ZVM_GUEST"),
        ({"ZVM_HOST": "host", "ZVM_GUEST": "guest"}, "ZVM_PASSWORD"),
    ],
)
def test_activate_requires_each_zvm_variable(monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], missing: str):
    console = make_console(**variables)
    calls: list[str] = []
    monkeypatch.setattr(local_xvnc.LocalXvnc, "activate", lambda self: setattr(self, "DISPLAY", ":5"))
    monkeypatch.setattr(console, "new_3270_console", lambda: calls.append("new_3270_console"))

    with pytest.raises(RuntimeError, match=f"Need variable {missing}"):
        console.activate()

    assert calls == []


def test_connect_3270_returns_the_login_screen(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    commands: list[str] = []

    def send(command: str = "", command_status: str = "ok") -> dict[str, object]:
        commands.append(command)
        return {"terminal_status": "x C(zvm.example) y", "command_output": [], "command_status": "ok"}

    monkeypatch.setattr(console, "send_3270", send)
    monkeypatch.setattr(console, "expect_3270", lambda: [LOGIN_PROMPT])

    assert console._connect_3270("zvm.example") == [LOGIN_PROMPT]
    assert commands == ["Connect(zvm.example)", "Wait(InputField)"]


def test_connect_3270_fails_without_the_connection_state(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command="", command_status="ok": {"terminal_status": "no connection state"},
    )

    with pytest.raises(RuntimeError, match=re.escape("connect to host >zvm.example< failed.")):
        console._connect_3270("zvm.example")


def test_connect_3270_fails_on_an_unexpected_screen(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    monkeypatch.setattr(
        console,
        "send_3270",
        lambda command="", command_status="ok": {"terminal_status": "x C(zvm.example) y"},
    )
    monkeypatch.setattr(console, "expect_3270", lambda: ["CP READ"])

    with pytest.raises(RuntimeError, match=re.escape("doesn't look like zVM login prompt.")):
        console._connect_3270("zvm.example")


def test_login_guest_sends_credentials_and_never_logs_the_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)
    login_ready: list[object] = []
    monkeypatch.setattr(console, "expect_3270", lambda **args: login_ready.append(args["buffer_ready"]) or ["CP READ"])

    assert console._login_guest("guest.user", "secret") == ["CP READ"]
    assert recorder.commands == ["String(guest)", "String(secret)", "ENTER", "Wait(InputField)"]
    assert login_ready == [LOGIN_READY]
    assert "secret" not in capsys.readouterr().err


def test_login_guest_sends_an_empty_user_without_a_domain(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    recorder = ConsoleRecorder()
    monkeypatch.setattr(console, "send_3270", recorder)
    monkeypatch.setattr(console, "expect_3270", lambda **args: [])

    console._login_guest("guest", "secret")

    assert recorder.commands[0] == "String()"


def test_expect_3270_returns_the_output_area(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    console = make_console()
    responder, _clock = install_expect(
        monkeypatch,
        console,
        [["OutputArea", "   ", "InputLine", "RUNNING"]],
        [True, False],
    )

    assert console.expect_3270() == ["OutputArea"]
    assert responder.commands == ["Wait(0,Output)", "Snap", "Snap(Ascii)"]
    err = capsys.readouterr().err
    assert "expect_3270 queue content" in err
    assert "expect_3270 result: ['OutputArea']" in err


def test_expect_3270_keeps_blank_output_lines_when_no_deletion_is_configured(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["OutputArea", "", "InputLine", "RUNNING"]], [True, False])

    assert console.expect_3270(delete_lines=None) == ["OutputArea", ""]


def test_expect_3270_handles_an_empty_output_area(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["InputLine", "RUNNING"]], [True])

    assert console.expect_3270() == []


def test_expect_3270_redraws_while_the_buffer_is_full(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    backend = FakeBackend()
    console.backend = backend  # type: ignore[assignment]
    monkeypatch.setattr(s3270, "_sleep", lambda _seconds: None)
    responder, _clock = install_expect(
        monkeypatch,
        console,
        [["Pending", "InputLine", "MORE..."]],
        [True, False],
    )

    assert console.expect_3270() == ["Pending"]
    assert responder.commands[-2:] == ["Clear", "Wait(0,Output)"]
    assert backend.calls == ["request_screen_update", "capture_screenshot"]


def test_expect_3270_stops_at_the_output_delimiter(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["first", "DELIM", "InputLine", "RUNNING"]], [True])

    assert console.expect_3270(output_delim="DELIM") == ["first", "DELIM"]


def test_expect_3270_times_out_after_the_deadline(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    responder, _clock = install_expect(
        monkeypatch,
        console,
        [["OutputArea", "InputLine", "RUNNING"]],
        [True],
        advance=10,
    )

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(output_delim="never")
    assert "Wait(0,Output)" in responder.commands


def test_expect_3270_accumulates_elapsed_time_across_repeated_output_waits(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(
        monkeypatch,
        console,
        [["OutputArea", "InputLine", "RUNNING"] for _ in range(20)],
        [True] * 40,
        advance=1,
    )

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(output_delim="never", timeout=3)


def test_expect_3270_keeps_waiting_until_new_output_arrives(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    responder, _clock = install_expect(
        monkeypatch,
        console,
        [["OutputArea", "InputLine", "RUNNING"]],
        [True, True, False, False],
    )

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(output_delim="never")
    assert responder.commands.count("Wait(7,Output)") == 2


def test_expect_3270_times_out_waiting_for_the_expected_status(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["OutputArea", "InputLine", "BLOCKED"]], [True, False])

    with pytest.raises(RuntimeError, match="timed out waiting for 'expected_status'") as error:
        console.expect_3270()
    assert "'OutputArea'" in str(error.value)
    assert console.raw_expect_queue == deque()


def test_expect_3270_keeps_reading_while_the_status_is_not_reached(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(
        monkeypatch,
        console,
        [["OutputArea", "InputLine", "BLOCKED"], ["OutputArea", "InputLine", "BLOCKED"]],
        [True, True, True, False],
    )

    with pytest.raises(RuntimeError, match="timed out waiting for 'expected_status'") as error:
        console.expect_3270()
    assert "'OutputArea', 'OutputArea'" in str(error.value)


def test_expect_3270_times_out_when_the_deadline_passed_for_the_status(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["OutputArea", "InputLine", "BLOCKED"]], [True], advance=10)

    with pytest.raises(RuntimeError, match="timed out waiting for 'expected_status'"):
        console.expect_3270()


def test_expect_3270_rejects_a_status_line_without_buffer_ready(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["OutputArea", "InputLine", "DONE"]], [True])

    with pytest.raises(RuntimeError, match="status line must match 'buffer_ready'"):
        console.expect_3270(expected_status=re.compile(r"DONE"))


def test_expect_3270_clears_a_pending_buffer_when_requested(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    console.raw_expect_queue.extend(["old"])
    monkeypatch.setattr(s3270, "_time", lambda: 1010.0)
    responder = ExpectResponder([], [False, False])
    console.send_3270 = responder  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(clear_buffer=True, output_delim="never")

    assert console.raw_expect_queue == deque()


def test_expect_3270_clearing_an_empty_buffer_is_a_noop(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    clock = Clock()
    monkeypatch.setattr(s3270, "_time", clock)
    responder = ExpectResponder([], [False, False])
    console.send_3270 = responder  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match=re.escape("expect_3270: timed out.")):
        console.expect_3270(clear_buffer=True, output_delim="never")


def test_expect_3270_drains_an_empty_queue_with_the_default_delimiter(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [], [False])

    assert console.expect_3270() == []


def test_expect_3270_filters_configured_lines(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(
        monkeypatch,
        console,
        [["-- skipped", "kept", "InputLine", "RUNNING"]],
        [True, False],
    )

    assert console.expect_3270(delete_lines=re.compile(r"^--")) == ["kept"]


def test_expect_3270_translates_perl_regex_strings(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(monkeypatch, console, [["VM", "InputLine", "VM READ"]], [True])

    assert console.expect_3270(buffer_ready="(?^:VM READ)", output_delim="(?^:VM)", timeout=20) == ["VM"]


def test_expect_3270_translates_a_perl_delete_lines_regex(monkeypatch: pytest.MonkeyPatch):
    console = make_console()
    install_expect(
        monkeypatch,
        console,
        [["-- skipped", "kept", "InputLine", "RUNNING"]],
        [True, False],
    )

    assert console.expect_3270(delete_lines="(?^:^--)") == ["kept"]


def test_connect_and_login_returns_on_a_clean_login(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    console = make_login_console()
    connects: list[str] = []
    monkeypatch.setattr(console, "_connect_3270", lambda host: connects.append(host) or [])
    monkeypatch.setattr(console, "_login_guest", lambda guest, password: ["CONNECTED"])
    monkeypatch.setattr(console, "cp_logoff_disconnect", lambda: pytest.fail("must not log off"))

    console.connect_and_login()

    assert connects == ["host"]
    assert not capsys.readouterr().err


def test_connect_and_login_stops_when_reconnecting_is_allowed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    console = make_login_console()
    monkeypatch.setattr(console, "_connect_3270", lambda host: [])
    monkeypatch.setattr(console, "_login_guest", lambda guest, password: ["RECONNECT"])
    monkeypatch.setattr(console, "cp_logoff_disconnect", lambda: pytest.fail("must not log off"))

    console.connect_and_login(reconnect_ok=True)

    err = capsys.readouterr().err
    assert "connect_and_login: machine is in use (host guest):" in err
    assert "RECONNECT" in err
    assert "secret" not in err


def test_connect_and_login_reclaims_the_guest_until_it_gives_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    console = make_login_console()
    logoffs: list[bool] = []
    sleeps: list[float] = []
    monkeypatch.setattr(console, "_connect_3270", lambda host: [])
    monkeypatch.setattr(console, "_login_guest", lambda guest, password: ["HCPLGA"])
    monkeypatch.setattr(console, "cp_logoff_disconnect", lambda: logoffs.append(True))
    monkeypatch.setattr(s3270, "_sleep", sleeps.append)

    with pytest.raises(RuntimeError, match="Could not reclaim guest despite hard_shutdown"):
        console.connect_and_login()

    assert len(logoffs) == 3
    assert sleeps == [7]
    err = capsys.readouterr().err
    assert err.count("trying hard shutdown and reconnect") == 3
    assert "Still connected, it's s390, so ... let's wait a bit" in err


def test_registry_selects_the_python_console_without_a_switch():
    config = {"x3270": {"class": "s3270", "args": {}}}

    assert ConsoleRegistry(config, env={}).console("x3270").testapi_console == "x3270"

    selected = ConsoleRegistry(config, env={"OS_AUTOINST_IMPL_CONSOLE_X3270": "python"}).console("x3270")
    assert isinstance(selected, S3270)

    long_name = {"x3270": {"class": "consoles::s3270", "args": {}}}
    selected = ConsoleRegistry(long_name, env={}).console("x3270")
    assert isinstance(selected, S3270)
