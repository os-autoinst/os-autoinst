# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH connection and channel layer of the svirt backend, mirroring backend/baseclass.pm."""

from __future__ import annotations

import time
from pathlib import Path
from typing import override

import paramiko

from os_autoinst import log
from os_autoinst.backend.errors import BackendError

DEFAULT_SSH_PORT = 22
SSH_CONNECT_RETRY = 5
SSH_CONNECT_RETRY_INTERVAL = 10
SSH_COMMAND_TIMEOUT_S = 300
SSH_READ_BUFFER_SIZE = 4096


class SshConnectionError(BackendError):
    """Raised when an SSH connection or channel cannot be used."""


class _AcceptUnknownHostKeys(paramiko.MissingHostKeyPolicy):
    """Accept unknown host keys, matching Net::SSH2's behaviour without known-hosts state."""

    @override
    def missing_host_key(self, _client: object, _hostname: str, _key: object) -> None:
        """Accept the host key instead of raising."""


class SshChannel:
    """SSH channel exposing the Net::SSH2 operations the ported code uses."""

    def __init__(self, channel: paramiko.Channel, owner: SshSession | None = None) -> None:
        """Wrap one open paramiko channel, optionally owned by a session."""
        self._channel = channel
        self._owner = owner

    def blocking(self) -> bool:
        """Return whether reads block."""
        return self._channel.gettimeout() is None

    def set_timeout(self, timeout: float | None) -> None:
        """Set the read timeout in seconds, None for blocking reads."""
        self._channel.settimeout(timeout)

    def request_pty(self) -> None:
        """Request a pseudo terminal for the next command."""
        self._channel.get_pty()

    def exec(self, cmd: str) -> bool:
        """Start cmd, returning whether the request was accepted."""
        try:
            self._channel.exec_command(cmd)
        except (OSError, paramiko.SSHException):
            return False
        return True

    def write(self, data: str) -> int:
        """Send data and return the number of bytes accepted."""
        return self._channel.send(data.encode("utf-8"))

    def read(self, size: int) -> str | None:
        """Read up to size bytes, returning None on timeout or a dead channel."""
        try:
            data = self._channel.recv(size)
        except TimeoutError:
            return None
        except (EOFError, OSError):
            self.forget()
            return None
        return data.decode("utf-8", errors="replace")

    def read2(self) -> tuple[str, str] | None:
        """Return pending stdout and stderr, or None when nothing is pending."""
        stdout = ""
        stderr = ""
        while self._channel.recv_ready():
            stdout += self._channel.recv(SSH_READ_BUFFER_SIZE).decode("utf-8", errors="replace")
        while self._channel.recv_stderr_ready():
            stderr += self._channel.recv_stderr(SSH_READ_BUFFER_SIZE).decode("utf-8", errors="replace")
        if stdout or stderr:
            return stdout, stderr
        return None

    def eof(self) -> bool:
        """Return whether the remote side closed the channel."""
        return bool(self._channel.eof_received)

    def exit_status(self) -> int:
        """Wait for and return the command exit status."""
        return self._channel.recv_exit_status()

    def send_eof(self) -> None:
        """Close the write direction of the channel."""
        self._channel.shutdown_write()

    def forget(self) -> None:
        """Drop this channel from its owning session."""
        if self._owner is not None:
            self._owner.forget_channel(self)

    def close(self) -> None:
        """Close the channel and drop it from its owning session."""
        self._channel.close()
        self.forget()


class SshSession:
    """SSH connection to a hypervisor host with the Net::SSH2 surface in use."""

    def __init__(
        self,
        hostname: str,
        *,
        username: str = "root",
        password: str | None = None,
        port: int = DEFAULT_SSH_PORT,
        use_ssh_agent: bool = False,
    ) -> None:
        """Connect with a password or the ssh agent, retrying like the Perl backend."""
        self._client = self._connect(hostname, username, password, port, use_ssh_agent=use_ssh_agent)
        self._channels: list[SshChannel] = []
        self._blocking = True
        self._error: tuple[int, str, str] = (0, "", "")

    @staticmethod
    def _connect(
        hostname: str,
        username: str,
        password: str | None,
        port: int,
        *,
        use_ssh_agent: bool = False,
    ) -> paramiko.SSHClient:
        """Connect and authenticate, retrying while the guest may still be booting."""
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(_AcceptUnknownHostKeys())
        pretty = f"{username}@{hostname}:{port}"
        credentials: dict[str, object] = {
            "username": username,
            "password": password,
            "use_ssh_agent": use_ssh_agent,
        }
        for remaining in range(SSH_CONNECT_RETRY, 0, -1):
            error = SshSession._connect_once(client, hostname, port, credentials)
            if error is None:
                log.diag(f"SSH connection to {pretty} established")
                return client
            log.diag(
                f"Could not connect to {pretty}: {error}. "
                f"Retrying up to {remaining - 1} more times after sleeping {SSH_CONNECT_RETRY_INTERVAL}s"
            )
            time.sleep(SSH_CONNECT_RETRY_INTERVAL)
        msg = f"Error connecting to <{pretty}>"
        raise SshConnectionError(msg)

    @staticmethod
    def _connect_once(
        client: paramiko.SSHClient, hostname: str, port: int, credentials: dict[str, object]
    ) -> Exception | None:
        """Connect once, returning the error instead of raising it."""
        password = credentials["password"]
        try:
            client.connect(
                hostname,
                port=port,
                username=str(credentials["username"]),
                password=None if password is None else str(password),
                timeout=SSH_COMMAND_TIMEOUT_S,
                allow_agent=bool(credentials["use_ssh_agent"]),
                look_for_keys=bool(credentials["use_ssh_agent"]),
            )
        except (OSError, paramiko.SSHException) as err:
            return err
        return None

    def channel(self) -> SshChannel | None:
        """Open a new channel, or return None when the transport is gone."""
        transport = self._client.get_transport()
        if transport is None:
            self._error = (-1, "SSH", "no transport")
            return None
        channel = SshChannel(transport.open_session(), owner=self)
        channel.set_timeout(None if self._blocking else 0.0)
        self._channels.append(channel)
        return channel

    def forget_channel(self, channel: SshChannel) -> None:
        """Forget a closed channel so the session does not retain it."""
        if channel in self._channels:
            self._channels.remove(channel)

    def blocking(self, val: int) -> None:
        """Switch every channel between blocking and non-blocking reads."""
        self._blocking = bool(val)
        for channel in self._channels:
            channel.set_timeout(None if self._blocking else 0.0)

    def error(self) -> tuple[int, str, str]:
        """Return the last error code, name and message like Net::SSH2."""
        return self._error

    def die_with_error(self, msg: str = "") -> None:
        """Raise an SSH error with the last error detail appended."""
        code, _name, text = self._error
        detail = f"{code} {text}".strip() if code or text else ""
        error_msg = f"{msg}{detail}"
        raise SshConnectionError(error_msg)

    def disconnect(self) -> None:
        """Close the connection."""
        self._client.close()

    def scp_get(self, src: str, dest: str) -> bool:
        """Download src to dest over SFTP, returning whether it succeeded."""
        try:
            sftp = self._client.open_sftp()
        except (OSError, paramiko.SSHException) as err:
            self._error = (-1, "SCP", str(err))
            return False
        try:
            with sftp.open(src, "rb") as remote:
                Path(dest).write_bytes(remote.read())
        except (OSError, paramiko.SSHException) as err:
            self._error = (-1, "SCP", str(err))
            return False
        finally:
            sftp.close()
        return True
