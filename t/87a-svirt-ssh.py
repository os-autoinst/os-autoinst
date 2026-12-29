# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
import paramiko
import pytest
import svirt_ssh_fakes
from svirt_ssh_fakes import FakeParamikoChannel, FakeSftp, FakeSSHClient

from os_autoinst import vars as runtime_vars
from os_autoinst.backend import svirt_ssh
from os_autoinst.backend.svirt import SshChannel, SshConnectionError, SshSession


@pytest.fixture(autouse=True)
def fake_paramiko(monkeypatch):
    svirt_ssh_fakes.install(monkeypatch)


def test_ssh_session_connects_and_reports_errors(capsys):
    session = SshSession("test-host", username="root", password="secret-password", port=2200)
    client = FakeSSHClient.last
    assert client.connection == (
        "test-host",
        {
            "port": 2200,
            "username": "root",
            "password": "secret-password",
            "timeout": svirt_ssh.SSH_COMMAND_TIMEOUT_S,
            "allow_agent": False,
            "look_for_keys": False,
        },
    )
    assert "SSH connection to root@test-host:2200 established" in capsys.readouterr().err
    assert isinstance(client.policy, svirt_ssh._AcceptUnknownHostKeys)
    assert client.policy.missing_host_key(None, "test-host", None) is None
    assert session.error() == (0, "", "")
    assert not session.error_string()
    assert session.hostname == "test-host"
    assert session.sock is client.transport.sock

    session.blocking(0)
    channel = session.channel()
    assert isinstance(channel, SshChannel)
    assert channel.blocking() is False
    session.blocking(1)
    assert channel.blocking() is True

    session.disconnect()
    assert client.closed is True


def test_ssh_session_agent_auth_and_retries(capsys):
    SshSession("agent-host", use_ssh_agent=True)
    assert FakeSSHClient.last.connection[1]["allow_agent"] is True
    assert FakeSSHClient.last.connection[1]["look_for_keys"] is True

    FakeSSHClient.failures = [paramiko.SSHException("guest not up")]
    SshSession("retry-host")
    assert "Retrying up to 4 more times" in capsys.readouterr().err
    assert FakeSSHClient.last.connection[0] == "retry-host"

    FakeSSHClient.failures = [paramiko.SSHException("down")] * svirt_ssh.SSH_CONNECT_RETRY
    with pytest.raises(SshConnectionError, match=r"Error connecting to <root@dead-host:22>"):
        SshSession("dead-host")


def test_ssh_session_retry_honors_runtime_variables(monkeypatch):
    monkeypatch.setitem(runtime_vars._VARS, "SSH_CONNECT_RETRY", "2")
    monkeypatch.setitem(runtime_vars._VARS, "SSH_CONNECT_RETRY_INTERVAL", ".001")
    sleeps = []
    monkeypatch.setattr(svirt_ssh.time, "sleep", sleeps.append)
    FakeSSHClient.failures = [paramiko.SSHException("down")] * 2
    with pytest.raises(SshConnectionError):
        SshSession("dead-host")
    assert sleeps == [0.001, 0.001]


def test_ssh_session_channel_without_transport_and_die_with_error():
    session = SshSession("test-host")
    client = FakeSSHClient.last
    client.transport = None
    assert session.channel() is None
    assert session.error() == (-1, "SSH", "no transport")

    with pytest.raises(SshConnectionError, match="unable to use SSH channel"):
        session.die_with_error("unable to use SSH channel")
    with pytest.raises(SshConnectionError, match=r"unable to use SSH channel-1 no transport"):
        session.die_with_error("unable to use SSH channel")


def test_ssh_session_scp_get(tmp_path):
    session = SshSession("test-host", password="pw")
    destination = tmp_path / "asset.qcow2"
    assert session.scp_get("/var/lib/libvirt/images/asset.qcow2", str(destination)) is True
    assert destination.read_bytes() == b"asset-from-hypervisor"
    assert FakeSSHClient.last.sftp.opened == [("/var/lib/libvirt/images/asset.qcow2", "rb")]
    assert FakeSSHClient.last.sftp.closed is True

    failing = SshSession("test-host", password="pw")
    client = FakeSSHClient.last
    client.sftp = FakeSftp(open_error=OSError("no such file"))
    assert failing.scp_get("missing", str(destination)) is False
    assert failing.error() == (-1, "SCP", "no such file")
    assert client.sftp.closed is True

    unreachable = SshSession("test-host", password="pw")
    FakeSSHClient.last.sftp_error = paramiko.SSHException("channel closed")
    assert unreachable.scp_get("missing", str(destination)) is False
    assert unreachable.error() == (-1, "SCP", "channel closed")


