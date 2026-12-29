# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""RFB connection setup and handshake."""

from __future__ import annotations

import re
import socket
import struct
import time
from typing import TYPE_CHECKING

from os_autoinst import core, log
from os_autoinst.console.vnc_constants import (
    CLIENT_IS_BIG_ENDIAN,
    DEFAULT_PORT,
    ENCODINGS,
    IKVM_TUNNEL_LIMIT,
    LOCAL_HOST,
    MAX_PROTOCOL_HANDSHAKE,
    MAX_PROTOCOL_VERSION,
    SEC_TYPE_IKVM,
    SEC_TYPE_NONE,
    SEC_TYPE_TLS,
    SEC_TYPE_VNC,
    SUPPORTED_DEPTHS,
)
from os_autoinst.console.vnc_des import _reverse_byte, des_encrypt
from os_autoinst.console.vnc_errors import VNCProtocolError, VNCSetupError
from os_autoinst.console.vnc_native import _native

if TYPE_CHECKING:
    import zlib


class VNCSocketMixin:
    """VNCSocketMixin mixin."""

    def __init__(
        self,
        args: dict[str, object] | str | None = None,
        console_args: dict[str, object] | None = None,
        *,
        variables: dict[str, object] | None = None,
        backend: object = None,
    ) -> None:
        """Create a VNC client from connection attributes and job variables."""
        _ = backend
        connection: dict[str, object] = args if isinstance(args, dict) else dict(console_args or {})
        self.variables = dict(variables or {})
        self.description: str | None = None
        self.hostname: str | None = None
        self.port: int | None = None
        self.username: str | None = None
        self.password: str | None = None
        self.socket: object | None = None
        self.name: str | None = None
        self.width: int | None = None
        self.height: int | None = None
        self.depth: int | None = None
        self.no_endian_conversion: int = 0
        self._pixinfo: dict[str, int] | None = None
        self._colourmap: object | None = None
        self._framebuffer: core.Image | None = None
        self._rfb_version: str | None = None
        self.screen_on: int = 1
        self._bpp: int | None = None
        self._true_colour: int | None = None
        self._do_endian_conversion: int = 0
        self.absolute: int | None = None
        self.ikvm: int = 0
        self.keymap: dict[str, object] | None = None
        self._last_update_received: float = 0.0
        self._last_update_requested: float = 0.0
        self.check_vnc_stalls: int = 1
        self._vnc_stalled: int = 0
        self.vncinfo: int | None = None
        self.old_ikvm: int = 0
        self.dell: int = 0
        self.vmware_vnc_over_ws_url: str | None = None
        self.original_hostname: str | None = None
        self.jpeg: int = 0
        self._inflater: zlib._Decompress | None = None
        self._inflater_total: int = 0
        self._recv_buffer = bytearray()
        for key, value in connection.items():
            setattr(self, key, value)

    def _write(self, data: bytes) -> bool:
        """Send bytes to the server socket."""
        self.socket.sendall(data)  # type: ignore[union-attr]
        return True

    def _read(self, size: int) -> bytes:
        """Receive up to size bytes, buffering lookahead from the server socket."""
        if not self._recv_buffer:
            self._recv_buffer.extend(self.socket.recv(max(size, 65536)))  # type: ignore[union-attr]
        if not self._recv_buffer:
            return b""
        data = bytes(self._recv_buffer[:size])
        del self._recv_buffer[:size]
        return data

    def _read_exact(self, size: int) -> bytes:
        """Receive exactly size bytes or raise a protocol error."""
        chunks = []
        remaining = size
        while remaining:
            chunk = self._read(remaining)
            if not chunk:
                msg = "unexpected end of data"
                raise VNCProtocolError(msg)
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _connected(self) -> bool:
        """Return whether the socket is still open."""
        return self.socket is not None and self.socket.fileno() >= 0  # type: ignore[union-attr]

    def login(self, connect_timeout: float | None = None, timeout: float | None = None) -> None:
        """Connect and run the RFB handshake with the configured retry budget."""
        from os_autoinst.console.vmware import setup_for_vnc_console  # ruff: ignore[import-outside-top-level]

        setup_for_vnc_console(self)
        connect_failure_limit = 2
        self.width = 0
        self.height = 0
        self.screen_on = 1
        self._last_update_received = 0.0
        self._last_update_requested = 0.0
        self._vnc_stalled = 0
        self.check_vnc_stalls = int(not self.ikvm)
        self._inflater, self._inflater_total, self._recv_buffer = None, 0, bytearray()
        hostname = self.hostname or "localhost"
        port = int(self.port or DEFAULT_PORT)
        description = self.description or "VNC server"
        is_local = bool(LOCAL_HOST.search(hostname))
        local_timeout = self.variables.get("VNC_TIMEOUT_LOCAL", 60)
        remote_timeout = self.variables.get("VNC_TIMEOUT_REMOTE", 60)
        local_connect = self.variables.get("VNC_CONNECT_TIMEOUT_LOCAL", 20)
        remote_connect = self.variables.get("VNC_CONNECT_TIMEOUT_REMOTE", 240)
        connect_timeout = (
            connect_timeout if connect_timeout is not None else (local_connect if is_local else remote_connect)
        )
        timeout = timeout if timeout is not None else (local_timeout if is_local else remote_timeout)
        endtime = time.time() + float(connect_timeout)
        attempts = 0
        while self.socket is None:
            try:
                self.socket = socket.create_connection((hostname, port), timeout=float(timeout))
            except OSError as err:
                attempts += 1
                message = f"Error connecting to {description} <{hostname}:{port}>: {err}"
                if time.time() > endtime:
                    raise VNCSetupError(message) from err
                if attempts > connect_failure_limit:
                    log.fctwarn(message)
                time.sleep(float(self.variables.get("VNC_CONNECT_SLEEP", 1)))
                continue
            self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # type: ignore[union-attr]
            try:
                self.socket.settimeout(float(timeout))  # type: ignore[union-attr]
            except OSError as err:
                log.fctwarn(f"Unable to set VNC socket timeout: {err}")
        try:
            self._handshake_protocol_version()
            self._handshake_security()
            self._client_initialization()
            self._server_initialization()
        except Exception:
            self.socket = None
            raise

    def _handshake_protocol_version(self) -> None:
        """Negotiate the RFB protocol version."""
        version = self._read_exact(12)
        match = re.fullmatch(rb"RFB (\d{3}\.\d{3})\s*", version)
        if not match:
            msg = f"Malformed RFB protocol: {version.decode(errors='replace')}"
            raise RuntimeError(msg)
        self._rfb_version = match.group(1).decode()
        if version > MAX_PROTOCOL_HANDSHAKE:
            version = MAX_PROTOCOL_HANDSHAKE
            self._rfb_version = MAX_PROTOCOL_VERSION
        if self._rfb_version < "003.003":
            msg = "RFB protocols earlier than v3.3 are not supported"
            raise RuntimeError(msg)
        self._write(version)

    def _security_types(self) -> int | None:
        """Read the server's security types for RFB 3.7 and later."""
        count = self._read_exact(1)[0]
        if count == 0:
            msg = "Error authenticating"
            raise RuntimeError(msg)
        offered = [self._read_exact(1)[0] for _ in range(count)]
        preferred = [SEC_TYPE_TLS, SEC_TYPE_NONE, SEC_TYPE_VNC] if self.username else [SEC_TYPE_NONE, SEC_TYPE_VNC]
        if self.ikvm:
            preferred = [SEC_TYPE_IKVM]
        return next((kind for kind in preferred if kind in offered), None)

    def _security_des(self) -> None:
        """Perform the DES challenge/response exchange."""
        if not self.password:
            msg = "VNC authentication requires a password"
            raise RuntimeError(msg)
        challenge = self._read_exact(16)
        key = self.password.encode()[:8]
        key += b"\0" * (8 - len(key) % 8) if len(key) % 8 else b""
        realkey = bytes(_reverse_byte(byte) for byte in key)
        self._write(des_encrypt(challenge, realkey))

    def _security_ikvm(self) -> None:
        """Perform the ikvm username/password exchange."""
        self._write(struct.pack("B", SEC_TYPE_IKVM))
        self._write(struct.pack("24s", (self.username or "").encode()))
        self._write(struct.pack("24s", (self.password or "").encode()))
        tunnels = struct.unpack(">I", self._read_exact(4))[0]
        self.old_ikvm = int(tunnels > IKVM_TUNNEL_LIMIT)
        session = self._read_exact(20)
        log.diag("Session info: " + "".join(f"{byte:02x} " for byte in session))
        result = self._read_exact(4)[0]
        log.diag(f"Security Result: {result}")
        if result != 0:
            msg = "Failed to login"
            raise RuntimeError(msg)

    def _handshake_security(self) -> None:
        """Negotiate and execute the RFB security type."""
        if self._rfb_version >= "003.007":
            security_type = self._security_types()
        else:
            security_type = struct.unpack(">I", self._read_exact(4))[0]
        if security_type == SEC_TYPE_NONE:
            if self._rfb_version >= "003.007":
                self._write(struct.pack("B", SEC_TYPE_NONE))
        elif security_type == SEC_TYPE_VNC:
            if self._rfb_version >= "003.007":
                self._write(struct.pack("B", SEC_TYPE_VNC))
            self._security_des()
        elif security_type == SEC_TYPE_IKVM:
            self._security_ikvm()
        else:
            msg = "VNC Server wants security, but we have no password"
            raise RuntimeError(msg)
        if (self._rfb_version >= "003.008" and security_type == SEC_TYPE_NONE) or security_type == SEC_TYPE_VNC:
            if struct.unpack(">I", self._read_exact(4))[0]:
                msg = "login failed"
                raise RuntimeError(msg)
        elif not self._connected():
            msg = "login failed"
            raise RuntimeError(msg)

    def _client_initialization(self) -> None:
        """Send the shared-flag byte."""
        self._write(struct.pack("B", int(not self.ikvm)))

    def _server_initialization(self) -> None:
        """Read the server's screen format and reply with our format and encodings."""
        values = struct.unpack(">HHBBBBHHHBBB3xI", self._read_exact(24))
        width, height, bits_per_pixel, depth, big_endian, true_colour = values[:6]
        keys = ("red_max", "green_max", "blue_max", "red_shift", "green_shift", "blue_shift")
        self._select_depth(depth, bits_per_pixel, true_colour)
        self.absolute = int(self.ikvm or 0)
        if not self.width and not self.ikvm:
            self.width = width
        if not self.height and not self.ikvm:
            self.height = height
        self._pixinfo = self._pixinfo_for(depth, dict(zip(keys, values[6:12], strict=True)))
        self._bpp = SUPPORTED_DEPTHS[self.depth]["bpp"]  # type: ignore[index]
        self._true_colour = SUPPORTED_DEPTHS[self.depth]["true_colour"]  # type: ignore[index]
        self._do_endian_conversion = 0 if self.no_endian_conversion else int(big_endian and CLIENT_IS_BIG_ENDIAN)
        if values[-1]:
            self.name = self._read_exact(values[-1]).decode(errors="replace")
        if self.ikvm:
            self._server_initialization_ikvm()
            return
        self.vncinfo = _native().vncinfo(
            conversion=bool(self._do_endian_conversion),
            true_colour=bool(self._true_colour),
            bpp=self._bpp // 8,  # type: ignore[operator]
            pix=self._pixinfo,
        )
        self._send_pixel_format()
        self._send_encodings()

    def _select_depth(self, depth: int, bits_per_pixel: int, true_colour: int) -> None:
        """Choose the server depth or validate the requested one."""
        if not self.depth:
            if depth not in SUPPORTED_DEPTHS:
                msg = f"Unsupported depth {depth}"
                raise RuntimeError(msg)
            if bits_per_pixel != SUPPORTED_DEPTHS[depth]["bpp"]:
                msg = f"Unsupported bits-per-pixel value {bits_per_pixel}"
                raise RuntimeError(msg)
            if true_colour != SUPPORTED_DEPTHS[depth]["true_colour"]:
                msg = "Unsupported true colour flag"
                raise RuntimeError(msg)
            self.depth = depth

    def _pixinfo_for(self, depth: int, server: dict[str, int]) -> dict[str, int]:
        """Return the pixel format to use, honouring a client depth preference."""
        selected = SUPPORTED_DEPTHS[self.depth or depth]
        if not self.depth or self.depth == depth:
            return server
        return {key: selected[key] for key in server}

    def _send_pixel_format(self) -> None:
        """Send the negotiated pixel format."""
        pix = self._pixinfo or {}
        self._write(
            struct.pack(
                ">BBBBBBBBHHHBBBBBB",
                0,
                0,
                0,
                0,
                self._bpp,
                self.depth,
                self._do_endian_conversion,
                self._true_colour,
                pix["red_max"],
                pix["green_max"],
                pix["blue_max"],
                pix["red_shift"],
                pix["green_shift"],
                pix["blue_shift"],
                0,
                0,
                0,
            )
        )

    def _send_encodings(self) -> None:
        """Send the encodings this client accepts."""
        encodings = [encoding for encoding in ENCODINGS if encoding["supported"]]
        if self.dell:
            encodings = [encoding for encoding in encodings if encoding["name"] != "ZRLE"]
        if not self.jpeg:
            encodings = [encoding for encoding in encodings if encoding["name"] not in {"Tight", "JPEG quality"}]
        self._write(struct.pack(">BBH", 2, 0, len(encodings)))
        for encoding in encodings:
            self._write(struct.pack(">i", encoding["num"]))

    def _server_initialization_ikvm(self) -> None:
        """Read the ikvm-specific initialization trailer."""
        current_thread, video, keyboard_mouse, kick, usb = struct.unpack(">4xIBBBB", self._read_exact(12))
        log.diag(f"IKVM specifics: {current_thread} {video} {keyboard_mouse} {kick} {usb}")
        if not keyboard_mouse:
            msg = "Can't use keyboard and mouse.  Is another ipmi vnc viewer logged in?"
            raise RuntimeError(msg)
