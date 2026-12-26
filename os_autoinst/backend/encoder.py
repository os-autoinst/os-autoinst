# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Video encoder lifecycle and frame-drain handling for backends."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pathlib
import re
import select as select_module
import shlex
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time

from os_autoinst import log
from os_autoinst.backend.capture import _variable_number
from os_autoinst.backend.errors import BackendError

FFMPEG_BIN = os.environ.get("OS_AUTOINST_FFMPEG_BIN", "ffmpeg")
DEFAULT_FFMPEG_CMD = f"{FFMPEG_BIN} -y -hide_banner -nostats -r 24 -f image2pipe -vcodec ppm -i - -pix_fmt yuv420p"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class EncoderMixin:
    """Start, drain and stop the external and built-in video encoders."""

    def _invoke_video_encoder(self, pipe_name: str, display_name: str, cmd: list[str]) -> None:
        """Start one video encoder process connected to a capture-loop pipe."""
        read_fd, write_fd = os.pipe()
        process = subprocess.Popen(cmd, stdin=read_fd)  # ruff: ignore[subprocess-without-shell-equals-true]
        os.close(read_fd)
        if self.variables.get("XRES") and self.variables.get("YRES"):
            pipe_size = self.xres * self.yres * 3
            try:
                fcntl.fcntl(write_fd, fcntl.F_SETPIPE_SZ, pipe_size)
            except OSError as err:
                log.fctwarn(
                    f"Can't increase video encoder pipe size to {pipe_size}: {err}. "
                    "Consider increasing /proc/sys/fs/pipe-max-size and/or /proc/sys/fs/pipe-user-pages-soft"
                )
        os.set_blocking(write_fd, bool(_variable_number(self.variables, "VIDEO_ENCODER_BLOCKING_PIPE", 1)))
        self.video_encoders[process.pid] = {
            "name": display_name,
            "pipe": write_fd,
            "cmd": " ".join(cmd),
            "process": process,
        }
        setattr(self, pipe_name, write_fd)

    @staticmethod
    def _ffmpeg_banner() -> str:
        """Return ffmpeg's version banner when the binary is available."""
        if not shutil.which(FFMPEG_BIN):
            return ""
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [FFMPEG_BIN, "-version"], check=False, capture_output=True, text=True
        )
        return completed.stdout

    def _auto_detect_external_video_encoder(self) -> str | None:
        """Select the best ffmpeg encoder available on this host."""
        banner = self._ffmpeg_banner()
        if re.search(r"--enable-libsvtav1(\s|$)", banner) and not re.search(r"ffmpeg\sversion\s4\.", banner):
            return f"{DEFAULT_FFMPEG_CMD} -c:v libsvtav1 -crf 50 -preset 7 -b:v 0"
        if re.search(r"--enable-libvpx(\s|$)", banner):
            return f"{DEFAULT_FFMPEG_CMD} -c:v libvpx-vp9 -crf 35 -b:v 1500k -cpu-used 1"
        return None

    def _start_external_video_encoder_if_configured(self) -> bool:
        """Start the configured or auto-detected external video encoder."""
        if _variable_number(self.variables, "NOVIDEO", 0):
            return False
        configured = self.variables.get("EXTERNAL_VIDEO_ENCODER_CMD")
        cmd = str(configured) if configured else self._auto_detect_external_video_encoder()
        if not cmd:
            return False
        extension = self.variables.get("EXTERNAL_VIDEO_ENCODER_OUTPUT_FILE_EXTENSION") or "webm"
        output_file_path = f"video.{extension}"
        if "%OUTPUT_FILE_NAME%" in cmd:
            cmd = cmd.replace("%OUTPUT_FILE_NAME%", output_file_path)
        else:
            cmd = f"{cmd} '{output_file_path}'"
        log.diag(f"Launching external video encoder: {cmd}")
        self._invoke_video_encoder("external_video_encoder_cmd_pipe", "external video encoder", shlex.split(cmd))
        return True

    def start_encoder(self) -> None:
        """Start the external and built-in video encoders and VTT capture."""
        has_external = self._start_external_video_encoder_if_configured()
        cwd = pathlib.Path.cwd()
        cmd = ["nice", "-n", "19", str(REPO_ROOT / "videoencoder"), f"{cwd}/video.ogv"]
        if _variable_number(self.variables, "NOVIDEO", 0) or (
            has_external and not _variable_number(self.variables, "EXTERNAL_VIDEO_ENCODER_ADDITIONALLY", 0)
        ):
            cmd.append("-n")
        cmd.extend(["-x", str(self.xres), "-y", str(self.yres)])
        self._invoke_video_encoder("encoder_pipe", "built-in video encoder", cmd)
        self.vtt_caption_file = (cwd / "video_time.vtt").open("w", encoding="utf-8")
        self.vtt_caption_file.write("WEBVTT\n")

    def _close_vtt_caption_file(self) -> None:
        """Close the subtitle caption stream if it was opened."""
        if self.vtt_caption_file is not None:
            self.vtt_caption_file.close()
            self.vtt_caption_file = None

    def _encoder_buffer_for(self, info: dict[str, object]) -> tuple[list[bytes], str]:
        """Return the frame buffer and label for one encoder pipe."""
        pipe = info["pipe"]
        if pipe == self.encoder_pipe:
            return self.video_frame_data, "Encoder"
        if pipe == self.external_video_encoder_cmd_pipe:
            return self.external_video_encoder_image_data, "External encoder"
        return info.get("frames", []), str(info["name"])

    def _drain_encoder_handles(self, handles: dict[int, tuple[list[bytes], str]], deadline: float) -> None:
        """Write buffered frames to the encoder pipes while they are writable."""
        while handles and time.time() < deadline:
            remaining_time = max(0.0, deadline - time.time())
            _, writable, _ = select_module.select([], list(handles), [], remaining_time)
            if not writable:
                log.diag("Unable to pass remaining frames to video encoder: timeout exceeded")
                return
            for pipe in writable:
                buffers, label = handles[pipe]
                self._write_buffered_data_to_file_handle(label, buffers, pipe)
                if not buffers:
                    del handles[pipe]

    def _drain_encoder_buffers(self, encoders: dict[int, dict[str, object]]) -> None:
        """Flush remaining frame buffers to encoder pipes until timeout."""
        handles: dict[int, tuple[list[bytes], str]] = {}
        for info in encoders.values():
            buffers, label = self._encoder_buffer_for(info)
            if buffers:
                handles[info["pipe"]] = (buffers, label)
        if not handles:
            return
        try:
            self._drain_encoder_handles(handles, time.time() + 30)
        except (OSError, BackendError) as err:
            log.diag(f"Unable to pass remaining frames to video encoder: {err}")

    def _stop_video_encoder(self) -> None:
        """Give remaining frames to the encoders, then terminate them."""
        self._close_vtt_caption_file()
        encoders = self.video_encoders
        if not encoders:
            return
        self.video_encoders = {}
        log.diag("Passing remaining frames to the video encoder")
        self._drain_encoder_buffers(encoders)
        for info in encoders.values():
            with contextlib.suppress(OSError):
                os.close(info["pipe"])
        remaining = dict(encoders)
        log.diag("Waiting for video encoder to finalize the video")
        deadline = time.time() + 30
        while remaining and time.time() < deadline:
            for pid in list(remaining):
                if self._reap_encoder(pid):
                    log.diag(f"The {remaining[pid]['name']} (pid {pid}) terminated")
                    del remaining[pid]
            if remaining:
                time.sleep(0.05)
        for pid, info in remaining.items():
            log.diag(f"Unable to terminate {info['name']}, sending SIGKILL")
            os.kill(pid, signal.SIGKILL)
        self.encoder_pipe = None
        self.external_video_encoder_cmd_pipe = None

    @staticmethod
    def _reap_encoder(pid: int) -> bool:
        try:
            waited, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            waited = pid
        return waited == pid
