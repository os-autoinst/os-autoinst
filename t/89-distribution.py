# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from typing import Any

import pytest

from os_autoinst import autotest, distribution, testapi, vars


@pytest.fixture(autouse=True)
def _reset_distri_state(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.clear_vars()
    testapi.set_serialdev("ttyS0")
    testapi.set_password("notsonecessary")
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: {})


def test_distribution_consoles() -> None:
    d = distribution.Distribution()
    d.init()
    d.activate_console("sut")
    d.console_selected("sut")

    console = d.add_console("root-console", "tty-console", {"tty": 3})
    assert d.get_console("root-console") is console
    assert d.console_configs["root-console"] == {"console_class": "tty-console", "console_args": {"tty": 3}}

    with pytest.raises(RuntimeError, match=r"Can't locate consoles/nonexistent-class\.pm"):
        d.add_console("custom-console", "nonexistent-class")
    assert d.get_console("unknown") is None


def test_x11_and_ensure_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    with pytest.raises(RuntimeError, match="TODO: implement x11_start_program"):
        d.x11_start_program()

    vars.set_var("DISTRI", "unknown_distri")
    with pytest.raises(RuntimeError, match="TODO: implement 'ensure_installed'"):
        d.ensure_installed("pkg1")

    called_x11: list[tuple[Any, Any]] = []
    monkeypatch.setattr(testapi, "x11_start_program", lambda *args, **kwargs: called_x11.append((args, kwargs)))
    monkeypatch.setattr(testapi, "wait_still_screen", lambda *args: None)
    monkeypatch.setattr(testapi, "type_password", lambda *args: None)
    monkeypatch.setattr(testapi, "send_key", lambda *args: None)

    vars.set_var("DISTRI", "debian")
    d.ensure_installed("pkg1", "pkg2")
    assert len(called_x11) == 1

    vars.set_var("DISTRI", "fedora")
    testapi.set_password("")
    d.ensure_installed("pkg3")
    assert len(called_x11) == 2


def test_user_management(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(d, "script_sudo", lambda *args, **kwargs: 0)
    monkeypatch.setattr(d, "script_run", lambda cmd, *args, **kwargs: "0" if cmd == "id -u" else 0)
    monkeypatch.setattr(testapi, "type_string", lambda *args, **kwargs: None)

    d._serial_marker_level["sut"] = 2
    d.become_root()

    monkeypatch.setattr(d, "script_run", lambda cmd, *args, **kwargs: "1" if cmd == "id -u" else 0)
    with pytest.raises(RuntimeError, match="Failed to become root"):
        d.become_root()

    with pytest.raises(RuntimeError, match="Invalid username"):
        d.become_user("bad user; rm -rf")

    d.become_user("gooduser")


def test_typing_error_and_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(testapi, "enter_cmd", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="typing command 'ls' timed out"):
        distribution._handle_cmd_typing_error("ls", {"check_typing_cmd": 1})
    distribution._handle_cmd_typing_error("ls", {"check_typing_cmd": 0})

    assert "OA:" in d.sut_marker("short")
    assert "OA:" in d.sut_marker("sh")

    d.set_expected_serial_failures([{"pattern": "err"}])
    assert len(d.serial_failures) == 1
    d.set_expected_autoinst_failures([{"pattern": "log_err"}])
    assert len(d.autoinst_failures) == 1

    d.disable_key_repeat()


def test_distribution_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()

    # add_console resolves the Python console class from the registry
    console = d.add_console("test_c", "tty-console")
    assert d.get_console("test_c") is console
    assert d.console_configs["test_c"] == {"console_class": "tty-console", "console_args": {}}

    # become_root with level 1
    d._serial_marker_level["sut"] = 1
    monkeypatch.setattr(d, "script_sudo", lambda *args, **kwargs: 0)
    monkeypatch.setattr(d, "script_run", lambda cmd, *args, **kwargs: "0" if cmd == "id -u" else 0)
    d.become_root()

    # _check_sudo_password with check_screen returning False
    monkeypatch.setattr(testapi, "check_screen", lambda *args, **kwargs: False)
    d._check_sudo_password({"check_password": 1})

    # _run_level3_script when wait_serial returns None
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: None)
    monkeypatch.setattr(testapi, "type_string", lambda *args, **kwargs: None)
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    assert d._run_level3_script("cmd", {"timeout": 10}) is None

    # _run_legacy_level_script when wait_serial returns None
    assert d._run_legacy_level_script("cmd", 1, {"timeout": 10}) is None

    # _run_legacy_level_script in serial terminal with typing error
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    with pytest.raises(RuntimeError, match=r"typing command .* timed out"):
        d._run_legacy_level_script("cmd", 1, {"timeout": 10, "check_typing_cmd": 1})

    # background_script_run in serial terminal with typing error
    with pytest.raises(RuntimeError, match=r"typing command .* timed out"):
        d.background_script_run("cmd", check_typing_cmd=1)

    # script_output when OFFLINE_SUT is not set
    vars.set_var("OFFLINE_SUT", None)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "OUTTOK\nres\nSCRIPT_FINISHEDOUTTOK-0-")
    monkeypatch.setattr(testapi, "hashed_string", lambda s: "OUTTOK")
    assert d.script_output("short") == "res"

    # detect_serial_marker_capability when not pretty and not serial_terminal
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    d.reset_serial_marker()
    d.set_pretty_serial_marker(0)
    assert d.detect_serial_marker_capability() == 1
    d = distribution.Distribution()
    monkeypatch.setattr(testapi, "enter_cmd", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="typing command 'ls' timed out"):
        distribution._handle_cmd_typing_error("ls", {"check_typing_cmd": 1})
    distribution._handle_cmd_typing_error("ls", {"check_typing_cmd": 0})

    assert "OA:" in d.sut_marker("short")
    assert "OA:" in d.sut_marker("sh")

    d.set_expected_serial_failures([{"pattern": "err"}])
    assert len(d.serial_failures) == 1
    d.set_expected_autoinst_failures([{"pattern": "log_err"}])
    assert len(d.autoinst_failures) == 1

    d.disable_key_repeat()


