#!/usr/bin/env python3
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared harness of the video stream console tests."""

# ruff: file-ignore[private-member-access]

import math
import os
import shlex
import struct
import sys
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from os_autoinst import osutils

CORE_LIBRARY = Path(__file__).resolve().parent.parent / "rust/target/release/libos_autoinst_core.so"


def _build_core_library() -> None:
    """Build the image core the console decodes frames with unless it is present."""
    if CORE_LIBRARY.is_file():
        return
    status, output = osutils.run(
        "cargo", "build", "--release", "--manifest-path", "rust/Cargo.toml", "-p", "os-autoinst-core"
    )
    assert status == 0, output


_build_core_library()

from os_autoinst import core
from os_autoinst.console import video_frames, video_stream
from os_autoinst.console.video_stream import VideoStreamConsole

DATA = Path(__file__).resolve().parent / "data"
SINK_NAME = "raw-sink-dev-video0.raw"
SPARE_SINK_NAME = "raw-sink-dev-video9.raw"
JPEG_DRIFT = (0.01, 4)

V4L2 = textwrap.dedent("""\
    #!/bin/sh
    printf '%s\\n' "$*" >> "$V4L2_LOG"
    case "$*" in
      *--set-edid*) printf '%s' "$V4L2_EDID" ;;
      *--set-dv-bt-timings*) printf '%s' "$V4L2_SET_DV" ;;
      *--get-dv-timings*) printf '%s' "$V4L2_GET" ;;
      *--query-dv-timings*) printf '%s' "$V4L2_QUERY" ;;
    esac
    exit "${V4L2_STATUS:-0}"
""")
SSH = '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$SSH_LOG"\nshift\nexec "$@"\n'
FFMPEG = '#!/bin/sh\ncat "$FRAME_SOURCE"\n'
FFMPEG_HOLD = '#!/bin/sh\ncat "$FRAME_SOURCE"\nexec sleep 60\n'
FFMPEG_CLOSED = "#!/bin/sh\nexec 1>&-\nsleep 60\n"
FFMPEG_IDLE = "#!/bin/sh\nexec sleep 60\n"
USTREAMER = "#!/bin/sh\nexec sleep 60\n"

INPUT_HELPER = textwrap.dedent("""\
    import sys
    from pathlib import Path
    with Path(sys.argv[1]).open("a") as target:
        for line in sys.stdin:
            target.write(line)
            target.flush()
            sys.stdout.write("ok\\n")
            sys.stdout.flush()
""")
BAD_INPUT_HELPER = textwrap.dedent("""\
    import sys
    from pathlib import Path
    with Path(sys.argv[1]).open("a") as target:
        for line in sys.stdin:
            target.write(line)
            target.flush()
            sys.stdout.write("no\\n")
            sys.stdout.flush()
""")


class Backend:
    """Backend surface the console reads, mirroring the Perl test's mock backend."""

    def __init__(self) -> None:
        """Create a backend with the resolution of the Perl oracle."""
        self.xres = 1024
        self.yres = 768
        self.capture_calls: list[float | None] = []

    def run_capture_loop(self, timeout: float | None = None) -> None:
        """Record one capture loop request."""
        self.capture_calls.append(timeout)


class Tools:
    """A PATH directory holding the fake helper binaries of one test."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Create the directory and put it first in the search path."""
        self.directory = directory / "bin"
        self.directory.mkdir()
        monkeypatch.setenv("PATH", f"{self.directory}{os.pathsep}{os.environ['PATH']}")

    def install(self, name: str, script: str) -> Path:
        """Install one executable fake under its name."""
        path = self.directory / name
        path.write_text(script)
        path.chmod(0o755)
        return path


