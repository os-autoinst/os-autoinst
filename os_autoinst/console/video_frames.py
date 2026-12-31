# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame decoding of the video stream console: PPM pipes and ustreamer memsinks."""

from __future__ import annotations

import ctypes
import fcntl
import importlib
import mmap
import os
import re
import struct
import tempfile
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, BinaryIO

from os_autoinst import log

if TYPE_CHECKING:
    import subprocess
    from types import ModuleType

    from os_autoinst import core

DEFAULT_PPM_HEADER_BYTES = 20
MAX_8BIT_VALUE = 256
USTREAMER_MAGIC = 14_627_333_968_358_193_854
USTREAMER_HEADER_BYTES = 32
USTREAMER_CLOCK_BYTES = 16
USTREAMER_LAYOUTS = {
    4: (112, 32, 129),
    7: (32, 52, 128),
    8: (32, 52, 128),
    10: (32, 68, 160),
    11: (48, 84, 176),
}
PPM_HEADER = re.compile(rb"P6\n(\d+) (\d+)\n(\d+)\n")
FRAME_ABI = {
    "from_ppm": ("tinycv_image_from_ppm", [ctypes.c_char_p, ctypes.c_size_t], ctypes.c_void_p),
    "new_image": ("tinycv_image_new", [ctypes.c_long, ctypes.c_long], ctypes.c_void_p),
    "map_uyvy": ("tinycv_image_map_raw_data_uyvy", [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t], ctypes.c_long),
}

_FUNCTIONS: dict[str, object] = {}


@dataclass(frozen=True)
class Frame:
    """One decoded frame with its pixel size."""

    image: core.Image
    width: int
    height: int


def _core() -> ModuleType:
    """Return the image core binding, imported on first frame decode."""
    return importlib.import_module("os_autoinst.core")


def _functions() -> dict[str, object]:
    """Declare the frame constructor ABI of the image core once."""
    if not _FUNCTIONS:
        library = ctypes.CDLL(str(_core().library_path()))
        for name, (symbol, arguments, result) in FRAME_ABI.items():
            function = getattr(library, symbol)
            function.argtypes = arguments
            function.restype = result
            _FUNCTIONS[name] = function
    return _FUNCTIONS


def _call(name: str, *arguments: object) -> object:
    """Invoke one declared frame constructor."""
    return _functions()[name](*arguments)  # type: ignore[operator]


def decode_ppm(data: bytes) -> core.Image:
    """Decode a binary PPM frame through the image core ABI."""
    return _core().Image(_call("from_ppm", data, len(data)))  # type: ignore[arg-type]


def decode_file(data: bytes) -> core.Image:
    """Decode JPEG frame bytes through the core file decoder, empty image if undecodable."""
    with tempfile.NamedTemporaryFile(suffix=".jpg") as handle:
        handle.write(data)
        handle.flush()
        return _core().Image.read(handle.name) or decode_ppm(b"")


def new_image(width: int, height: int) -> core.Image:
    """Create an empty image of the given size."""
    return _core().Image(_call("new_image", width, height))  # type: ignore[arg-type]


def swap_red_blue(data: bytes) -> bytes:
    """Swap the red and blue bytes of a packed 3-byte-per-pixel raster."""
    swapped = bytearray(data)
    swapped[0::3] = data[2::3]
    swapped[2::3] = data[0::3]
    return bytes(swapped)


def decode_ustreamer(format_name: bytes, data: bytes, width: int, height: int) -> core.Image:
    """Decode one raw ustreamer frame according to its V4L2 format."""
    if format_name == b"JPEG":
        return decode_file(data)
    if format_name in {b"RGB3", b"BGR3"}:
        raster = data if format_name == b"RGB3" else swap_red_blue(data)
        return decode_ppm(f"P6\n{width} {height}\n255\n".encode() + raster)
    if format_name == b"UYVY":
        image = new_image(width, height)
        _call("map_uyvy", image.pointer, data, len(data))
        return image
    message = f"Unsupported video format '{format_name.decode(errors='replace')}'"
    raise RuntimeError(message)


