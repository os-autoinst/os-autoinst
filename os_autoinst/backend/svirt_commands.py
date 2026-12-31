# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""SSH command, asset and serial-grab operations of the svirt backend."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.ssh_connection import SshConnectionMixin

SERIAL_TERMINAL_LOG_PATH = "serial_terminal.txt"


class CommandMixin(SshConnectionMixin):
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
