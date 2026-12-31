# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Helper command lines and v4l2 control of the video stream console."""

from __future__ import annotations

import re
import urllib.parse

from os_autoinst import osutils

FPS_PATTERN = re.compile(r"[?&]fps=([0-9]+)")
FORMAT_PATTERN = re.compile(r"[?&]format=([A-Z0-9]+)")
DEFAULT_FFMPEG_FPS = "4"
DEFAULT_USTREAMER_FPS = "5"
DEFAULT_USTREAMER_FORMAT = "UYVY"
V4L2_OUTPUT_BYTES = 50
V4L2_TIMINGS_MARKER = "DV timings:"


def ffmpeg_command(url: str, cmd_prefix: object = None) -> list[str]:
    """Return the ffmpeg command line reading one video URL as PPM frames."""
    match = FPS_PATTERN.search(url)
    fps = match.group(1) if match else DEFAULT_FFMPEG_FPS
    url = FPS_PATTERN.sub("", url)
    if FORMAT_PATTERN.search(url):
        message = "ffmpeg url does not support format="
        raise RuntimeError(message)
    command: list[str] = []
    if cmd_prefix:
        command.extend(str(cmd_prefix).split())
    command.extend(["ffmpeg", "-loglevel", "fatal", "-i", url])
    command.extend(["-vcodec", "ppm", "-f", "rawvideo", "-r", fps, "-"])
    return command


def ustreamer_command(url: str, sink_name: str) -> list[str]:
    """Return the ustreamer command line writing raw frames to a memsink."""
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parsed.query)
    fps = (query.get("fps") or [DEFAULT_USTREAMER_FPS])[0]
    format_name = (query.get("format") or [DEFAULT_USTREAMER_FORMAT])[0]
    mediadev = (query.get("mediadev") or [None])[0]
    mediaentity = (query.get("mediaentity") or [None])[0]
    swap = format_name.endswith("swap")
    command = [
        "ustreamer",
        "--device",
        parsed.path,
        "-f",
        fps,
        "-m",
        format_name.removesuffix("swap"),
        "-c",
        "NOOP",
        "--raw-sink",
        sink_name,
        "--raw-sink-rm",
        "--persistent",
        "--dv-timings",
    ]
    if mediadev:
        command.extend(["--media-device", mediadev])
    if mediaentity:
        command.extend(["--media-entity-name", mediaentity])
    if swap:
        command.extend(["--format-swap-rgb", "1"])
    return command


def v4l2_ctl(device: object, cmd_prefix: object, cmd: str) -> str | None:
    """Run v4l2-ctl and return its first output line, or None when it fails."""
    command = str(cmd_prefix or "").split()
    stripped = re.sub(r"\?fps=[0-9]+", "", str(device))
    command.extend(["v4l2-ctl", "--device", stripped, "--concise"])
    command.extend(cmd.split())
    try:
        status, output = osutils.run(*command)
    except OSError:
        return None
    if status != 0:
        return None
    return output[:V4L2_OUTPUT_BYTES].replace(V4L2_TIMINGS_MARKER, "").strip()


def v4l2_significant(result: str | None) -> bool:
    """Return whether Perl would treat one v4l2-ctl result as true."""
    return bool(result) and result != "0"
