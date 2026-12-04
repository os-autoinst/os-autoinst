# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[import-private-name, private-member-access]

import hashlib
import lzma
from pathlib import Path

import pytest
from vmware_helpers import LocalSvirt, SequencedSvirt, StaticSvirt, make_datastore

from os_autoinst import vars as runtime_vars
from os_autoinst.console import vmware as vmware_module
from os_autoinst.console import vmware_datastore as datastore_module
from os_autoinst.console import vnc_socket
from os_autoinst.console.registry import ConsoleRegistry
from os_autoinst.console.vmware_datastore import copy_image_to_datastore, provide_image_in_datastore
from os_autoinst.console.vmware_scripts import (
    _atomic_copy_script,
    _atomic_decompress_script,
    _claim_copy_script,
    _copy_marker_path,
    _digest_script,
    _expected_checksum,
    _failure_note_path,
    _indent,
    _record_verified_script,
    _replace_notice_script,
    _tmp_image_path,
    _verified_record_path,
    _verified_script,
    vmid_script,
)
from os_autoinst.console.vnc import VNC
from os_autoinst.console.vnc_errors import VNCSetupError


@pytest.fixture(autouse=True)
def clean_runtime_vars():
    runtime_vars.clear_vars()
    yield
    runtime_vars.clear_vars()


def test_script_helpers_match_the_perl_oracle(tmp_path):
    temp = str(tmp_path / "a")
    assert _indent("a\n  b\n\n") == "a\n  b\n"
    assert _indent("a\n  b\n\n", 2) == "        a\n          b\n"
    assert vmid_script("openQA-SUT-1") == (
        "vmid=$(vim-cmd vmsvc/getallvms | awk '$2 == \"openQA-SUT-1\" { print $1 }')"
    )
    assert _tmp_image_path("/ds/a.iso", "job") == "/ds/a.iso.job.part"
    assert _failure_note_path("/ds/a.iso", "job") == "/ds/a.iso.job.failed"
    assert _verified_record_path("/ds/a.iso") == "/ds/a.iso.verified"
    assert _copy_marker_path("/ds/a.iso") == "/ds/a.iso.copying"
    assert _replace_notice_script("/ds/a.iso").startswith('[ ! -e "/ds/a.iso" ]')
    assert "sha256" in _digest_script(temp, "a" * 64)
    assert "sha512" in _digest_script(temp, "a" * 128)
    assert not _record_verified_script("/ds/a.iso")
    assert _record_verified_script("/ds/a.iso", "sum") == 'echo "sum" > "/ds/a.iso.verified"\n'
    assert _verified_script() == '_verified() { test -e "$1"; }\n'
    assert "verified" in _verified_script("sum")
    assert "Checksum mismatch" in _atomic_copy_script("/src", "/ds/a", temp, "a" * 64, "/ds/a.failed")
    assert "Decompressed" in _atomic_decompress_script("/src", "/ds/a", temp, "a" * 64)
    assert "Waiting for another job" in _claim_copy_script("/ds/a", "job")
    assert "Not copying" in _claim_copy_script("/ds/a", "job", "a" * 64, 1, 2)


def test_expected_checksum_selects_only_a_usable_digest(monkeypatch):
    digest = "a" * 64
    runtime_vars.set_var("CHECKSUM_ISO", digest.upper())
    runtime_vars.set_var("ISO", "/factory/iso/image.iso")
    assert _expected_checksum("image.iso") == digest
    assert _expected_checksum("other.iso") is None
    runtime_vars.clear_vars()
    runtime_vars.set_var("CHECKSUM_ISO", digest)
    runtime_vars.set_var("ISO", "/factory/iso/image.iso.xz")
    assert _expected_checksum("image.iso") is None
    runtime_vars.clear_vars()
    runtime_vars.set_var("CHECKSUM_MISSING", digest)
    assert _expected_checksum("missing.iso") is None
    runtime_vars.clear_vars()
    runtime_vars.set_var("CHECKSUM_EMPTY", None)
    runtime_vars.set_var("EMPTY", "/factory/iso/empty.iso")
    assert _expected_checksum("empty.iso") is None
    runtime_vars.clear_vars()
    runtime_vars.set_var("CHECKSUM_ISO", "deadbeef")
    runtime_vars.set_var("ISO", "/factory/iso/image.iso")
    logged = []
    monkeypatch.setattr(datastore_module.log, "diag", logged.append)
    assert _expected_checksum("image.iso") is None
    assert logged == ["Ignoring CHECKSUM_ISO, 'deadbeef' is not a SHA-256 or SHA-512 digest"]


