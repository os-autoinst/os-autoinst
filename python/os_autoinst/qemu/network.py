# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Network helpers used by the QEMU command line and Open vSwitch wiring."""

from __future__ import annotations

from os_autoinst import osutils

DEFAULT_MAC = "52:54:00:12:34:56"


def generate_mac(worker_id: int = 0, index: int = 0) -> str:
    """Derive a globally unique MAC address for a worker and network index."""
    return f"52:54:00:12:{((worker_id // 256) + index * 64) % 256:02x}:{worker_id % 256:02x}"


def tap_device_name(worker_instance: object, index: int, offset: int = 64) -> str:
    """Derive the predictable tap device name for a worker instance."""
    instance = 255 if worker_instance in {None, "", "manual"} else int(worker_instance)
    return f"tap{instance - 1 + index * offset}"


def network_settings(variables: dict[str, object]) -> dict[str, object]:
    """Normalise NIC, VLAN and tap settings for the given variables."""
    nicmac = [value for value in str(variables.get("NICMAC", "")).split(",") if value]
    nicvlan = [value for value in str(variables.get("NICVLAN", "")).split(",") if value]
    tapdev = [value for value in str(variables.get("TAPDEV", "")).split(",") if value]
    tapscript = [value for value in str(variables.get("TAPSCRIPT", "")).split(",") if value]
    tapdownscript = [value for value in str(variables.get("TAPDOWNSCRIPT", "")).split(",") if value]
    count = 0 if variables.get("OFFLINE_SUT") else max(1, len(nicmac), len(nicvlan), len(tapdev))
    offset = variables.get("NICOFFSET", 64)
    worker_id = variables.get("WORKER_ID", 0)
    for index in range(count):
        if index >= len(nicmac):
            nicmac.append(generate_mac(worker_id, index))
        if index >= len(tapdev) or tapdev[index] == "auto":
            name = tap_device_name(variables.get("WORKER_INSTANCE"), index, offset)
            if index < len(tapdev):
                tapdev[index] = name
            else:
                tapdev.append(name)
        vlan = nicvlan[-1] if nicvlan else 0
        if index >= len(nicvlan):
            nicvlan.append(vlan)
    while len(tapscript) < count:
        tapscript.append("no")
    while len(tapdownscript) < count:
        tapdownscript.append("no")
    return {
        "count": count,
        "nicmac": nicmac,
        "nicvlan": nicvlan,
        "tapdev": tapdev,
        "tapscript": tapscript,
        "tapdownscript": tapdownscript,
    }


def tap_create(name: str) -> None:
    """Create a tap device on the host."""
    status, output = osutils.run("ip", "tuntap", "add", name, "mode", "tap")
    if status != 0:
        msg = f"Unable to create tap device {name}: {output}"
        raise RuntimeError(msg)


def tap_delete(name: str) -> None:
    """Delete a tap device from the host."""
    status, output = osutils.run("ip", "tuntap", "delete", name, "mode", "tap")
    if status != 0:
        msg = f"Unable to delete tap device {name}: {output}"
        raise RuntimeError(msg)


def ovs_add_port(bridge: str, port: str) -> None:
    """Add a tap device as a port of an Open vSwitch bridge."""
    status, output = osutils.run("ovs-vsctl", "--may-exist", "add-port", bridge, port)
    if status != 0:
        msg = f"Open vSwitch add-port {bridge} {port} failed: {output}"
        raise RuntimeError(msg)


def ovs_delete_port(bridge: str, port: str) -> None:
    """Remove a tap device from an Open vSwitch bridge."""
    status, output = osutils.run("ovs-vsctl", "--if-exists", "del-port", bridge, port)
    if status != 0:
        msg = f"Open vSwitch del-port {bridge} {port} failed: {output}"
        raise RuntimeError(msg)
