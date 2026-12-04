# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH command, asset and serial-grab operations of the svirt backend."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_ssh import (
    DEFAULT_SSH_PORT,
    SSH_COMMAND_TIMEOUT_S,
    SSH_READ_BUFFER_SIZE,
    SshChannel,
    SshConnectionError,
    SshSession,
)

MASKED_ARG_VALUE = "SECRET"
SERIAL_TERMINAL_LOG_PATH = "serial_terminal.txt"


class CommandMixin:
    """SSH commands, asset downloads and serial grabs from backend/svirt.pm."""

    def serial_terminal_log_file(self) -> str:
        """Return the remote path for the serial terminal log."""
        jobtoken = self.variables.get("JOBTOKEN")
        if not jobtoken:
            msg = "Need variable JOBTOKEN"
            raise BackendError(msg)
        tmp = tempfile.gettempdir()
        return f"{tmp}/{SERIAL_TERMINAL_LOG_PATH}.{jobtoken}"

    def delete_log(self) -> None:
        """Delete remote serial terminal logfile."""
        log_file = self.serial_terminal_log_file()
        self.run_ssh_cmd(f"[ -f '{log_file}' ] && rm -v {log_file}")

    def die(self, err: str = "") -> None:
        """Clean up logfiles if needed and raise BackendError."""
        if self.need_delete_log:
            log.fctwarn("error, cleanup logs before die")
            self.delete_log()
        raise BackendError(err)

    def open_serial_console_via_ssh(
        self,
        name: str,
        *,
        devname: str = "",
        port: object = "",
        blocking: bool = False,
    ) -> tuple[object, object]:
        """Open SSH session running script-wrapped serial console."""
        jobtoken = self.variables.get("JOBTOKEN")
        if not jobtoken:
            msg = "Need variable JOBTOKEN"
            raise BackendError(msg)
        marker = f"CONSOLE_EXIT_{jobtoken}"
        log_file = self.serial_terminal_log_file()
        p = str(port) if port else ""
        d = str(devname) if devname else ""

        if self.is_hyperv:
            server = self.variables.get("HYPERV_SERVER", "")
            cmd = f"socat - TCP4:{server}:{p},crnl"
        elif self.is_vmware:
            server = self.variables.get("VMWARE_HOST", "")
            cmd = f"socat - TCP4:{server}:{p},crnl"
        else:
            cmd = f"virsh console {name} {d}{p}"

        cmd_full = f"script -f {log_file} -c '{cmd}; echo \"{marker} $?\"'"
        log.diag(
            f"Starting SSH connection to connect to libvirt domain '{name}' (cmd: '{cmd}'), full cmd: '{cmd_full}'"
        )
        ssh, chan = self.run_ssh(cmd_full, blocking=blocking)

        max_tries = 10
        while self.run_ssh_cmd(f"test -e {log_file}") != 0 and max_tries > 0:
            max_tries -= 1
            time.sleep(0.01)

        if max_tries < 1:
            msg = f"Command 'script' did not create logfile {log_file}"
            self.die(msg)

        self.need_delete_log = True
        ret = self.run_ssh_cmd(f"grep -q '^{marker}' {log_file}")
        if not ret:
            res = self.run_ssh_cmd(f"cat {log_file}", wantarray=True)
            stdout = res[1] if isinstance(res, (list, tuple)) and len(res) > 1 else str(res)
            msg = f"problem with virsh: cmd: '{cmd}', output of script wrapper: '{stdout}')"
            self.die(msg)

        return ssh, chan

    def scp_get(self, src: str, dest: str) -> None:
        """Download remote file over SCP."""
        log.diag(f"SCP file: '{src}' => '{dest}'")
        creds = self.get_ssh_credentials("hyperv" if self.is_hyperv else "default")
        ssh = self.new_ssh_connection(**creds)
        dest_path = Path(dest)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if not ssh.scp_get(src, str(dest_path)):
            msg = "SCP failed"
            raise BackendError(msg)
        ssh.disconnect()

    def do_extract_assets(self, args: dict[str, object]) -> dict[str, object]:
        """Extract domain disk image asset to target directory."""
        name = str(args.get("name", "asset.qcow2"))
        img_dir = str(args.get("dir", "assets"))
        Path(img_dir).mkdir(parents=True, exist_ok=True)
        dest = Path(img_dir) / name
        src = str(args.get("source") or f"/var/lib/libvirt/images/{name}")
        self.scp_get(src, str(dest))
        return {"exported": str(dest)}

    def start_serial_grab(self, name: str | None = None) -> bool | None:
        """Start serial console grab via SSH, returning None when the grab fails."""
        vm = name or self.vmname
        creds = self.get_ssh_credentials("hyperv" if self.is_hyperv else "default")
        ssh, chan = self.start_ssh_serial(**creds)
        if self.is_hyperv:
            srv = self.variables.get("HYPERV_SERVER", "")
            port = self.variables.get("HYPERV_SERIAL_PORT", "")
            cmd = f"socat - TCP4:{srv}:{port},crnl"
        elif self.is_vmware:
            srv = self.variables.get("VMWARE_HOST", "")
            port = self.variables.get("VMWARE_SERIAL_PORT", "")
            cmd = f"socat - TCP4:{srv}:{port},crnl"
        else:
            cmd = f"virsh console {vm}"

        log.diag("svirt: grabbing serial console")
        ssh.blocking(1)
        if not chan.exec(cmd):
            _code, _name, text = ssh.error()
            log.fctwarn(f"svirt: unable to grab serial console at this point: {text or 'unknown SSH error'}")
            ssh.blocking(0)
            return None
        ssh.blocking(0)
        return True

    def stop_serial_grab(self, *_args: object) -> None:
        """Stop serial console grab."""
        self.stop_ssh_serial()

    @staticmethod
    def hide_password(args: dict[str, object]) -> dict[str, object]:
        """Return connection arguments with the password masked."""
        hidden = dict(args)
        if hidden.get("password"):
            hidden["password"] = MASKED_ARG_VALUE
        return hidden

    def new_ssh_connection(self, **kwargs: object) -> SshSession:
        """Return a cached or freshly established SSH connection."""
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

    def start_ssh_serial(self, **kwargs: object) -> tuple[SshSession, SshChannel]:
        """Open a non-blocking SSH channel for grabbing the serial console."""
        self.stop_ssh_serial()
        ssh = self.new_ssh_connection(**kwargs)
        chan = ssh.channel()
        if chan is None:
            ssh.die_with_error("Unable to establish SSH channel for serial console")
        chan.request_pty()
        ssh.blocking(0)
        self._serial_ssh = ssh
        self._serial_channel = chan
        return ssh, chan

    def stop_ssh_serial(self) -> None:
        """Close the active SSH serial connection."""
        ssh = self._serial_ssh
        if ssh is None:
            return
        log.diag("Closing SSH serial connection")
        ssh.disconnect()
        self._serial_channel = None
        self._serial_ssh = None

    def close_ssh_connections(self) -> None:
        """Close and forget every kept-open SSH connection."""
        for key, conn in self._cached_ssh_connections.items():
            log.diag(f"SSH disconnect {key}")
            conn.disconnect()
        self._cached_ssh_connections.clear()
