# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Backend process spawn ported from ``backend/driver.pm`` and ``OpenQA/Isotovideo/Backend.pm``."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import threading
from pathlib import Path

from os_autoinst import impl_switch, ipc, log
from os_autoinst import vars as runtime_vars

ERR_NO_BACKEND = "no backend running"
ERR_LEGACY_BACKEND = "the Python orchestrator requires OS_AUTOINST_IMPL_BACKEND=python"
BACKEND_PID_FILE = "os-autoinst.pid"
BACKEND_RUN_FILE = "backend.run"
SERIAL_REPLY_LENGTH = 2
ERR_START_VM = "failed to start VM"


def backend_implementation(env: dict[str, str] | None = None, variables: dict[str, object] | None = None) -> str:
    """Return the backend implementation, environment winning over job variables."""
    source_env = os.environ if env is None else env
    source_vars = runtime_vars.to_dict() if variables is None else variables
    if source_env.get("OS_AUTOINST_PYTHON_BACKEND"):
        log.diag("OS_AUTOINST_PYTHON_BACKEND is deprecated, use OS_AUTOINST_IMPL_BACKEND=python")
        return "python"
    value = str(source_env.get("OS_AUTOINST_IMPL_BACKEND") or source_vars.get("OS_AUTOINST_IMPL_BACKEND") or "python")
    return impl_switch.current("OS_AUTOINST_IMPL_BACKEND", value, "python")


_PYTHON_CODE = (
    "import os; from os_autoinst import vars; vars.load_vars('vars.json'); "
    "from os_autoinst.backend.base import Backend; "
    "Backend(vars.to_dict()).run(int(os.environ['OS_AUTOINST_BACKEND_CMDPIPE']), "
    "int(os.environ['OS_AUTOINST_BACKEND_RSPPIPE']))"
)


class Driver:
    """Parent-side handle of one backend child process."""

    def __init__(self, name: str = "qemu") -> None:
        """Spawn the backend selected by the component registry."""
        self.backend_name = name
        self.process: subprocess.Popen[bytes] | None = None
        self.cmd_fd: socket.socket | None = None
        self.rsp_fd: socket.socket | None = None
        self._lock = threading.Lock()
        self.implementation = impl_switch.current("OS_AUTOINST_IMPL_BACKEND", backend_implementation(), "python")
        if self.implementation != "python":
            raise RuntimeError(ERR_LEGACY_BACKEND)
        self.start()

    @staticmethod
    def _child_python() -> list[str]:
        return [sys.executable, "-c", _PYTHON_CODE]

    def start(self) -> None:
        """Create both pipes and exec the Python backend framework."""
        parent_cmd, child_cmd = socket.socketpair()
        child_rsp, parent_rsp = socket.socketpair()
        env = dict(os.environ)
        env["OS_AUTOINST_BACKEND_CMDPIPE"] = str(child_cmd.fileno())
        env["OS_AUTOINST_BACKEND_RSPPIPE"] = str(child_rsp.fileno())
        parent = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = parent + os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else parent
        self.process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            self._child_python(),
            env=env,
            pass_fds=(child_cmd.fileno(), child_rsp.fileno()),
        )
        child_cmd.close()
        child_rsp.close()
        self.cmd_fd = parent_cmd
        self.rsp_fd = parent_rsp
        log.diag(f"{os.getpid()}: channel_out {self.rsp_fd.fileno()}, channel_in {self.cmd_fd.fileno()}")
        Path(BACKEND_PID_FILE).write_text(str(self.process.pid), encoding="utf-8")

    def send_json(self, data: dict[str, object]) -> object:
        """Send one command and wait for the matching reply."""
        if self.cmd_fd is None or self.rsp_fd is None:
            raise RuntimeError(ERR_NO_BACKEND)
        with self._lock:
            token = ipc.send_json(self.cmd_fd, data)
            reply = ipc.read_json(self.rsp_fd, token)
        if not isinstance(reply, dict):
            return None
        return reply.get("rsp")

    def read_serial(self, position: int | None) -> tuple[str, int]:
        """Return serial output since position and the new position."""
        result = self.send_json({"cmd": "read_serial", "arguments": position})
        if isinstance(result, (list, tuple)) and len(result) == SERIAL_REPLY_LENGTH:
            return str(result[0]), int(result[1])
        return "", int(position or 0)

    def extract_assets(self, asset: dict[str, object]) -> object:  # ruff: ignore[no-self-use]
        """Extract one generated asset from the saved state, after the child stopped."""
        from os_autoinst.backend.base import Backend  # ruff: ignore[import-outside-top-level]

        return Backend(runtime_vars.to_dict()).do_extract_assets(asset)

    def start_vm(self) -> int:
        """Publish backend.run, clear old screenshots and start the VM."""
        Path(BACKEND_RUN_FILE).write_text(f'{{"backend": "{self.backend_name}"}}\n', encoding="utf-8")
        screenshot_path = Path(str(runtime_vars.get_var("SCREENSHOTPATH") or "qemuscreenshot"))
        if screenshot_path.exists():
            shutil.rmtree(screenshot_path)
        screenshot_path.mkdir(parents=True)
        if self.send_json({"cmd": "start_vm"}) is None:
            raise RuntimeError(ERR_START_VM)
        return 1

    def stop(self) -> None:
        """Stop the backend process and remove its run marker."""
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        Path(BACKEND_RUN_FILE).unlink(missing_ok=True)
        if self.cmd_fd is not None:
            self.cmd_fd.close()
            self.cmd_fd = None
        if self.rsp_fd is not None:
            self.rsp_fd.close()
            self.rsp_fd = None
        self.process = None
