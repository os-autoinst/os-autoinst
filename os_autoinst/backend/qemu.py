# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU backend: job variables, command line, QMP surface and process lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from os_autoinst import log, osutils
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError
from os_autoinst.backend.qemu_cmdline import CmdlineMixin
from os_autoinst.backend.qemu_migration import MigrationMixin
from os_autoinst.backend.qemu_params import (
    OVMF_LOCATIONS,
    add_graphics_backend,
    assert_port_availability,
    check_firmware,
    check_laptop,
    console_fifo,
    create_virtio_console_fifos,
    delete_virtio_console_fifos,
    extract_hostfwd_ports,
    find_ovmf,
    find_qemu_binary,
    find_qemu_img,
    graphics_backend_params,
    parse_qemu_version,
    process_qemu_output,
    qemu_params_ofw,
    requires_audiodev,
    start_audiocapture_payload,
    stop_audiocapture_payload,
    tpm_setup,
    version_key,
    virtio_console_fifo_names,
    virtio_console_names,
    wrap_hmc,
)
from os_autoinst.backend.qemu_process import ProcessMixin
from os_autoinst.backend.qemu_qmp import QmpControlMixin
from os_autoinst.backend.qemu_setup import QemuSetupMixin
from os_autoinst.backend.qemu_snapshot import SnapshotMixin
from os_autoinst.backend.virt import VirtBackend
from os_autoinst.qemu.builder import QemuBuilder, is_arm, is_riscv
from os_autoinst.qemu.hw_profiles import get_profile
from os_autoinst.qemu.proc import Proc

if TYPE_CHECKING:
    import subprocess

    from os_autoinst.console.registry import ConsoleRegistry
    from os_autoinst.qemu.qmp import QmpClient

__all__ = [
    "OVMF_LOCATIONS",
    "Backend",
    "BackendError",
    "QemuBackend",
    "add_graphics_backend",
    "assert_port_availability",
    "check_firmware",
    "check_laptop",
    "console_fifo",
    "create_virtio_console_fifos",
    "delete_virtio_console_fifos",
    "extract_hostfwd_ports",
    "find_ovmf",
    "find_qemu_binary",
    "find_qemu_img",
    "graphics_backend_params",
    "parse_qemu_version",
    "process_qemu_output",
    "qemu_params_ofw",
    "requires_audiodev",
    "start_audiocapture_payload",
    "stop_audiocapture_payload",
    "tpm_setup",
    "version_key",
    "virtio_console_fifo_names",
    "virtio_console_names",
    "wrap_hmc",
]