def read_exact(descriptor: int, count: int) -> bytes:
    """Read exactly count bytes from a blocking descriptor, less only at end of file."""
    chunks: list[bytes] = []
    missing = count
    while missing > 0:
        chunk = os.read(descriptor, missing)
        if not chunk:
            break
        chunks.append(chunk)
        missing -= len(chunk)
    return b"".join(chunks)


def ppm_shape(header: bytes) -> tuple[int, int, int, int]:
    """Return width, height, bytes per pixel and header length of one P6 header."""
    parsed = PPM_HEADER.match(header)
    if parsed is None:
        message = f"Invalid PPM header: {header!r}"
        raise RuntimeError(message)
    width = int(parsed.group(1))
    height = int(parsed.group(2))
    bytes_per_pixel = 1 if int(parsed.group(3)) < MAX_8BIT_VALUE else 2
    return width, height, bytes_per_pixel, parsed.end()


def read_ffmpeg_frame(process: subprocess.Popen[bytes], state: object) -> Frame | None:
    """Read at most one PPM frame from the ffmpeg pipe."""
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    try:
        header = os.read(descriptor, DEFAULT_PPM_HEADER_BYTES)
    except BlockingIOError:
        return None
    finally:
        os.set_blocking(descriptor, True)
    if not header:
        if process.poll() is not None:
            return None
        message = f"ffmpeg closed: 0\n{state!r}"
        raise RuntimeError(message)
    width, height, bytes_per_pixel, header_len = ppm_shape(header)
    remaining = header_len + width * height * 3 * bytes_per_pixel - len(header)
    data = read_exact(descriptor, remaining)
    if len(data) != remaining:
        log.diag(f"Incomplete frame (got {len(data)} instead of {remaining})")
        return None
    return Frame(decode_ppm(header + data), width, height)


def ustreamer_header(data: bytes | mmap.mmap) -> tuple[int, int, int, int]:
    """Return magic, version, frame id and used bytes of a memsink mapping."""
    if len(data) < USTREAMER_HEADER_BYTES:
        return 0, 0, 0, 0
    return struct.unpack_from("<QL4xQQ", data, 0)


class UstreamerSink:
    """Frames read from one ustreamer shared memory sink."""

    def __init__(self, handle: BinaryIO) -> None:
        """Wrap an already opened memsink handle."""
        self.handle = handle
        self.last_id = 0

    def read(self) -> Frame | None:
        """Read at most one frame from the sink under its lock."""
        descriptor = self.handle.fileno()
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            size = os.fstat(descriptor).st_size
            data = mmap.mmap(descriptor, size, access=mmap.ACCESS_WRITE) if size else b""
            try:
                return self._parse(data)
            finally:
                if isinstance(data, mmap.mmap):
                    data.close()
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)

    def _parse(self, data: bytes | mmap.mmap) -> Frame | None:
        """Decode one memsink mapping without touching the file lock."""
        magic, version, frame_id, used = ustreamer_header(data)
        if magic != USTREAMER_MAGIC:
            log.diag(f"Invalid ustreamer magic: {magic}")
            return None
        layout = USTREAMER_LAYOUTS.get(version)
        if layout is None:
            message = f"Unsupported ustreamer version '{version}' (only versions 4, 7, 8, 10 and 11 are supported)"
            raise RuntimeError(message)
        clock_offset, meta_offset, data_offset = layout
        clock_value = ctypes.c_longdouble(time.clock_gettime(time.CLOCK_MONOTONIC))
        data[clock_offset : clock_offset + USTREAMER_CLOCK_BYTES] = bytes(clock_value)  # type: ignore[index]
        if self.last_id and frame_id == self.last_id:
            return None
        self.last_id = frame_id
        if not used:
            return None
        width, height, format_name, _stride = struct.unpack_from("<II4sI", data, meta_offset)
        image = decode_ustreamer(format_name, bytes(data[data_offset : data_offset + used]), width, height)
        return Frame(image, width, height)

    def close(self) -> None:
        """Close the memsink handle."""
        self.handle.close()
