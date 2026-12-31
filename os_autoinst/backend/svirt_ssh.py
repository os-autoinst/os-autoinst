# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH connection and channel layer of the svirt backend, mirroring backend/baseclass.pm."""

from __future__ import annotations

import codecs
import inspect
import time
from pathlib import Path
from typing import override

import paramiko

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.backend.errors import BackendError

DEFAULT_SSH_PORT = 22
SSH_CONNECT_RETRY = 5
SSH_CONNECT_RETRY_INTERVAL = 10
SSH_COMMAND_TIMEOUT_S = 300
SSH_READ_BUFFER_SIZE = 4096
DEFAULT_PTY_TERM = "vt100"
DEFAULT_PTY_WIDTH = 80
DEFAULT_PTY_HEIGHT = 24
PTY_REQUEST_FLAG = 1
LIBSSH2_ERROR_EAGAIN = -37
SSH_CHANNEL_CLOSED = -1
# paramiko releases without terminal-mode support reject a modes keyword argument
_PTY_MODES_SUPPORTED = "modes" in inspect.signature(paramiko.Channel.get_pty).parameters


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
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def blocking(self, value: object = None) -> bool | None:
        """Return whether reads block, or switch the mode like Net::SSH2."""
        if value is None:
            return self._channel.gettimeout() is None
        self.set_timeout(None if value else 0.0)
        return None

    def set_timeout(self, timeout: float | None) -> None:
        """Set the read timeout in seconds, None for blocking reads."""
        self._channel.settimeout(timeout)

    def request_pty(
        self,
        *,
        term: str = DEFAULT_PTY_TERM,
        width: int = DEFAULT_PTY_WIDTH,
        height: int = DEFAULT_PTY_HEIGHT,
        modes: dict[str, object] | None = None,
    ) -> None:
        """Request a pseudo terminal for the next command."""
        arguments: dict[str, object] = {"term": term, "width": width, "height": height}
        if modes and _PTY_MODES_SUPPORTED:
            arguments["modes"] = modes
        self._channel.get_pty(**arguments)

    def pty(self, *args: object) -> bool:
        """Request a pty, accepting the Perl flag or the term, modes and columns form."""
        term, width, modes = DEFAULT_PTY_TERM, DEFAULT_PTY_WIDTH, None
        if args and args[0] != PTY_REQUEST_FLAG:
            requested_term, *rest = args
            term = str(requested_term)
            modes = rest[0] if rest and isinstance(rest[0], dict) else None
            width = int(str(rest[1])) if len(rest) > 1 else DEFAULT_PTY_WIDTH
        try:
            self.request_pty(term=term, width=width, modes=modes)
        except (OSError, paramiko.SSHException):
            return False
        return True

    def ext_data(self, mode: str) -> bool:
        """Merge extended data into reads like the Net::SSH2 merge mode."""
        if mode != "merge":
            return False
        self._channel.set_combine_stderr(True)
        return True

    def shell(self) -> bool:
        """Start an interactive shell, returning whether the request was accepted."""
        try:
            self._channel.invoke_shell()
        except (OSError, paramiko.SSHException):
            return False
        return True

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
            self._record_error(LIBSSH2_ERROR_EAGAIN, "LIBSSH2_ERROR_EAGAIN", "would block")
            return None
        except (EOFError, OSError) as err:
            self._record_error(SSH_CHANNEL_CLOSED, "SSH_CHANNEL_CLOSED", str(err))
            self.forget()
            return None
        if not data:
            self._record_error(SSH_CHANNEL_CLOSED, "SSH_CHANNEL_CLOSED", "remote side closed the channel")
            self.forget()
            return self._decoder.decode(b"", final=True)
        return self._decoder.decode(data)

    def _record_error(self, code: int, name: str, text: str) -> None:
        """Keep the read error on the session so callers see the Net::SSH2 error()."""
        if self._owner is not None:
            self._owner.set_error(code, name, text)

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
        self.hostname = hostname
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
        retry = int(runtime_vars.get_var("SSH_CONNECT_RETRY", SSH_CONNECT_RETRY))
        interval = float(runtime_vars.get_var("SSH_CONNECT_RETRY_INTERVAL", SSH_CONNECT_RETRY_INTERVAL))
        for remaining in range(retry, 0, -1):
            error = SshSession._connect_once(client, hostname, port, credentials)
            if error is None:
                log.diag(f"SSH connection to {pretty} established")
                return client
            log.diag(
                f"Could not connect to {pretty}: {error}. "
                f"Retrying up to {remaining - 1} more times after sleeping {interval:g}s"
            )
            time.sleep(interval)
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

    @property
    def sock(self) -> object | None:
        """Transport socket usable with select.select, like Net::SSH2's socket accessor."""
        transport = self._client.get_transport()
        return None if transport is None else transport.sock

    def error(self) -> tuple[int, str, str]:
        """Return the last error code, name and message like Net::SSH2."""
        return self._error

    def error_string(self) -> str:
        """Return only the last error message, as Net::SSH2's error() is used in scalar context."""
        return self._error[2]

    def set_error(self, code: int, name: str, text: str) -> None:
        """Record the last channel error for error()."""
        self._error = (code, name, text)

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
