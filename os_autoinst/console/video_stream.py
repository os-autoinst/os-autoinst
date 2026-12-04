# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Video stream console reading ustreamer or ffmpeg frames (consoles/video_stream.pm)."""

from __future__ import annotations

import fcntl
import os
import platform
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log
from os_autoinst.console import video_commands, video_frames, video_input
from os_autoinst.console.registry import register_console
from os_autoinst.console.video_base import VideoBaseConsole

if TYPE_CHECKING:
    from os_autoinst import core
    from os_autoinst.backend.base import Backend

DV_TIMINGS_CHECK_INTERVAL = 3
STALL_THRESHOLD = 4
DEFAULT_MAX_RES_X = 1680
DEFAULT_MAX_RES_Y = 1050
DEFAULT_BYTES_PER_PIXEL = 3
USTREAMER_STARTUP_ATTEMPTS = 100
USTREAMER_STARTUP_INTERVAL = 0.1
DEFAULT_VIDEO_STREAM_PIPE_BUFFER_SIZE = (
    DEFAULT_MAX_RES_X * DEFAULT_MAX_RES_Y * DEFAULT_BYTES_PER_PIXEL + video_frames.DEFAULT_PPM_HEADER_BYTES
)
SUPPORTED_ARCHES = ("aarch64", "x86_64")
V4L2_DEVICE = re.compile(r"^(?:ustreamer://)?(/dev/video\d+)")
SINK_DIRECTORY = Path("/dev/shm")  # ruff: ignore[hardcoded-temp-file]