def test_provide_image_in_datastore_publishes_a_verified_copy(tmp_path):
    source, datastore = make_datastore(tmp_path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    runtime_vars.set_var("CHECKSUM_ISO", digest.upper())
    runtime_vars.set_var("ISO", str(source))
    svirt = LocalSvirt()
    dest = provide_image_in_datastore(svirt, str(source), str(datastore))
    assert Path(dest).read_bytes() == source.read_bytes()
    assert dest == str(datastore / "image.iso")
    assert "Verified" in svirt.results[0][1]
    assert not list(datastore.glob("*.part"))


def test_provide_image_in_datastore_decompresses_an_xz_image(tmp_path):
    source, datastore = make_datastore(tmp_path)
    compressed = lzma.compress(b"decompressed payload")
    xz_source = source.with_name("disk.vmdk.xz")
    xz_source.write_bytes(compressed)
    digest = hashlib.sha256(compressed).hexdigest()
    runtime_vars.set_var("CHECKSUM_ISO", digest)
    runtime_vars.set_var("ISO", str(xz_source))
    svirt = LocalSvirt()
    dest = provide_image_in_datastore(svirt, str(xz_source), str(datastore))
    assert Path(dest).read_bytes() == b"decompressed payload"
    assert Path(str(dest) + ".xz").exists()
    assert "Decompressed" in svirt.results[0][1]
    assert not list(datastore.glob("*.part"))


def test_provide_image_in_datastore_rejects_a_mismatch(tmp_path):
    source, datastore = make_datastore(tmp_path)
    runtime_vars.set_var("CHECKSUM_ISO", "b" * 64)
    runtime_vars.set_var("ISO", str(source))
    svirt = LocalSvirt()
    with pytest.raises(RuntimeError, match=r"Error on VMware image .* preparation"):
        provide_image_in_datastore(svirt, str(source), str(datastore))
    dest = datastore / "image.iso"
    assert not dest.exists()
    assert "Checksum mismatch" in Path(_failure_note_path(str(dest), "openQA-SUT-1")).read_text(encoding="utf-8")
    assert not list(datastore.glob("*.part"))


def test_provide_image_in_datastore_copies_unverified_without_a_checksum(tmp_path):
    source, datastore = make_datastore(tmp_path)
    svirt = LocalSvirt()
    dest = provide_image_in_datastore(svirt, str(source), str(datastore))
    assert Path(dest).read_bytes() == source.read_bytes()
    assert "Verified" not in svirt.results[0][1]


def test_provide_image_in_datastore_reuses_a_verified_image(tmp_path):
    source, datastore = make_datastore(tmp_path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    runtime_vars.set_var("CHECKSUM_ISO", digest)
    runtime_vars.set_var("ISO", str(source))
    dest = datastore / "image.iso"
    dest.write_bytes(b"published earlier")
    Path(_verified_record_path(str(dest))).write_text(digest, encoding="utf-8")
    svirt = LocalSvirt()
    provide_image_in_datastore(svirt, str(source), str(datastore))
    assert dest.read_bytes() == b"published earlier"
    assert "ready" in svirt.results[0][1]


def test_provide_image_in_datastore_requires_the_nfs_datastore(tmp_path):
    source, datastore = make_datastore(tmp_path)
    runtime_vars.clear_vars()
    with pytest.raises(RuntimeError, match="Need variable VMWARE_NFS_DATASTORE"):
        provide_image_in_datastore(StaticSvirt(), str(source), str(datastore))


def test_provide_image_in_datastore_uses_debug_and_default_basedir(tmp_path):
    _source, datastore = make_datastore(tmp_path)
    runtime_vars.clear_vars()
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    runtime_vars.set_var("VMWARE_NFS_DATASTORE_DEBUG", 1)
    svirt = StaticSvirt()
    provide_image_in_datastore(svirt, "image.iso", str(datastore), backingfile=1)
    cmd = svirt.commands[0][0]
    assert cmd.startswith("set -x;")
    assert 'src="/vmfs/volumes/nfs/hdd/image.iso"' in cmd
    assert svirt.commands[0][1] == {"domain": "sshVMwareServer", "wantarray": True}


def test_provide_image_in_datastore_reports_command_failures(tmp_path):
    source, datastore = make_datastore(tmp_path)
    logged = []
    original_diag = datastore_module.log.diag
    datastore_module.log.diag = logged.append
    try:
        with pytest.raises(RuntimeError, match=r"Error on VMware image .* preparation"):
            provide_image_in_datastore(StaticSvirt((1, "out", "err")), str(source), str(datastore))
        with pytest.raises(RuntimeError, match=r"Error on VMware image .* preparation"):
            provide_image_in_datastore(StaticSvirt((1, "", "")), str(source), str(datastore))
    finally:
        datastore_module.log.diag = original_diag
    assert "Exit code: 1" in logged[0]
    assert len(logged) == 1


def test_copy_image_to_datastore_returns_after_a_plain_copy(tmp_path):
    datastore = tmp_path / "ds"
    datastore.mkdir()
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    svirt = StaticSvirt()
    copy_image_to_datastore(
        svirt,
        "openQA-SUT-1",
        0,
        "image.iso",
        vmware_openqa_datastore=str(datastore),
        vmware_disk_path="/ds/disk",
        vmware_disk_path_thinfile="/ds/thin",
    )
    cmd = svirt.commands[0][0]
    assert f'dest="{datastore}/image.iso"' in cmd
    assert 'src="/vmfs/volumes/nfs/iso/image.iso"' in cmd
    assert svirt.commands[0][1] == {"domain": "sshVMwareServer", "timeout": 600, "wantarray": True}


def test_copy_image_to_datastore_recreates_a_thin_disk(tmp_path):
    datastore = tmp_path / "ds"
    datastore.mkdir()
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    runtime_vars.set_var("VMWARE_NFS_DATASTORE_DEBUG", 1)
    svirt = StaticSvirt()
    copy_image_to_datastore(
        svirt,
        "openQA-SUT-1",
        1,
        "image.qcow2",
        vmware_openqa_datastore=str(datastore),
        vmware_disk_path="/ds/disk",
        vmware_disk_path_thinfile="/ds/thin",
        copy_timeout=5,
    )
    assert svirt.commands[0][0].startswith("set -x;")
    assert svirt.commands[0][1] == {"domain": "sshVMwareServer", "timeout": 5, "wantarray": True}
    assert "vim-cmd vmsvc/power.off $vmid" in svirt.commands[1][0]
    assert "vmkfstools -v1 -i /ds/disk --diskformat thin /ds/thin" in svirt.commands[1][0]
    assert svirt.commands[1][1] == {"domain": "sshVMwareServer", "wantarray": False}


def test_copy_image_to_datastore_reports_failures(tmp_path):
    datastore = tmp_path / "ds"
    datastore.mkdir()
    runtime_vars.set_var("VMWARE_NFS_DATASTORE", "nfs")
    logged = []
    original_diag = datastore_module.log.diag
    datastore_module.log.diag = logged.append
    try:
        with pytest.raises(RuntimeError, match=r"Can't copy VMware image image.iso"):
            copy_image_to_datastore(
                StaticSvirt((1, "out", "err")),
                "openQA-SUT-1",
                0,
                "image.iso",
                vmware_openqa_datastore=str(datastore),
                vmware_disk_path="/ds/disk",
                vmware_disk_path_thinfile="/ds/thin",
            )
        with pytest.raises(RuntimeError, match=r"Can't copy VMware image image.iso"):
            copy_image_to_datastore(
                StaticSvirt((1, "", "")),
                "openQA-SUT-1",
                0,
                "image.iso",
                vmware_openqa_datastore=str(datastore),
                vmware_disk_path="/ds/disk",
                vmware_disk_path_thinfile="/ds/thin",
            )
        with pytest.raises(RuntimeError, match="Can't create thin VMware image"):
            copy_image_to_datastore(
                SequencedSvirt([(0, "", ""), 1]),
                "openQA-SUT-1",
                1,
                "image.qcow2",
                vmware_openqa_datastore=str(datastore),
                vmware_disk_path="/ds/disk",
                vmware_disk_path_thinfile="/ds/thin",
            )
    finally:
        datastore_module.log.diag = original_diag
    assert "Can't copy VMware image" in logged[0]


def test_copy_image_to_datastore_requires_the_nfs_datastore(tmp_path):
    with pytest.raises(RuntimeError, match="Need variable VMWARE_NFS_DATASTORE"):
        copy_image_to_datastore(
            StaticSvirt(),
            "openQA-SUT-1",
            0,
            "image.iso",
            vmware_openqa_datastore=str(tmp_path),
            vmware_disk_path="/ds/disk",
            vmware_disk_path_thinfile="/ds/thin",
        )


def test_vmware_is_registered_under_its_perl_class_name():
    registry = ConsoleRegistry(
        {"vmware": {"class": "consoles::VMWare", "args": {}}},
        env={"OS_AUTOINST_IMPL_CONSOLE_VMWARE": "python"},
    )
    assert isinstance(registry.console("vmware"), vmware_module.VMWare)


def test_vnc_login_asks_the_vmware_helper_to_set_up(monkeypatch):
    calls = []
    monkeypatch.setattr(vmware_module, "setup_for_vnc_console", calls.append)

    def refuse(*_args, **_kwargs):
        raise OSError("no server")

    monkeypatch.setattr(vnc_socket.socket, "create_connection", refuse)
    client = VNC({"hostname": "localhost"}, variables={"VNC_CONNECT_SLEEP": 0})
    with pytest.raises(VNCSetupError):
        client.login(connect_timeout=0)
    assert calls == [client]
