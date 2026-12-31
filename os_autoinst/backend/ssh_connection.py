# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generic SSH connection layer of every backend, mirroring backend/baseclass.pm."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.backend.capture import NamedSelect, _fileno

if TYPE_CHECKING:
    from os_autoinst.backend.svirt_ssh import SshChannel, SshSession

MASKED_ARG_VALUE = "SECRET"
SSH_SERIAL_READ_BUFFER_SIZE = 4096


class SshConnectionMixin:
    """SSH connections and serial channels any backend may need.

    svirt_ssh pulls in paramiko, so it is imported per call: a backend that
    never opens an SSH connection must not need paramiko at import time.
    """

    _cached_ssh_connections: dict[str, SshSession]
    _serial_ssh: SshSession | None
    _serial_channel: SshChannel | None
    _serial_socket: object | None
    select_read: NamedSelect
    serialfile: str

    def init_ssh_connections(self) -> None:
        """Start without cached connections and without an SSH serial channel."""
        self._cached_ssh_connections = {}
        self._serial_ssh = None
        self._serial_channel = None
        self._serial_socket = None

    @staticmethod
    def hide_password(args: dict[str, object]) -> dict[str, object]:
        """Return connection arguments with the password masked."""
        hidden = dict(args)
        if hidden.get("password"):
            hidden["password"] = MASKED_ARG_VALUE
        return hidden

    def get_ssh_credentials(self, *_args: object) -> dict[str, object]:  # ruff: ignore[no-self-use]
        """Return no implicit credentials; callers pass them explicitly."""
        return {}

    def new_ssh_connection(self, **kwargs: object) -> SshSession:
        """Return a cached or freshly established SSH connection."""
        from os_autoinst.backend.svirt_ssh import DEFAULT_SSH_PORT, SshSession  # ruff: ignore[import-outside-top-level]

        log.diag(f"new_ssh_connection: {self.hide_password(kwargs)}")
        args = dict(self.get_ssh_credentials())
        args.update({key: value for key, value in kwargs.items() if value is not None})
        args.setdefault("username", "root")
        args.setdefault("port", DEFAULT_SSH_PORT)
        keep_open = bool(args.pop("keep_open", False))
        key = ",".join(f"{name}={args[name]}" for name in ("hostname", "username", "port"))
        if keep_open:
            cached = self._cached_ssh_connections.get(key)
            if cached is not None:
                probe = cached.channel()
                if probe is not None:
                    probe.close()
                    log.diag(f"Using existing SSH connection (key:{key})")
                    return cached
                log.diag(f"Closing broken SSH connection (key:{key})")
                cached.disconnect()
                del self._cached_ssh_connections[key]
        session = SshSession(
            str(args["hostname"]),
            username=str(args["username"]),
            password=None if args.get("password") is None else str(args["password"]),
            port=int(str(args["port"])),
            use_ssh_agent=bool(args.get("use_ssh_agent")),
        )
        if keep_open:
            self._cached_ssh_connections[key] = session
        return session

    def run_ssh(
        self,
        cmd: str,
        *,
        blocking: bool = True,
        **kwargs: object,
    ) -> tuple[SshSession, SshChannel]:
        """Execute cmd over SSH and return the connection and its channel."""
        log.diag(f"run_ssh: {cmd} {self.hide_password(kwargs)}")
        ssh = self.new_ssh_connection(**kwargs)
        chan = ssh.channel()
        if chan is None:
            msg = f'Unable to create SSH channel for executing "{cmd}"'
            ssh.die_with_error(msg)
        if not chan.exec(cmd):
            msg = f'Unable to execute "{cmd}"'
            ssh.die_with_error(msg)
        ssh.blocking(blocking)
        return ssh, chan

    def run_ssh_cmd(
        self,
        cmd: str,
        *,
        wantarray: bool = False,
        keep_open: bool = True,
        timeout: float | None = None,
        **kwargs: object,
    ) -> object:
        """Execute cmd over SSH and return its exit code or code, stdout and stderr."""
        from os_autoinst.backend.svirt_ssh import SSH_COMMAND_TIMEOUT_S  # ruff: ignore[import-outside-top-level]

        log.diag(f"run_ssh_cmd: {cmd} {self.hide_password(kwargs)}")
        ssh, chan = self.run_ssh(cmd, keep_open=keep_open, **kwargs)
        chan.send_eof()
        chan.set_timeout(timeout if timeout is not None else SSH_COMMAND_TIMEOUT_S)
        stdout, stderr = self._read_ssh_output(cmd, chan)
        ret = chan.exit_status()
        if stdout:
            log.diag(f"[run_ssh_cmd({cmd})] stdout:\n{stdout}")
        if stderr:
            log.diag(f"[run_ssh_cmd({cmd})] stderr:\n{stderr}")
        log.diag(f"[run_ssh_cmd({cmd})] exit-code: {ret}")
        chan.close()
        if not keep_open:
            ssh.disconnect()
        return (ret, stdout, stderr) if wantarray else ret

    @staticmethod
    def _read_ssh_output(cmd: str, chan: SshChannel) -> tuple[str, str]:
        """Read stdout and stderr of a running command until the channel ends."""
        from os_autoinst.backend.svirt_ssh import (  # ruff: ignore[import-outside-top-level]
            SSH_READ_BUFFER_SIZE,
            SshConnectionError,
        )

        stdout = ""
        stderr = ""
        while not chan.eof():
            pending = chan.read2()
            if pending is not None:
                stdout += pending[0]
                stderr += pending[1]
                continue
            chunk = chan.read(SSH_READ_BUFFER_SIZE)
            if chunk is None:
                chan.close()
                msg = f"Time out waiting for data (LIBSSH2_ERROR_TIMEOUT) on '{cmd}'"
                raise SshConnectionError(msg)
            stdout += chunk
        return stdout, stderr

    def start_ssh_serial(self, **kwargs: object) -> tuple[SshSession, SshChannel]:
        """Open a non-blocking SSH channel for grabbing the serial console."""
        self.stop_ssh_serial()
        ssh = self.new_ssh_connection(**kwargs)
        chan = ssh.channel()
        if chan is None:
            ssh.die_with_error("Unable to establish SSH channel for serial console")
        if not chan.pty(1):
            chan.close()
            ssh.disconnect()
            ssh.die_with_error("Unable to request a pty for the serial console")
        sock = ssh.sock
        if sock is None:
            chan.close()
            ssh.disconnect()
            ssh.die_with_error("Unable to get the SSH socket for the serial console")
        chan.blocking(0)
        chan.ext_data("merge")
        self._serial_ssh = ssh
        self._serial_channel = chan
        self._serial_socket = sock
        self.select_read.add(sock, "backend::baseclass::start_ssh_serial")
        return ssh, chan

    def check_ssh_serial(self, handle: object, *, write: bool = False) -> bool:
        """Drain pending SSH serial data into stdout and the serial file."""
        ssh = self._serial_ssh
        channel = self._serial_channel
        sock = self._serial_socket or (ssh.sock if ssh is not None else None)
        if ssh is None or channel is None or sock is None:
            return False
        if _fileno(handle) != _fileno(sock):
            return False
        if write:
            log.fctwarn("SSH serial: setup error: socket has been wrongly selected for writing")
            return True
        self._drain_ssh_serial(ssh, channel)
        return True

    def drain_buffered_ssh_serial(self) -> None:
        """Drain serial data the paramiko transport already buffered without waking select."""
        ssh = self._serial_ssh
        channel = self._serial_channel
        if ssh is None or channel is None:
            return
        self._drain_ssh_serial(ssh, channel)

    def _drain_ssh_serial(self, ssh: SshSession, channel: SshChannel) -> None:
        """Append every readable chunk to stdout and the serial file, closing a dead connection."""
        from os_autoinst.backend.svirt_ssh import LIBSSH2_ERROR_EAGAIN  # ruff: ignore[import-outside-top-level]

        while (chunk := channel.read(SSH_SERIAL_READ_BUFFER_SIZE)) is not None:
            if not chunk:
                break
            sys.stdout.write(chunk)
            with Path(self.serialfile).open("a", encoding="utf-8", errors="replace") as serial:
                serial.write(chunk)
        error_code, _error_name, error_string = ssh.error()
        if error_code == LIBSSH2_ERROR_EAGAIN:
            return
        log.fctwarn(f"ssh serial: unable to read: {error_string} (error code: {error_code}) - closing connection")
        self.stop_ssh_serial()

    def stop_ssh_serial(self) -> None:
        """Close the active SSH serial connection."""
        ssh = self._serial_ssh
        if ssh is None:
            return
        log.diag(f"Closing SSH serial connection with {ssh.hostname}")
        sock = self._serial_socket or ssh.sock
        if sock is not None:
            self.select_read.remove(sock)
        ssh.disconnect()
        self._serial_socket = None
        self._serial_channel = None
        self._serial_ssh = None

    def close_ssh_connections(self) -> None:
        """Close and forget every kept-open SSH connection."""
        for key, conn in self._cached_ssh_connections.items():
            log.diag(f"SSH disconnect {key}")
            conn.disconnect()
        self._cached_ssh_connections.clear()
