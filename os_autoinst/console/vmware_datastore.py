# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VMware datastore image provisioning mirroring consoles/VMWare.pm."""

from __future__ import annotations

import re
from pathlib import Path

from os_autoinst import log
from os_autoinst import vars as runtime_vars
from os_autoinst.console.vmware_scripts import (
    _atomic_copy_script,
    _atomic_decompress_script,
    _claim_copy_script,
    _expected_checksum,
    _failure_note_path,
    _indent,
    _tmp_image_path,
    _verified_script,
    vmid_script,
)


def provide_image_in_datastore(  # ruff: ignore[too-many-locals]
    svirt: object,
    input_file: str,
    vmware_openqa_datastore: str,
    **args: object,
) -> str:
    """Verify that a VMware image is present in the datastore, otherwise copy it from input."""
    nfs_dir = "hdd" if args.get("backingfile") else "iso"
    vmware_nfs_datastore = runtime_vars.get_var("VMWARE_NFS_DATASTORE")
    if not vmware_nfs_datastore:
        msg = "Need variable VMWARE_NFS_DATASTORE"
        raise RuntimeError(msg)
    debug = "set -x;" if (runtime_vars.get_var("VMWARE_NFS_DATASTORE_DEBUG") or 0) else ""
    base_dir = runtime_vars.get_var("VIRSH_OPENQA_BASEDIR") or "/vmfs/volumes"
    basefile = Path(input_file).name
    baseimage = re.sub(r"\.xz$", "", basefile)
    dest_image = re.sub(r"//+", "/", f"{vmware_openqa_datastore}/{baseimage}")
    file_origin = f"{base_dir}/{vmware_nfs_datastore}/{nfs_dir}/{basefile}" if input_file == basefile else input_file
    dest_xz = f"{dest_image}.xz"
    name = str(svirt.name)  # type: ignore[attr-defined]
    checksum = _expected_checksum(basefile)
    verified = _indent(_verified_script(checksum))
    claim = _indent(_claim_copy_script("$dest", name, checksum))
    failure_note = _failure_note_path("$dest", name)
    copy_xz = _indent(
        _atomic_copy_script("$src", "$dest_xz", _tmp_image_path("$dest_xz", name), checksum, failure_note), 3
    )
    decompress = _indent(_atomic_decompress_script("$dest_xz", "$dest", _tmp_image_path("$dest", name), checksum), 2)
    copy_image = _indent(
        _atomic_copy_script("$src", "$dest", _tmp_image_path("$dest", name), checksum, failure_note), 2
    )
    cmd = (
        f"{debug}\n"
        f'input_file="{input_file}"\n'
        f'dest="{dest_image}"\n'
        f'dest_xz="{dest_xz}"\n'
        f'src="{file_origin}"\n'
        f"{verified}\n"
        f"{claim}\n"
        'if _verified "$dest"; then\n'
        '    echo "VMware image $dest ready"\n'
        "else\n"
        '    if [ "${input_file##*.}" = "xz" ]; then\n'
        '        if ! _verified "$dest_xz"; then\n'
        f"{copy_xz}\n"
        "        fi\n"
        f"{decompress}\n"
        "    else\n"
        f"{copy_image}\n"
        "    fi\n"
        "fi\n"
        'echo "Done: origin: $src ; dest.: $dest"\n'
        "exit 0\n"
    )
    result = svirt.run_cmd(cmd, domain="sshVMwareServer", wantarray=True)  # type: ignore[attr-defined]
    ret, stdout, stderr = result
    if ret:
        stdout = stdout or ""
        stderr = stderr or ""
        if stdout or stderr:
            log.diag(
                f"Error on VMware image preparation command. Exit code: {ret}\nStdout:\n{stdout}\nStderr:\n{stderr}"
            )
        msg = f"Error on VMware image {input_file} preparation."
        raise RuntimeError(msg)
    return dest_image


def copy_image_to_datastore(  # ruff: ignore[too-many-locals]
    svirt: object,
    name: str,
    backingfile: object,
    file_basename: str,
    **args: object,
) -> None:
    """Copy an image into the VMware datastore and recreate a thin disk when asked."""
    vmware_openqa_datastore = args.get("vmware_openqa_datastore")
    vmware_disk_path = args.get("vmware_disk_path")
    vmware_disk_path_thinfile = args.get("vmware_disk_path_thinfile")
    copy_timeout = args.get("copy_timeout")
    if copy_timeout is None:
        copy_timeout = 600
    nfs_dir = "hdd" if backingfile else "iso"
    vmware_nfs_datastore = runtime_vars.get_var("VMWARE_NFS_DATASTORE")
    if not vmware_nfs_datastore:
        msg = "Need variable VMWARE_NFS_DATASTORE"
        raise RuntimeError(msg)
    ds_debug = "set -x;" if (runtime_vars.get_var("VMWARE_NFS_DATASTORE_DEBUG") or 0) else ""
    dest_image = re.sub(r"//+", "/", f"{vmware_openqa_datastore}/{file_basename}")
    file_origin = f"/vmfs/volumes/{vmware_nfs_datastore}/{nfs_dir}/{file_basename}"
    checksum = _expected_checksum(file_basename)
    verified = _indent(_verified_script(checksum))
    claim = _indent(_claim_copy_script("$dest", name, checksum))
    copy_image = _indent(
        _atomic_copy_script(
            "$src", "$dest", _tmp_image_path("$dest", name), checksum, _failure_note_path("$dest", name)
        ),
        1,
    )
    cmd = (
        f"{ds_debug}\n"
        f'dest="{dest_image}"\n'
        f'src="{file_origin}"\n'
        f"{verified}\n"
        f"{claim}\n"
        'if _verified "$dest"; then\n'
        '    echo "VMware image $dest is already present and verified"\n'
        "else\n"
        f"{copy_image}\n"
        "fi\n"
        "exit 0\n"
    )
    retval = svirt.run_cmd(  # type: ignore[attr-defined]
        cmd, domain="sshVMwareServer", timeout=copy_timeout, wantarray=True
    )
    retval, stdout, stderr = retval
    if retval:
        stdout = stdout or ""
        stderr = stderr or ""
        if stdout or stderr:
            log.diag(f"Can't copy VMware image. Exit code: {retval}\nStdout:\n{stdout}\nStderr:\n{stderr}")
        msg = f"Can't copy VMware image {file_basename}"
        raise RuntimeError(msg)
    if not backingfile:
        return
    cmd = (
        "( set -x; "
        + vmid_script(name)
        + ";"
        + "if [ $vmid ]; then "
        + "vim-cmd vmsvc/power.off $vmid;"
        + "fi;"
        + f"vmkfstools -v1 -U {vmware_disk_path_thinfile};"
        + f"vmkfstools -v1 -i {vmware_disk_path} --diskformat thin {vmware_disk_path_thinfile}; sleep 10 ) 2>&1"
    )
    retval = svirt.run_cmd(cmd, domain="sshVMwareServer")  # type: ignore[attr-defined]
    if retval:
        msg = "Can't create thin VMware image"
        raise RuntimeError(msg)
