# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import pytest

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.spvm import SPVM_CONSOLE, SPVM_CONSOLE_CLASS, SpvmBackend
from os_autoinst.console.base import Console
from os_autoinst.console.registry import ConsoleRegistry

CONSOLE_OVERRIDE = "OS_AUTOINST_IMPL_CONSOLE_NOVALINK_SSH"


class FakeConsole(Console):
    """Record how the backend configured and disabled the NovaLink console."""

    def __init__(self, testapi_console, args=None, *, backend=None, variables=None):
        """Create the console and start with the disabled flag unset."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self.disabled = False

    def disable(self):
        """Record the deactivation."""
        self.disabled = True


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    """Run every test in a scratch directory so the serial file stays local."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def make_backend(variables, *, python_console=True):
    """Return an spvm backend whose registry can instantiate the fake console."""
    env = {CONSOLE_OVERRIDE: "python"} if python_console else {}
    registry = ConsoleRegistry({}, classes={SPVM_CONSOLE_CLASS: FakeConsole}, env=env, variables=variables)
    return SpvmBackend(variables, registry=registry)


def recording_run_cmd(commands):
    def record_run_cmd(_self, cmd):
        commands.append(cmd)
        return cmd

    return record_run_cmd


def test_constructor_requires_the_worker_hostname():
    with pytest.raises(BackendError, match="Need variable 'WORKER_HOSTNAME'"):
        SpvmBackend({})
    with pytest.raises(BackendError, match="Need variable 'WORKER_HOSTNAME'"):
        SpvmBackend({"NOVALINK_HOSTNAME": "nl-host", "NOVALINK_PASSWORD": "nl-secret"})


def test_constructor_keeps_the_given_variables():
    variables = {"WORKER_HOSTNAME": "worker", "NOVALINK_HOSTNAME": "nl-host"}
    backend = SpvmBackend(variables)
    assert backend.variables is variables
    assert backend.get_ssh_credentials() == {}


def test_start_vm_registers_the_novalink_console_with_the_perl_defaults(workdir):
    variables = {"WORKER_HOSTNAME": "worker", "NOVALINK_HOSTNAME": "nl-host", "NOVALINK_PASSWORD": "nl-secret"}
    backend = make_backend(variables)
    assert backend.do_start_vm() == {}
    assert backend.console_registry.names() == [SPVM_CONSOLE]
    console = backend.console(SPVM_CONSOLE)
    assert isinstance(console, FakeConsole)
    assert console.backend is backend
    assert console.args == {
        "hostname": "nl-host",
        "password": "nl-secret",
        "username": "root",
        "persistent": 1,
        "log": 0,
    }
    assert (workdir / "serial0").exists()


def test_start_vm_honours_username_and_hardware_console_log():
    variables = {
        "WORKER_HOSTNAME": "worker",
        "NOVALINK_HOSTNAME": "nl-host",
        "NOVALINK_PASSWORD": "nl-secret",
        "NOVALINK_USERNAME": "tony",
        "HARDWARE_CONSOLE_LOG": "hardware-console-log.txt",
    }
    backend = make_backend(variables)
    backend.do_start_vm()
    assert backend.console(SPVM_CONSOLE).args["username"] == "tony"
    assert backend.console(SPVM_CONSOLE).args["log"] == "hardware-console-log.txt"


def test_start_vm_truncates_the_serial_file_before_it_requires_credentials(workdir):
    backend = make_backend({"WORKER_HOSTNAME": "worker", "NOVALINK_PASSWORD": "nl-secret"})
    with pytest.raises(BackendError, match="Need variable 'NOVALINK_HOSTNAME'"):
        backend.do_start_vm()
    assert (workdir / "serial0").exists()
    backend = make_backend({"WORKER_HOSTNAME": "worker", "NOVALINK_HOSTNAME": "nl-host"})
    with pytest.raises(BackendError, match="Need variable 'NOVALINK_PASSWORD'"):
        backend.do_start_vm()


def test_stop_vm_deactivates_the_running_console():
    backend = make_backend({
        "WORKER_HOSTNAME": "worker",
        "NOVALINK_HOSTNAME": "nl-host",
        "NOVALINK_PASSWORD": "nl-secret",
    })
    backend.do_start_vm()
    console = backend.console(SPVM_CONSOLE)
    backend.current_console = console
    assert backend.do_stop_vm() == {}
    assert console.disabled is True
    assert backend.current_console is None
    assert backend.stop_serial_grab() is None


