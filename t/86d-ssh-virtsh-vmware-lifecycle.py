# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, magic-value-comparison, too-many-locals, hardcoded-temp-file]
import base64
import gzip
import re
from pathlib import Path

import pytest
from svirt_virtsh_fakes import FakeBackend
from vmware_helpers import RecordingUserAgent

from os_autoinst import vars as runtime_vars
from os_autoinst.console import virsh_vmware_domain, vmware_console
from os_autoinst.console.ssh_virtsh import SshVirtsh, SshVirtshError
from os_autoinst.console.virsh_vmware_domain import VirshVMwareDomainMixin

VMWARE_VARIABLES = {
    "QEMURAM": 1024,
    "QEMUCPUS": 1,
    "VIRSH_VMM_FAMILY": "vmware",
    "VMWARE_HOST": "esx-host",
    "VMWARE_USERNAME": "vmware-user",
    "VMWARE_PASSWORD": "vmware-password",
}


@pytest.fixture(autouse=True)
def clean_runtime_vars():
    runtime_vars.clear_vars()
    yield
    runtime_vars.clear_vars()


def make_console(backend, **variables):
    configured = {**VMWARE_VARIABLES, **variables}
    return SshVirtsh("svirt", {"hostname": "vm-host"}, backend=backend, variables=configured)


def install_virsh(backend, *, nvram_present=True, define_result=(0, "", "")):
    def run_ssh_cmd(cmd, **kwargs):
        backend.ssh_cmds.append((cmd, kwargs))
        if " define " in cmd:
            return define_result
        if " dumpxml " in cmd:
            return (0, "<domain type='vmware' id='7'><name>openQA-SUT-1</name></domain>", "")
        if cmd.startswith("test -e ") and cmd.endswith(".nvram"):
            return 0 if nvram_present else 1
        return 0

    backend.run_ssh_cmd = run_ssh_cmd


def auth_file_of(backend):
    command = backend.ssh_cmds[0][0]
    match = re.match(r"cat > (\S+) <<__END\n", command)
    assert match
    return match.group(1), command


def commands_of(backend):
    return [command for command, _kwargs in backend.ssh_cmds]


