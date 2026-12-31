# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access, unused-method-argument, undocumented-public-class, undocumented-public-method, undocumented-public-function, undocumented-public-init, float-equality-comparison]
from __future__ import annotations

import struct

import pytest
from vnc_helpers import FakeSocket, make_vnc, server_init

import os_autoinst.backend as backend_package
from os_autoinst.console import vnc as vnc_module
from os_autoinst.console import vnc_socket as vnc_socket_module
from os_autoinst.console.vnc import VNC, VNCProtocolError, VNCSetupError, des_encrypt


def test_package_import_order_is_circular_safe():
    assert backend_package.Backend is not None


def test_vnc_defaults_and_arguments():
    defaults = VNC()
    assert defaults.hostname is None
    assert defaults.width is None
    assert defaults.check_vnc_stalls == 1
    assert defaults.screen_on == 1
    configured = VNC({"hostname": "example", "port": 5901, "jpeg": 1}, variables={"VNC_TIMEOUT_LOCAL": 1})
    assert configured.hostname == "example"
    assert configured.port == 5901
    assert configured.jpeg == 1
    assert configured.variables["VNC_TIMEOUT_LOCAL"] == 1


def test_des_encrypt_matches_the_perl_oracle():
    key = bytes(int(f"{byte:08b}"[::-1], 2) for byte in b"supersecret"[:8])
    assert des_encrypt(bytes(16), key).hex() == "80d03992b0db449580d03992b0db4495"


def test_handshake_protocol_version():
    client = make_vnc(b"RFB 003.006\n")
    client._handshake_protocol_version()
    assert client._rfb_version == "003.006"
    assert bytes(client.socket.sent) == b"RFB 003.006\n"

    client = make_vnc(b"RFB 003.106\n")
    client._handshake_protocol_version()
    assert client._rfb_version == "003.008"
    assert bytes(client.socket.sent) == b"RFB 003.008\n"

    with pytest.raises(RuntimeError, match="Malformed RFB protocol"):
        make_vnc(b"REB 003.006\n")._handshake_protocol_version()
    with pytest.raises(RuntimeError, match=r"earlier than v3\.3"):
        make_vnc(b"RFB 003.002\n")._handshake_protocol_version()


def test_handshake_security_des_and_result():
    client = make_vnc(
        struct.pack("B", 1),
        struct.pack("B", 2),
        bytes(16),
        struct.pack(">I", 0),
        password="supersecret",
    )
    client._rfb_version = "003.007"
    client._handshake_security()
    assert bytes(client.socket.sent) == struct.pack("B", 2) + bytes.fromhex("80d03992b0db449580d03992b0db4495")

    client = make_vnc(struct.pack("B", 1), struct.pack("B", 2), bytes(16), struct.pack(">I", 1), password="abc")
    client._rfb_version = "003.007"
    with pytest.raises(RuntimeError, match="login failed"):
        client._handshake_security()


def test_handshake_security_rejects_empty_types_and_unknown_type():
    client = make_vnc(struct.pack("B", 0))
    client._rfb_version = "003.007"
    with pytest.raises(RuntimeError, match="Error authenticating"):
        client._handshake_security()

    client = make_vnc(struct.pack("B", 1), struct.pack("B", 30))
    client._rfb_version = "003.007"
    client.username = "user"
    with pytest.raises(RuntimeError, match="wants security"):
        client._handshake_security()


def test_handshake_security_rfb33_and_connection_result():
    client = make_vnc(struct.pack(">I", 1))
    client._rfb_version = "003.006"
    client._handshake_security()
    assert bytes(client.socket.sent) == b""

    client = make_vnc(struct.pack(">I", 1))
    client._rfb_version = "003.006"
    client.socket.close()
    with pytest.raises(RuntimeError, match="login failed"):
        client._handshake_security()

    client = make_vnc(struct.pack("B", 1), struct.pack("B", 1), struct.pack(">I", 1))
    client._rfb_version = "003.008"
    with pytest.raises(RuntimeError, match="login failed"):
        client._handshake_security()