def test_script_run_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    typed: list[str] = []
    monkeypatch.setattr(testapi, "type_string", lambda s, *args, **kwargs: typed.append(s))
    monkeypatch.setattr(testapi, "send_key", lambda k: typed.append(f"<{k}>"))
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "SRtoken-0-")
    monkeypatch.setattr(testapi, "hashed_string", lambda s: "token")
    monkeypatch.setattr(testapi, "check_screen", lambda *args: True)
    monkeypatch.setattr(testapi, "type_password", lambda: typed.append("<pwd>"))

    # timeout 0
    res_zero = d.script_run("echo zero", timeout=0)
    assert res_zero is None
    assert "<ret>" in typed[-1]

    # terminator &
    with pytest.raises(RuntimeError, match="Terminator '&' found"):
        d.script_run("echo background &")

    # level 1 script run
    d._serial_marker_level["sut"] = 1
    res_l1 = d.script_run("echo l1", timeout=10, check_password=1)
    assert res_l1 == 0

    # level 2 script run
    d._serial_marker_level["sut"] = 2
    res_l2 = d.script_run("echo l2", timeout=10)
    assert res_l2 == 0

    # level 3 script run
    d._serial_marker_level["sut"] = 3
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *args, **kwargs: None)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "OA:DONE-0000-0-OA:echo9echo")
    monkeypatch.setattr(d, "sut_marker", lambda cmd: "OA:echo9echo")
    res_l3 = d.script_run("echo l3", timeout=10)
    assert res_l3 == 0

    # positional timeout
    d._serial_marker_level["sut"] = 1
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "SRtoken-0-")
    assert d.script_run("echo pos", 15) == 0

    # Level downgrade on serial redirection and special chars
    d._serial_marker_level["sut"] = 2
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "SRtoken-0-")
    d.script_run("echo test > /dev/ttyS0", timeout=10)
    d._serial_marker_level["sut"] = 2
    d.script_run("echo test\twith\ttab", timeout=10)

    # Serial terminal typing
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    d._serial_marker_level["sut"] = 1
    res_term = d.script_run("echo term", timeout=10)
    assert res_term == 0


def test_script_run_with_carriage_return_does_not_wait_for_the_command_echo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    d = distribution.Distribution()
    typed: list[str] = []
    waits: list[tuple[object, dict[str, object]]] = []
    monkeypatch.setattr(testapi, "type_string", lambda text, *args, **kwargs: typed.append(text))
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    monkeypatch.setattr(testapi, "hashed_string", lambda text: "CRTOK")

    def wait_serial(regexp: object = None, *args: object, **kwargs: object) -> object:
        waits.append((regexp, kwargs))
        return "CRTOK-0-" if regexp == r"CRTOK-(\d+)-" else None

    monkeypatch.setattr(testapi, "wait_serial", wait_serial)
    d._serial_marker_level["sut"] = 1
    assert d.assert_script_run("echo start\rcontinue", timeout=10) == 0
    assert any("continue" in text for text in typed)
    assert all("continue" not in str(regexp) for regexp, _kwargs in waits)


