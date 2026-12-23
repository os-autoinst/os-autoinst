# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, float-equality-comparison, import-private-name, typing-only-standard-library-import]
from __future__ import annotations

import struct
import time
import zlib
from pathlib import Path

import pytest
from vnc_helpers import DATA, make_vnc, rectangle, update_message

from os_autoinst.console.vnc import VNC, VNCProtocolError, _native
from os_autoinst.console.vnc_constants import (
    ENC_LAST_RECT,
    ENC_RAW,
    IKVM_ENC_AST2100,
    IKVM_ENC_RGB555,
    MSG_BELL,
    MSG_COLOUR_MAP,
    MSG_CUT_TEXT,
    MSG_FRAMEBUFFER_UPDATE,
    MSG_IKVM_FRONT_GROUND,
    MSG_IKVM_KEEP_ALIVE,
    MSG_IKVM_MOUSE_INFO,
    MSG_IKVM_SESSION,
    MSG_IKVM_VIDEO_INFO,
    MSG_IKVM_VIEWER_LANG,
)


def test_send_update_requests_force_and_stall(monkeypatch: pytest.MonkeyPatch):
    client = make_vnc(width=1024, height=512)
    client.send_update_request()
    assert bytes(client.socket.sent) == struct.pack(">BBHHHH", 3, 0, 0, 0, 1024, 512)

    client = make_vnc(width=1024, height=512)
    client._framebuffer = object()
    client._last_update_received = time.time() - 3
    client.send_update_request()
    assert bytes(client.socket.sent) == (
        struct.pack(">BBHHHH", 3, 0, 0, 0, 16, 16) + struct.pack(">BBHHHH", 3, 1, 0, 0, 1024, 512)
    )
    assert client._vnc_stalled == 1

    client = make_vnc(width=1024, height=512)
    client.send_update_request(0)
    assert bytes(client.socket.sent) == struct.pack(">BBHHHH", 3, 0, 0, 0, 1024, 512)

    client = make_vnc()
    client._framebuffer = object()
    client._vnc_stalled = 1
    client._last_update_received = time.time() - 100
    logged_in = []
    monkeypatch.setattr(client, "login", lambda: logged_in.append(True))
    old_socket = client.socket
    client.send_update_request()
    assert logged_in == [True]
    assert old_socket.closed
    assert client._last_update_received == 0.0

    client = make_vnc()
    assert client.send_forced_update_request() is True
    assert client._last_update_requested > 0


def test_update_framebuffer_drains_and_recovers(monkeypatch: pytest.MonkeyPatch):
    client = make_vnc()
    assert client.update_framebuffer() is False

    client = make_vnc(bytes([MSG_BELL]))
    assert client.update_framebuffer() is False

    client = make_vnc(update_message(rectangle(0, 0, 0, 0, -224)))
    assert client.update_framebuffer() is True

    client = make_vnc()
    monkeypatch.setattr(client, "_receive_message", lambda: (_ for _ in ()).throw(VNCProtocolError("bad")))
    monkeypatch.setattr(client, "login", lambda: None)
    assert client.update_framebuffer() is False

    client = make_vnc()
    monkeypatch.setattr(client, "_receive_message", lambda: (_ for _ in ()).throw(RuntimeError("other")))
    with pytest.raises(RuntimeError, match="other"):
        client.update_framebuffer()


def test_receive_message_dispatch_and_errors():
    payloads = {
        MSG_FRAMEBUFFER_UPDATE: update_message(),
        MSG_COLOUR_MAP: struct.pack(">BHH", 0, 0, 0),
        MSG_BELL: b"",
        MSG_CUT_TEXT: struct.pack(">xxxI", 0),
        MSG_IKVM_SESSION: struct.pack(">II256s", 1, 2, b"x"),
        MSG_IKVM_FRONT_GROUND: bytes(20),
        MSG_IKVM_KEEP_ALIVE: bytes(1),
        MSG_IKVM_VIDEO_INFO: bytes(4),
        MSG_IKVM_MOUSE_INFO: bytes(3),
        MSG_IKVM_VIEWER_LANG: bytes(8),
    }
    for message_type, payload in payloads.items():
        client = make_vnc(bytes([message_type]), payload)
        client.socket.timeout = 5.0
        assert client._receive_message() == message_type
        assert client.socket.blocking is True
        assert client.socket.timeout == 5.0

    client = make_vnc(bytes([MSG_IKVM_MOUSE_INFO]), bytes(2))
    client.old_ikvm = 1
    assert client._receive_message() == MSG_IKVM_MOUSE_INFO

    with pytest.raises(RuntimeError, match="unsupported message type"):
        make_vnc(bytes([0x55]))._receive_message()
    with pytest.raises(RuntimeError, match="socket closed: 0"):
        make_vnc(b"")._receive_message()
    with pytest.raises(RuntimeError, match="socket does not exist"):
        VNC()._receive_message()
    assert make_vnc()._receive_message() is None