def test_handshake_security_ikvm():
    client = make_vnc(
        struct.pack("B", 1),
        struct.pack("B", 16),
        struct.pack(">I", 0x1000001),
        bytes(20),
        struct.pack(">I", 0),
        username="nobody",
        password="supersecret",
    )
    client._rfb_version = "003.007"
    client.ikvm = 1
    client._handshake_security()
    assert client.old_ikvm == 1
    assert bytes(client.socket.sent) == (
        struct.pack("B", 16) + struct.pack("24s", b"nobody") + struct.pack("24s", b"supersecret")
    )

    client = make_vnc(
        struct.pack("B", 1),
        struct.pack("B", 16),
        struct.pack(">I", 0),
        bytes(20),
        struct.pack(">I", 0x01000000),
        username="nobody",
        password="secret",
    )
    client._rfb_version = "003.007"
    client.ikvm = 1
    with pytest.raises(RuntimeError, match="Failed to login"):
        client._handshake_security()


def test_server_initialization_negotiates_pixel_format_and_encodings():
    client = make_vnc(server_init())
    client._server_initialization()
    assert (client.depth, client._bpp, client.width, client.height) == (32, 32, 1024, 512)
    assert client._pixinfo == {
        "red_max": 255,
        "green_max": 255,
        "blue_max": 255,
        "red_shift": 16,
        "green_shift": 8,
        "blue_shift": 0,
    }
    assert bytes(client.socket.sent).startswith(struct.pack(">BBBB", 0, 0, 0, 0))
    assert struct.pack(">BBH", 2, 0, 6) in bytes(client.socket.sent)


def test_server_initialization_honours_client_depth_and_name():
    client = make_vnc(server_init(depth=32, name=b"hello"))
    client.depth = 16
    client._server_initialization()
    assert client._pixinfo == {
        "red_max": 31,
        "green_max": 31,
        "blue_max": 31,
        "red_shift": 10,
        "green_shift": 5,
        "blue_shift": 0,
    }
    assert client.name == "hello"
    assert client.depth == 16


def test_server_initialization_dell_and_jpeg_encoding_lists():
    client = make_vnc(server_init(depth=16, bpp=16))
    client.depth = 16
    client.dell = 1
    client._server_initialization()
    sent = bytes(client.socket.sent)
    header = struct.pack(">BBH", 2, 0, 5)
    assert header in sent
    assert struct.pack(">i", 16) not in sent[sent.index(header) + len(header) :]

    client = make_vnc(server_init(depth=16, bpp=16))
    client.depth = 16
    client.jpeg = 1
    client._server_initialization()
    sent = bytes(client.socket.sent)
    header = struct.pack(">BBH", 2, 0, 8)
    assert header in sent
    encodings = sent[sent.index(header) + len(header) :]
    assert struct.pack(">i", 7) in encodings
    assert struct.pack(">i", -24) in encodings


def test_server_initialization_rejects_unsupported_formats():
    with pytest.raises(RuntimeError, match="Unsupported depth 12"):
        make_vnc(server_init(depth=12))._server_initialization()
    with pytest.raises(RuntimeError, match="Unsupported bits-per-pixel"):
        make_vnc(server_init(bpp=16))._server_initialization()
    with pytest.raises(RuntimeError, match="Unsupported true colour flag"):
        make_vnc(server_init(depth=8, bpp=8, true_colour=1))._server_initialization()


def test_server_initialization_ikvm():
    client = make_vnc(server_init(), struct.pack(">4xIBBBB", 1, 2, 3, 4, 5))
    client.ikvm = 1
    client._server_initialization()
    assert client.vncinfo is None
    assert bytes(client.socket.sent) == b""

    client = make_vnc(server_init(), struct.pack(">4xIBBBB", 1, 2, 0, 4, 5))
    client.ikvm = 1
    with pytest.raises(RuntimeError, match="Can't use keyboard and mouse"):
        client._server_initialization()


def test_login_success_and_timeouts(monkeypatch: pytest.MonkeyPatch):
    created: list[tuple[tuple[str, int], float]] = []

    def create_connection(address: tuple[str, int], *, timeout: float) -> FakeSocket:
        created.append((address, timeout))
        return FakeSocket()

    monkeypatch.setattr(vnc_socket_module.socket, "create_connection", create_connection)
    monkeypatch.setattr(vnc_module.VNC, "_handshake_protocol_version", lambda _self: None)
    monkeypatch.setattr(vnc_module.VNC, "_handshake_security", lambda _self: None)
    monkeypatch.setattr(vnc_module.VNC, "_client_initialization", lambda _self: None)
    monkeypatch.setattr(vnc_module.VNC, "_server_initialization", lambda _self: None)

    client = VNC({"hostname": "localhost", "port": 5901}, variables={"VNC_TIMEOUT_LOCAL": 5})
    client.login()
    assert created[0] == (("localhost", 5901), 5.0)
    assert client.socket.timeout == 5.0
    assert client.socket.sockopts

    client = VNC({"hostname": "remote", "port": 5902}, variables={"VNC_TIMEOUT_REMOTE": 7})
    client.login()
    assert created[1] == (("remote", 5902), 7.0)

    client = VNC({"hostname": "localhost"}, variables={"VNC_TIMEOUT_LOCAL": 1})
    client.login(connect_timeout=1, timeout=2)
    assert created[2] == (("localhost", 5900), 2.0)


