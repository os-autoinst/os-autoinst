# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import os
import socket
import time

import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import FakeParamikoChannel, FakeSSHClient, make_vars

from os_autoinst.backend import capture as capture_module
from os_autoinst.backend.svirt import SshConnectionError, SshSession, SvirtBackend


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def make_backend(channel):
    backend = SvirtBackend(make_vars())
    session = SshSession("sut", password="pw")
    FakeSSHClient.last.transport.channel = channel
    backend.new_ssh_connection = lambda **_kwargs: session
    return backend, session


def test_start_ssh_serial_requests_a_pty_and_registers_the_transport_socket():
    channel = FakeParamikoChannel()
    backend, session = make_backend(channel)

    ssh, chan = backend.start_ssh_serial()

    assert ssh is session
    assert chan.blocking() is False
    assert channel.pty_kwargs == {"term": "vt100", "width": 80, "height": 24}
    assert channel.combine_stderr is True
    assert backend.select_read.select() == [session.sock]
    assert backend.select_read.get_name(session.sock) == "backend::baseclass::start_ssh_serial"


def test_start_ssh_serial_closes_the_channel_when_the_pty_is_rejected():
    channel = FakeParamikoChannel(pty_error=OSError("pty rejected"))
    backend, _session = make_backend(channel)

    with pytest.raises(SshConnectionError, match="Unable to request a pty for the serial console"):
        backend.start_ssh_serial()

    assert channel.closed is True
    assert FakeSSHClient.last.closed is True
    assert backend.select_read.select() == []
    assert backend._serial_ssh is None
    assert backend._serial_channel is None


def test_start_ssh_serial_fails_without_a_transport_socket():
    backend, session = make_backend(FakeParamikoChannel())
    session._client.transport.sock = None

    with pytest.raises(SshConnectionError, match="Unable to get the SSH socket for the serial console"):
        backend.start_ssh_serial()

    assert backend.select_read.select() == []
    assert backend._serial_ssh is None
    assert backend._serial_channel is None


def test_stop_ssh_serial_removes_the_socket_and_disconnects():
    backend, _session = make_backend(FakeParamikoChannel())
    backend.start_ssh_serial()

    backend.stop_ssh_serial()

    assert backend.select_read.select() == []
    assert FakeSSHClient.last.closed is True
    assert backend._serial_ssh is None
    assert backend._serial_channel is None


def test_check_ssh_serial_drains_every_chunk_to_stdout_and_the_serial_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    channel = FakeParamikoChannel(stdout=[b"SCRIPT_STARTED\n", b"SCRIPT_FINISHED\n"], read_timeout=True)
    backend, session = make_backend(channel)
    ssh, chan = backend.start_ssh_serial()
    chan.exec("cat /dev/sshserial")

    assert backend.check_socket(ssh.sock) is True

    assert capsys.readouterr().out == "SCRIPT_STARTED\nSCRIPT_FINISHED\n"
    assert (tmp_path / "serial0").read_text() == "SCRIPT_STARTED\nSCRIPT_FINISHED\n"
    assert backend._serial_ssh is session


def test_check_ssh_serial_drains_data_buffered_before_the_select_call(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, _session = make_backend(FakeParamikoChannel(stdout=[b"SCRIPT_FINISHED\n"], read_timeout=True))
    backend.start_ssh_serial()

    backend.drain_buffered_ssh_serial()

    assert capsys.readouterr().out == "SCRIPT_FINISHED\n"
    assert (tmp_path / "serial0").read_text() == "SCRIPT_FINISHED\n"


def test_capture_loop_drains_serial_data_buffered_by_the_transport(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, _session = make_backend(FakeParamikoChannel(stdout=[b"SCRIPT_FINISHED\n"], read_timeout=True))
    backend.start_ssh_serial()
    parent, child = socket.socketpair()
    backend.cmdpipe = os.dup(child.fileno())
    backend.update_request_interval = 1000
    backend.screenshot_interval = 1000
    backend.last_screenshot = time.time()
    monkeypatch.setattr(capture_module.select_module, "select", lambda *_args: ([], [], []))

    assert backend.do_capture({}) is True

    assert capsys.readouterr().out == "SCRIPT_FINISHED\n"
    assert (tmp_path / "serial0").read_text() == "SCRIPT_FINISHED\n"
    os.close(backend.cmdpipe)
    backend.cmdpipe = None
    parent.close()
    child.close()


def test_check_ssh_serial_ignores_other_handles(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel())
    backend.start_ssh_serial()

    assert backend.check_ssh_serial(7) is False
    assert backend._serial_ssh is session


def test_check_ssh_serial_warns_when_the_socket_is_selected_for_writing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel())
    backend.start_ssh_serial()

    assert backend.check_ssh_serial(session.sock, write=True) is True

    assert "SSH serial: setup error: socket has been wrongly selected for writing" in capsys.readouterr().err


def test_check_ssh_serial_keeps_the_connection_on_a_timeout(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel(read_timeout=True))
    backend.start_ssh_serial()

    assert backend.check_socket(session.sock) is True

    assert session.error() == (-37, "LIBSSH2_ERROR_EAGAIN", "would block")
    assert backend._serial_ssh is session
    assert "closing connection" not in capsys.readouterr().err


def test_check_ssh_serial_closes_the_connection_on_eof(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel(stdout=[b"SCRIPT_FINISHED\n"]))
    backend.start_ssh_serial()

    assert backend.check_socket(session.sock) is True

    captured = capsys.readouterr()
    assert captured.out == "SCRIPT_FINISHED\n"
    assert backend._serial_ssh is None
    assert backend.select_read.select() == []
    assert "ssh serial: unable to read: remote side closed the channel (error code: -1) - closing connection" in (
        captured.err
    )


def test_check_ssh_serial_removes_a_socket_that_closed_before_eof_cleanup(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel(stdout=[b"SCRIPT_FINISHED\n"]))
    backend.start_ssh_serial()
    session.sock._fileno = -1

    assert backend.check_socket(session.sock) is True

    assert backend.select_read.select() == []
    assert backend._serial_socket is None
    assert "remote side closed the channel" in capsys.readouterr().err


def test_stop_ssh_serial_removes_the_socket_when_the_transport_dropped_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel())
    backend.start_ssh_serial()
    session._client.transport.sock = None

    backend.stop_ssh_serial()

    assert backend.select_read.select() == []
    assert backend._serial_socket is None
    assert FakeSSHClient.last.closed is True


def test_stop_ssh_serial_without_any_socket_disconnects():
    backend, session = make_backend(FakeParamikoChannel())
    backend.start_ssh_serial()
    backend._serial_socket = None
    session._client.transport.sock = None

    backend.stop_ssh_serial()

    assert backend._serial_ssh is None
    assert backend._serial_socket is None
    assert FakeSSHClient.last.closed is True


def test_check_ssh_serial_closes_the_connection_on_a_read_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    backend, session = make_backend(FakeParamikoChannel(read_error=OSError("connection reset")))
    backend.start_ssh_serial()

    assert backend.check_socket(session.sock) is True

    assert backend._serial_ssh is None
    assert backend.select_read.select() == []
    assert (
        "ssh serial: unable to read: connection reset (error code: -1) - closing connection" in capsys.readouterr().err
    )