def test_receive_raw_update_writes_the_framebuffer():
    client = make_vnc(
        update_message(rectangle(1, 1, 1, 1, 0))[1:],
        bytes([31, 37, 41, 0]),
        width=4,
        height=4,
        _bpp=32,
        _true_colour=1,
        _do_endian_conversion=0,
    )
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=True,
        bpp=4,
        pix={"red_max": 255, "green_max": 255, "blue_max": 255, "red_shift": 0, "green_shift": 8, "blue_shift": 16},
    )
    assert client._receive_update() == 1
    assert client._framebuffer is not None
    assert (client._framebuffer.width, client._framebuffer.height) == (4, 4)


def test_receive_update_pseudo_encodings_and_delegation(monkeypatch: pytest.MonkeyPatch):
    client = make_vnc()
    assert client._apply_rectangle(-223, (2, 2, 8, 6), None) is not None
    assert (client.width, client.height) == (8, 6)
    assert client._apply_rectangle(-257, (1, 2, 3, 4), client._framebuffer) is not None
    assert client.absolute == 1
    client.socket.chunks.append(bytes([7]))
    assert client._apply_rectangle(-261, (0, 0, 1, 1), client._framebuffer) is not None
    assert client._apply_rectangle(-224, (0, 0, 0, 0), client._framebuffer) is client._framebuffer
    with pytest.raises(RuntimeError, match="unsupported update encoding -225"):
        client._apply_rectangle(-225, (0, 0, 0, 0), client._framebuffer)

    calls: list[object] = []
    monkeypatch.setattr(client, "_receive_tight_encoding", lambda rect: calls.append(("tight", rect)))
    monkeypatch.setattr(client, "_receive_zrle_encoding", lambda rect: calls.append(("zrle", rect)))
    monkeypatch.setattr(client, "_receive_ikvm_encoding", lambda encoding, rect: calls.append((encoding, rect)))
    client._apply_rectangle(7, (1, 2, 3, 4), None)
    client._apply_rectangle(16, (1, 2, 3, 4), None)
    client.ikvm = 1
    client._apply_rectangle(89, (1, 2, 3, 4), None)
    assert calls == [("tight", (1, 2, 3, 4)), ("zrle", (1, 2, 3, 4)), (89, (1, 2, 3, 4))]

    client = make_vnc(update_message(rectangle(0, 0, 0, 0, 7), rectangle(0, 0, 0, 0, -224))[1:])
    assert client._receive_update() == 2


def test_receive_update_stops_reading_at_last_rect_despite_larger_count():
    trailing = rectangle(0, 0, 1, 1, ENC_RAW)
    client = make_vnc(
        b"\x00\x00\x03" + rectangle(0, 0, 0, 0, 7) + rectangle(0, 0, 0, 0, ENC_LAST_RECT),
        trailing,
    )
    assert client._receive_update() == 3
    assert client.socket.chunks == [trailing]


def test_receive_zrle_success_and_errors():
    colour = bytes([0x11, 0x22, 0x33])
    stream = zlib.compress(bytes([1]) + colour)
    client = make_vnc(struct.pack(">I", len(stream)), stream, width=2, height=2, _bpp=32, _true_colour=1)
    client._framebuffer = _native().new_image(2, 2)
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=True,
        bpp=4,
        pix={"red_max": 255, "green_max": 255, "blue_max": 255, "red_shift": 16, "green_shift": 8, "blue_shift": 0},
    )
    client._receive_zrle_encoding((0, 0, 2, 2))
    assert client._inflater_total > 0

    client = make_vnc(struct.pack(">I", 3), b"bad")
    client._framebuffer = _native().new_image(2, 2)
    with pytest.raises(VNCProtocolError, match="inflation failed"):
        client._receive_zrle_encoding((0, 0, 2, 2))

    stream = zlib.compress(bytes([1]) + colour + b"\x00")
    client = make_vnc(struct.pack(">I", len(stream)), stream)
    client._framebuffer = _native().new_image(2, 2)
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=True,
        bpp=4,
        pix={"red_max": 255, "green_max": 255, "blue_max": 255, "red_shift": 16, "green_shift": 8, "blue_shift": 0},
    )
    with pytest.raises(VNCProtocolError, match="not read enough data"):
        client._receive_zrle_encoding((0, 0, 2, 2))


