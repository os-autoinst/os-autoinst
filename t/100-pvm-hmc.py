# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access, hardcoded-password-string, hardcoded-password-func-arg]
import pytest
import svirt_ssh_fakes
from backend_helpers import FakeConsole
from svirt_ssh_fakes import FakeParamikoChannel

from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.pvm_hmc import CONSOLE_CLASS, CONSOLE_NAME, PvmHmcBackend
from os_autoinst.backend.svirt_ssh import SshSession
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.ssh_xterm_vt import SshXtermVt


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def make_vars(**extra):
    base = {
        "HMC_MACHINE_NAME": "openqa-machine",
        "HMC_HOSTNAME": "hmc.example.com",
        "HMC_PASSWORD": "hmc-secret",
    }
    base.update(extra)
    return base


def python_registry(variables, **env):
    return ConsoleRegistry(
        {},
        classes={CONSOLE_CLASS: FakeConsole},
        env={"OS_AUTOINST_IMPL_CONSOLE_POWERHMC_SSH": "python", **env},
        variables=variables,
    )


def make_backend(variables=None, registry=None):
    return PvmHmcBackend(make_vars() if variables is None else variables, registry=registry)


def test_machine_name_is_required():
    with pytest.raises(BackendError, match="Need variable HMC_MACHINE_NAME"):
        PvmHmcBackend({})
    assert isinstance(make_backend({"HMC_MACHINE_NAME": ""}), PvmHmcBackend)


def test_no_default_ssh_credentials_are_configured():
    assert make_backend().get_ssh_credentials() == {}


def test_start_vm_registers_the_powerhmc_console_for_the_python_implementation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "serial0").write_text("stale serial output")
    variables = make_vars(HMC_USERNAME="hmcuser", HARDWARE_CONSOLE_LOG=1)
    backend = make_backend(variables, python_registry(variables))

    assert backend.do_start_vm() == {}
    assert not (tmp_path / "serial0").read_text()
    console = backend.console_registry.console(CONSOLE_NAME)
    assert console.testapi_console == CONSOLE_NAME
    assert console.args == {
        "hostname": "hmc.example.com",
        "password": "hmc-secret",
        "username": "hmcuser",
        "persistent": 1,
        "log": 1,
    }
    assert console.backend is backend


