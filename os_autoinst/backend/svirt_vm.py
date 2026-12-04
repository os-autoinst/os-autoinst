# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VM lifecycle, shutdown and snapshot operations of the svirt backend."""

from __future__ import annotations

import time

from os_autoinst import log
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.svirt_commands import SERIAL_TERMINAL_LOG_PATH

MAX_FREERDP_ATTEMPTS = 5
FREERDP_START_WAIT_S = 10


class VmMixin:
    """VM lifecycle, shutdown and snapshot commands from backend/svirt.pm."""

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Initialize variables and register the svirt console."""
        num_disks = self.variables.get("NUMDISKS", 1)
        if "RAIDLEVEL" in self.variables:
            self.variables.setdefault("NUMDISKS", 4)
        else:
            self.variables.setdefault("NUMDISKS", num_disks)
        self.truncate_serial_file()

        hostname = self.variables.get("VIRSH_HOSTNAME")
        if not hostname:
            msg = "Need variables VIRSH_HOSTNAME"
            raise BackendError(msg)
        ssh_args: dict[str, object] = {
            "hostname": str(hostname),
            "username": self.variables.get("VIRSH_USERNAME", "root"),
            "password": self.variables.get("VIRSH_PASSWORD", ""),
        }
        self.console_registry.add_console("svirt", ssh_args, "consoles::sshVirtsh")
        return {}

    def do_stop_vm_hyperv(self) -> None:
        """Stop and remove VM on Hyper-V host."""
        vm = self.vmname
        ps = "powershell -Command"
        self.run_ssh_cmd(f"{ps} Stop-VM -Force -VMName {vm} -TurnOff")
        self.run_ssh_cmd(f"{ps} \"$ProgressPreference='SilentlyContinue'; Remove-VM -Force -VMName {vm}\"")

    def do_stop_vm_svirt(self) -> None:
        """Destroy and undefine domain on libvirt host."""
        vm = self.vmname
        v = self.virsh()
        if self.run_ssh_cmd(f"{v} dominfo {vm} 2>/dev/null") == 0:
            self.run_ssh_cmd(f"{v} destroy {vm}")
            self.run_ssh_cmd(f"{v} undefine --snapshots-metadata {vm}")
            if self.run_ssh_cmd(f"{v} dominfo {vm} 2>/dev/null") == 0:
                warn_msg = (
                    f"Domain '{vm}' still exists after undefine attempt. "
                    "The QEMU process is likely stuck (D-state) on the host."
                )
                log.fctwarn(warn_msg)

    def _is_keep_vm_running(self) -> bool:
        """Return whether VM destruction is disabled."""
        return bool(self.variables.get("SVIRT_KEEP_VM_RUNNING"))

    def do_stop_vm(self, *_args: object) -> dict[str, object]:
        """Stop serial capture, destroy VM unless kept, and retrieve logs."""
        self.stop_serial_grab()
        if not self._is_keep_vm_running():
            vm = self.vmname
            log.diag(f"Destroying {vm} virtual machine")
            if self.is_hyperv:
                self.do_stop_vm_hyperv()
            else:
                self.do_stop_vm_svirt()

        if self.need_delete_log:
            self.scp_get(self.serial_terminal_log_file(), SERIAL_TERMINAL_LOG_PATH)
            self.delete_log()

        return {}

    @staticmethod
    def is_shutdown_cmd_hyperv(vmname: str) -> str:
        """Return powershell shutdown check command for Hyper-V."""
        return (
            f'powershell -Command "if ($(Get-VM -VMName {vmname} | '
            "Where-Object {$_.state -eq 'Off'})) { exit 1 } else { exit 0 }\""
        )

    def is_shutdown_cmd_svirt(self, vmname: str) -> str:
        """Return virsh shutdown check command."""
        return f"! {self.virsh()} dominfo {vmname} 2>/dev/null | grep -w 'shut off'"

    def is_shutdown(self, *_args: object) -> object:
        """Check whether the VM is in shutdown state."""
        vm = self.vmname
        cmd = self.is_shutdown_cmd_hyperv(vm) if self.is_hyperv else self.is_shutdown_cmd_svirt(vm)
        return self.run_ssh_cmd(cmd)

    def can_handle(self, args: dict[str, object]) -> dict[str, int] | None:
        """Return whether this backend handles snapshots."""
        if args.get("function") == "snapshots" and self.vmm_family in {"kvm", "hyperv", "vmware"}:
            return {"ret": 1}
        return None

    def save_snapshot(self, args: dict[str, object]) -> None:
        """Save a snapshot on the hypervisor."""
        snapname = str(args.get("name", ""))
        vm = self.vmname
        if self.is_hyperv:
            ps = "powershell -Command"
            cmd = (
                f"{ps} Remove-VMSnapshot -VMName {vm} -Name {snapname}; "
                f"{ps} \"$ProgressPreference='SilentlyContinue'; "
                f'Checkpoint-VM -VMName {vm} -SnapshotName {snapname}"'
            )
        else:
            v = self.virsh()
            cmd = f"{v} snapshot-delete {vm} {snapname}; {v} snapshot-create-as {vm} {snapname}"
        rsp = self.run_ssh_cmd(cmd)
        log.diag(f"SAVE VM {vm} as {snapname} snapshot, return code={rsp}")
        if rsp:
            msg = "svirt: save_snapshot failed"
            raise BackendError(msg)

    def load_snapshot(self, args: dict[str, object]) -> str:
        """Load a snapshot on the hypervisor."""
        snapname = str(args.get("name", ""))
        vm = self.vmname
        post_cmd = ""
        if self.is_hyperv:
            ps = "powershell -Command"
            cmd = (
                f"{ps} \"$ProgressPreference='SilentlyContinue'; "
                f'Restore-VMSnapshot -VMName {vm} -Name {snapname} -Confirm:$false"'
            )
            self.run_ssh_cmd(cmd)
            creds = self.get_ssh_credentials("hyperv")
            self.run_ssh_cmd(f"mv -v xfreerdp_{vm}_stop xfreerdp_{vm}_stop.bkp", **creds)
            for _ in range(MAX_FREERDP_ATTEMPTS):
                time.sleep(FREERDP_START_WAIT_S)
                pgrep_cmd = f"pgrep --full --list-full xfreerdp.*$(cat xfreerdp_{vm}_stop.bkp)"
                if not self.run_ssh_cmd(pgrep_cmd, **creds):
                    break
            else:
                msg = "xfreerdp did not start"
                raise BackendError(msg)
            rsp = 0
        else:
            rsp = self.run_ssh_cmd(f"{self.virsh()} snapshot-revert {vm} {snapname}")
            if self.is_vmware:
                post_cmd = "vmware_fixup"

        log.diag(f"LOAD snapshot {snapname} to {vm}, return code={rsp}")
        if rsp:
            msg = "svirt: load_snapshot failed"
            raise BackendError(msg)
        return post_cmd
