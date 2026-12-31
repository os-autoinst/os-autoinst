# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for the Tkinter debug viewer."""

import atexit
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
import tkinter as tk
from pathlib import Path

import pytest
from PIL import Image

from os_autoinst import debugviewer


def _start_xvfb() -> None:
    xvfb = shutil.which("Xvfb")
    if not xvfb:
        pytest.fail("Xvfb is required for the debugviewer test")
    for number in range(99, 120):
        socket = Path(f"/tmp/.X11-unix/X{number}")  # ruff: ignore[hardcoded-temp-file]
        if socket.exists():
            continue
        process = subprocess.Popen([xvfb, f":{number}", "-screen", "0", "1024x768x24"])  # ruff: ignore[subprocess-without-shell-equals-true]
        atexit.register(process.terminate)
        for _ in range(100):
            if socket.exists():
                os.environ["DISPLAY"] = f":{number}"
                return
            time.sleep(0.05)
        process.terminate()
    pytest.fail("unable to start Xvfb for the debugviewer test")


if not os.environ.get("DISPLAY"):
    if shutil.which("xvfb-run") and not os.environ.get("DEBUGVIEWER_UNDER_XVFB_RUN"):
        environment = dict(os.environ, DEBUGVIEWER_UNDER_XVFB_RUN="1")
        xvfb_run = shutil.which("xvfb-run")
        command = [xvfb_run, "-a", sys.executable, "-m", "pytest", __file__]
        result = subprocess.run(command, env=environment, check=False)  # ruff: ignore[subprocess-without-shell-equals-true]
        sys.exit(result.returncode)
    _start_xvfb()


def test_frame_is_scaled_to_display_size(tmp_path: Path) -> None:
    frame = tmp_path / "last.png"
    Image.new("RGB", (10, 20), "red").save(frame)
    assert debugviewer.load_frame(frame).size == (debugviewer.WIDTH, debugviewer.HEIGHT)


def test_missing_frame_falls_back_to_placeholder(tmp_path: Path) -> None:
    image = debugviewer.load_frame(tmp_path / "absent.png")
    assert image.size == (debugviewer.WIDTH, debugviewer.HEIGHT)
    assert image.getpixel((0, 0)) == (0, 0, 0)


def test_refresh_tick_is_bounded(tmp_path: Path) -> None:
    viewer = debugviewer.DebugViewer(tmp_path / "last.png")
    scheduled: list[tuple[int, object]] = []
    viewer.root.after = lambda milliseconds, callback: scheduled.append((milliseconds, callback))  # type: ignore[method-assign]
    viewer.tick()
    assert len(scheduled) == 1
    assert scheduled[0][0] == debugviewer.REFRESH_MS
    assert scheduled[0][1] == viewer.tick
    assert viewer.photo is not None
    viewer.root.destroy()


def test_keystroke_exits_and_stops_refreshing(tmp_path: Path) -> None:
    viewer = debugviewer.DebugViewer(tmp_path / "last.png")
    scheduled: list[tuple[int, object]] = []
    viewer.root.after = lambda milliseconds, callback: scheduled.append((milliseconds, callback))  # type: ignore[method-assign]
    assert viewer.root.bind("<Key>")
    viewer.running = False
    viewer.tick()
    assert scheduled == []
    viewer.running = True
    viewer.quit()
    assert not viewer.running


def test_viewer_accepts_existing_root(tmp_path: Path) -> None:
    root = tk.Tk()
    viewer = debugviewer.DebugViewer(tmp_path / "last.png", root)
    assert viewer.root is root
    viewer.root.after = lambda *_: None  # type: ignore[method-assign]
    viewer.root.mainloop = lambda: None  # type: ignore[method-assign]
    viewer.run()
    viewer.root.destroy()


def test_main_usage() -> None:
    assert debugviewer.main(["debugviewer"]) == -1
    assert debugviewer.main(["debugviewer", "one", "two"]) == -1


def test_main_runs_viewer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started: list[Path] = []

    class Recorder:
        def __init__(self, path: Path) -> None:
            started.append(path)

        @staticmethod
        def run() -> None:
            started.append(Path("ran"))

    monkeypatch.setattr(debugviewer, "DebugViewer", Recorder)
    assert debugviewer.main(["debugviewer", str(tmp_path / "last.png")]) == 0
    assert started == [tmp_path / "last.png", Path("ran")]
