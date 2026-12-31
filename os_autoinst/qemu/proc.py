# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""QEMU process and storage lifecycle mirroring OpenQA/Qemu/Proc.pm."""

from __future__ import annotations

import contextlib
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log, osutils
from os_autoinst.qemu.blockdev import BlockDevConf
from os_autoinst.qemu.controller import ControllerConf
from os_autoinst.qemu.qmp import QmpClient
from os_autoinst.qemu.snapshot import SnapshotConf
from os_autoinst.qemu.state import StateMixin
from os_autoinst.qemu.storage import StorageMixin

if TYPE_CHECKING:
    from os_autoinst.qemu.mutparams import MutParams

PID_FILE = "qemu.pid"
READ_SIZE = 4096
_PARAM_WITH_VALUE = 2


class Proc(StorageMixin, StateMixin):
    """Own a QEMU child process and the structured QEMU state."""

    def __init__(self, qemu_bin: str = "qemu-kvm", qemu_img_bin: str = "qemu-img") -> None:
        """Create a process wrapper with empty storage configuration."""
        self.qemu_bin = qemu_bin
        self.qemu_img_bin = qemu_img_bin
        self.pidfile = PID_FILE
        self.controller_conf = ControllerConf()
        self.blockdev_conf = BlockDevConf()
        self.snapshot_conf = SnapshotConf()
        self.mut_params: list[MutParams] = [self.controller_conf, self.blockdev_conf, self.snapshot_conf]
        self.static_params: list[str] = []
        self.process: subprocess.Popen[bytes] | None = None
        self._qemu_terminated = False
        self._stopping = False
        self._stdout = bytearray()
        self._stderr = bytearray()
        self._condition = threading.Condition()
        self._readers: list[threading.Thread] = []

    def static_param(self, *args: object, no_quotes: bool = False) -> Proc:
        """Add a plain QEMU parameter."""
        if not args:
            self.static_params.append("-")
        elif len(args) < _PARAM_WITH_VALUE:
            self.static_params.append(f"-{args[0]}")
        else:
            osutils.gen_params(self.static_params, str(args[0]), args[1], *args[2:], no_quotes=no_quotes)
        return self

    def gen_cmdline(self) -> list[str]:
        """Return the complete QEMU command line."""
        result = [self.qemu_bin, *self.static_params]
        for params in self.mut_params:
            result.extend(params.gen_cmdline())
        return result

    def _reader(self, stream: object, buffer: bytearray) -> None:
        while True:
            try:
                chunk = stream.read(READ_SIZE)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with self._condition:
                buffer.extend(chunk)
                self._condition.notify_all()

    def close_output(self, timeout: float = 1) -> bool:
        """Stop the output readers and close the current QEMU streams.

        Returns whether the process model owned the streams, so the caller
        must not close the descriptor a second time. Streams of a still
        running QEMU stay open; the caller closes their descriptor instead.
        """
        for reader in self._readers:
            reader.join(timeout)
        self._readers = [reader for reader in self._readers if reader.is_alive()]
        if self.process is None or self._readers:
            return False
        for stream in (getattr(self.process, "stdout", None), getattr(self.process, "stderr", None)):
            if stream is not None:
                with contextlib.suppress(OSError, ValueError):
                    stream.close()
        return True

    def exec_qemu(self, params: list[str] | None = None) -> int:
        """Spawn QEMU with piped streams and return its stdout descriptor."""
        cmdline = params if params is not None else self.gen_cmdline()
        self.close_output()
        self._stdout.clear()
        self._stderr.clear()
        log.diag(f"starting: {' '.join(cmdline)}")
        self._qemu_terminated = False
        self._stopping = False
        self.process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            cmdline,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        Path(self.pidfile).write_text(str(self.process.pid), encoding="utf-8")
        assert self.process.stdout is not None  # ruff: ignore[assert]
        assert self.process.stderr is not None  # ruff: ignore[assert]
        self._readers = [
            threading.Thread(target=self._reader, args=(self.process.stdout, self._stdout), daemon=True),
            threading.Thread(target=self._reader, args=(self.process.stderr, self._stderr), daemon=True),
        ]
        for reader in self._readers:
            reader.start()
        return self.process.stdout.fileno()

    def qemu_pid(self) -> int | None:
        """Return the QEMU pid, if QEMU was started."""
        return self.process.pid if self.process is not None else None

    def waitpid(self, timeout: float | None = None) -> int | None:
        """Wait for QEMU to exit and return its pid, or None on timeout."""
        if self.process is None:
            return None
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        return self.process.pid

    def _read_stream(self, buffer: bytearray, size: int, timeout: float) -> bytes:
        deadline = time.time() + timeout
        with self._condition:
            while not buffer and any(reader.is_alive() for reader in self._readers):
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                self._condition.wait(remaining)
            data = bytes(buffer[:size])
            del buffer[:size]
            return data

    def read_stdout(self, size: int = 1024, timeout: float = 1.0) -> bytes:
        """Read drained QEMU stdout bytes."""
        return self._read_stream(self._stdout, size, timeout)

    def read_stderr(self, size: int = 1024, timeout: float = 1.0) -> bytes:
        """Read drained QEMU stderr bytes."""
        return self._read_stream(self._stderr, size, timeout)

    def stop_qemu(self, timeout: float = 30) -> None:
        """Terminate QEMU, escalating to SIGKILL after the timeout."""
        self._stopping = True
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            if self.waitpid(timeout) is None:
                self.process.kill()
                self.waitpid(timeout)
        self.close_output(timeout)
        self._qemu_terminated = True

    def connect_qmp(self) -> QmpClient:
        """Connect to QEMU's QMP socket."""
        client = QmpClient(attempts=int(os.environ.get("QEMU_QMP_CONNECT_ATTEMPTS", "20")))
        return client.connect(lambda: self.process is not None and self.process.poll() is None)
