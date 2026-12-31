# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VMware specifics of the sshVirtsh domain define/start flow of consoles/sshVirtsh.pm."""

from __future__ import annotations

import base64
import gzip
import os
import re
import tempfile
from pathlib import Path

from os_autoinst import vars as runtime_vars
from os_autoinst.console.virsh_errors import SshVirtshError

DEFAULT_VMWARE_DATASTORE = "datastore1"
VMWARE_BOOT_DELAY_MS = "10000"
VMWARE_CONFIG_ENCODING = "gzip+base64"
VMWARE_DOMAIN = "sshVMwareServer"


class VirshVMwareDomainMixin:
    """Prepare the ESX connection and the VMX settings the domain needs on VMware."""

    def prepare_vmware_domain(self) -> None:
        """Write the libvirt auth file and point VMWARE_REMOTE_VMM at the ESX host."""
        username = self._vmware_variable("VMWARE_USERNAME")
        password = self._vmware_variable("VMWARE_PASSWORD")
        host = self._vmware_variable("VMWARE_HOST")
        handle, auth_file = tempfile.mkstemp(prefix="libvirtauth-", dir="/tmp")
        os.close(handle)
        self.run_cmd(
            f"cat > {auth_file} <<__END\n"
            "[credentials-vmware]\n"
            f"username={username}\n"
            f"password={password}\n"
            f"[auth-esx-{host}]\n"
            "credentials=vmware\n"
            "__END"
        )
        self._set_console_variable(
            "VMWARE_REMOTE_VMM",
            f"-c esx://{username}@{host}/?no_verify=1\\&authfile={auth_file} ",
        )

    def configure_vmware_vmx(self) -> None:
        """Set the boot delay, NVRAM, hardware version and guest info settings in the VMX file."""
        datastore = self.variables.get("VMWARE_DATASTORE") or DEFAULT_VMWARE_DATASTORE
        vmx = f"/vmfs/volumes/{datastore}/openQA/{self.name}.vmx"
        self._append_vmx(vmx, f'bios.bootDelay = "{VMWARE_BOOT_DELAY_MS}"')
        nvram = f"{self.name}.nvram"
        if not self.run_cmd(f"test -e /vmfs/volumes/{datastore}/openQA/{nvram}", domain=VMWARE_DOMAIN):
            self._append_vmx(vmx, f'nvram = "{nvram}"')
        hardware_version = self.variables.get("VMWARE_VM_HWVERSION")
        if hardware_version:
            self.run_cmd(
                f"""sed -i 's/^virtualHW.version = ".*"/virtualHW.version = "{hardware_version}"/' {vmx}""",
                domain=VMWARE_DOMAIN,
            )
        self._configure_guestinfo(vmx)

    def encode_config(self, config: str, key: str) -> str:
        """Return a gzip and base64 encoded config file below CASEDIR/data."""
        path = Path(str(self.variables.get("CASEDIR") or "")) / "data" / config
        if not path.is_file():
            msg = f"'{path}' either doesn't exist or it is not a file, update the {key} variable"
            raise SshVirtshError(msg)
        encoded = base64.b64encode(gzip.compress(path.read_bytes())).decode("ascii")
        return re.sub(r"\s+", "", encoded)

    def _set_console_variable(self, name: str, value: object) -> None:
        """Set a console variable and mirror it into the global runtime variables."""
        self.variables[name] = value
        runtime_vars.set_var(name, value)

    def _vmware_variable(self, name: str) -> str:
        """Return a required VMware variable."""
        value = self.variables.get(name)
        if not value:
            msg = f"Need variable {name}"
            raise SshVirtshError(msg)
        return str(value)

    def _append_vmx(self, vmx: str, setting: str) -> None:
        """Append one setting line to the VMX file of the domain."""
        self.run_cmd(f"echo '{setting}' >> {vmx}", domain=VMWARE_DOMAIN)

    def _configure_guestinfo(self, vmx: str) -> None:
        """Write the guestinfo settings of the configured provisioning tool into the VMX file."""
        tool = self.variables.get("GUESTINFO_CONFIG")
        if not tool or tool == "wizard":
            return
        if re.search(r"combustion|ignition", str(tool)):
            self._configure_combustion_and_ignition(vmx)
            return
        if tool == "cloud-init":
            self._configure_cloud_init(vmx)
            return
        msg = "Unknown provisioning option has been passed through GUESTINFO_CONFIG test variable"
        raise SshVirtshError(msg)

    def _configure_combustion_and_ignition(self, vmx: str) -> None:
        """Write the guestinfo settings of combustion and ignition configs."""
        combustion = self.variables.get("GUESTINFO_COMBUSTION")
        if combustion:
            conf = self.encode_config(str(combustion), "GUESTINFO_COMBUSTION")
            self._append_vmx(vmx, f'guestinfo.combustion.script = "{conf}"')
        ignition = self.variables.get("GUESTINFO_IGNITION")
        if ignition:
            conf = self.encode_config(str(ignition), "GUESTINFO_IGNITION")
            self._append_vmx(vmx, f'guestinfo.ignition.config.data.encoding = "{VMWARE_CONFIG_ENCODING}"')
            self._append_vmx(vmx, f'guestinfo.ignition.config.data = "{conf}"')

    def _configure_cloud_init(self, vmx: str) -> None:
        """Write the guestinfo settings of the cloud-init user-data and meta-data configs."""
        cloud_init = self.variables.get("GUESTINFO_CLOUD_INIT")
        if not cloud_init:
            msg = "GUESTINFO_CLOUD_INIT is unset, or does not contain user-data and meta-data configs"
            raise SshVirtshError(msg)
        conf_config, meta_config = str(cloud_init).split(",", 1)
        self._append_vmx(vmx, f'guestinfo.userdata.encoding = "{VMWARE_CONFIG_ENCODING}"')
        self._append_vmx(vmx, f'guestinfo.metadata.encoding = "{VMWARE_CONFIG_ENCODING}"')
        conf = self.encode_config(conf_config, "GUESTINFO_CLOUD_INIT")
        self._append_vmx(vmx, f'guestinfo.userdata = "{conf}"')
        meta = self.encode_config(meta_config, "GUESTINFO_CLOUD_INIT")
        self._append_vmx(vmx, f'guestinfo.metadata = "{meta}"')
