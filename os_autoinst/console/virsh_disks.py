# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Disk provisioning surface of the sshVirtsh console mirroring consoles/sshVirtsh.pm."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from pathlib import Path

from os_autoinst import log
from os_autoinst.console.virsh_commands import MIN_CMD_OUTPUT_PARTS
from os_autoinst.console.virsh_errors import SshVirtshError
from os_autoinst.console.vmware_datastore import copy_image_to_datastore, provide_image_in_datastore
from os_autoinst.console.vmware_scripts import vmid_script

DISK_BASEDIR = "/var/lib/libvirt/images/"
DEFAULT_DISK_SIZE = "20G"
ONE_MINUTE_S = 60
DISK_LOCK_RETRY_BUCKET = 5
DISK_LOCK_RETRY_AFTER_RECOVERY = 2
DISK_LOCK_RETRY_DELAY_S = 5


class DiskMixin:
    """Create, copy and render disk images for the sshVirtsh console."""

    def add_disk(self, args: dict[str, object] | None = None) -> None:
        """Create or attach a disk and render it like consoles/sshVirtsh.pm does."""
        a = dict(args or {})
        cdrom = bool(a.get("cdrom"))
        datastore = str(self.variables.get("VMWARE_DATASTORE") or "")
        openqa_datastore = f"/vmfs/volumes/{datastore}/openQA/"
        suffix = ".vmdk" if self.vmm_family == "vmware" else ".img"
        disk_file = f"{self.name}{a.get('dev_id')}{suffix}"
        if a.get("create"):
            disk_file = self._create_disk(a, openqa_datastore, disk_file)
        else:
            disk_file = self._copy_image_to_vm_host(a, openqa_datastore, disk_file, cdrom=cdrom)
        self._add_disk_xml(a, cdrom=cdrom, disk_file=disk_file, datastore=datastore)

    def _add_disk_xml(
        self,
        args: dict[str, object],
        *,
        cdrom: bool,
        disk_file: str,
        datastore: str,
    ) -> None:
        """Render an already prepared disk image into the domain XML."""
        dev, bus = self._handle_disk_type(vmm_family=self.vmm_family, cdrom=cdrom, dev_id=args.get("dev_id"))
        source_file = f"[{datastore}] openQA/{disk_file}" if self.vmm_family == "vmware" else disk_file
        source_file = re.sub(r"\.xz$", "", source_file)
        driver_type = None if self.vmm_family == "vmware" else ("raw" if cdrom else "qcow2")
        driver_cache = "unsafe" if driver_type == "qcow2" else None
        self._get_xml().add_disk(
            device="cdrom" if cdrom else "disk",
            source_file=source_file,
            dev=dev,
            bus=bus,
            driver_type=driver_type,
            driver_cache=driver_cache,
            bootorder=args.get("bootorder"),
        )

    @staticmethod
    def _handle_disk_type(*, vmm_family: str, cdrom: bool, dev_id: object) -> tuple[str, str]:
        """Return the target device name and bus for a disk like consoles/sshVirtsh.pm does."""
        if cdrom and vmm_family == "xen":
            return f"sd{dev_id}", "scsi"
        if vmm_family == "xen":
            return f"xvd{dev_id}", "xen"
        if vmm_family == "vmware" or (cdrom and vmm_family == "kvm"):
            return f"hd{dev_id}", "ide"
        if vmm_family == "kvm":
            return f"vd{dev_id}", "virtio"
        msg = f"Unsupported VMM family {vmm_family} for disk configuration"
        raise SshVirtshError(msg)

    def _create_disk(
        self,
        args: dict[str, object],
        openqa_datastore: str,
        disk_file: str,
    ) -> str:
        """Create an empty disk image either in the VMware datastore or on the host."""
        size = str(args.get("size") or DEFAULT_DISK_SIZE)
        if self.vmm_family == "vmware":
            vmware_disk_path = f"{openqa_datastore}{disk_file}"
            command = (
                f"( set -x; {vmid_script(self.name)};"
                "if [ $vmid ]; then "
                "vim-cmd vmsvc/power.off $vmid;"
                "for i in $(seq 1 10); do vim-cmd vmsvc/power.getstate $vmid | "
                'grep -q "Powered off" && break; sleep 1; done;'
                "vim-cmd vmsvc/destroy $vmid;"
                f"else rm -f {self.name}*;"
                "fi;"
                f"vmkfstools -v1 -U {vmware_disk_path};"
                f"vmkfstools -v1 -c {size} --diskformat thin {vmware_disk_path}; sleep 10 ) 2>&1"
            )
            if self.run_cmd(command, domain="sshVMwareServer"):
                msg = f"Can't create VMware image {vmware_disk_path}"
                raise SshVirtshError(msg)
            return disk_file
        file_path = f"{DISK_BASEDIR}{disk_file}"
        self._do_create_disk(file_path, size)
        return file_path

    def _do_create_disk(self, file_path: str, size: str, additional_args: str | None = None) -> None:
        """Create a qcow2 image, retrying while qemu-img cannot get its write lock."""
        command = f"qemu-img create '{file_path}' -f qcow2"
        if additional_args:
            command = f"{command} {additional_args}"
        command = f"{command} {size}"
        bucket = DISK_LOCK_RETRY_BUCKET
        active_recovery_attempted = False
        while True:
            ret, _stdout, stderr = self._cmd_result(command)
            if not (stderr and "lock" in stderr.lower()):
                if ret:
                    msg = f"qemu-img create failed for {file_path}: {stderr or ret}"
                    raise SshVirtshError(msg)
                return
            bucket -= 1
            if not bucket:
                if active_recovery_attempted:
                    msg = "Too many attempts to create disk"
                    raise SshVirtshError(msg)
                self._free_lock_forcefully()
                active_recovery_attempted = True
                bucket = DISK_LOCK_RETRY_AFTER_RECOVERY
            log.diag(f"Resource is still not free, waiting a bit more. {bucket} attempts left")
            time.sleep(DISK_LOCK_RETRY_DELAY_S)

    def _cmd_result(self, command: str) -> tuple[object, object, object]:
        """Run a command expecting the exit code, stdout and stderr tuple."""
        result = self.run_cmd(command, wantarray=True)
        if not isinstance(result, (list, tuple)) or len(result) < MIN_CMD_OUTPUT_PARTS:
            msg = f"Unexpected run_cmd result for '{command}': {result!r}"
            raise SshVirtshError(msg)
        return result[0], result[1], result[2]

    def _free_lock_forcefully(self) -> None:
        """Kill lingering processes when a qemu-img lock does not go away."""
        log.diag(f"Lock is still held. Attempting active recovery by force-killing lingering processes for {self.name}")
        self.run_cmd(f"{self.virsh()} destroy '{self.name}'")
        self.run_cmd(f"pkill -9 -f '{self.name}'")

    def _copy_image_to_vm_host(
        self,
        args: dict[str, object],
        openqa_datastore: str,
        disk_file: str,
        *,
        cdrom: bool,
    ) -> str:
        """Copy an image to the hypervisor and prepare its backing file when requested."""
        input_file = args.get("file")
        if not input_file:
            msg = "No file given"
            raise SshVirtshError(msg)
        file_basename = Path(str(input_file)).name
        backingfile = args.get("backingfile")
        vmware_disk_path = f"{openqa_datastore}{file_basename}"
        thinfile = re.sub(r"\.vmdk$", f"_{self.name}_thinfile.vmdk", vmware_disk_path)
        if cdrom or backingfile:
            if self.vmm_family == "vmware":
                copy_image_to_datastore(
                    self,
                    self.name,
                    backingfile,
                    file_basename,
                    vmware_openqa_datastore=openqa_datastore,
                    vmware_disk_path=vmware_disk_path,
                    vmware_disk_path_thinfile=thinfile,
                )
                if backingfile:
                    self._copy_nvram_vmware(openqa_datastore, vmware_disk_path)
            else:
                self._copy_image_else(str(input_file), file_basename)
        if not backingfile:
            basedir = "" if self.vmm_family == "vmware" else DISK_BASEDIR
            return f"{basedir}{file_basename}"
        if self.vmm_family == "vmware":
            return Path(thinfile).name
        file_path = f"{DISK_BASEDIR}{disk_file}"
        size = self._backingfile_size(args)
        self._do_create_disk(
            file_path,
            size,
            additional_args=f"-F qcow2 -b '{DISK_BASEDIR}{file_basename}'",
        )
        return file_path

    def _backingfile_size(self, args: dict[str, object]) -> str:
        """Return the larger of the requested size and the backing file virtual size."""
        size = str(args.get("size") or 0).replace("G", "")
        _ret, stdout, _stderr = self._cmd_result(f"qemu-img info --force-share --output=json {args.get('file')}")
        image_vsize = int(json.loads(str(stdout))["virtual-size"])
        requested = float(size)
        return str(image_vsize) if requested * 1024**3 <= image_vsize else f"{size}G"

    def _copy_nvram_vmware(self, openqa_datastore: str, vmware_disk_path: str) -> None:
        """Copy the nvram of a source VMX file into the datastore."""
        vmware_vmx_path = re.sub(r"\.vmdk$", ".vmx", vmware_disk_path)
        vmware_nvram_path = re.sub(r"\.vmdk$", ".nvram", vmware_disk_path)
        command = (
            f"set -x; if [ -e {vmware_vmx_path} ] && [ -e {vmware_nvram_path} ]; then "
            f"cp -f {vmware_nvram_path} {openqa_datastore}{self.name}.nvram; fi;"
        )
        if self.run_cmd(command, domain="sshVMwareServer"):
            msg = "No nvram was set in the source vmx file"
            raise SshVirtshError(msg)

    def _copy_image_else(self, input_file: str, file_basename: str) -> None:
        """Copy an image with rsync, optionally directly from the worker cache."""
        download_timeout = self._download_timeout("SVIRT_ASSET_DOWNLOAD_TIMEOUT_M", 15)
        inactivity_timeout = self._download_timeout("SVIRT_ASSET_DOWNLOAD_INACTIVITY_TIMEOUT_M", 2.5)
        rsync_args = f"--timeout='{inactivity_timeout}' --stats --partial --append-verify -av"
        if self.variables.get("SVIRT_WORKER_CACHE") and Path(file_basename).exists() and shutil.which("rsync"):
            credentials = self.get_ssh_credentials()
            absolute = Path(file_basename).resolve()
            log.diag(f"Syncing '{file_basename}' directly from worker host to {credentials['hostname']}")
            self._system(
                f"sshpass -p '{credentials['password']}' rsync -e 'ssh -o StrictHostKeyChecking=no' "
                f"{rsync_args} '{absolute}' '{credentials['username']}@{credentials['hostname']}:"
                f"{DISK_BASEDIR}{file_basename}'"
            )
        elif self.run_cmd_retrying_on_timeouts(
            f"rsync {rsync_args} '{input_file}' '{DISK_BASEDIR}{file_basename}'",
            timeout=download_timeout,
        ):
            msg = "rsync failed"
            raise SshVirtshError(msg)
        if file_basename.endswith(".xz"):
            self.run_cmd(f"nice ionice unxz -f -k '{DISK_BASEDIR}{file_basename}'")

    def _download_timeout(self, variable: str, default: float) -> int:
        """Return an asset download timeout in seconds."""
        raw = self.variables.get(variable)
        value = float(raw) if raw is not None else default
        return int(ONE_MINUTE_S * value)

    @staticmethod
    def _system(command: str) -> int:
        """Run a local command and return its exit status."""
        return subprocess.run(shlex.split(command), check=False).returncode  # ruff: ignore[subprocess-without-shell-equals-true]

    def provide_image_vmware_in_ds(self, *args: object, **kwargs: object) -> str:
        """Provide an image in the VMware datastore like consoles/VMWare.pm does."""
        return provide_image_in_datastore(self, *args, **kwargs)
