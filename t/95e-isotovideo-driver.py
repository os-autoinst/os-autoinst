# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import signal
import socket
import subprocess
from pathlib import Path

import pytest

from os_autoinst import impl_switch, vars
from os_autoinst.isotovideo import driver


@pytest.fixture(autouse=True)
def clean_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.clear_vars()
    monkeypatch.chdir(tmp_path)


class FakeSocket:
    def __init__(self) -> None:
        self.closed = False

    def fileno(self) -> int:
        return 7

    def close(self) -> None:
        self.closed = True


class FakeProcess:
    def __init__(self, running: bool = True, timeout: bool = False) -> None:
        self.pid = 123
        self.running = running
        self.timeout = timeout
        self.signals: list[int] = []
        self.killed = False
        self.waits = 0

    def poll(self) -> int | None:
        return None if self.running else 0

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)
        self.running = False

    def wait(self, timeout: int | None = None) -> int:
        self.waits += 1
        if self.timeout:
            self.timeout = False
            raise subprocess.TimeoutExpired("backend", timeout or 0)
        return 0

    def kill(self) -> None:
        self.killed = True


def test_backend_implementation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert driver.backend_implementation({}, {}) == "python"
    assert driver.backend_implementation({"OS_AUTOINST_IMPL_BACKEND": "python"}, {}) == "python"
    assert driver.backend_implementation({}, {"OS_AUTOINST_IMPL_BACKEND": "rust"}) == "rust"
    assert driver.backend_implementation({"OS_AUTOINST_PYTHON_BACKEND": "1"}, {}) == "python"
    vars.set_var("OS_AUTOINST_IMPL_BACKEND", "python")
    assert driver.backend_implementation({}, None) == "python"

    messages: list[str] = []
    monkeypatch.setattr(impl_switch.log, "fctwarn", messages.append)
    impl_switch.reset_legacy_warnings()
    assert driver.backend_implementation({"OS_AUTOINST_IMPL_BACKEND": "legacy"}, {}) == "python"
    assert messages == [impl_switch.warning_text("OS_AUTOINST_IMPL_BACKEND")]


def test_constructor_maps_legacy_to_python(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[str] = []
    monkeypatch.setattr(impl_switch.log, "fctwarn", messages.append)
    impl_switch.reset_legacy_warnings()
    monkeypatch.setattr(driver, "backend_implementation", lambda: "legacy")
    starts: list[bool] = []
    monkeypatch.setattr(driver.Driver, "start", lambda self: starts.append(True))
    instance = driver.Driver("qemu")
    assert starts == [True]
    assert instance.implementation == "python"
    assert messages == [impl_switch.warning_text("OS_AUTOINST_IMPL_BACKEND")]


def test_constructor_requires_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver, "backend_implementation", lambda: "rust")
    with pytest.raises(RuntimeError, match="requires OS_AUTOINST_IMPL_BACKEND=python"):
        driver.Driver()


def test_constructor_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver, "backend_implementation", lambda: "python")
    starts: list[bool] = []
    monkeypatch.setattr(driver.Driver, "start", lambda self: starts.append(True))
    instance = driver.Driver("qemu")
    assert starts == [True]
    assert instance.backend_name == "qemu"
    assert driver.Driver._child_python()[0].endswith("python3") or driver.Driver._child_python()[0]