class QemuBackend(
    QmpControlMixin, MigrationMixin, SnapshotMixin, ProcessMixin, CmdlineMixin, QemuSetupMixin, VirtBackend
):
    """The QEMU backend: variable handling, command line and QMP control."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialise the QEMU backend with variables and an optional console registry."""
        super().__init__(variables, registry=registry)
        self.pidfilename = "qemu.pid"
        self.proc = Proc()
        self.proc.pidfile = self.pidfilename
        self.expected_shutdown = False
        self.qemu_version = ""
        self.qemupipe: int | None = None
        self.qmpsocket: QmpClient | None = None
        self.stop_only_qemu = False
        self.allocated_networks = 0
        self.allocated_tap_devices: list[str] = []
        self.allocated_vlan_tags: list[object] = []
        self._qemu_saved_request_interval: float | None = None
        self._children_processes: list[subprocess.Popen[bytes]] = []
        self.hwprofile: dict[str, object] = {"provides": []}

    def determine_qemu_version(self, qemubin: str) -> str:
        """Query QEMU for its version and store it on this backend."""
        status, output = osutils.run(qemubin, "--version")
        version = parse_qemu_version(output) if status == 0 else ""
        self.qemu_version = version
        log.diag(f"Using provided QEMU: {qemubin} (version: {version})")
        return version

    @staticmethod
    def _dbus_do_call(fn: str, *args: object) -> tuple[int, str]:
        """Perform a D-Bus method call on org.opensuse.os_autoinst.switch."""
        cmd = [
            "busctl",
            "call",
            "org.opensuse.os_autoinst.switch",
            "/switch",
            "org.opensuse.os_autoinst.switch",
            fn,
            "".join("s" for _ in args),
            *(str(a) for a in args),
        ]
        status, output = osutils.run(*cmd)
        return status, output.strip()

    def _dbus_call(self, fn: str, *args: object) -> tuple[int | None, str | None]:
        """Invoke an Open vSwitch D-Bus command."""
        status, message = self._dbus_do_call(fn, *args)
        if status != 0:
            arg_str = " ".join(str(a) for a in args)
            msg = f"Open vSwitch command '{fn}' with arguments '{arg_str}' failed: {message}\n"
            if not self.variables.get("QEMU_NON_FATAL_DBUS_CALL"):
                raise RuntimeError(msg)
            log.diag(msg)
            return None, None
        return status, message

    def can_handle(self, args: dict[str, object]) -> dict[str, object] | None:
        """Check whether the QEMU backend can handle optional features like snapshots."""
        if not isinstance(args, dict) or args.get("function") != "snapshots":
            return None
        if self.variables.get("QEMU_DISABLE_SNAPSHOTS"):
            return None
        num_disks = int(self.variables.get("NUMDISKS") or 0)
        models = [
            self.variables.get("HDDMODEL"),
            *(self.variables.get(f"HDDMODEL_{i}") for i in range(1, num_disks + 1)),
        ]
        if any(str(m or "") == "nvme" for m in models):
            if not args.get("no_warn"):
                log.fctwarn("NVMe drives can not be migrated which is required for snapshotting")
            return None
        return {"ret": 1}

    _assert_port_availability = staticmethod(assert_port_availability)

    def _profile_has(self, capability: str) -> bool:
        """Return whether the active hardware profile provides a capability."""
        return capability in cast("list[str]", self.hwprofile.get("provides", []))

    def _apply_hwprofile(self, builder: QemuBuilder) -> None:
        """Apply the configured predefined or custom QEMU hardware profile."""
        value = self.variables.get("QEMU_HWPROFILE")
        name = "default" if value is None else str(value)
        path: Path | None = None
        if name.startswith("/"):
            path = Path(name)
        elif self.variables.get("CASEDIR"):
            path = Path(str(self.variables["CASEDIR"])) / name
        if path is not None and path.is_file():
            log.diag(f"Loading custom QEMU hardware profile from {path}")
            for line in path.read_text(encoding="utf-8").splitlines():
                tokens = line.split("#", 1)[0].split()
                if tokens:
                    tokens[0] = tokens[0].lstrip("-")
                    builder.static_param(*tokens)
            self.hwprofile = {"provides": []}
            return
        arch = str(self.variables.get("ARCH") or "")
        profile = get_profile(name, arch)
        if profile is None:
            msg = f"QEMU hardware profile '{name}' not found for architecture '{arch}'"
            raise RuntimeError(msg)
        log.diag(f"Applying QEMU hardware profile: {name}")
        for args in profile["args"]:
            builder.static_param(*args)
        self.hwprofile = profile

    def start_qemu(self) -> None:
        """Configure QEMU, start its child process and establish communication."""
        qemubin, qemuimg = self._init_qemu_binaries()
        builder = QemuBuilder(qemu_bin=qemubin, qemu_img_bin=qemuimg)
        builder.proc = self.proc

        bootfrom, settings = self._prepare_settings()

        arch = str(self.variables.get("ARCH") or "")
        use_usb_kbd = False
        if is_arm(arch) or is_riscv(arch):
            use_usb_kbd = True
        elif self.variables.get("OFW"):
            use_usb_kbd = qemu_params_ofw(builder, self.variables, int(self.xres), int(self.yres))

        basedir = Path("raid").resolve()
        basedir.mkdir(parents=True, exist_ok=True)
        osutils.run_diag("/usr/bin/chattr", "+C", str(basedir))

        self._setup_storage(bootfrom, basedir)
        cmdline = self._build_cmdline(builder, basedir, settings, use_usb_kbd=use_usb_kbd)
        self._start_process_and_wiring(cmdline, settings)