def test_receive_tight_fill_and_errors():
    client = make_vnc(struct.pack("B", 0x80), bytes([31, 37, 41]), _bpp=32, _true_colour=1, depth=24)
    client._framebuffer = _native().new_image(4, 4)
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=True,
        bpp=4,
        pix={"red_max": 255, "green_max": 255, "blue_max": 255, "red_shift": 16, "green_shift": 8, "blue_shift": 0},
    )
    client._receive_tight_encoding((0, 0, 2, 2))

    client = make_vnc(struct.pack("B", 0x80), bytes([31, 37]), _bpp=16, _true_colour=0, depth=16)
    client._framebuffer = _native().new_image(4, 4)
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=False,
        bpp=2,
        pix={"red_max": 31, "green_max": 31, "blue_max": 31, "red_shift": 10, "green_shift": 5, "blue_shift": 0},
    )
    client._receive_tight_encoding((0, 0, 2, 2))

    with pytest.raises(RuntimeError, match="Unsupported compression"):
        make_vnc(struct.pack("B", 0x70))._receive_tight_encoding((0, 0, 1, 1))


def test_receive_updates_before_server_init_raise():
    client = make_vnc(struct.pack("B", 0x80), bytes([31, 37, 41]), _bpp=32, _true_colour=1, depth=24)
    client._framebuffer = _native().new_image(4, 4)
    assert client.vncinfo is None
    with pytest.raises(VNCProtocolError, match="pixel format is not initialized"):
        client._receive_tight_encoding((0, 0, 2, 2))

    client = make_vnc(bytes(16), _bpp=32)
    image = _native().new_image(4, 4)
    client._framebuffer = image
    with pytest.raises(VNCProtocolError, match="pixel format is not initialized"):
        client._apply_rectangle(ENC_RAW, (0, 0, 2, 2), image)

    stream = zlib.compress(bytes([1]) + bytes(3))
    client = make_vnc(struct.pack(">I", len(stream)), stream, _bpp=32)
    client._framebuffer = _native().new_image(2, 2)
    with pytest.raises(VNCProtocolError, match="pixel format is not initialized"):
        client._receive_zrle_encoding((0, 0, 2, 2))


def test_native_rectangle_errors_are_documented():
    image = _native().new_image(4, 4)
    info = _native().vncinfo(
        conversion=False,
        true_colour=True,
        bpp=4,
        pix={"red_max": 255, "green_max": 255, "blue_max": 255, "red_shift": 16, "green_shift": 8, "blue_shift": 0},
    )
    with pytest.raises(ValueError, match="fill_pixel: rectangle 0,0 5x1 is outside the image"):
        _native().fill_pixel(image, bytes(4), info, (0, 0, 5, 1))
    with pytest.raises(ValueError, match="fill_pixel: data is shorter than one pixel"):
        _native().fill_pixel(image, b"", info, (0, 0, 1, 1))
    with pytest.raises(ValueError, match="map_raw_data: rectangle 0,0 5x1 is outside the image"):
        _native().map_raw_data(image, bytes(20), info, (0, 0, 5, 1))
    with pytest.raises(ValueError, match="map_raw_data: data is shorter than 2x2 pixels"):
        _native().map_raw_data(image, b"", info, (0, 0, 2, 2))
    source = _native().new_image(3, 3)
    with pytest.raises(ValueError, match="blend: source at 2,2 does not fit the image"):
        _native().blend(image, source, 2, 2)
    with pytest.raises(ValueError, match="copyrect: rectangle 0,0 5x1 does not fit the image"):
        _native().copyrect(image, (0, 0, 5, 1))
    with pytest.raises(ValueError, match="VNC pixel format must not be null"):
        _native().fill_pixel(image, bytes(4), 0, (0, 0, 1, 1))
    with pytest.raises(ValueError, match="VNC pixel format must not be null"):
        _native().map_raw_data(image, bytes(4), 0, (0, 0, 1, 1))
    with pytest.raises(ValueError, match="VNC pixel format must not be null"):
        _native().map_zrle(image, 0, (0, 0, 1, 1), bytes(1))


