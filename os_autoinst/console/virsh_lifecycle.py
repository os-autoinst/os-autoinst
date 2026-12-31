# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Domain define/start flow of the sshVirtsh console."""

from __future__ import annotations

from os_autoinst import log
from os_autoinst.console.virsh_errors import SshVirtshError
from os_autoinst.console.virsh_vmware_domain import VirshVMwareDomainMixin


class VirshLifecycleMixin(VirshVMwareDomainMixin):
    """Define, start and identify the libvirt domain as consoles/sshVirtsh.pm does."""

    def define_and_start(self, **kwargs: object) -> None:
        """Define the domain in libvirt, start it and remember its VM id."""
        if self.vmm_family == "vmware":
            self.prepare_vmware_domain()
        run_ssh = self._backend_method("run_ssh")
        xml_data = self.domain_xml_string()
        xml_file = f"/var/lib/libvirt/images/{self.name}.xml"
        log.diag(f"Creating libvirt configuration file {xml_file}:\n{self._masked_xml(xml_data)}")
        ssh, chan = run_ssh(f"cat > {xml_file}", keep_open=True, **self.get_ssh_credentials())
        if not chan.write(xml_data):
            ssh.die_with_error()
        chan.send_eof()
        chan.close()

        if kwargs.get("pre_cleanup", True):
            self._backend_method("do_stop_vm_svirt")()

        virsh = self.virsh()
        ret, _stdout, stderr = self.run_cmd(f"{virsh} define {xml_file}", wantarray=True)
        if ret:
            detail = self._masked_xml(str(stderr or "").rstrip()) or f"exit code {ret}"
            msg = f"virsh define failed: {detail}"
            raise SshVirtshError(msg)

        if self.vmm_family == "vmware":
            self.configure_vmware_vmx()

        ret = self.run_cmd(f"{virsh} start {self.name} 2> >(tee /tmp/os-autoinst-{self.name}-stderr.log >&2)")
        log.diag(f"Dump actually used libvirt configuration file {'(broken)' if ret else '(working)'}")
        config = self.get_cmd_output(f"{virsh} dumpxml {self.name}")
        if ret:
            msg = f"virsh start failed: {ret}\n\nvirsh domain XML:\n{self._masked_xml(str(config))}"
            raise SshVirtshError(msg)
        vm_id = self._domain_id(config)
        if not vm_id and self.variables.get("VMWARE_VNC_OVER_WS"):
            msg = (
                "virsh domain XML does not specify VM ID which is required from VNC over WebSockets:\n"
                f"{self._masked_xml(str(config))}"
            )
            raise SshVirtshError(msg)
        self._set_console_variable("VIRSH_VM_ID", vm_id)

        self.start_serial_grab()
