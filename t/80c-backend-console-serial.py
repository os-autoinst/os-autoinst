# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, import-private-name]
import time

from backend_helpers import FakeConsole, FakeImage, FakeScreen, _FailingConsole, _TestBackend, make_backend

from os_autoinst.console.registry import ConsoleRegistry


def test_serial(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    backend = make_backend(monkeypatch)
    (tmp_path / "serial0").write_text("first\nsecond value\n", encoding="utf-8")
    assert backend.clear_serial_buffer() == 19
    assert backend.read_serial(0) == ("first\nsecond value\n", 19)
    backend.serial_offset = 0
    assert backend.wait_serial({"regexp": "second", "timeout": 1}) == {"matched": True, "string": "first\nsecond"}
    backend.serial_offset = 0
    assert backend.wait_serial({"regexp": "missing", "timeout": 0}) == {"matched": False, "string": ""}
    backend.serial_offset = 0
    assert backend.wait_serial({"regexp": "value", "timeout": 1, "no_regex": True}) == {
        "matched": True,
        "string": "first\nsecond value",
    }

    backend.serial_offset = 0
    original_run = backend.run_capture_loop

    def append_and_wait(_timeout):
        with (tmp_path / "serial0").open("a", encoding="utf-8") as handle:
            handle.write(" appended")
        time.sleep(0.01)
        return original_run(0)

    monkeypatch.setattr(backend, "run_capture_loop", append_and_wait)
    assert backend.wait_serial({"regexp": "appended", "timeout": 1}) == {
        "matched": True,
        "string": "first\nsecond value\n appended",
    }

    console = FakeConsole("serial")
    console.serial = True
    backend.current_console = console
    backend.current_screen = FakeScreen()
    assert backend.wait_serial({"regexp": "x", "timeout": 1}) == {"matched": 1, "string": "serial"}

    (tmp_path / "serial0").unlink()
    assert backend.clear_serial_buffer() == 0
    assert backend.read_serial(0) == ("", 0)


def test_serial_no_regex_list(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "serial0").write_text("alpha beta", encoding="utf-8")
    backend = make_backend(monkeypatch)
    backend.serial_offset = 0
    assert backend.wait_serial({"regexp": ["missing", "beta"], "timeout": 1, "no_regex": True}) == {
        "matched": True,
        "string": "alpha beta",
    }


def test_bouncer_and_console_helpers(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend.bouncer("send_key", {}) is None
    screen = FakeScreen()
    backend.current_screen = screen
    assert backend.send_key({"hold_duration": 1}) == {}
    assert ("hold_key", {"hold_duration": 1}) in screen.calls
    assert ("release_key", {"hold_duration": 1}) in screen.calls
    backend.current_screen = None
    assert backend.send_key({"hold_duration": 1}) is None
    backend.current_screen = screen
    assert backend.send_key({"key": "a"}) is None
    for name in (
        "hold_key",
        "release_key",
        "type_string",
        "mouse_set",
        "mouse_hide",
        "mouse_button",
        "get_last_mouse_set",
    ):
        backend.bouncer(name, {"x": 1})
    backend.hold_key({"x": 1})
    backend.release_key({"x": 1})
    backend.type_string({"x": 1})
    backend.mouse_set({"x": 1})
    backend.mouse_hide({"x": 1})
    backend.mouse_button({"x": 1})
    backend.get_last_mouse_set({"x": 1})
    backend.current_console = FakeConsole("console")
    assert backend.is_serial_terminal({}) == {"yesorno": False}
    assert backend.request_screen_update() is None
    backend.current_screen = screen
    backend.request_screen_update({"incremental": 0})
    assert ("request_screen_update", {"incremental": 0}) in screen.calls

    def current_image():
        return FakeImage()

    screen.current_screen = current_image
    captured = []
    monkeypatch.setattr(backend, "enqueue_screenshot", captured.append)
    backend.capture_screenshot()
    assert captured
    screen.current_screen = lambda: 0
    captured.clear()
    backend.capture_screenshot()
    assert captured == []
    assert backend.last_screenshot_data({}) == {}
    backend.last_image = FakeImage()
    assert backend.last_screenshot_data({}) == {"image": "UFBN", "frame": 0}
    backend.set_reference_screenshot({})
    assert backend.reference_screenshot is backend.last_image


def test_console_operations(monkeypatch):
    registry = ConsoleRegistry(
        {
            "one": {"class": "consoles::fake", "args": {}, "persistent": False},
            "two": {"class": "consoles::fake", "args": {}, "persistent": True},
        },
        classes={"consoles::fake": FakeConsole},
        env={
            "OS_AUTOINST_IMPL_CONSOLE_ONE": "python",
            "OS_AUTOINST_IMPL_CONSOLE_TWO": "python",
        },
    )
    backend = _TestBackend({}, registry=registry)
    backend.current_console = None
    backend.current_screen = None
    result = backend.select_console({"testapi_console": "one"})
    assert result == {"activated": True}
    assert backend.current_console is registry.console("one")
    backend.deactivate_console({"testapi_console": "one"})
    assert backend.current_console is None
    backend.reset_console({"testapi_console": "one"})
    backend.reset_consoles()
    backend.disable_consoles()
    backend.reenable_consoles()
    backend.save_console_snapshots("snap")
    backend.load_console_snapshots("snap")


def test_select_console_error_and_deactivate_other(monkeypatch):
    failing = ConsoleRegistry(
        {"fail": {"class": "consoles::fail", "args": {}}},
        classes={"consoles::fail": _FailingConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_FAIL": "python"},
    )
    backend = _TestBackend({}, registry=failing)
    result = backend.select_console({"testapi_console": "fail"})
    assert "error" in result
    other = FakeConsole("other")
    backend.current_console = other

    def different_console(name):
        return FakeConsole(name)

    monkeypatch.setattr(backend, "console", different_console)
    backend.deactivate_console({"testapi_console": "different"})
    assert backend.current_console is other