def test_receive_tight_jpeg_paths(tmp_path: Path):
    jpeg = (DATA / "frame1.jpeg").read_bytes()
    encoded_length = bytes([(len(jpeg) & 0x7F) | 0x80, ((len(jpeg) >> 7) & 0x7F) | 0x80, len(jpeg) >> 14])
    client = make_vnc(struct.pack("B", 0x90), encoded_length, jpeg)
    client._framebuffer = _native().new_image(1024, 768)
    client._receive_tight_encoding((0, 0, 1024, 768))
    assert client._framebuffer is not None

    short_path = tmp_path / "short.png"
    assert _native().new_image(2, 2).write(short_path)
    short_png = short_path.read_bytes()
    client = make_vnc(
        struct.pack("B", 0x90), bytes([(len(short_png) & 0x7F) | 0x80, (len(short_png) >> 7) & 0x7F]), short_png
    )
    client._framebuffer = _native().new_image(2, 2)
    client._receive_tight_encoding((0, 0, 2, 2))

    client = make_vnc(struct.pack("B", 0x90), bytes([3]), b"bad")
    client._framebuffer = _native().new_image(4, 4)
    with pytest.raises(VNCProtocolError, match="Invalid width/height"):
        client._receive_tight_encoding((0, 0, 4, 4))

    client = make_vnc(
        struct.pack("B", 0x90), bytes([(len(short_png) & 0x7F) | 0x80, (len(short_png) >> 7) & 0x7F]), short_png
    )
    client._framebuffer = _native().new_image(3, 3)
    with pytest.raises(VNCProtocolError, match="Invalid width/height"):
        client._receive_tight_encoding((0, 0, 3, 3))


def test_receive_ikvm_encodings():
    client = make_vnc(
        struct.pack(">II", 0, 8),
        bytes(8),
        width=2,
        height=2,
        _bpp=16,
        _true_colour=0,
        depth=16,
    )
    client._framebuffer = _native().new_image(2, 2)
    client._receive_ikvm_encoding(IKVM_ENC_RGB555, (0, 0, 2, 2))
    assert client.screen_on == 1

    client = make_vnc(struct.pack(">II", 0, 0), width=2, height=2)
    client._receive_ikvm_encoding(IKVM_ENC_RGB555, (0, 0, 2, 2))

    client = make_vnc(
        struct.pack(">II", 0, 9),
        struct.pack(">BxII", 0, 2, 1),
        struct.pack(">HHBB", 0, 0, 0, 0),
        bytes(512),
        struct.pack(">HHBB", 0, 0, 0, 1),
        bytes(512),
        width=2,
        height=2,
    )
    client._framebuffer = _native().new_image(2, 2)
    client._receive_ikvm_encoding(0, (0, 0, 2, 2))

    client = make_vnc(
        struct.pack(">II", 0, 4),
        struct.pack(">BBH", 10, 11, 444),
        width=2,
        height=2,
    )
    client._framebuffer = _native().new_image(2, 2)
    client._receive_ikvm_encoding(IKVM_ENC_AST2100, (0, 0, 2, 2))

    client = make_vnc(struct.pack(">II", 0, 0), width=2, height=2)
    client._receive_ikvm_encoding(IKVM_ENC_AST2100, (0, 0, 2, 2))

    client = make_vnc(struct.pack(">II", 0, 4), struct.pack(">BBH", 11, 11, 444), width=2, height=2)
    client._framebuffer = _native().new_image(2, 2)
    client._receive_ikvm_encoding(IKVM_ENC_AST2100, (0, 0, 2, 2))

    client = make_vnc(struct.pack(">II", 0, 4), width=2, height=2)
    client.old_ikvm = 1
    with pytest.raises(RuntimeError, match="we guessed wrong"):
        client._receive_ikvm_encoding(IKVM_ENC_AST2100, (0, 0, 2, 2))

    with pytest.raises(RuntimeError, match="unsupported encoding 88"):
        make_vnc(struct.pack(">II", 0, 0))._receive_ikvm_encoding(88, (0, 0, 1, 1))