def test_run_cmd_forwards_the_perl_credentials(monkeypatch):
    calls = []

    def fake_run_ssh_cmd(_self, cmd, **kwargs):
        calls.append((cmd, kwargs))
        return 0 if "true" in cmd else 1

    monkeypatch.setattr(SpvmBackend, "run_ssh_cmd", fake_run_ssh_cmd)
    backend = make_backend({
        "WORKER_HOSTNAME": "worker",
        "NOVALINK_HOSTNAME": "nl-host",
        "NOVALINK_PASSWORD": "nl-secret",
    })
    assert backend.run_cmd("true") == 0
    assert calls[-1] == (
        "true",
        {"username": "root", "password": "nl-secret", "hostname": "nl-host", "keep_open": False},
    )
    assert backend.run_cmd("false") == 1
    backend.variables["NOVALINK_USERNAME"] = "tony"
    assert backend.run_cmd("true") == 0
    assert calls[-1][1]["username"] == "tony"
    assert backend.run_cmd("true", "specific-hostname", "specific-password") == 0
    assert calls[-1] == (
        "true",
        {"username": "tony", "password": "specific-password", "hostname": "specific-hostname", "keep_open": False},
    )


def test_run_cmd_masks_the_password_in_the_log(tmp_path, monkeypatch):
    monkeypatch.setattr(SpvmBackend, "run_ssh_cmd", lambda _self, _cmd, **_kwargs: 0)
    log_path = tmp_path / "autoinst-log.txt"
    monkeypatch.setattr(log, "logger", type(log.logger)(log_path))
    backend = make_backend({"WORKER_HOSTNAME": "worker", "NOVALINK_HOSTNAME": "nl-host", "NOVALINK_PASSWORD": "s3cr3t"})
    assert backend.run_cmd("pvmctl lpar list") == 0
    written = log_path.read_text(encoding="utf-8")
    assert "cmd='pvmctl lpar list'" in written
    assert "username='root'" in written
    assert "hostname='nl-host'" in written
    assert "password=[masked]" in written
    assert "s3cr3t" not in written


def test_is_shutdown_queries_the_configured_lpar(monkeypatch):
    commands = []
    monkeypatch.setattr(SpvmBackend, "run_cmd", recording_run_cmd(commands))
    backend = make_backend({"WORKER_HOSTNAME": "worker", "NOVALINK_LPAR_ID": 3})
    assert backend.is_shutdown() == "! pvmctl  lpar list -i id=3 | grep  'not a'"
    assert commands == ["! pvmctl  lpar list -i id=3 | grep  'not a'"]
    with pytest.raises(BackendError, match="Need variable 'NOVALINK_LPAR_ID'"):
        make_backend({"WORKER_HOSTNAME": "worker"}).is_shutdown()


def test_power_sends_the_perl_commands(monkeypatch):
    commands = []
    monkeypatch.setattr(SpvmBackend, "run_cmd", recording_run_cmd(commands))
    backend = make_backend({"WORKER_HOSTNAME": "worker", "NOVALINK_LPAR_ID": 3})
    assert backend.power({"action": "on"}) == "pvmctl lpar power-on -i id=3 --bootmode norm"
    assert backend.power({"action": "off"}) == "pvmctl lpar power-off -i id=3 --hard"
    assert backend.power({"action": "reset"}) == "pvmctl lpar restart -i id=3"
    assert commands == [
        "pvmctl lpar power-on -i id=3 --bootmode norm",
        "pvmctl lpar power-off -i id=3 --hard",
        "pvmctl lpar restart -i id=3",
    ]
    with pytest.raises(BackendError, match="Unknown power action reboot"):
        backend.power({"action": "reboot"})
    with pytest.raises(BackendError, match="Unknown power action None"):
        backend.power({})
    with pytest.raises(BackendError, match="Need variable 'NOVALINK_LPAR_ID'"):
        make_backend({"WORKER_HOSTNAME": "worker"}).power({"action": "on"})


def test_can_handle_and_check_socket_match_the_perl_backend():
    backend = make_backend({"WORKER_HOSTNAME": "worker"})
    assert backend.can_handle({"function": "snapshots"}) is None
    assert backend.check_socket(None) is False