def test_start_vm_registers_the_powerhmc_console_with_default_credentials(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    variables = make_vars()
    backend = make_backend(variables, python_registry(variables))

    backend.do_start_vm()
    assert backend.console_registry.console(CONSOLE_NAME).args == {
        "hostname": "hmc.example.com",
        "password": "hmc-secret",
        "username": "hscroot",
        "persistent": 1,
        "log": 0,
    }


def test_start_vm_resolves_the_powerhmc_console_without_a_feature_switch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    variables = make_vars()
    backend = make_backend(variables, ConsoleRegistry({}, variables=variables))

    assert backend.do_start_vm() == {}
    assert backend.console_registry.names() == [CONSOLE_NAME]
    console = backend.console_registry.console(CONSOLE_NAME)
    assert isinstance(console, SshXtermVt)
    assert console.testapi_console == CONSOLE_NAME


def test_start_vm_requires_the_hostname_and_password(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(BackendError, match="Need variable HMC_HOSTNAME"):
        make_backend({"HMC_MACHINE_NAME": "openqa-machine", "HMC_PASSWORD": "hmc-secret"}).do_start_vm()
    with pytest.raises(BackendError, match="Need variable HMC_PASSWORD"):
        make_backend({"HMC_MACHINE_NAME": "openqa-machine", "HMC_HOSTNAME": "hmc.example.com"}).do_start_vm()


def test_stop_vm_stops_the_serial_grab_and_deactivates_the_console(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    variables = make_vars()
    backend = make_backend(variables, python_registry(variables))
    backend.do_start_vm()
    console = backend.console_registry.console(CONSOLE_NAME)
    backend.current_console = console
    session = SshSession("hmc.example.com", password="hmc-secret")
    backend._serial_ssh = session

    assert backend.do_stop_vm() == {}
    assert svirt_ssh_fakes.FakeSSHClient.last.closed is True
    assert backend._serial_ssh is None
    assert backend.current_console is None
    assert console.disabled == 1


def test_run_cmd_passes_the_hmc_credentials(monkeypatch):
    backend = make_backend()
    calls = []

    def fake_run_ssh_cmd(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return 7

    monkeypatch.setattr(backend, "run_ssh_cmd", fake_run_ssh_cmd)
    assert backend.run_cmd("true") == 7
    assert calls[-1] == (
        "true",
        {"username": "hscroot", "password": "hmc-secret", "hostname": "hmc.example.com", "keep_open": 0},
    )

    backend.variables["HMC_USERNAME"] = "tony"
    backend.run_cmd("true")
    assert calls[-1][1]["username"] == "tony"

    backend.run_cmd("lssyscfg", "specific-host", "specific-secret")
    assert calls[-1] == (
        "lssyscfg",
        {"username": "tony", "password": "specific-secret", "hostname": "specific-host", "keep_open": 0},
    )


def test_run_cmd_requires_the_hmc_credentials(monkeypatch):
    with pytest.raises(BackendError, match="Need variable HMC_HOSTNAME"):
        make_backend({"HMC_MACHINE_NAME": "openqa-machine", "HMC_PASSWORD": "hmc-secret"}).run_cmd("true")
    with pytest.raises(BackendError, match="Need variable HMC_PASSWORD"):
        make_backend({"HMC_MACHINE_NAME": "openqa-machine", "HMC_HOSTNAME": "hmc.example.com"}).run_cmd("true")
    backend = make_backend()
    with pytest.raises(BackendError, match="Need variable HMC_PASSWORD"):
        backend.run_cmd("true", "specific-host", "")


def test_run_cmd_never_logs_the_password(capsys):
    backend = make_backend()

    assert backend.run_cmd("true") == 0
    log_output = capsys.readouterr().err
    assert "hmc-secret" not in log_output
    assert "'password': 'SECRET'" in log_output


def test_can_handle_is_nothing():
    assert make_backend().can_handle({}) is None


def test_is_shutdown_probes_the_lpar_state(monkeypatch):
    backend = make_backend({"HMC_MACHINE_NAME": "openqa-machine", "LPAR_ID": "3"})
    commands = []
    monkeypatch.setattr(backend, "run_cmd", lambda cmd: commands.append(cmd) or 0)

    assert backend.is_shutdown() == 0
    assert commands == [
        "! lssyscfg -m openqa-machine -r lpar --filter 'lpar_ids=3' -F state | grep -i 'not activated' -q"
    ]


def test_is_shutdown_requires_the_lpar_id_and_machine_name():
    with pytest.raises(BackendError, match="Need variable LPAR_ID"):
        make_backend().is_shutdown()
    backend = make_backend({"HMC_MACHINE_NAME": "openqa-machine", "LPAR_ID": "3"})
    del backend.variables["HMC_MACHINE_NAME"]
    with pytest.raises(BackendError, match="Need variable HMC_MACHINE_NAME"):
        backend.is_shutdown()


def test_check_socket_falls_back_to_the_command_pipe():
    backend = make_backend()
    assert backend.check_socket(7) is False
    assert backend.check_ssh_serial(7) is False


def test_check_socket_reads_pending_serial_data(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend = make_backend()
    session = SshSession("hmc.example.com", password="hmc-secret")
    svirt_ssh_fakes.FakeSSHClient.last.transport.channel = FakeParamikoChannel(
        stdout=[b"LPAR booting"], read_timeout=True
    )
    channel = session.channel()
    backend._serial_ssh = session
    backend._serial_channel = channel

    assert backend.check_socket(7) is False
    assert backend.check_socket(session.sock, write=True) is True
    assert "wrongly selected for writing" in capsys.readouterr().err
    assert backend.check_socket(session.sock) is True
    assert (tmp_path / "serial0").read_text() == "LPAR booting"
    assert capsys.readouterr().out == "LPAR booting"


def test_check_socket_keeps_the_connection_on_eagain(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend = make_backend()
    session = SshSession("hmc.example.com", password="hmc-secret")
    svirt_ssh_fakes.FakeSSHClient.last.transport.channel = FakeParamikoChannel(read_timeout=True)
    backend._serial_ssh = session
    backend._serial_channel = session.channel()

    assert backend.check_socket(session.sock) is True
    assert session.error() == (-37, "LIBSSH2_ERROR_EAGAIN", "would block")
    assert backend._serial_ssh is session
    assert "closing connection" not in capsys.readouterr().err


def test_check_socket_closes_the_connection_on_a_read_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend = make_backend()
    session = SshSession("hmc.example.com", password="hmc-secret")
    svirt_ssh_fakes.FakeSSHClient.last.transport.channel = FakeParamikoChannel(read_error=OSError("unable to read"))
    backend._serial_ssh = session
    backend._serial_channel = session.channel()

    assert backend.check_socket(session.sock) is True
    assert backend._serial_ssh is None
    assert svirt_ssh_fakes.FakeSSHClient.last.closed is True
    assert "ssh serial: unable to read: unable to read (error code: -1) - closing connection" in capsys.readouterr().err
