# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU child process, pipe and shutdown plumbing."""

from __future__ import annotations

import contextlib
import fcntl
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]

from os_autoinst import log
from os_autoinst.backend.capture import _fileno
from os_autoinst.backend.qemu_params import delete_virtio_console_fifos, process_qemu_output


class ProcessMixin:
    """Read QEMU output, track shutdown and stop the child process."""

    def read_qemupipe(self) -> int:
        """Read pending QEMU process output, route it to log, and return byte count."""
        if self.qemupipe is None:
            return 0
        try:
            chunk = os.read(self.qemupipe, 1000)
        except OSError:
            return 0
        if not chunk:
            return 0
        text = chunk.decode("utf-8", errors="replace").rstrip("\n")
        process_qemu_output(text)
        return len(chunk)

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Check readable/writable socket, draining qemupipe if active."""
        if self.qemupipe is not None and _fileno(handle) == self.qemupipe:
            if not write and not self.read_qemupipe():
                self.close_pipes()
            return True
        return super().check_socket(handle, write=write)

    def is_shutdown(self, *_args: object) -> int:
        """Return whether QEMU has reached the shutdown state."""
        rsp = self.handle_qmp_command({"execute": "query-status"}) or {}
        ret = rsp.get("return") if isinstance(rsp.get("return"), dict) else {}
        status = str(ret.get("status") or "unknown")
        if status != "shutdown":
            log.diag(f"QEMU status is not 'shutdown', it is '{status}'")
            return 0
        return 1

    def _release_tap_networks(self) -> None:
        """Unset the VLAN tags this backend allocated for its tap devices."""
        if self.stop_only_qemu:
            return
        for index in range(self.allocated_networks):
            with contextlib.suppress(RuntimeError, OSError):
                self._dbus_call("unset_vlan", self.allocated_tap_devices[index], self.allocated_vlan_tags[index])
        self.allocated_networks = 0

    def stop_qemu(self) -> None:
        """Terminate the QEMU process, remove fifos, and stop child processes."""
        self.proc.stop_qemu()
        delete_virtio_console_fifos(self.variables)
        self._stop_children_processes()
        self._release_tap_networks()

    def do_stop_vm(self, *_args: object) -> None:
        """Stop the virtual machine and save QEMU state."""
        if self.variables.get("QEMU_WAIT_FINISH") and self.proc.qemu_pid() is not None:
            self.proc.waitpid()
        self.proc.save_state()
        self.stop_qemu()

    def close_pipes(self, *, _closeall: bool = False, closeall: bool = False) -> None:
        """Close QEMU process pipe, QMP socket, and communication pipes."""
        if self.started:
            self.do_stop_vm()

        if self.qemupipe is not None:
            with contextlib.suppress(OSError):
                flags = fcntl.fcntl(self.qemupipe, fcntl.F_GETFL)
                fcntl.fcntl(self.qemupipe, fcntl.F_SETFL, flags | os.O_NONBLOCK)
            self.read_qemupipe()
            self.select_read.remove(self.qemupipe)
            self.select_write.remove(self.qemupipe)
            if not self.proc.close_output():
                with contextlib.suppress(OSError):
                    os.close(self.qemupipe)
            self.qemupipe = None

        if self.qmpsocket is not None:
            self.qmpsocket.close()
            self.qmpsocket = None

        all_pipes = _closeall or closeall
        if all_pipes or not (self.stop_only_qemu or self.expected_shutdown):
            super().close_pipes(_closeall=all_pipes)

    def _start_child_process(self, cmd: list[str]) -> int:
        """Spawn a managed background child process (e.g. slirpvde)."""
        proc = subprocess.Popen(cmd)  # ruff: ignore[subprocess-without-shell-equals-true]
        self._children_processes.append(proc)
        return proc.pid

    def _stop_children_processes(self) -> None:
        """Terminate all managed child processes."""
        for proc in self._children_processes:
            with contextlib.suppress(OSError):
                proc.terminate()
                proc.wait(timeout=5)
        self._children_processes.clear()

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Start the QEMU virtual machine."""
        self.start_qemu()
        return {}