def test_define_and_start_prepares_the_vmware_domain():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend)
    console.add_vnc({"port": 5901})

    console.define_and_start()

    auth_file, auth_command = auth_file_of(backend)
    try:
        assert auth_file.startswith("/tmp/libvirtauth-")
        assert auth_command == (
            f"cat > {auth_file} <<__END\n"
            "[credentials-vmware]\n"
            "username=vmware-user\n"
            "password=vmware-password\n"
            "[auth-esx-esx-host]\n"
            "credentials=vmware\n"
            "__END"
        )
        prefix = f"virsh -c esx://vmware-user@esx-host/?no_verify=1\\&authfile={auth_file} "
        assert console.variables["VMWARE_REMOTE_VMM"] == (
            f"-c esx://vmware-user@esx-host/?no_verify=1\\&authfile={auth_file} "
        )
        assert commands_of(backend) == [
            auth_command,
            f"{prefix} define /var/lib/libvirt/images/openQA-SUT-1.xml",
            "echo 'bios.bootDelay = \"10000\"' >> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx",
            "test -e /vmfs/volumes/datastore1/openQA/openQA-SUT-1.nvram",
            "echo 'nvram = \"openQA-SUT-1.nvram\"' >> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx",
            f"{prefix} start openQA-SUT-1 2> >(tee /tmp/os-autoinst-openQA-SUT-1-stderr.log >&2)",
            f"{prefix} dumpxml openQA-SUT-1",
        ]
        assert backend.stopped_svirt == 1
        assert '<domain type="vmware">' in backend.channel.written[0]
        assert 'port="5901" autoport="no"' in backend.channel.written[0]
        assert console.variables["VIRSH_VM_ID"] == "7"
        assert runtime_vars.get_var("VIRSH_VM_ID") == "7"
        assert runtime_vars.get_var("VMWARE_REMOTE_VMM") == console.variables["VMWARE_REMOTE_VMM"]
        assert backend.serial_grab_started == ["openQA-SUT-1"]
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_mirrors_the_vm_id_to_the_websocket_console(monkeypatch):
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend)
    fake = RecordingUserAgent(["", "<url>wss://esx-host/sdk</url>"])
    monkeypatch.setattr(vmware_console, "_UserAgent", lambda: fake)

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert console.variables["VIRSH_VM_ID"] == "7"
        assert runtime_vars.get_var("VIRSH_VM_ID") == "7"
        helper = vmware_console.VMWare()
        helper.host = "esx-host"
        helper.password = "vmware-password"
        assert helper.get_vmware_wss_url() == ("wss://esx-host/sdk", "vmware_soap_session=session")
        assert 'type="VirtualMachine">7<' in fake.transactions[1].req.body
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_skips_the_nvram_reference_when_the_nvram_is_missing():
    backend = FakeBackend()
    install_virsh(backend, nvram_present=False)
    console = make_console(backend)

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert "test -e /vmfs/volumes/datastore1/openQA/openQA-SUT-1.nvram" in commands_of(backend)
        assert not any(command.startswith("echo 'nvram = ") for command in commands_of(backend))
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_uses_a_custom_datastore():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, VMWARE_DATASTORE="my_datastore")

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert (
            "echo 'bios.bootDelay = \"10000\"' >> /vmfs/volumes/my_datastore/openQA/openQA-SUT-1.vmx"
        ) in commands_of(backend)
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_sets_the_requested_hardware_version():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, VMWARE_VM_HWVERSION="13")

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert (
            'sed -i \'s/^virtualHW.version = ".*"/virtualHW.version = "13"/\' '
            "/vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx"
        ) in commands_of(backend)
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_writes_the_combustion_guestinfo(tmp_path):
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(
        backend, CASEDIR=str(tmp_path), GUESTINFO_CONFIG="combustion", GUESTINFO_COMBUSTION="someTestScript"
    )
    console.encode_config = lambda *_args: "testingCombustion"

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert (
            "echo 'guestinfo.combustion.script = \"testingCombustion\"' "
            ">> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx"
        ) in commands_of(backend)
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_writes_the_ignition_guestinfo():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, GUESTINFO_CONFIG="ignition", GUESTINFO_IGNITION="testing/config.ign")
    console.encode_config = lambda *_args: "ignitionTEST"

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        commands = commands_of(backend)
        start = next(index for index, command in enumerate(commands) if " start " in command)
        assert commands[start - 2 : start] == [
            (
                "echo 'guestinfo.ignition.config.data.encoding = \"gzip+base64\"' "
                ">> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx"
            ),
            (
                "echo 'guestinfo.ignition.config.data = \"ignitionTEST\"' "
                ">> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx"
            ),
        ]
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_writes_the_cloud_init_guestinfo():
    backend = FakeBackend()
    install_virsh(backend)
    call_list = []
    console = make_console(backend, GUESTINFO_CONFIG="cloud-init", GUESTINFO_CLOUD_INIT="userdata.yaml,metadata.yaml")

    def record(config, key):
        call_list.append((config, key))
        return f"encoded-{config}"

    console.encode_config = record

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        vmx = "/vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx"
        assert call_list == [("userdata.yaml", "GUESTINFO_CLOUD_INIT"), ("metadata.yaml", "GUESTINFO_CLOUD_INIT")]
        commands = commands_of(backend)
        start = next(index for index, command in enumerate(commands) if " start " in command)
        assert commands[start - 4 : start] == [
            f"echo 'guestinfo.userdata.encoding = \"gzip+base64\"' >> {vmx}",
            f"echo 'guestinfo.metadata.encoding = \"gzip+base64\"' >> {vmx}",
            f"echo 'guestinfo.userdata = \"encoded-userdata.yaml\"' >> {vmx}",
            f"echo 'guestinfo.metadata = \"encoded-metadata.yaml\"' >> {vmx}",
        ]
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_rejects_an_unknown_provisioning_tool():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, GUESTINFO_CONFIG="not-valid")

    with pytest.raises(SshVirtshError, match="Unknown provisioning option"):
        console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert not any("start" in command for command in commands_of(backend))
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_rejects_cloud_init_without_configs():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, GUESTINFO_CONFIG="cloud-init")

    with pytest.raises(SshVirtshError, match="GUESTINFO_CLOUD_INIT is unset"):
        console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_skips_the_wizard_provisioning_tool():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, GUESTINFO_CONFIG="wizard")

    console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert not any("guestinfo" in command for command in commands_of(backend))
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_reports_a_failed_vmware_define():
    backend = FakeBackend()
    install_virsh(backend, define_result=(2, "", None))
    console = make_console(backend)

    with pytest.raises(SshVirtshError, match="virsh define failed: exit code 2"):
        console.define_and_start()

    auth_file, _auth_command = auth_file_of(backend)
    try:
        assert not any("bios.bootDelay" in command for command in commands_of(backend))
    finally:
        Path(auth_file).unlink(missing_ok=True)


def test_define_and_start_requires_the_vmware_username():
    backend = FakeBackend()
    install_virsh(backend)
    console = make_console(backend, VMWARE_USERNAME=None)

    with pytest.raises(SshVirtshError, match="Need variable VMWARE_USERNAME"):
        console.define_and_start()

    assert backend.ssh_cmds == []


def test_encode_config_writes_a_gzipped_and_base64_encoded_config(tmp_path):
    console = make_console(FakeBackend(), CASEDIR=str(tmp_path))
    data = tmp_path / "data"
    data.mkdir()
    (data / "combustion.script").write_text("combustion" * 100, encoding="utf-8")

    encoded = console.encode_config("combustion.script", "GUESTINFO_COMBUSTION")

    assert re.fullmatch(r"[A-Za-z0-9+/=]+", encoded)
    assert gzip.decompress(base64.b64decode(encoded)).decode() == "combustion" * 100
    assert len(encoded) < len("combustion" * 100)


def test_encode_config_rejects_a_missing_file(tmp_path):
    console = make_console(FakeBackend(), CASEDIR=str(tmp_path))

    with pytest.raises(SshVirtshError, match="update the GUESTINFO_COMBUSTION variable"):
        console.encode_config("missing.script", "GUESTINFO_COMBUSTION")


def test_vmware_domain_mixin_is_a_standalone_unit():
    class Minimal(VirshVMwareDomainMixin):
        def __init__(self):
            self.variables = {"VMWARE_HOST": "esx-host"}
            self.name = "openQA-SUT-1"
            self.commands = []

        def run_cmd(self, cmd, **kwargs):
            self.commands.append((cmd, kwargs))
            return 0

    unit = Minimal()
    unit.configure_vmware_vmx()
    assert unit.commands[0] == (
        "echo 'bios.bootDelay = \"10000\"' >> /vmfs/volumes/datastore1/openQA/openQA-SUT-1.vmx",
        {"domain": virsh_vmware_domain.VMWARE_DOMAIN},
    )