def test_assert_script_run_and_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(d, "script_run", lambda cmd, *args, **kwargs: 0 if "ok" in cmd else 1)
    assert d.assert_script_run("echo ok") == 0
    assert d.script_sudo("echo ok") == 0
    assert d.assert_script_sudo("echo ok") == 0

    with pytest.raises(RuntimeError, match="failed with exit code 1"):
        d.assert_script_run("echo fail")
    with pytest.raises(RuntimeError, match="failed with exit code 1: named detail"):
        d.assert_script_run("echo fail", fail_message="named detail")
    with pytest.raises(RuntimeError, match="failed with exit code 1: positional detail"):
        d.assert_script_run("echo fail", 10, "positional detail")


def test_background_script_run(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(testapi, "type_string", lambda *args, **kwargs: None)
    monkeypatch.setattr(testapi, "hashed_string", lambda s: "BGTOK")
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "BGTOK-12345-")

    pid = d.background_script_run("sleep 100", output="comment")
    assert pid == "12345"

    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    pid_term = d.background_script_run("sleep 100")
    assert pid_term == "12345"

    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="PID marker not found"):
        d.background_script_run("sleep 100")


def test_script_output(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(testapi, "hashed_string", lambda s: "OUTTOK")
    monkeypatch.setattr(testapi, "type_string", lambda *args, **kwargs: None)
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    vars.set_var("OFFLINE_SUT", 1)

    raw_output = "OUTTOK\nhello world\nSCRIPT_FINISHEDOUTTOK-0-"
    waits: list[dict[str, object]] = []
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: waits.append(kwargs) or raw_output)
    out = d.script_output("echo hello world")
    assert out == "hello world"

    d.script_output("echo positional", 300)
    assert waits[-1]["timeout"] == 300
    d.script_output("echo keyword", timeout=42)
    assert waits[-1]["timeout"] == 42

    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    assert d.script_output("echo hello world") == "hello world"

    assert d.validate_script_output("echo hello world", lambda s: "hello" in s) == "hello world"
    with pytest.raises(RuntimeError, match="Output validation failed"):
        d.validate_script_output("echo hello world", lambda s: "missing" in s)
    assert d.validate_script_output("echo hello world", None) == "hello world"

    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="script timeout"):
        d.script_output("echo timeout")

    fail_output = "OUTTOK\nerror\nSCRIPT_FINISHEDOUTTOK-1-"
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: fail_output)
    with pytest.raises(RuntimeError, match="script failed with"):
        d.script_output("echo fail")
    assert d.script_output("echo fail", proceed_on_failure=1) == "error"


def test_serial_marker_capabilities_and_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    d = distribution.Distribution()
    monkeypatch.setattr(testapi, "type_string", lambda *args, **kwargs: None)
    monkeypatch.setattr(testapi, "current_console", lambda: "sut")
    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "")

    d.install_serial_marker_hook(1)
    d.install_serial_marker_hook(2)
    assert d._serial_marker_hook_installed.get("sut") == 1
    d.install_serial_marker_hook(3)

    d.invalidate_serial_marker_hook()
    assert "sut" not in d._serial_marker_hook_installed

    d.reset_serial_marker()
    assert "sut" not in d._serial_marker_level

    d.set_pretty_serial_marker(1)
    assert d.get_pretty_serial_marker() == 1
    d.set_pretty_serial_marker(1)

    with d.pretty_serial_marker_guard(0):
        assert d.get_pretty_serial_marker() == 0
    assert d.get_pretty_serial_marker() == 1

    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: True)
    assert d.detect_serial_marker_capability() == 1

    monkeypatch.setattr(testapi, "is_serial_terminal", lambda: False)
    d.reset_serial_marker()
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "BASH:5.2:")
    assert d.detect_serial_marker_capability() == 3
    assert d.detect_serial_marker_capability() == 3

    d.reset_serial_marker()
    monkeypatch.setattr(testapi, "wait_serial", lambda *args, **kwargs: "BASH:2.0:")
    assert d.detect_serial_marker_capability() == 1


def test_script_timeout_defaults_like_testapi_pm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Utils::Systemd passes timeout => undef; testapi.pm falls back to its default timeout."""
    d = distribution.Distribution()
    assert d._prepare_script_args((), {"timeout": None})["timeout"] == 30
    assert d._prepare_script_args((), {})["timeout"] == 30
    assert d._prepare_script_args((120,), {})["timeout"] == 120
    monkeypatch.setattr(d, "_run_legacy_level_script", lambda cmd, level, parsed: parsed["timeout"])
    monkeypatch.setattr(d, "detect_serial_marker_capability", lambda: 1)
    assert d.script_run("true", timeout=None) == 30
