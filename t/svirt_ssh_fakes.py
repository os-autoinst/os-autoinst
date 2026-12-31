# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, no-self-use, private-member-access]
from typing import ClassVar

from os_autoinst.backend import svirt_ssh


class FakeParamikoChannel:
    def __init__(
        self,
        *,
        stdout=None,
        stderr=None,
        exit_status=0,
        exec_error=None,
        shell_error=None,
        pty_error=None,
        read_timeout=False,
        read_error=None,
    ):
        self.stdout = list(stdout or [])
        self.stderr = list(stderr or [])
        self.exit_status = exit_status
        self.exec_error = exec_error
        self.shell_error = shell_error
        self.pty_error = pty_error
        self.read_timeout = read_timeout
        self.read_error = read_error
        self.timeout = None
        self.command = ""
        self.sent = b""
        self.pty_kwargs = None
        self.combine_stderr = False
        self.shell_requested = False
        self.write_closed = False
        self.closed = False
        self.eof_received = False

    @property
    def pty_requested(self):
        return self.pty_kwargs is not None

    def gettimeout(self):
        return self.timeout

    def settimeout(self, timeout):
        self.timeout = timeout

    def get_pty(self, **kwargs):
        if self.pty_error is not None:
            raise self.pty_error
        self.pty_kwargs = kwargs

    def set_combine_stderr(self, combine):
        self.combine_stderr = combine

    def invoke_shell(self):
        if self.shell_error is not None:
            raise self.shell_error
        self.shell_requested = True

    def exec_command(self, command):
        self.command = command
        if self.exec_error is not None:
            raise self.exec_error

    def send(self, data):
        self.sent += data
        return len(data)

    def recv(self, size):
        if self.stdout:
            return self.stdout.pop(0)
        if self.read_error is not None:
            raise self.read_error
        if self.read_timeout:
            raise TimeoutError
        self.eof_received = True
        return b""

    def recv_ready(self):
        return bool(self.stdout)

    def recv_stderr(self, size):
        return self.stderr.pop(0)

    def recv_stderr_ready(self):
        return bool(self.stderr)

    def recv_exit_status(self):
        return self.exit_status

    def shutdown_write(self):
        self.write_closed = True

    def close(self):
        self.closed = True


class FakeSocket:
    def __init__(self, fileno=17):
        self._fileno = fileno

    def fileno(self):
        return self._fileno


class FakeTransport:
    def __init__(self):
        self.channel = FakeParamikoChannel()
        self.sock = FakeSocket()

    def open_session(self):
        return self.channel


class FakeSftpFile:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        """Return the open file."""
        return self

    def __exit__(self, *_exc):
        """Close the file."""
        return


class FakeSftp:
    def __init__(self, *, data=b"", open_error=None):
        self.data = data
        self.open_error = open_error
        self.opened = []
        self.closed = False

    def open(self, path, mode):
        self.opened.append((path, mode))
        if self.open_error is not None:
            raise self.open_error
        return FakeSftpFile(self.data)

    def close(self):
        self.closed = True


class FakeSSHClient:
    failures: ClassVar[list[Exception]] = []
    last = None

    def __init__(self, *, transport=..., sftp_error=None):
        self.policy = None
        self.connection = None
        self.closed = False
        self.transport = FakeTransport() if transport is ... else transport
        self.sftp = FakeSftp(data=b"asset-from-hypervisor")
        self.sftp_error = sftp_error
        FakeSSHClient.last = self

    def set_missing_host_key_policy(self, policy):
        self.policy = policy

    def connect(self, hostname, **kwargs):
        if FakeSSHClient.failures:
            raise FakeSSHClient.failures.pop(0)
        self.connection = (hostname, kwargs)

    def get_transport(self):
        return self.transport

    def open_sftp(self):
        if self.sftp_error is not None:
            raise self.sftp_error
        return self.sftp

    def close(self):
        self.closed = True


def install(monkeypatch):
    FakeSSHClient.failures = []
    FakeSSHClient.last = None
    monkeypatch.setattr(svirt_ssh.paramiko, "SSHClient", FakeSSHClient)
    monkeypatch.setattr(svirt_ssh, "SSH_CONNECT_RETRY_INTERVAL", 0)


def make_vars(**extra):
    base = {
        "WORKER_HOSTNAME": "localhost",
        "VIRSH_HOSTNAME": "test-host",
        "VIRSH_USERNAME": "root",
        "VIRSH_PASSWORD": "secret-password",
        "JOBTOKEN": "Token123",
    }
    base.update(extra)
    return base
