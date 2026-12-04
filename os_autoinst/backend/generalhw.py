# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""General hardware backend mirroring backend/generalhw.pm.

Every power, serial and video action is an external command named by a
``GENERAL_HW_*`` variable executed from ``GENERAL_HW_CMD_DIR``. The console is
either ``vnc-base`` or ``video-stream``.
"""

from __future__ import annotations

import os
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from os_autoinst import log
from os_autoinst.backend.base import Backend
from os_autoinst.backend.errors import BackendError

if TYPE_CHECKING:
    from os_autoinst.console.registry import ConsoleRegistry

__all__ = ["ARG_VARIABLES", "GeneralhwBackend"]

CONSOLE = "sut"
VNC_CONSOLE_CLASS = "consoles::vnc_base"
VIDEO_CONSOLE_CLASS = "consoles::video_stream"
HARDWARE_CONSOLE_LOG_PATH = Path("ulogs/hardware-console-log.txt")
DEFAULT_VNC_PORT = 5900
DEFAULT_VNC_DEPTH = 16
DEFAULT_VNC_JPEG = 0
CONNECT_TIMEOUT = 50
DEFAULT_HDD_SIZE_GB = 10
RESTART_SLEEP_S = 3
RELOGIN_SLEEP_S = 1

# The argument variable of each command variable, as in the Perl hash.
ARG_VARIABLES = {
    "GENERAL_HW_FLASH_CMD": "GENERAL_HW_FLASH_ARGS",
    "GENERAL_HW_SOL_CMD": "GENERAL_HW_SOL_ARGS",
    "GENERAL_HW_INPUT_CMD": "GENERAL_HW_INPUT_ARGS",
    "GENERAL_HW_POWERON_CMD": "GENERAL_HW_POWERON_ARGS",
    "GENERAL_HW_POWEROFF_CMD": "GENERAL_HW_POWEROFF_ARGS",
    "GENERAL_HW_IMAGE_CMD": "GENERAL_HW_IMAGE_ARGS",
    "GENERAL_HW_EJECT_CMD": "GENERAL_HW_EJECT_ARGS",
    "GENERAL_HW_IS_SHUTDOWN_CMD": "GENERAL_HW_IS_SHUTDOWN_ARGS",
}

# The Perl replaces CORE::GLOBAL::sleep in its test, so this seam is replaced there too.
_sleep = time.sleep


class VncSocket(Protocol):
    """The socket of a VNC client, closed before re-login."""

    def close(self) -> None:
        """Close the socket."""


class VncClient(Protocol):
    """The VNC client the backend closes before it selects a fresh console."""

    socket: VncSocket


def _system(cmd: list[str]) -> int:
    """Run one command synchronously and return its exit status."""
    return subprocess.run(cmd, check=False).returncode  # ruff: ignore[subprocess-without-shell-equals-true]


class GeneralhwBackend(Backend):
    """Backend for worker-attached hardware driven by external commands."""

    def __init__(
        self,
        variables: dict[str, object] | None = None,
        *,
        registry: ConsoleRegistry | None = None,
    ) -> None:
        """Initialise the backend and require WORKER_HOSTNAME like the Perl constructor."""
        vars_dict = variables if variables is not None else {}
        if vars_dict.get("WORKER_HOSTNAME") is None:
            msg = "Need variable WORKER_HOSTNAME"
            raise BackendError(msg)
        super().__init__(vars_dict, registry=registry)
        self.serialpid: int | None = None
        self.serial_process: subprocess.Popen[bytes] | None = None
        self.vnc: VncClient | None = None

    def get_cmd(self, cmd: str) -> str:
        """Return the command variable expanded with GENERAL_HW_CMD_DIR and its arguments."""
        directory = self.variables.get("GENERAL_HW_CMD_DIR")
        if not directory:
            msg = "Need variable GENERAL_HW_CMD_DIR"
            raise BackendError(msg)
        if not Path(str(directory)).is_dir():
            msg = "GENERAL_HW_CMD_DIR is not pointing to a directory"
            raise BackendError(msg)
        value = self.variables.get(cmd)
        if not value:
            msg = f"Need test variable '{cmd}'"
            raise BackendError(msg)
        args = self.variables.get(ARG_VARIABLES.get(cmd, ""))
        expanded = f"{directory}/{Path(str(value)).name}"
        return f"{expanded} {args}" if args else expanded

    def run_cmd_retcode(self, cmd: str, *extra_args: object) -> int:
        """Run one command variable with extra arguments and return its exit status."""
        full_cmd = self.get_cmd(cmd).split(" ")
        full_cmd.extend(str(arg) for arg in extra_args)
        log.diag(f"Calling {cmd}")
        return _system(full_cmd)

    def run_cmd(self, cmd: str, *extra_args: object) -> None:
        """Run one command variable and raise with the expanded command on a non-zero exit status."""
        ret = self.run_cmd_retcode(cmd, *extra_args)
        if ret != 0:
            extra = "".join(str(arg) for arg in extra_args)
            msg = f"Failed to run command '{self.get_cmd(cmd)}{extra}' (deduced from test variable {cmd}): {ret}"
            raise BackendError(msg)

    def is_shutdown(self, *_args: object) -> int | bool:
        """Return -1 without a probe, else whether the probe's zero exit status says it is off."""
        if self.variables.get("GENERAL_HW_IS_SHUTDOWN_CMD") is None:
            return -1
        return not self.run_cmd_retcode("GENERAL_HW_IS_SHUTDOWN_CMD")

    def poweroff_host(self) -> None:
        """Power the SUT off through GENERAL_HW_POWEROFF_CMD."""
        self.run_cmd("GENERAL_HW_POWEROFF_CMD")

    def restart_host(self) -> None:
        """Power the SUT off, wait, and power it on through GENERAL_HW_POWERON_CMD."""
        self.poweroff_host()
        _sleep(RESTART_SLEEP_S)
        self.run_cmd("GENERAL_HW_POWERON_CMD")

    def power(self, args: dict[str, object]) -> None:
        """Power the SUT on or off, rejecting any other action as not implemented."""
        action = args.get("action")
        if action == "on":
            self.run_cmd("GENERAL_HW_POWERON_CMD")
        elif action == "off":
            self.run_cmd("GENERAL_HW_POWEROFF_CMD")
        else:
            self.notimplemented("power")

    def eject_cd(self, args: dict[str, object] | None = None) -> None:
        """Eject a CD, passing the optional id and force arguments through."""
        settings = args or {}
        extra_args = []
        if settings.get("id"):
            extra_args.append(f"--id={settings['id']}")
        if settings.get("force"):
            extra_args.append("--force")
        self.run_cmd("GENERAL_HW_EJECT_CMD", *extra_args)

    def relogin_vnc(self) -> bool:
        """Close the old VNC socket and select a fresh vnc-base console."""
        if self.vnc is not None:
            self.vnc.socket.close()
            _sleep(RELOGIN_SLEEP_S)
        hostname = self.variables.get("GENERAL_HW_VNC_IP")
        if not hostname:
            msg = "Need variable GENERAL_HW_VNC_IP"
            raise BackendError(msg)
        port = self.variables.get("GENERAL_HW_VNC_PORT")
        depth = self.variables.get("GENERAL_HW_VNC_DEPTH")
        jpeg = self.variables.get("GENERAL_HW_VNC_JPEG")
        self.console_registry.add_console(
            CONSOLE,
            {
                "hostname": hostname,
                "port": DEFAULT_VNC_PORT if port is None else port,
                "password": self.variables.get("GENERAL_HW_VNC_PASSWORD"),
                "depth": DEFAULT_VNC_DEPTH if depth is None else depth,
                "connect_timeout": CONNECT_TIMEOUT,
                "jpeg": DEFAULT_VNC_JPEG if jpeg is None else jpeg,
            },
            VNC_CONSOLE_CLASS,
        )
        self.console_registry.console(CONSOLE).backend = self
        return self._select_sut()

    def compute_hdd_args(self) -> list[object]:
        """Return the alternating HDD path and size arguments for the flash command."""
        hdd_args: list[object] = []
        if not self.variables.get("HDD_1"):
            return hdd_args
        numdisks = self.variables.get("NUMDISKS") or 1
        for index in range(1, int(numdisks) + 1):
            path = self.variables.get(f"HDD_{index}")
            if not path:
                msg = f"Need variable HDD_{index}"
                raise BackendError(msg)
            hdd_args.append(path)
            size = self.variables.get(f"HDDSIZEGB_{index}")
            if size is None:
                size = self.variables.get("HDDSIZEGB")
            if size is None:
                size = DEFAULT_HDD_SIZE_GB
            hdd_args.append(f"{size}G")
        return hdd_args

    def reconnect_video_stream(self) -> bool:
        """Select a fresh video-stream console, including the optional input command."""
        input_cmd = None
        if self.variables.get("GENERAL_HW_INPUT_CMD"):
            input_cmd = self.get_cmd("GENERAL_HW_INPUT_CMD")
        self.console_registry.add_console(
            CONSOLE,
            {
                "url": self.variables.get("GENERAL_HW_VIDEO_STREAM_URL"),
                "connect_timeout": CONNECT_TIMEOUT,
                "video_cmd_prefix": self.variables.get("GENERAL_HW_VIDEO_CMD_PREFIX"),
                "input_cmd": input_cmd,
                "edid": self.variables.get("GENERAL_HW_EDID"),
            },
            VIDEO_CONSOLE_CLASS,
        )
        self.console_registry.console(CONSOLE).backend = self
        return self._select_sut()

    def _select_sut(self) -> bool:
        """Select the sut console and raise the console's own error text when it fails."""
        result = self.select_console({"testapi_console": CONSOLE})
        if "error" in result:
            raise BackendError(str(result["error"]))
        return True

    def do_start_vm(self, *_args: object) -> dict[str, object]:
        """Flash if requested, restart the host and start the configured consoles."""
        self.truncate_serial_file()
        if self.variables.get("GENERAL_HW_FLASH_CMD"):
            hdd_args = self.compute_hdd_args()
            self.poweroff_host()
            self.run_cmd("GENERAL_HW_FLASH_CMD", *hdd_args)
        self.restart_host()
        if self.variables.get("GENERAL_HW_VNC_IP"):
            self.relogin_vnc()
        if self.variables.get("GENERAL_HW_VIDEO_STREAM_URL"):
            self.reconnect_video_stream()
        if self._use_serial() or self._use_hardware_console_log():
            self.start_serial_grab()
        return {}

    def do_stop_vm(self, *_args: object) -> dict[str, object]:
        """Power the host off, stop the serial grab and disable every console."""
        self.poweroff_host()
        if self._use_serial() or self._use_hardware_console_log():
            self.stop_serial_grab()
        self.disable_consoles()
        return {}

    def check_socket(self, handle: object, *, write: bool = False) -> bool:
        """Handle the command pipe; the serial grab writes its file without a socket."""
        return super().check_socket(handle, write=write)

    def _use_serial(self) -> bool:
        """Return whether the serial grab should capture into the serial file."""
        configured = self.variables.get("GENERAL_HW_VNC_IP") or self.variables.get("GENERAL_HW_SOL_CMD")
        return bool(configured) and not self.variables.get("GENERAL_HW_NO_SERIAL")

    def _use_hardware_console_log(self) -> bool:
        """Return whether the serial grab should duplicate its output into the job log."""
        return bool(self.variables.get("HARDWARE_CONSOLE_LOG")) and bool(self.variables.get("GENERAL_HW_SOL_CMD"))

    def _serial_grab_cmd(self) -> str:
        """Return the serial command, piped into the hardware console log when enabled."""
        cmd = self.get_cmd("GENERAL_HW_SOL_CMD")
        if not self._use_hardware_console_log():
            return cmd
        HARDWARE_CONSOLE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        return f"{cmd} 2>&1 | tee -a {HARDWARE_CONSOLE_LOG_PATH}"

    def start_serial_grab(self) -> None:
        """Start the serial grab, writing into the serial file or /dev/null without serial."""
        output = Path(self.serialfile) if self._use_serial() else Path(os.devnull)
        with output.open("wb") as handle:
            self.serial_process = subprocess.Popen(  # ruff: ignore[subprocess-popen-with-shell-equals-true]
                self._serial_grab_cmd(),
                shell=True,
                stdout=handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.serialpid = self.serial_process.pid

    def stop_serial_grab(self) -> int:
        """Terminate the serial grab; -1 when it is already gone, 0 when none was started."""
        if self.serialpid is None or self.serial_process is None:
            return 0
        try:
            os.kill(self.serialpid, signal.SIGTERM)
        except ProcessLookupError:
            return -1
        return self.serial_process.wait()

    def do_extract_assets(self, args: dict[str, object]) -> None:
        """Extract one disk image through GENERAL_HW_IMAGE_CMD; pflash variables are unsupported."""
        name = args.get("name")
        img_dir = args.get("dir")
        hdd_num = int(args["hdd_num"]) - 1
        if args.get("pflash_vars"):
            msg = "extracting pflash vars not supported"
            raise BackendError(msg)
        self.run_cmd("GENERAL_HW_IMAGE_CMD", hdd_num, f"{img_dir}/{name}")