def test_login_retries_warns_and_times_out(monkeypatch: pytest.MonkeyPatch):
    attempts = 0

    def eventually_connect(_address: tuple[str, int], *, timeout: float) -> FakeSocket:
        nonlocal attempts
        attempts += 1
        if attempts < 4:
            raise OSError("refused")
        return FakeSocket()

    monkeypatch.setattr(vnc_socket_module.socket, "create_connection", eventually_connect)
    for name in (
        "_handshake_protocol_version",
        "_handshake_security",
        "_client_initialization",
        "_server_initialization",
    ):
        monkeypatch.setattr(vnc_module.VNC, name, lambda _self: None)
    VNC({"hostname": "localhost"}, variables={"VNC_CONNECT_SLEEP": 0}).login(connect_timeout=100)
    assert attempts == 4

    monkeypatch.setattr(
        vnc_socket_module.socket, "create_connection", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("down"))
    )
    with pytest.raises(VNCSetupError, match="Error connecting"):
        VNC({"hostname": "localhost"}).login(connect_timeout=0)


def test_login_settimeout_warning_and_handshake_failure(monkeypatch: pytest.MonkeyPatch):
    sock = FakeSocket()

    def failing_timeout(_timeout: float) -> None:
        raise OSError("timeout unsupported")

    sock.settimeout = failing_timeout  # type: ignore[method-assign]
    monkeypatch.setattr(vnc_socket_module.socket, "create_connection", lambda *_args, **_kwargs: sock)
    for name in (
        "_handshake_protocol_version",
        "_handshake_security",
        "_client_initialization",
        "_server_initialization",
    ):
        monkeypatch.setattr(vnc_module.VNC, name, lambda _self: None)
    VNC({"hostname": "localhost"}).login()

    sock = FakeSocket()
    monkeypatch.setattr(vnc_socket_module.socket, "create_connection", lambda *_args, **_kwargs: sock)
    monkeypatch.setattr(
        vnc_module.VNC, "_handshake_protocol_version", lambda _self: (_ for _ in ()).throw(RuntimeError("bad"))
    )
    client = VNC({"hostname": "localhost"})
    with pytest.raises(RuntimeError, match="bad"):
        client.login()
    assert client.socket is None


def test_read_exact_reports_short_reads():
    client = make_vnc(b"a", b"")
    with pytest.raises(VNCProtocolError, match="unexpected end of data"):
        client._read_exact(2)


def test_client_initialization_shares_only_without_ikvm():
    client = make_vnc()
    client._client_initialization()
    client.ikvm = 1
    client._client_initialization()
    assert bytes(client.socket.sent) == struct.pack("B", 1) + struct.pack("B", 0)


def test_handshake_security_rfb33_des_without_type_byte():
    client = make_vnc(struct.pack(">I", 2), bytes(16), struct.pack(">I", 0), password="abc")
    client._rfb_version = "003.006"
    client._handshake_security()
    assert bytes(client.socket.sent) == des_encrypt(
        bytes(16), bytes(int(f"{byte:08b}"[::-1], 2) for byte in b"abc" + b"\0" * 5)
    )


def test_handshake_security_des_without_password_fails_fast():
    client = make_vnc(struct.pack("B", 1), struct.pack("B", 2))
    client._rfb_version = "003.007"
    with pytest.raises(RuntimeError, match="requires a password"):
        client._handshake_security()


def test_handshake_security_ikvm_needs_an_open_socket():
    client = make_vnc(
        struct.pack("B", 1),
        struct.pack("B", 16),
        struct.pack(">I", 0),
        bytes(20),
        struct.pack(">I", 0),
        username="nobody",
        password="secret",
    )
    client._rfb_version = "003.007"
    client.ikvm = 1
    client.socket.close()
    with pytest.raises(RuntimeError, match="login failed"):
        client._handshake_security()


def test_vnc_helper_constructor_is_registry_compatible():
    client = VNC("vnc", {"hostname": "helper"}, backend=object())
    assert client.hostname == "helper"