class V4l2:
    """Fake v4l2-ctl whose answers and exit status each test scripts."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch, tools: Tools) -> None:
        """Install the fake and start with empty answers."""
        tools.install("v4l2-ctl", V4L2)
        self.log = directory / "v4l2.log"
        self.names = {
            "get": "V4L2_GET",
            "set_dv": "V4L2_SET_DV",
            "edid": "V4L2_EDID",
            "query": "V4L2_QUERY",
            "status": "V4L2_STATUS",
        }
        self.setenv = monkeypatch.setenv
        self.setenv("V4L2_LOG", str(self.log))
        self.configure()

    def configure(self, **changes: str) -> None:
        """Replace every answer, as the Perl test replaces its result table."""
        values = {"get": "", "set_dv": "", "edid": "", "query": "", "status": "0"}
        values.update(changes)
        for key, value in values.items():
            self.setenv(self.names[key], value)

    def calls(self) -> list[str]:
        """Return the recorded command lines."""
        return self.log.read_text().splitlines() if self.log.exists() else []

    def clear(self) -> None:
        """Forget the recorded command lines."""
        self.log.unlink(missing_ok=True)


def console(
    url: str = "udp://@:5004",
    *,
    variables: dict[str, object] | None = None,
    with_backend: bool = True,
    **args: object,
) -> VideoStreamConsole:
    """Create a video stream console for one URL and set of console arguments."""
    settings: dict[str, object] = {"url": url, **args}
    backend = Backend() if with_backend else None
    return VideoStreamConsole("video-stream", settings, backend=backend, variables=variables or {})


def shm_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the console's memsink directory at a directory private to one test."""
    directory = tmp_path / "shm"
    directory.mkdir()
    monkeypatch.setattr(video_stream, "SINK_DIRECTORY", directory)
    return directory


def raster(image: object, directory: Path, name: str) -> bytes:
    """Encode one image as PPM and return the bytes."""
    path = directory / f"{name}.ppm"
    assert image.write(path)  # type: ignore[attr-defined]
    return path.read_bytes()


def reference(directory: Path, name: str) -> bytes:
    """Encode the PPM raster of one PNG fixture."""
    return raster(core.Image.read(DATA / name), directory, name)


def drift(actual: bytes, expected: bytes) -> tuple[float, int]:
    """Return the mean and the maximum absolute byte difference of two PPM rasters."""
    if len(actual) != len(expected):
        return math.inf, math.inf
    header = expected.index(b"\n255\n") + 5
    left = actual[header:]
    right = expected[header:]
    differences = [abs(a - b) for a, b in zip(left, right, strict=True)]
    return sum(differences) / len(differences), max(differences)


def wait_for_screen(
    console_to_wait: VideoStreamConsole,
    directory: Path,
    expected: bytes,
    tolerance: tuple[float, int] | None = None,
) -> object:
    """Poll until the decoded frame matches exactly, or within the given drift."""
    deadline = time.monotonic() + 10
    while True:
        screen = console_to_wait.current_screen()
        if screen is not None:
            data = raster(screen, directory, "screen")
            if data == expected:
                return screen
            mean, maximum = drift(data, expected)
            if tolerance is not None and mean <= tolerance[0] and maximum <= tolerance[1]:
                return screen
        assert time.monotonic() < deadline, "console produced no matching frame"
        time.sleep(0.01)


def wait_for_update(console_to_wait: VideoStreamConsole) -> None:
    """Poll the console until it reports a received frame."""
    deadline = time.monotonic() + 10
    while not console_to_wait.update_framebuffer():
        assert time.monotonic() < deadline, "console received no frame"
        time.sleep(0.01)


def input_command(directory: Path, script: str, log: Path) -> str:
    """Write one input helper script and return the shell command line starting it."""
    helper = directory / f"helper-{len(list(directory.iterdir()))}.py"
    helper.write_text(script)
    return f"{shlex.quote(sys.executable)} -u {shlex.quote(str(helper))} {shlex.quote(str(log))}"


def serve_keyboard(recorded: list[str], status: int = 200) -> ThreadingHTTPServer:
    """Start an HTTP server standing in for the RPi Pico W keyboard emulator."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # ruff: ignore[invalid-function-name]
            recorded.append(self.path)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(b"hallo\n")

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def ustreamer_frame(
    *,
    version: int = 7,
    frame_id: int = 1,
    used: int | None = None,
    format_name: bytes = b"RGB3",
    width: int = 2,
    height: int = 2,
    data: bytes = b"",
) -> bytes:
    """Build one memsink mapping from the documented ustreamer shared struct layout."""
    clock_offset, meta_offset, data_offset = {
        4: (112, 32, 129),
        7: (32, 52, 128),
        10: (32, 68, 160),
        11: (48, 84, 176),
    }[version]
    used = len(data) if used is None else used
    buffer = bytearray(data_offset + len(data))
    buffer[0:32] = struct.pack("<QL4xQQ", video_frames.USTREAMER_MAGIC, version, frame_id, used)
    buffer[meta_offset : meta_offset + 16] = struct.pack("<II4sI", width, height, format_name, width * 3)
    buffer[data_offset : data_offset + len(data)] = data
    assert clock_offset < data_offset
    return bytes(buffer)
