# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import paramiko
import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import FakeParamikoChannel, FakeSSHClient, make_vars

from os_autoinst.backend import svirt_ssh
from os_autoinst.backend.svirt import SshConnectionError, SshSession, SvirtBackend


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def _session_with_channel(backend, channel):
    session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport.channel = channel
    backend.new_ssh_connection = lambda **_kwargs: session
    return session


def test_ssh_session_command_output_and_returncodes(capsys):
    backend = SvirtBackend(make_vars())
    channel = FakeParamikoChannel(stdout=[b"BLAFAFU"], stderr=[b"warning"], exit_status=0)
    session = _session_with_channel(backend, channel)

    assert backend.run_ssh_cmd('echo -n "BLAFAFU"') == 0
    assert channel.command == 'echo -n "BLAFAFU"'
    assert channel.write_closed is True
    assert channel.closed is True
    assert not session._channels
    assert channel.timeout == svirt_ssh.SSH_COMMAND_TIMEOUT_S
    assert FakeSSHClient.last.closed is False
    captured = capsys.readouterr().err
    assert '[run_ssh_cmd(echo -n "BLAFAFU")] exit-code: 0' in captured

    channel = FakeParamikoChannel(stdout=[b"STDOUT"], stderr=[b"STDERR"], exit_status=3)
    _session_with_channel(backend, channel)
    assert backend.run_ssh_cmd("virsh define x", wantarray=True) == (3, "STDOUT", "STDERR")

    channel = FakeParamikoChannel(read_timeout=True)
    session = _session_with_channel(backend, channel)
    with pytest.raises(SshConnectionError, match="LIBSSH2_ERROR_TIMEOUT"):
        backend.run_ssh_cmd("sleep forever")
    assert channel.closed is True
    assert not session._channels

    channel = FakeParamikoChannel(stdout=[b"out"], exit_status=0)
    _session_with_channel(backend, channel)
    assert backend.run_ssh_cmd("true", keep_open=False) == 0
    assert FakeSSHClient.last.closed is True


def test_ssh_command_that_cannot_start():
    backend = SvirtBackend(make_vars())
    _session_with_channel(backend, FakeParamikoChannel())
    FakeSSHClient.last.transport = None
    with pytest.raises(SshConnectionError, match='Unable to create SSH channel for executing "true"'):
        backend.run_ssh("true")

    channel = FakeParamikoChannel(exec_error=paramiko.SSHException("refused"))
    _session_with_channel(backend, channel)
    with pytest.raises(SshConnectionError, match='Unable to execute "true"'):
        backend.run_ssh("true")


def test_ssh_connection_cache_reuses_open_connection(capsys):
    backend = SvirtBackend(make_vars())
    first = backend.new_ssh_connection(keep_open=True)
    second = backend.new_ssh_connection(keep_open=True)
    assert first is second
    assert FakeSSHClient.last.transport.channel.closed is True
    assert not first._channels
    assert "Using existing SSH connection" in capsys.readouterr().err

    FakeSSHClient.last.transport = None
    third = backend.new_ssh_connection(keep_open=True)
    assert third is not first
    assert "Closing broken SSH connection" in capsys.readouterr().err

    backend.close_ssh_connections()
    assert not backend._cached_ssh_connections


def test_start_and_stop_ssh_serial(capsys):
    backend = SvirtBackend(make_vars())
    failing_channel = FakeParamikoChannel(exec_error=paramiko.SSHException("cannot exec"))
    failing_session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport.channel = failing_channel
    backend.new_ssh_connection = lambda **_kwargs: failing_session

    ssh, chan = backend.start_ssh_serial()
    assert ssh is failing_session
    assert failing_channel.pty_requested is True
    assert chan.blocking() is False
    assert backend.start_serial_grab() is None
    assert "unable to grab serial console at this point: unknown SSH error" in capsys.readouterr().err

    backend.stop_ssh_serial()
    assert backend._serial_ssh is None
    assert backend._serial_channel is None

    working_channel = FakeParamikoChannel()
    working_session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport.channel = working_channel
    backend.new_ssh_connection = lambda **_kwargs: working_session
    assert backend.start_serial_grab("guest") is True
    assert working_channel.command == "virsh console guest"


def test_start_ssh_serial_without_channel():
    backend = SvirtBackend(make_vars())
    session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport = None
    backend.new_ssh_connection = lambda **_kwargs: session
    with pytest.raises(SshConnectionError, match="Unable to establish SSH channel for serial console"):
        backend.start_ssh_serial()
    assert backend._serial_ssh is None
