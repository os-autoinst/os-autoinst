# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QMP commands, power control, balloons and migration for the QEMU backend."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from os_autoinst import log, osutils
from os_autoinst.backend.qemu_params import version_key

_sleep = time.sleep


class QmpControlMixin:
    """Send QMP commands and implement the migration-based operations."""

    def handle_qmp_command(
        self,
        cmd: dict[str, object],
        *,
        fatal: bool = False,
        send_fd: int | None = None,
    ) -> dict[str, object] | None:
        """Send a QMP command to QEMU and return its response."""
        if self.variables.get("QEMU_ONLY_EXEC"):
            payload = json.dumps(cmd)
            log.fctinfo(f"Skipping the following qmp_command because QEMU_ONLY_EXEC is enabled:\n{payload}")
            return None
        if self.qmpsocket is None:
            if "query-status" in str(cmd.get("execute")) and self.expected_shutdown:
                return {"return": {"status": "shutdown"}}
            if self.expected_shutdown:
                payload = json.dumps(cmd)
                warn_msg = (
                    "The following qmp_command failed because qemu was explicitly stopped from "
                    f"test code via power('off'):\n{payload}"
                )
                log.fctwarn(warn_msg)
            msg = "handle_qmp_command: Unexpected error: QMP socket not connected"
            raise RuntimeError(msg)
        try:
            return self.qmpsocket.qmp_cmd(
                str(cmd["execute"]),
                cmd.get("arguments") if isinstance(cmd.get("arguments"), dict) else None,
                fatal=fatal,
                send_fd=send_fd,
            )
        except Exception as err:
            if "query-status" in str(cmd.get("execute")) and self.expected_shutdown:
                return {"return": {"status": "shutdown"}}
            if self.expected_shutdown:
                payload = json.dumps(cmd)
                warn_msg = (
                    "The following qmp_command failed because qemu was explicitly stopped from "
                    f"test code via power('off'):\n{payload}"
                )
                log.fctwarn(warn_msg)
            msg = f"handle_qmp_command: Unexpected error: {err}"
            raise RuntimeError(msg) from err

    def execute_qmp_command(self, args: dict[str, object]) -> dict[str, object] | None:
        """Forward a query command to handle_qmp_command."""
        query = args.get("query") if isinstance(args, dict) else None
        return self.handle_qmp_command(query if isinstance(query, dict) else {})

    def cpu_stat(self) -> list[str]:
        """Return utime and stime from /proc/<pid>/stat."""
        pid = self.proc.qemu_pid()
        if pid is None:
            return []
        stat_path = Path(f"/proc/{pid}/stat")
        if not stat_path.exists():
            return []
        parts = stat_path.read_text(encoding="utf-8").split()
        return [parts[13], parts[14]]

    def power(self, args: dict[str, object] | None = None) -> None:
        """Control virtual machine power via ACPI, reset or quit."""
        action_to_cmd = {
            "acpi": "system_powerdown",
            "reset": "system_reset",
            "off": "quit",
        }
        action = str((args or {}).get("action", ""))
        if action == "off":
            self.expected_shutdown = True
            self.disable_consoles()
        log.diag(f"POWER: action: {action}, expected_shutdown: {1 if self.expected_shutdown else 0}")
        cmd = action_to_cmd.get(action)
        if cmd:
            self.handle_qmp_command({"execute": cmd})

    def eject_cd(self, args: dict[str, object] | None = None) -> None:
        """Eject optical disc and remove its block device medium."""
        arguments = args or {}
        if "device" in arguments and arguments["device"] is not None:
            msg = "'device' parameter is not supported anymore, use 'id'"
            raise RuntimeError(msg)
        cd_id = str(arguments.get("id") or "cd0-device")
        force = bool(arguments["force"]) if "force" in arguments and arguments["force"] is not None else True
        self.handle_qmp_command({
            "execute": "eject",
            "arguments": {"id": cd_id, "force": force},
        })
        self.handle_qmp_command({
            "execute": "blockdev-remove-medium",
            "arguments": {"id": cd_id},
        })

    def disconnect_usb(self, args: dict[str, object] | None = None) -> None:
        """Disconnect USB device via device_del."""
        arguments = args or {}
        usb_id = str(arguments.get("id") or "usbstick-device")
        self.handle_qmp_command({"execute": "device_del", "arguments": {"id": usb_id}})

    def freeze_vm(self, *_args: object) -> dict[str, object] | None:
        """Stop VM execution and pause screen updates."""
        ret = self.handle_qmp_command({"execute": "stop"}, fatal=True)
        if self._qemu_saved_request_interval is None:
            self._qemu_saved_request_interval = self.update_request_interval
            self.update_request_interval = 1000.0
        return ret

    def cont_vm(self, *_args: object) -> dict[str, object] | None:
        """Resume VM execution and restore screen update interval."""
        if self._qemu_saved_request_interval is not None:
            self.update_request_interval = self._qemu_saved_request_interval
            self._qemu_saved_request_interval = None
        return self.handle_qmp_command({"execute": "cont"})

    def stop(self) -> None:
        """Pause the VM."""
        self.freeze_vm()

    def cont(self) -> None:
        """Resume the VM."""
        self.cont_vm()

    def switch_network(self, args: dict[str, object] | None = None) -> None:
        """Switch virtual network link state (up/down)."""
        arguments = args or {}
        name = str(arguments.get("network_link_name") or "qanet0")
        up = (
            bool(arguments["network_enabled"])
            if "network_enabled" in arguments and arguments["network_enabled"] is not None
            else True
        )
        self.handle_qmp_command(
            {"execute": "set_link", "arguments": {"name": name, "up": up}},
            fatal=True,
        )

    def inflate_balloon(self) -> None:
        """Inflate memory balloon to target size."""
        target = self.variables.get("QEMU_BALLOON_TARGET")
        if not target:
            return
        target_bytes = int(target) * 1_048_576
        self.handle_qmp_command({"execute": "balloon", "arguments": {"value": target_bytes}}, fatal=True)
        rsp = self.handle_qmp_command({"execute": "query-balloon"}, fatal=True) or {}
        return_dict = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        prev_actual = int(return_dict.get("actual") or 0)
        timeout = int(self.variables.get("QEMU_BALLOON_TIMEOUT") or 5)
        for _ in range(timeout):
            _sleep(1)
            rsp = self.handle_qmp_command({"execute": "query-balloon"}, fatal=True) or {}
            ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
            if prev_actual <= int(ret.get("actual") or 0):
                break

    def deflate_balloon(self) -> None:
        """Deflate memory balloon back to full RAM."""
        if not self.variables.get("QEMU_BALLOON_TARGET"):
            return
        ram_bytes = int(self.variables.get("QEMURAM") or 0) * 1_048_576
        self.handle_qmp_command({"execute": "balloon", "arguments": {"value": ram_bytes}}, fatal=True)

    def save_memory_dump(self, args: dict[str, object] | None = None) -> None:
        """Create and compress a VM memory dump via migration."""
        arguments = args or {}
        compress_method = (
            str(self.variables["QEMU_DUMP_COMPRESS_METHOD"]) if "QEMU_DUMP_COMPRESS_METHOD" in self.variables else "xz"
        )
        compress_level = int(self.variables.get("QEMU_COMPRESS_LEVEL") or 6)
        compress_threads = int(self.variables.get("QEMU_COMPRESS_THREADS") or self.variables.get("QEMUCPUS") or 2)
        migration_use_multifd = version_key(self.qemu_version) >= version_key("9.1")
        multifd_channels = int(self.variables.get("QEMU_MULTIFD_CHANNELS") or 2)
        filename = f"{arguments.get('filename')}-vm-memory-dump"

        rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        current_status = str(ret.get("status") or "")
        log.diag(f"Migrating the machine (Current VM state is {current_status})")
        was_running = current_status == "running"

        ulogs_dir = Path("ulogs")
        ulogs_dir.mkdir(parents=True, exist_ok=True)
        dump_path = ulogs_dir / filename

        self._migrate_to_file(
            filename=dump_path,
            compress_level=compress_level if compress_method == "internal" else 0,
            compress_threads=compress_threads,
            multifd_channels=multifd_channels,
            migration_use_multifd=migration_use_multifd,
            max_bandwidth=int(self.variables["QEMU_MAX_BANDWIDTH"]) if "QEMU_MAX_BANDWIDTH" in self.variables else None,
        )
        log.diag("Memory dump completed")

        if was_running:
            self.cont_vm()

        if not compress_method:
            return

        if compress_method == "xz":
            if shutil.which("xz"):
                osutils.runcmd("xz", "--no-warn", "-T", str(compress_threads), f"-v{compress_level}", str(dump_path))
            else:
                log.fctwarn("xz not found; falling back to bzip2")
                compress_method = "bzip2"
        if compress_method == "bzip2":
            osutils.runcmd("bzip2", f"-v{compress_level}", str(dump_path))