def test_receive_ikvm_screen_off_and_resize():
    client = make_vnc(struct.pack(">II", 0, 0), width=4, height=4)
    client._framebuffer = _native().new_image(4, 4)
    client._receive_ikvm_encoding(IKVM_ENC_RGB555, (0, 0, 65535, 4))
    assert client.screen_on == 0
    assert client._framebuffer is None

    client = make_vnc(struct.pack(">II", 0, 0), width=4, height=4)
    client._framebuffer = _native().new_image(4, 4)
    client._receive_ikvm_encoding(IKVM_ENC_RGB555, (0, 0, 2, 2))
    assert (client.width, client.height) == (2, 2)


def test_receive_simple_messages_and_colour_map():
    client = make_vnc(struct.pack(">BHH", 0, 0, 1), struct.pack(">HHH", 51 * 256, 53 * 256, 57 * 256))
    client.vncinfo = _native().vncinfo(
        conversion=False,
        true_colour=False,
        bpp=1,
        pix={"red_max": 0, "green_max": 0, "blue_max": 0, "red_shift": 0, "green_shift": 0, "blue_shift": 0},
    )
    assert client._receive_colour_map() == 1
    assert _native().get_colour(client.vncinfo, 0) == (57, 53, 51)
    assert client._receive_bell() == 1

    client = make_vnc(struct.pack(">xxxI", 1), b"x")
    assert client._receive_cut_text() == 1

    client = make_vnc(struct.pack(">II256s", 1, 2, b"3"))
    assert client._receive_ikvm_session() == 1


def test_read_socket_and_discard_helpers():
    client = make_vnc(b"")
    data = bytearray(4)
    assert client._read_socket(client.socket, data, 4, 0) == 0

    client = make_vnc(bytes(3))
    assert client._read_socket(client.socket, data, 3, 1) == 3
    assert data[1:4] == bytes(3)

    client = make_vnc(bytes(2))
    client._discard_ikvm_message(0x16, 2)
    assert client.socket.chunks == []


def test_send_update_request_without_stall_forces_normal_incremental():
    client = make_vnc(width=10, height=20)
    client._framebuffer = object()
    client._last_update_received = time.time()
    client.send_update_request()
    assert bytes(client.socket.sent) == struct.pack(">BBHHHH", 3, 1, 0, 0, 10, 20)


def test_receive_update_skips_empty_positive_rectangles():
    client = make_vnc(update_message(rectangle(0, 0, 0, 0, 7))[1:])
    assert client._receive_update() == 1
    assert bytes(client.socket.sent) == b""


def test_receive_ikvm_rgb555_skips_surplus_bytes_and_raw_clamps():
    client = make_vnc(
        struct.pack(">II", 0, 9),
        b"\x01" + bytes(8),
        width=2,
        height=2,
        _bpp=16,
        _true_colour=0,
        depth=16,
    )
    client._framebuffer = _native().new_image(2, 2)
    client._receive_ikvm_encoding(IKVM_ENC_RGB555, (0, 0, 2, 2))

    client = make_vnc(
        struct.pack(">II", 0, 0),
        struct.pack(">BxII", 0, 2, 1),
        struct.pack(">HHBB", 0, 0, 0, 0),
        bytes(512),
        struct.pack(">HHBB", 0, 0, 1, 0),
        bytes(512),
        width=8,
        height=8,
    )
    client._framebuffer = _native().new_image(8, 8)
    client._receive_ikvm_encoding(0, (0, 0, 8, 8))

    client = make_vnc(
        struct.pack(">II", 0, 0),
        struct.pack(">BxII", 0, 1, 1),
        struct.pack(">HHBB", 0, 0, 0, 0),
        bytes(512),
        width=16,
        height=16,
    )
    client._framebuffer = _native().new_image(16, 16)
    client._receive_ikvm_encoding(0, (0, 0, 16, 16))


def test_raw_update_without_framebuffer_is_rejected():
    client = make_vnc(bytes(4), _bpp=32)
    with pytest.raises(RuntimeError, match="no framebuffer for RAW"):
        client._apply_rectangle(0, (0, 0, 1, 1), None)