def test_start_and_send_json(monkeypatch: pytest.MonkeyPatch) -> None:
    parent_cmd, child_cmd = socket.socketpair()
    child_rsp, parent_rsp = socket.socketpair()
    pairs = iter([(parent_cmd, child_cmd), (child_rsp, parent_rsp)])
    monkeypatch.setattr(driver.socket, "socketpair", lambda: next(pairs))
    process = FakeProcess()
    monkeypatch.setattr(driver.subprocess, "Popen", lambda *args, **kwargs: process)
    instance = driver.Driver.__new__(driver.Driver)
    instance.backend_name = "qemu"
    instance.process = None
    instance.cmd_fd = None
    instance.rsp_fd = None
    instance._lock = __import__("threading").Lock()
    instance.start()
    assert instance.process is process
    assert Path(driver.BACKEND_PID_FILE).read_text() == "123"

    tokens: list[object] = []
    monkeypatch.setattr(driver.ipc, "send_json", lambda fd, data: tokens.append(data) or "token")
    monkeypatch.setattr(driver.ipc, "read_json", lambda fd, token: {"rsp": "reply"})
    assert instance.send_json({"cmd": "x"}) == "reply"
    monkeypatch.setattr(driver.ipc, "read_json", lambda fd, token: None)
    assert instance.send_json({"cmd": "x"}) is None
    instance.cmd_fd = None
    with pytest.raises(RuntimeError, match="no backend running"):
        instance.send_json({"cmd": "x"})
    instance.cmd_fd = parent_cmd
    instance.rsp_fd = parent_rsp
    for sock in (parent_cmd, parent_rsp, child_cmd, child_rsp):
        sock.close()


def make_driver() -> driver.Driver:
    instance = driver.Driver.__new__(driver.Driver)
    instance.backend_name = "qemu"
    instance.process = FakeProcess()
    instance.cmd_fd = FakeSocket()
    instance.rsp_fd = FakeSocket()
    instance._lock = __import__("threading").Lock()
    return instance


def test_read_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = make_driver()
    monkeypatch.setattr(instance, "send_json", lambda data: ["serial", 3])
    assert instance.read_serial(2) == ("serial", 3)
    monkeypatch.setattr(instance, "send_json", lambda data: "bad")
    assert instance.read_serial(None) == ("", 0)


def test_extract_assets_uses_the_saved_state(monkeypatch: pytest.MonkeyPatch) -> None:
    extracted: list[dict[str, object]] = []
    variables: list[dict[str, object]] = []

    class FakeBackend:
        def __init__(self, values: dict[str, object]) -> None:
            variables.append(values)

        def do_extract_assets(self, asset: dict[str, object]) -> None:
            extracted.append(asset)

    monkeypatch.setattr("os_autoinst.backend.base.Backend", FakeBackend)
    vars.set_var("BACKEND", "qemu")
    instance = make_driver()
    instance.cmd_fd = None
    instance.rsp_fd = None
    instance.extract_assets({"name": "x"})
    assert variables == [vars.to_dict()]
    assert extracted == [{"name": "x"}]


def test_start_vm(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = make_driver()
    screenshots = Path("qemuscreenshot")
    screenshots.mkdir()
    (screenshots / "old").write_text("x", encoding="utf-8")
    monkeypatch.setattr(instance, "send_json", lambda data: 1)
    assert instance.start_vm() == 1
    assert not (screenshots / "old").exists()
    screenshots.rmdir()
    assert instance.start_vm() == 1
    assert '"qemu"' in Path(driver.BACKEND_RUN_FILE).read_text()
    monkeypatch.setattr(instance, "send_json", lambda data: None)
    with pytest.raises(RuntimeError, match="failed to start VM"):
        instance.start_vm()


def test_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    instance = driver.Driver.__new__(driver.Driver)
    instance.process = None
    instance.cmd_fd = None
    instance.rsp_fd = None
    instance.stop()

    instance = make_driver()
    Path(driver.BACKEND_RUN_FILE).write_text("x", encoding="utf-8")
    instance.stop()
    assert instance.process is None
    assert instance.cmd_fd is None
    assert not Path(driver.BACKEND_RUN_FILE).exists()

    instance = make_driver()
    instance.process = FakeProcess(running=False)
    instance.stop()
    assert instance.process is None

    instance = make_driver()
    instance.process = FakeProcess(timeout=True)
    instance.stop()
    assert instance.process is None

    instance = make_driver()
    instance.cmd_fd = None
    instance.rsp_fd = FakeSocket()
    instance.stop()
    assert instance.rsp_fd is None

    instance = make_driver()
    instance.cmd_fd = FakeSocket()
    instance.rsp_fd = None
    instance.stop()
    assert instance.cmd_fd is None
