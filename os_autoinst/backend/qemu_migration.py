# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Migration capabilities and migrate-to-file helpers for the QEMU backend."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from os_autoinst import log
from os_autoinst.backend.qemu_params import version_key

_sleep = time.sleep
_now = time.time


class MigrationMixin:
    """Configure, run and wait for QEMU migrations."""

    def set_migrate_capability(self, name: str, *, state: bool) -> None:
        """Set a migration capability flag."""
        self.handle_qmp_command(
            {
                "execute": "migrate-set-capabilities",
                "arguments": {
                    "capabilities": [{"capability": name, "state": bool(state)}],
                },
            },
            fatal=True,
        )

    def _wait_while_status_is(self, status_pattern: str, timeout: float, fail_msg: str) -> None:
        """Wait until QEMU status no longer matches status_pattern."""
        rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        current_status = str(ret.get("status") or "")
        pattern = re.compile(status_pattern)
        elapsed = 0
        while pattern.search(current_status):
            elapsed += 1
            if elapsed > timeout:
                msg = f"{fail_msg}; QEMU status is {current_status}"
                raise RuntimeError(msg)
            _sleep(1)
            rsp = self.handle_qmp_command({"execute": "query-status"}, fatal=True) or {}
            ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
            current_status = str(ret.get("status") or "")

    def _wait_for_migrate(self) -> None:
        """Wait for QEMU migration to complete."""
        start_time = _now()
        max_time = float(self.variables.get("QEMU_MAX_MIGRATION_TIME") or 240)
        while True:
            _sleep(0.5)
            execution_time = _now() - start_time
            rsp = self.handle_qmp_command({"execute": "query-migrate"}, fatal=True) or {}
            ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
            status = ret.get("status")
            if status == "failed":
                msg = "Migrate to file failed"
                raise RuntimeError(msg)
            ram = ret.get("ram") if isinstance(ret.get("ram"), dict) else {}
            log.diag(f"Migrating total bytes:     \t{ram.get('total')}")
            log.diag(f"Migrating remaining bytes:   \t{ram.get('remaining')}")
            if execution_time > max_time:
                self.handle_qmp_command({"execute": "migrate_cancel"})
                msg = f"Migrate to file failed, it has been running for more than {max_time} seconds"
                raise RuntimeError(msg)
            if status == "completed":
                break

        remaining_time = max_time - (_now() - start_time)
        self._wait_while_status_is(
            "paused|finish-migrate", max(0.0, remaining_time), "Timed out waiting for migration to finalize"
        )

    def open_file_and_send_fd_to_qemu(self, path: str | Path, fdname: str) -> None:
        """Open a file and pass its file descriptor to QEMU via getfd."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(target), os.O_CREAT | os.O_RDWR, 0o666)
        try:
            self.handle_qmp_command(
                {"execute": "getfd", "arguments": {"fdname": fdname}},
                send_fd=fd,
                fatal=True,
            )
        finally:
            os.close(fd)

    def _migrate_to_file(  # ruff: ignore[too-many-arguments]
        self,
        *,
        filename: str | Path,
        compress_level: int = 0,
        compress_threads: int = 2,
        multifd_channels: int = 2,
        migration_use_multifd: bool | None = None,
        max_bandwidth: int | None = None,
    ) -> None:
        """Migrate running machine state to a file."""
        fdname = "dumpfd"
        use_multifd = (
            migration_use_multifd
            if migration_use_multifd is not None
            else version_key(self.qemu_version) >= version_key("9.1")
        )
        bandwidth = int(max_bandwidth) if max_bandwidth is not None else 9223372036854775807
        self.set_migrate_capability("events", state=True)

        if use_multifd:
            self.set_migrate_capability("multifd", state=True)
            self.set_migrate_capability("mapped-ram", state=True)
            self.handle_qmp_command(
                {
                    "execute": "migrate-set-parameters",
                    "arguments": {
                        "multifd-channels": int(multifd_channels),
                        "direct-io": False,
                        "max-bandwidth": bandwidth,
                    },
                },
                fatal=True,
            )
        else:
            if compress_level > 0:
                self.set_migrate_capability("compress", state=True)
            self.handle_qmp_command(
                {
                    "execute": "migrate-set-parameters",
                    "arguments": {
                        "compress-level": int(compress_level),
                        "compress-threads": int(compress_threads),
                        "max-bandwidth": bandwidth,
                    },
                },
                fatal=True,
            )

        self.open_file_and_send_fd_to_qemu(filename, fdname)
        self.freeze_vm()
        strategy = "file" if use_multifd else "fd"
        self.handle_qmp_command(
            {"execute": "migrate", "arguments": {"uri": f"{strategy}:{fdname}"}},
            fatal=True,
        )
        self._wait_for_migrate()
