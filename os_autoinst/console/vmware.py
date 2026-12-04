# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""VMware integration mirroring consoles/VMWare.pm."""

from os_autoinst.console.registry import register_console
from os_autoinst.console.vmware_console import VMWare, deduce_url_from_vars, setup_for_vnc_console
from os_autoinst.console.vmware_datastore import copy_image_to_datastore, provide_image_in_datastore
from os_autoinst.console.vmware_scripts import vmid_script

__all__ = [
    "VMWare",
    "copy_image_to_datastore",
    "deduce_url_from_vars",
    "provide_image_in_datastore",
    "setup_for_vnc_console",
    "vmid_script",
]

register_console("consoles::VMWare", VMWare)  # type: ignore[arg-type]
register_console("VMWare", VMWare)  # type: ignore[arg-type]
