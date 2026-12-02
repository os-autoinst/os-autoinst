# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local Xvnc server console mirroring consoles/localXvnc.pm."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from pathlib import Path
from typing import override

from os_autoinst import log
from os_autoinst.console.vnc_base import VncBase

MISC_FONT_DIR = "/usr/share/fonts/misc"
FONTS_DIR_CONTENT = (
    "3\n"
    "6x13.pcf.gz fixed\n"
    "6x13.pcf.gz -misc-fixed-medium-r-normal--13-120-75-75-c-70-iso8859-1\n"
    "eurlatgr.pcf.gz eurlatgr\n"
)
DEFAULT_SSH_PORT = 22
FONT_INDEX_MIN_BYTES = 2


class LocalXvnc(VncBase):
    """VNC console backed by an Xvnc process started in this job."""

    def ssh_command(
        self,
        username: str,
        host: str,
        port: int | None = None,
        gui: int | None = None,
    ) -> str:
        """Build the SSH command used by the Xterm-based consoles."""
        server_alive_count_max = self.variables.get("_SSH_SERVER_ALIVE_COUNT_MAX", 480)
        server_alive_interval = self.variables.get("_SSH_SERVER_ALIVE_INTERVAL", 60)
        port_option = f"-p {port} " if port and port != DEFAULT_SSH_PORT else ""
        options = (
            "-o TCPKeepAlive=yes"
            f" -o ServerAliveCountMax={server_alive_count_max}"
            f" -o ServerAliveInterval={server_alive_interval}"
            " -o UserKnownHostsFile=/dev/null"
            " -o StrictHostKeyChecking=no"
            f" -o PubkeyAuthentication=no {port_option}{username}@{host}"
        )
        options = f"-X {options}" if gui else options
        return f"ssh {options}; read"

    sshCommand = ssh_command  # ruff: ignore[mixed-case-variable-in-class-scope]

    def callxterm(self, command: str, window_name: str) -> int:
        """Start an xterm-console window and return its process id."""
        display = getattr(self, "DISPLAY", "")
        command = f"TERM=xterm {command}"
        xterm_vt_cmd = shutil.which("xterm-console")
        if not xterm_vt_cmd:
            msg = "Missing 'xterm-console'"
            raise RuntimeError(msg)
        for tool in ("Xvnc", "icewm", "xterm"):
            if not shutil.which(tool):
                msg = f'Missing "{tool}"'
                raise RuntimeError(msg)
        arguments = [xterm_vt_cmd, "-title", window_name, "-e", "bash", "-c", command]
        if self.args.get("log"):
            Path("ulogs").mkdir(parents=True, exist_ok=True)
            command = f'script -af ulogs/hardware-console-log.txt -c "{command}"'
            arguments[-1] = command
        environment = {**os.environ, "DISPLAY": display}
        process = subprocess.Popen(arguments, env=environment)  # ruff: ignore[subprocess-without-shell-equals-true]
        log.diag(f"Xterm PID: {process.pid}")
        return process.pid

    def fullscreen(self, args: dict[str, object]) -> int:
        """Resize and move a window to fill the local Xvnc screen."""
        display = getattr(self, "DISPLAY", "")
        window_name = str(args.get("window_name") or "")
        xdotool = os.environ.get("OS_AUTOINST_XDOTOOL") or shutil.which("xdotool")
        if not xdotool:
            msg = "Missing 'xdotool'"
            raise RuntimeError(msg)
        environment = {**os.environ, "DISPLAY": display}
        found = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [xdotool, "search", "--sync", "--onlyvisible", "--name", window_name],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )
        window_id = re.sub(r"\D", "", found.stdout)
        subprocess.run([xdotool, "windowsize", window_id, "100%", "100%"], check=False, env=environment)  # ruff: ignore[subprocess-without-shell-equals-true]
        moved = subprocess.run([xdotool, "windowmove", window_id, "0", "0"], check=False, env=environment)  # ruff: ignore[subprocess-without-shell-equals-true]
        return moved.returncode

    @staticmethod
    def _ensure_font_dir(directory: str = MISC_FONT_DIR) -> None:
        """Populate an empty writable misc font directory with the required index."""
        path = Path(directory)
        if not path.is_dir() or not os.access(path, os.W_OK):
            return
        fonts_dir = path / "fonts.dir"
        if fonts_dir.exists() and fonts_dir.stat().st_size > FONT_INDEX_MIN_BYTES:
            return
        fonts_dir.write_text(FONTS_DIR_CONTENT, encoding="utf-8")

    @staticmethod
    def start_xvnc(listener: socket.socket, display: str) -> None:
        """Accept the inetd connection and exec Xvnc on it."""
        peer, _address = listener.accept()
        listener.close()
        os.dup2(peer.fileno(), 0)
        os.dup2(peer.fileno(), 1)
        peer.close()
        LocalXvnc._ensure_font_dir()
        font_option = ["-fp", MISC_FONT_DIR] if Path(MISC_FONT_DIR).is_dir() else []
        os.execvp(  # ruff: ignore[start-process-with-no-shell]
            "Xvnc",  # ruff: ignore[start-process-with-partial-path]
            ["Xvnc", "-depth", "16", "-inetd", "-SecurityTypes", "None", "-ac", *font_option, display],
        )

    def _fork_xvnc(self, listener: socket.socket, display: str) -> int:
        """Fork the Xvnc helper and return its process id."""
        pid = os.fork()
        if pid == 0:
            self.start_xvnc(listener, display)
            os._exit(1)
        return pid

    @override
    def activate(self) -> None:
        """Start Xvnc on a random high port and connect to it."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        display = f":{port}"
        pid = self._fork_xvnc(listener, display)
        listener.close()
        vnc = self.connect_remote({"hostname": "localhost", "port": port, "ikvm": 0, "description": "local Xvnc"})
        vnc.check_vnc_stalls = 0
        log.diag(f"Connected to Xvnc - PID {pid}")
        self.DISPLAY = display
        time.sleep(1)
        config = Path(__file__).resolve().parents[3] / "consoles" / "icewm.cfg"
        environment = {**os.environ, "DISPLAY": display}
        process = subprocess.Popen(["icewm", "--replace", "-c", str(config)], env=environment)  # ruff: ignore[subprocess-without-shell-equals-true, start-process-with-partial-path]
        log.diag(f"icewm PID is {process.pid}")