def test_ssh_channel_operations():
    inner = FakeParamikoChannel(stdout=[b"out"], stderr=[b"err"], exit_status=7)
    channel = SshChannel(inner)

    assert channel.blocking() is True
    assert channel.exec("virsh list") is True
    assert inner.command == "virsh list"

    channel.request_pty()
    assert inner.pty_requested is True
    assert channel.write("xml data") == len("xml data")
    assert inner.sent == b"xml data"
    assert channel.read2() == ("out", "err")
    assert channel.read2() is None
    assert not channel.read(16)
    assert inner.eof_received is True
    assert channel.eof() is True
    assert channel.exit_status() == 7

    channel.send_eof()
    assert inner.write_closed is True
    channel.close()
    assert inner.closed is True

    timed_out = SshChannel(FakeParamikoChannel(read_timeout=True))
    assert timed_out.read(16) is None

    rejected = SshChannel(FakeParamikoChannel(exec_error=paramiko.SSHException("refused")))
    assert rejected.exec("false") is False

    rejected_shell = SshChannel(FakeParamikoChannel(shell_error=paramiko.SSHException("no shell")))
    assert rejected_shell.shell() is False

    session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport.channel = FakeParamikoChannel()
    tracked = session.channel()
    assert session._channels == [tracked]
    tracked.close()
    assert not session._channels
    tracked.forget()
    assert not session._channels


def test_ssh_channel_requests_the_perl_pty_and_merges_stderr():
    inner = FakeParamikoChannel()
    channel = SshChannel(inner)

    assert channel.pty(1) is True
    assert inner.pty_kwargs == {"term": "vt100", "width": 80, "height": 24}
    assert channel.pty("dumb", {"echo": 1}, 2048) is True
    assert inner.pty_kwargs == {"term": "dumb", "width": 2048, "height": 24}
    assert channel.ext_data("merge") is True
    assert inner.combine_stderr is True
    assert channel.ext_data("split") is False
    assert channel.shell() is True
    assert inner.shell_requested is True
    channel.blocking(0)
    assert channel.blocking() is False
    channel.blocking(1)
    assert channel.blocking() is True

    rejected_pty = SshChannel(FakeParamikoChannel(pty_error=paramiko.SSHException("rejected")))
    assert rejected_pty.pty(1) is False


def test_ssh_channel_passes_pty_modes_when_paramiko_supports_them(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(svirt_ssh, "_PTY_MODES_SUPPORTED", True)
    inner = FakeParamikoChannel()
    channel = SshChannel(inner)
    assert channel.pty("dumb", {"echo": 1}, 2048) is True
    assert inner.pty_kwargs == {"term": "dumb", "width": 2048, "height": 24, "modes": {"echo": 1}}


def test_ssh_channel_decodes_utf8_split_across_reads():
    channel = SshChannel(FakeParamikoChannel(stdout=[b"gr\xc3", b"\xbc\xc3\x9f"]))

    assert channel.read(16) == "gr"
    assert channel.read(16) == "üß"
    assert not channel.read(16)


def test_ssh_channel_records_read_errors_on_the_session():
    session = SshSession("test-host", password="pw")
    FakeSSHClient.last.transport.channel = FakeParamikoChannel(read_timeout=True)
    timing_out = session.channel()

    assert timing_out.read(16) is None
    assert session.error() == (-37, "LIBSSH2_ERROR_EAGAIN", "would block")

    FakeSSHClient.last.transport.channel = FakeParamikoChannel(read_error=OSError("connection reset"))
    broken = session.channel()

    assert broken in session._channels
    assert broken.read(16) is None
    assert session.error() == (-1, "SSH_CHANNEL_CLOSED", "connection reset")
    assert broken not in session._channels

    FakeSSHClient.last.transport.channel = FakeParamikoChannel(stdout=[b"last words"])
    ended = session.channel()

    assert ended.read(16) == "last words"
    assert not ended.read(16)
    assert session.error() == (-1, "SSH_CHANNEL_CLOSED", "remote side closed the channel")
    assert ended not in session._channels


def test_ssh_channel_eof_uses_paramiko_eof_received_without_removed_eof_attribute():
    inner = FakeParamikoChannel()
    channel = SshChannel(inner)

    assert not hasattr(inner, "eof")
    assert channel.eof() is False
    inner.eof_received = True
    assert channel.eof() is True