class VideoStreamConsole(VideoBaseConsole):
    """Console reading a live video stream and sending input events to the SUT."""

    def __init__(
        self,
        testapi_console: str,
        args: dict[str, object] | None = None,
        *,
        backend: Backend | None = None,
        variables: dict[str, object] | None = None,
    ) -> None:
        """Create a video stream console with no helper process running yet."""
        super().__init__(testapi_console, args, backend=backend, variables=variables)
        self._last_update_received = 0.0
        self._framebuffer: core.Image | None = None
        self.width = 0
        self.height = 0
        self.dv_timings: str | None = None
        self.dv_timings_supported = 0
        self.dv_timings_last_check = 0.0
        self.ffmpeg: subprocess.Popen[bytes] | None = None
        self.ustreamer: subprocess.Popen[bytes] | None = None
        self.ustreamer_pipe: video_frames.UstreamerSink | None = None
        self.input: video_input.InputChannel | None = None

    def screen(self) -> object:
        """Return the screen object for this console."""
        return self

    @property
    def ustreamer_last_id(self) -> int:
        """The id of the last frame read from the ustreamer sink."""
        return 0 if self.ustreamer_pipe is None else self.ustreamer_pipe.last_id

    def _stop_process(self, name: str) -> int | None:
        """Terminate one helper process, close its pipes and reap it."""
        process: subprocess.Popen[bytes] | None = getattr(self, name, None)
        if process is None:
            return None
        setattr(self, name, None)
        pipe = getattr(self, f"{name}_pipe", None)
        if pipe is not None:
            setattr(self, f"{name}_pipe", None)
            pipe.close()
        process.terminate()
        process.stdout.close()
        return process.wait()

    def disable_video(self) -> int | None:
        """Stop the ffmpeg or ustreamer process feeding the console."""
        result = self._stop_process("ffmpeg")
        if not result:
            result = self._stop_process("ustreamer")
        return result

    def disable(self) -> int | None:
        """Stop the video source and the input helper process."""
        result = self.disable_video()
        if self.input is not None:
            self.input.close()
            self.input = None
        return result

    @staticmethod
    def _v4l2_ctl(device: object, cmd_prefix: object, cmd: str) -> str | None:
        """Run v4l2-ctl and return its first output line, or None when it fails."""
        return video_commands.v4l2_ctl(device, cmd_prefix, cmd)

    def connect_remote(self, args: dict[str, object] | None = None) -> None:
        """Connect the video source and the optional input helper of one console."""
        settings = args or {}
        self._last_update_received = 0.0
        url = str(settings.get("url", ""))
        device = V4L2_DEVICE.match(url)
        edid = settings.get("edid")
        if device and edid:
            result = self._v4l2_ctl(device.group(1), settings.get("video_cmd_prefix"), f"--set-edid {edid}")
            if result is None:
                message = "Failed to set EDID"
                raise RuntimeError(message)
        self._detect_dv_timings(url)
        log.diag(f"Starting to receive video stream at {url}")
        self.connect_remote_video(url)
        input_cmd = settings.get("input_cmd")
        if input_cmd:
            self.connect_remote_input(str(input_cmd))

    def _detect_dv_timings(self, url: str) -> None:
        """Record whether the capture device supports DV timings."""
        if not url.startswith("/dev/video"):
            self.dv_timings_supported = 0
            return
        timings = self._v4l2_ctl(url, self.args.get("video_cmd_prefix"), "--get-dv-timings")
        if not video_commands.v4l2_significant(timings):
            self.dv_timings_supported = 0
            log.diag("DV timings not supported")
            return
        self.dv_timings = "" if timings == "0x0pnan" else timings
        self.dv_timings_supported = 1
        self.dv_timings_last_check = time.time()
        log.diag(f"Current DV timings: {timings}")

    def _get_ffmpeg_cmd(self, url: str) -> list[str]:
        """Return the ffmpeg command line reading one video URL as PPM frames."""
        return video_commands.ffmpeg_command(url, self.args.get("video_cmd_prefix"))

    @staticmethod
    def _get_ustreamer_cmd(url: str, sink_name: str) -> list[str]:
        """Return the ustreamer command line writing raw frames to a memsink."""
        return video_commands.ustreamer_command(url, sink_name)

    def connect_remote_video(self, url: str) -> int | None:
        """Start the ffmpeg or ustreamer process reading the given URL."""
        if self.dv_timings_supported:
            bt_timings = self._v4l2_ctl(url, self.args.get("video_cmd_prefix"), "--set-dv-bt-timings query")
            if not video_commands.v4l2_significant(bt_timings):
                log.diag("No video signal")
                self.dv_timings = ""
                return None
            self.dv_timings = self._v4l2_ctl(url, self.args.get("video_cmd_prefix"), "--get-dv-timings")
        if url.startswith("ustreamer://"):
            if not platform.machine().startswith(SUPPORTED_ARCHES):
                message = "unsupported arch"
                raise RuntimeError(message)
            self._start_ustreamer(url)
        else:
            self._start_ffmpeg(url)
        self._last_update_received = time.time()
        return 1

    def _start_ustreamer(self, url: str) -> None:
        """Start ustreamer and open its shared memory sink."""
        device = url.removeprefix("ustreamer://")
        sink_name = re.sub(r"\?.*\.raw", ".raw", f"raw-sink{device}.raw".replace("/", "-"))
        command = self._get_ustreamer_cmd(device, sink_name)
        try:
            process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
                command, stdout=subprocess.PIPE
            )
        except OSError as err:
            message = f"Failed to start ustreamer for video stream at {url}"
            raise RuntimeError(message) from err
        self.ustreamer = process
        sink_path = SINK_DIRECTORY / sink_name
        attempts = USTREAMER_STARTUP_ATTEMPTS
        while attempts and not sink_path.is_file():
            time.sleep(USTREAMER_STARTUP_INTERVAL)
            attempts -= 1
        if attempts <= 0:
            message = "ustreamer startup timeout"
            raise RuntimeError(message)
        try:
            self.ustreamer_pipe = video_frames.UstreamerSink(sink_path.open("r+b"))
        except OSError as err:
            message = "Failed to open ustreamer memsink"
            raise RuntimeError(message) from err

    def _start_ffmpeg(self, url: str) -> None:
        """Start ffmpeg and enlarge its output pipe to hold one frame."""
        command = self._get_ffmpeg_cmd(url)
        try:
            process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
                command, stdout=subprocess.PIPE
            )
        except OSError as err:
            message = f"Failed to start ffmpeg for video stream at {url}"
            raise RuntimeError(message) from err
        self.ffmpeg = process
        descriptor = process.stdout.fileno()
        buffer_size = int(self._variable("VIDEO_STREAM_PIPE_BUFFER_SIZE") or DEFAULT_VIDEO_STREAM_PIPE_BUFFER_SIZE)
        try:
            fcntl.fcntl(descriptor, fcntl.F_SETPIPE_SZ, buffer_size)
        except OSError:
            log.diag(f"cannot enlarge video pipe to {buffer_size} bytes")
        os.set_blocking(descriptor, False)

    def connect_remote_input(self, cmd: str) -> object:
        """Start the input helper command and return its standard input."""
        self.mouse = {"x": -1, "y": -1}
        log.diag("Connecting input device")
        self.input = video_input.InputChannel(cmd)
        return self.input.stdin

    def _receive_frame_ffmpeg(self) -> video_frames.Frame | None:
        """Read at most one PPM frame from the ffmpeg pipe."""
        process = self.ffmpeg
        if process is None:
            message = "ffmpeg is not running. Probably your backend instance could not start or died."
            raise RuntimeError(message)
        frame = video_frames.read_ffmpeg_frame(process, self.__dict__)
        self._store_frame(frame)
        return frame

    def _receive_frame_ustreamer(self) -> video_frames.Frame | None:
        """Read at most one frame from the ustreamer shared memory sink."""
        sink = self.ustreamer_pipe
        if sink is None:
            message = "ustreamer is not running. Probably your backend instance could not start or died."
            raise RuntimeError(message)
        frame = sink.read()
        self._store_frame(frame)
        return frame

    def _store_frame(self, frame: video_frames.Frame | None) -> None:
        """Remember one decoded frame as the current screen."""
        if frame is None:
            return
        self._framebuffer = frame.image
        self.width = frame.width
        self.height = frame.height
        self._last_update_received = time.time()

    def _refresh_dv_timings(self) -> None:
        """Reconnect when the capture device resolution changed or vanished."""
        if time.time() - self.dv_timings_last_check < DV_TIMINGS_CHECK_INTERVAL:
            return
        url = str(self.args.get("url", ""))
        current = self._v4l2_ctl(url, self.args.get("video_cmd_prefix"), "--query-dv-timings")
        if video_commands.v4l2_significant(current) and current != self.dv_timings:
            log.diag(f"Updating DV timings, new: {current}")
            self.disable_video()
            self.connect_remote_video(url)
        elif self.dv_timings and not video_commands.v4l2_significant(current):
            log.diag("video disconnected")
            self.disable_video()
            self.dv_timings = ""
        self.dv_timings_last_check = time.time()

    def update_framebuffer(self) -> int:
        """Read every pending frame and return whether the screen changed."""
        if self.dv_timings_supported:
            self._refresh_dv_timings()
        if not (self.ffmpeg or self.ustreamer_pipe):
            return 0
        received = 0
        if self.ffmpeg:
            while self._receive_frame_ffmpeg():
                received = 1
        elif self._receive_frame_ustreamer():
            received = 1
        return received

    def current_screen(self) -> core.Image | None:
        """Read the latest frame and return it, or None before the first frame."""
        self.update_framebuffer()
        return self._framebuffer

    def request_screen_update(self, _args: dict[str, object] | None = None) -> None:
        """Reconnect a stalled ffmpeg stream after a missed resolution change."""
        if self.update_framebuffer():
            return
        if self.ffmpeg and time.time() - self._last_update_received > STALL_THRESHOLD:
            self.disable_video()
            self.connect_remote_video(str(self.args.get("url", "")))

    def send_key_event(self, key: str, _delay: float) -> None:
        """Send one key through the input helper and require its ok reply."""
        if self.input is None:
            return
        if not self.input.write(f"{key}\n"):
            message = f"failed to send '{key}' input event"
            raise RuntimeError(message)
        response = self.input.read()
        if response != video_input.OK:
            message = f"Send key failed: {response}"
            raise RuntimeError(message)

    def _send_keyboard_emulator_cmd(self, **args: object) -> dict[str, object]:
        """Send keyboard events to the RPi Pico W based keyboard emulator."""
        return video_input.KeyboardEmulator(str(self._variable("GENERAL_HW_KEYBOARD_URL") or "")).send(**args)

    def type_string(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Type a string, through the keyboard emulator when one is configured."""
        if self._variable("GENERAL_HW_KEYBOARD_URL"):
            return self._send_keyboard_emulator_cmd(type=str((args or {}).get("text", "")))
        return super().type_string(args)

    def send_key(self, args: dict[str, object] | None = None) -> dict[str, object]:
        """Send one key combination, through the keyboard emulator when configured."""
        if self._variable("GENERAL_HW_KEYBOARD_URL"):
            return self._send_keyboard_emulator_cmd(sendkey=str((args or {}).get("key", "")))
        return super().send_key(args)

    def mouse_move_to(self, x: int, y: int) -> None:
        """Move the pointer through the input helper."""
        if self.input is None:
            return
        self.input.write(f"mouse_move {x} {y}\n")
        response = self.input.read()
        if response != video_input.OK:
            message = f"Mouse move failed: {response}"
            raise RuntimeError(message)

    def mouse_button(self, args: dict[str, object] | None = None) -> dict[str, object] | None:
        """Press or release a pointer button through the input helper."""
        if self.input is None:
            return None
        settings = args or {}
        shift = {"left": 0, "right": 1, "middle": 2}.get(str(settings.get("button")))
        mask = int(settings.get("bstate") or 0) << shift if shift is not None else 0
        log.diag(f"pointer_event {mask} {self.mouse['x']}, {self.mouse['y']}")
        self.input.write(f"mouse_button {mask}\n")
        response = self.input.read()
        if response != video_input.OK:
            message = f"Mouse button failed: {response}"
            raise RuntimeError(message)
        return {}


register_console("consoles::video_stream", VideoStreamConsole)
register_console("video_stream", VideoStreamConsole)
register_console("video-stream", VideoStreamConsole)
