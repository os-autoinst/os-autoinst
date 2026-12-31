# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame-buffer update requests and server message decoding."""

from __future__ import annotations

import struct
import time
import zlib

from os_autoinst import core, log
from os_autoinst.console.vnc_constants import (
    _SOCKET_ERROR,
    ENC_DESKTOP_SIZE,
    ENC_LAST_RECT,
    ENC_LED_STATE,
    ENC_POINTER_TYPE_CHANGE,
    ENC_RAW,
    ENC_TIGHT,
    ENC_ZRLE,
    IKVM_ENC_AST2100,
    IKVM_ENC_RGB555,
    IKVM_SCREEN_OFF_LIMIT,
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
    STALL_FORCE_SECONDS,
    TIGHT_FILL,
    TIGHT_JPEG,
    TIGHT_PIXEL_SIZE,
    TIGHT_TRUE_COLOUR_BPP,
    TIGHT_TRUE_COLOUR_DEPTH,
)
from os_autoinst.console.vnc_errors import VNCClosedError, VNCProtocolError
from os_autoinst.console.vnc_native import _native


class VNCFramebufferMixin:
    """VNCFramebufferMixin mixin."""

    def update_framebuffer(self) -> bool:
        """Drain pending server messages and relogin after a protocol error."""
        try:
            return self._drain_messages()
        except VNCProtocolError as err:
            log.fctwarn(f"Error in VNC protocol - relogin: {err}")
            self.login()
            return False

    def _drain_messages(self) -> bool:
        """Read messages until the non-blocking socket has no more data."""
        received = False
        while True:
            message_type = self._receive_message()
            if message_type is None:
                return received
            if message_type == MSG_FRAMEBUFFER_UPDATE:
                received = True

    def _send_frame_buffer(self, args: dict[str, int]) -> bool:
        """Send one framebuffer update request."""
        return self._write(
            struct.pack(
                ">BBHHHH",
                3,
                args["incremental"],
                args["x"],
                args["y"],
                args["width"],
                args["height"],
            )
        )

    def send_update_request(self, incremental: int | None = None) -> object:
        """Request a framebuffer update, forcing one when the connection stalled."""
        threshold = self.variables.get("VNC_STALL_THRESHOLD", 4)
        since_update = time.time() - self._last_update_received
        if self._framebuffer and self.check_vnc_stalls:
            if self._vnc_stalled and since_update > float(threshold):
                self._last_update_received = 0.0
                log.diag(f"considering VNC stalled, no update for {since_update:.2f} seconds")
                self.socket.close()  # type: ignore[union-attr]
                self.socket = None
                return self.login()
            if since_update > STALL_FORCE_SECONDS:
                self.send_forced_update_request()
                self._vnc_stalled = 1
        if incremental is None:
            incremental = int(bool(self._framebuffer and self._last_update_received))
        return self._send_frame_buffer({
            "incremental": incremental,
            "x": 0,
            "y": 0,
            "width": int(self.width or 0),
            "height": int(self.height or 0),
        })

    def send_forced_update_request(self) -> bool:
        """Request the upper-left 16x16 pixels to probe for liveness."""
        self._last_update_requested = time.time()
        return self._send_frame_buffer({"incremental": 0, "x": 0, "y": 0, "width": 16, "height": 16})

    def _message_handlers(self) -> dict[int, object]:
        """Return the dispatch table for incoming server messages."""
        return {
            MSG_FRAMEBUFFER_UPDATE: self._receive_update,
            MSG_COLOUR_MAP: self._receive_colour_map,
            MSG_BELL: self._receive_bell,
            MSG_CUT_TEXT: self._receive_cut_text,
            MSG_IKVM_SESSION: self._receive_ikvm_session,
            MSG_IKVM_FRONT_GROUND: lambda: self._discard_ikvm_message(MSG_IKVM_FRONT_GROUND, 20),
            MSG_IKVM_KEEP_ALIVE: lambda: self._discard_ikvm_message(MSG_IKVM_KEEP_ALIVE, 1),
            MSG_IKVM_VIDEO_INFO: lambda: self._discard_ikvm_message(MSG_IKVM_VIDEO_INFO, 4),
            MSG_IKVM_MOUSE_INFO: lambda: self._discard_ikvm_message(MSG_IKVM_MOUSE_INFO, 2 if self.old_ikvm else 3),
            MSG_IKVM_VIEWER_LANG: lambda: self._discard_ikvm_message(MSG_IKVM_VIEWER_LANG, 8),
        }

    def _receive_message(self) -> int | None:
        """Receive and dispatch one non-blocking server message."""
        if self.socket is None:
            raise VNCClosedError(_SOCKET_ERROR)
        if not self._recv_buffer:
            timeout = self.socket.gettimeout()  # type: ignore[union-attr]
            self.socket.setblocking(False)  # type: ignore[union-attr]  # ruff: ignore[boolean-positional-value-in-call]
            try:
                chunk = self.socket.recv(65536)  # type: ignore[union-attr]
            except BlockingIOError:
                return None
            finally:
                self.socket.settimeout(timeout)  # type: ignore[union-attr]
            if not chunk:
                msg = "socket closed: 0"
                raise VNCClosedError(msg)
            self._recv_buffer.extend(chunk)
        message_type = self._recv_buffer[0]
        del self._recv_buffer[:1]
        self._vnc_stalled = 0
        handler = self._message_handlers().get(message_type)
        if handler is None:
            msg = "unsupported message type received"
            raise RuntimeError(msg)
        handler()  # type: ignore[operator]
        return message_type

    def _framebuffer_for_update(self) -> core.Image | None:
        """Return the framebuffer, allocating it once the screen size is known."""
        image = self._framebuffer
        if image is None and self.width and self.height:
            image = _native().new_image(self.width, self.height)
            self._framebuffer = image
        return image

    def _receive_update(self) -> int:
        """Read one framebuffer update and apply every rectangle."""
        self._last_update_received = time.time()
        image = self._framebuffer_for_update()
        number_of_rectangles = struct.unpack(">H", self._read_exact(3)[1:])[0]
        for _ in range(number_of_rectangles):
            x, y, width, height, encoding = struct.unpack(">HHHHi", self._read_exact(12))
            if encoding > 0 and width * height == 0:
                continue
            image = self._apply_rectangle(encoding, (x, y, width, height), image)
            if encoding == ENC_LAST_RECT:
                break
        return number_of_rectangles

    def _pixel_format(self) -> int:
        """Return the native pixel-format pointer, refusing use before ServerInit."""
        if self.vncinfo is None:
            msg = "VNC pixel format is not initialized"
            raise VNCProtocolError(msg)
        return int(self.vncinfo)

    def _apply_rectangle(
        self, encoding: int, rect: tuple[int, int, int, int], image: core.Image | None
    ) -> core.Image | None:
        """Apply one framebuffer rectangle and return the current image."""
        x, y, width, height = rect
        if encoding == ENC_RAW and not self.ikvm:
            data = self._read_exact(int(width * height * (self._bpp or 0) / 8))
            if image is None:
                msg = "no framebuffer for RAW update"
                raise RuntimeError(msg)
            _native().map_raw_data(image, data, self._pixel_format(), rect)
        elif encoding == ENC_TIGHT:
            self._receive_tight_encoding(rect)
        elif encoding == ENC_ZRLE:
            self._receive_zrle_encoding(rect)
        elif encoding == ENC_DESKTOP_SIZE:
            self.width = width
            self.height = height
            image = _native().new_image(width, height)
            self._framebuffer = image
        elif encoding == ENC_POINTER_TYPE_CHANGE:
            log.diag(f"pointer type {x} {y} {width} {height} {encoding}")
            self.absolute = x
        elif encoding == ENC_LED_STATE:
            led = self._read_exact(1)[0]
            log.diag(f"led state {led} {width} {height} {encoding}")
        elif encoding == ENC_LAST_RECT:
            return image
        elif self.ikvm:
            self._receive_ikvm_encoding(encoding, rect)
        else:
            msg = f"unsupported update encoding {encoding}"
            raise RuntimeError(msg)
        return image

    def _discard_ikvm_message(self, message_type: int, size: int) -> None:
        """Read and discard one ikvm-specific message."""
        self._read_exact(size)
        log.diag(f"discarding {size} bytes for message {message_type}")

    def _receive_zrle_encoding(self, rect: tuple[int, int, int, int]) -> None:
        """Read and apply one ZRLE rectangle."""
        image = self._framebuffer
        length = struct.unpack(">I", self._read_exact(4))[0]
        data = self._read_exact(length)
        self._inflater = self._inflater or zlib.decompressobj()
        try:
            output = self._inflater.decompress(data)
        except zlib.error as err:
            msg = f"inflation failed {err}"
            raise VNCProtocolError(msg) from err
        old_total = self._inflater_total
        self._inflater_total += len(output)
        used = _native().map_zrle(image, self._pixel_format(), rect, output)  # type: ignore[arg-type]
        if old_total + used != self._inflater_total:
            msg = "not read enough data"
            raise VNCProtocolError(msg)

    @staticmethod
    def _read_socket(handle: object, data: bytearray, size: int, offset: int) -> int:
        """Read into a caller-provided buffer, separated for testability."""
        chunk = handle.recv(size)  # type: ignore[union-attr]
        data[offset : offset + len(chunk)] = chunk
        return len(chunk)

    def _receive_tight_encoding(self, rect: tuple[int, int, int, int]) -> None:
        """Read and apply one Tight-encoded rectangle."""
        image = self._framebuffer
        compression = self._read_exact(1)[0]
        if compression & 0xF0 == TIGHT_FILL:
            self._apply_tight_fill(image, rect)  # type: ignore[arg-type]
            return
        if compression & 0xF0 != TIGHT_JPEG:
            msg = f"Unsupported compression {compression}"
            raise RuntimeError(msg)
        length = self._read_exact(1)[0]
        if length & 0x80:
            second = self._read_exact(1)[0]
            length = (length & 0x7F) | (second & 0x7F) << 7
            if second & 0x80:
                length |= self._read_exact(1)[0] << 14
        data = self._read_exact(length)
        rectangle = _native().image_from_jpeg(data)
        width, height = rect[2], rect[3]
        if rectangle is None or width != rectangle.width or height != rectangle.height:
            size = f"{getattr(rectangle, 'width', 0)}x{getattr(rectangle, 'height', 0)}"
            msg = f"Invalid width/height of the rectangle ({width}x{height} != {size})"
            raise VNCProtocolError(msg)
        _native().blend(image, rectangle, rect[0], rect[1])  # type: ignore[arg-type]
        self._framebuffer = image

    def _apply_tight_fill(self, image: core.Image, rect: tuple[int, int, int, int]) -> None:
        """Apply the Tight FillCompression variant."""
        pixel_size = (
            TIGHT_PIXEL_SIZE
            if (self._true_colour and self._bpp == TIGHT_TRUE_COLOUR_BPP and self.depth == TIGHT_TRUE_COLOUR_DEPTH)
            else int((self._bpp or 0) / 8)
        )
        pixel = self._read_exact(pixel_size)
        if pixel_size == TIGHT_PIXEL_SIZE:
            pixel = struct.pack("BBBx", *pixel)
        _native().fill_pixel(image, pixel, self._pixel_format(), rect)

    def _receive_ikvm_encoding(self, encoding: int, rect: tuple[int, int, int, int]) -> None:
        """Read and apply one ikvm-specific encoding."""
        image = self._framebuffer
        _prefix, data_length = struct.unpack(">II", self._read_exact(8))
        width, height = rect[2], rect[3]
        self.screen_on = int(width < IKVM_SCREEN_OFF_LIMIT)
        if width != self.width or height != self.height:
            image = self._resize_ikvm_screen(image, width, height)
        if encoding == IKVM_ENC_RGB555:
            self._receive_ikvm_rgb555(image, data_length, rect)  # type: ignore[arg-type]
        elif encoding == ENC_RAW:
            self._receive_ikvm_raw(image, width, height)  # type: ignore[arg-type]
        elif encoding == IKVM_ENC_AST2100:
            self._receive_ikvm_ast2100(image, data_length)
        else:
            msg = f"unsupported encoding {encoding}"
            raise RuntimeError(msg)

    def _resize_ikvm_screen(self, image: core.Image | None, width: int, height: int) -> core.Image | None:
        """Resize the framebuffer for an ikvm screen-size change."""
        if not self.screen_on:
            self._framebuffer = None
            return None
        new_image = _native().new_image(width, height)
        if image is not None:
            cropped = _native().copyrect(
                image,
                (0, 0, min(_native().xres(image), width), min(image.height, height)),
            )
            _native().blend(new_image, cropped, 0, 0)
        self.width = width
        self.height = height
        self._framebuffer = new_image
        self._write(struct.pack(">BH", 7, 1920))
        return new_image

    def _receive_ikvm_rgb555(self, image: core.Image, data_length: int, rect: tuple[int, int, int, int]) -> None:
        """Apply the ikvm RGB555 rectangle encoding."""
        if data_length == 0:
            return
        width, height, x, y = rect[2], rect[3], rect[0], rect[1]
        required = width * height * 2
        while data_length > required:
            byte = self._read_exact(1)[0]
            log.diag(f"Additional Bytes: {byte:02x}")
            data_length -= 1
        data = self._read_exact(required)
        rectangle = _native().new_image(width, height)
        _native().map_rgb555(rectangle, data)
        _native().blend(image, rectangle, x, y)

    def _receive_ikvm_raw(self, image: core.Image, width: int, height: int) -> None:
        """Apply the ikvm segmented raw encoding."""
        _kind, segments, _length = struct.unpack(">BxII", self._read_exact(10))
        for _ in range(segments):
            _dummy_a, _dummy_b, segment_y, segment_x = struct.unpack(">HHBB", self._read_exact(6))
            data = self._read_exact(512)
            rectangle = _native().new_image(16, 16)
            _native().map_rgb555(rectangle, data)
            if segment_x * 16 + rectangle.width > image.width:
                visible = image.width - segment_x * 16
                if visible < 0:
                    continue
                rectangle = _native().copyrect(rectangle, (0, 0, visible, rectangle.height))
            if segment_y * 16 + rectangle.height > image.height:
                visible = image.height - segment_y * 16
                if visible < 0:
                    continue
                rectangle = _native().copyrect(rectangle, (0, 0, rectangle.width, visible))
            _native().blend(image, rectangle, segment_x * 16, segment_y * 16)
        _ = width, height

    def _receive_ikvm_ast2100(self, image: core.Image, data_length: int) -> None:
        """Apply the ikvm ast2100 frame encoding."""
        if data_length == 0:
            return
        if self.old_ikvm:
            msg = "we guessed wrong - this is a new board!"
            raise RuntimeError(msg)
        data = self._read_exact(data_length)
        if data[:4] != struct.pack(">BBH", 11, 11, 444):
            log.diag("fixing quality")
            self._write(struct.pack(">BBBH", 0x32, 0, 11, 444))
        else:
            _native().map_ast2100(image, data)

    def _receive_colour_map(self) -> int:
        """Read and store one colour map."""
        _padding, first_colour, number_of_colours = struct.unpack(">BHH", self._read_exact(5))
        for index in range(number_of_colours):
            red, green, blue = struct.unpack(">HHH", self._read_exact(6))
            _native().set_colour(int(self.vncinfo or 0), first_colour + index, red // 256, green // 256, blue // 256)
        return 1

    @staticmethod
    def _receive_bell() -> int:
        """Discard a bell signal."""
        return 1

    def _receive_ikvm_session(self) -> int:
        """Read and log one ikvm session message."""
        first, second, text = struct.unpack(">II256s", self._read_exact(264))
        log.diag(f"IKVM Session Message: {first} {second} {text.split(bytes(1), 1)[0].decode(errors='replace')}")
        return 1

    def _receive_cut_text(self) -> int:
        """Read and discard server clipboard text."""
        length = struct.unpack(">xxxI", self._read_exact(7))[0]
        self._read_exact(length)
        return 1
