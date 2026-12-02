# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[undocumented-public-class, undocumented-public-method, undocumented-public-init, boolean-type-hint-positional-argument]
from __future__ import annotations

import struct
from pathlib import Path

from os_autoinst.console.vnc import VNC

DATA = Path(__file__).parent / "data"


class FakeSocket:
    def __init__(self, chunks: list[bytes] | None = None):
        self.chunks = list(chunks or [])
        self.sent = bytearray()
        self.blocking = True
        self.closed = False
        self.timeout: float | None = None
        self.sockopts: list[tuple[int, int, int]] = []

    def recv(self, size: int) -> bytes:
        if not self.chunks:
            raise BlockingIOError
        chunk = self.chunks[0]
        if len(chunk) > size:
            self.chunks[0] = chunk[size:]
            return chunk[:size]
        return self.chunks.pop(0)

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)

    def setblocking(self, value: bool) -> None:
        self.blocking = value

    def settimeout(self, value: float | None) -> None:
        self.timeout = value
        self.blocking = True

    def gettimeout(self) -> float | None:
        return self.timeout

    def setsockopt(self, level: int, option: int, value: int) -> None:
        self.sockopts.append((level, option, value))

    def close(self) -> None:
        self.closed = True

    def fileno(self) -> int:
        return -1 if self.closed else 1


def make_vnc(*chunks: bytes, variables: dict[str, object] | None = None, **attributes: object) -> VNC:
    client = VNC(attributes, variables=variables)
    client.socket = FakeSocket(list(chunks))
    return client


def server_init(
    width: int = 1024,
    height: int = 512,
    bpp: int = 32,
    depth: int = 32,
    big_endian: int = 0,
    true_colour: int = 1,
    red_max: int = 255,
    green_max: int = 255,
    blue_max: int = 255,
    red_shift: int = 16,
    green_shift: int = 8,
    blue_shift: int = 0,
    name: bytes = b"",
) -> bytes:
    return (
        struct.pack(
            ">HHBBBBHHHBBB3xI",
            width,
            height,
            bpp,
            depth,
            big_endian,
            true_colour,
            red_max,
            green_max,
            blue_max,
            red_shift,
            green_shift,
            blue_shift,
            len(name),
        )
        + name
    )


def update_message(*rectangles: bytes) -> bytes:
    return b"\x00\x00" + struct.pack(">H", len(rectangles)) + b"".join(rectangles)


def rectangle(x: int, y: int, width: int, height: int, encoding: int) -> bytes:
    return struct.pack(">HHHHi", x, y, width, height, encoding)
