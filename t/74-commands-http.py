# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""HTTP route parity between the legacy and the Python command server."""

import io
import json
import socket
import struct
import threading
from pathlib import Path

import pytest
from migration_commands_parity import HTTP_CASES, UNSET, parse_cpio, run_http_cases
from migration_commands_servers import InProcessServer, LegacyServer, make_workdir

from os_autoinst import commands as cs
from os_autoinst import ipc


@pytest.fixture
def parity_servers(tmp_path: Path):
    legacy_dir = make_workdir(tmp_path / "legacy")
    python_dir = make_workdir(tmp_path / "python")
    legacy = LegacyServer(legacy_dir)
    python_server = InProcessServer(python_dir)
    try:
        yield legacy, python_server, legacy_dir, python_dir
    finally:
        python_server.stop()
        legacy.stop()


def test_route_table_matches_both_implementations(parity_servers) -> None:
    legacy, python_server, legacy_dir, python_dir = parity_servers
    legacy_results = run_http_cases(legacy.port, legacy_dir)
    python_results = run_http_cases(python_server.port, python_dir)

    assert len(legacy_results) == len(HTTP_CASES)
    assert len(python_results) == len(HTTP_CASES)
    for case, legacy_result, python_result in zip(HTTP_CASES, legacy_results, python_results, strict=True):
        assert legacy_result.status == case.status, case.name
        assert python_result.status == case.status, case.name
        if case.expect_type is not None:
            assert legacy_result.content_type == case.expect_type, case.name
            assert python_result.content_type == case.expect_type, case.name
        if case.expect_body is not UNSET:
            assert legacy_result.body == case.expect_body, case.name
            assert python_result.body == case.expect_body, case.name
        assert python_result == legacy_result, case.name

    assert (python_dir / "assets_private" / "private-asset").read_bytes() == b"private-content"
    assert (python_dir / "assets_public" / "public-asset").read_bytes() == b"public-content"
    assert (python_dir / "ulogs" / "renamed").read_bytes() == b"log-content"


def test_content_type_for() -> None:
    assert cs.content_type_for(Path("a.xml")) == "application/xml"
    assert cs.content_type_for(Path("a.oga")) == "audio/ogg"
    assert cs.content_type_for(Path("a.txt")) == "text/plain;charset=UTF-8"
    assert cs.content_type_for(Path("a.iso")) == "application/x-iso9660-image"
    assert cs.content_type_for(Path("current_script")) == "application/octet-stream"


def test_is_allowed_path() -> None:
    assert cs.is_allowed_path("mod1/test1.txt")
    assert cs.is_allowed_path("x../y")
    assert not cs.is_allowed_path("..")
    assert not cs.is_allowed_path("mod1/../../etc/passwd")
    assert not cs.is_allowed_path(None)


def test_hashed_string_matches_testapi() -> None:
    assert cs.hashed_string("some-temp") == "aAaYa"
    assert cs.hashed_string("some-temp", 3) == "aAa"


def test_developer_mode_versions() -> None:
    assert cs.INTERFACE_VERSION == 60
    assert cs.DEVELOPER_MODE_MAJOR_VERSION == 1
    assert cs.DEVELOPER_MODE_MINOR_VERSION == 1
    assert cs.developer_mode_versions() == {"devel_mode_major_version": 1, "devel_mode_minor_version": 1}


def test_cpio_entry_padding(tmp_path: Path) -> None:
    for name in ("a", "data/ab", "data/abcd"):
        path = tmp_path / "file"
        path.write_bytes(b"xy")
        entry = cs.make_cpio_entry(name, path.stat())
        assert len(entry) % 4 == 0
        assert name.encode() in entry
    zero = tmp_path / "zero"
    zero.write_bytes(b"")
    assert cs.make_cpio_entry("a", zero.stat()).endswith(b"a\0")


def test_cpio_archive_roundtrip(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "three.txt").write_bytes(b"123")
    (tmp_path / "one.txt").write_bytes(b"1")
    (tmp_path / "four.bin").write_bytes(b"1234")
    assert parse_cpio(cs.build_cpio(tmp_path)) == {
        "data/four.bin": b"1234",
        "data/one.txt": b"1",
        "data/sub/three.txt": b"123",
    }


def test_serve_path_and_file(tmp_path: Path) -> None:
    assert cs.serve_path(tmp_path / "missing").status == 404
    assert cs.serve_file(tmp_path).status == 404


def test_parse_multipart_variants() -> None:
    assert cs.parse_multipart("text/plain", b"body") == ({}, {})
    body = (
        b'--b\r\nContent-Disposition: form-data; name="field"\r\n\r\nvalue\r\n'
        b"--b\r\nContent-Type: text/plain\r\n\r\nanonymous\r\n"
        b'--b\r\nContent-Disposition: form-data; name="upload"; filename="f"\r\n\r\ncontent\r\n'
        b"--b--\r\n"
    )
    fields, files = cs.parse_multipart("multipart/form-data; boundary=b", body)
    assert fields == {"field": "value"}
    assert files == {"upload": b"content"}


def test_exceeds_limit_and_max_message_size() -> None:
    assert cs.exceeds_limit(10, None) is False
    assert cs.exceeds_limit(10, 5) is True
    assert cs.exceeds_limit(5, 5) is False
    assert cs.max_message_size({}) is None
    assert cs.max_message_size({"UPLOAD_MAX_MESSAGE_SIZE_GB": 0}) is None
    assert cs.max_message_size({"UPLOAD_MAX_MESSAGE_SIZE_GB": 1}) == 1024**3


class _FakeClient:
    def __init__(self, *, broken: bool = False) -> None:
        self.broken = broken
        self.messages: list[dict[str, object]] = []

    def send_json(self, message: dict[str, object]) -> None:
        if self.broken:
            raise OSError("connection reset")
        self.messages.append(message)


def test_client_ids_and_broadcast_drops_broken_clients(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    first = _FakeClient()
    second = _FakeClient(broken=True)
    first_id = app.register_client(first)
    second_id = app.register_client(second)
    assert first_id != second_id
    app.broadcast({"hello": "world"})
    assert first.messages == [{"hello": "world"}]
    assert list(app.clients) == [first_id]
    app.unregister_client(first_id)
    app.unregister_client("absent")
    assert app.clients == {}


def test_send_command_without_isotovideo(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    assert app.send_command({"cmd": "status"}) is None


def test_send_command_times_out(tmp_path: Path) -> None:
    local, peer = socket.socketpair()
    try:
        app = cs.CommandApp(tmp_path, local)
        assert app.send_command({"cmd": "status"}, timeout=0.05) is None
        assert app.pending == {}
    finally:
        local.close()
        peer.close()


def test_isotovideo_message_handling(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    client = _FakeClient()
    app.register_client(client)
    event = threading.Event()
    box: list[dict[str, object]] = []
    app.pending["tok"] = (event, box)
    message = {"json_cmd_token": "tok", "answer": 1}
    app.handle_isotovideo_message(message)
    assert event.is_set()
    assert box == [message]
    assert client.messages == [{"answer": 1}]

    app.handle_isotovideo_message({"json_cmd_token": 5, "answer": 2})
    assert client.messages[-1] == {"answer": 2}

    app.handle_isotovideo_message({"stop_processing_isotovideo_commands": 1})
    assert app.isotovideo is None
    assert client.messages[-1] == {"stop_processing_isotovideo_commands": 1}


def test_on_ws_message_paths(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None)
    app.on_ws_message(b'{"cmd": "status"}')
    local, peer = socket.socketpair()
    try:
        app.isotovideo = local
        app.on_ws_message(b"not json")
        app.on_ws_message(b'"a string"')
        app.on_ws_message(json.dumps({"cmd": "status"}).encode())
        forwarded = ipc.read_json(peer)
        assert forwarded is not None
        assert forwarded.get("cmd") == "status"
        assert "json_cmd_token" in forwarded
    finally:
        local.close()
        peer.close()


def test_upload_route_without_boundary(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo", "UPLOAD_MAX_MESSAGE_SIZE_GB": 1})
    request = cs.Request("POST", "/Hallo/upload_asset/x", {}, "text/plain", b"no multipart")
    assert cs.dispatch(app, request).body == b"Upload file content missing"


def test_dispatch_rejects_unknown_paths(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo"})
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/nope", {}, "", b"")).status == 404
    assert cs.dispatch(app, cs.Request("DELETE", "/Hallo/vars", {}, "", b"")).status == 404
    assert cs.dispatch(app, cs.Request("GET", "/Hallo", {}, "", b"")).status == 404
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/vars?x=1", {}, "", b"")).status == 404


def test_isotovideo_get_without_connection(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo"})
    response = cs.dispatch(app, cs.Request("GET", "/Hallo/isotovideo/version", {}, "", b""))
    assert response == cs.UNAVAILABLE


def test_serve_file_content(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("data", encoding="utf-8")
    response = cs.serve_file(target)
    assert (response.status, response.body, response.content_type) == (200, b"data", "text/plain;charset=UTF-8")


def test_response_helpers() -> None:
    assert cs.text_response("hi", 418).status == 418
    assert cs.json_response({"a": 1}).content_type == "application/json;charset=UTF-8"
    assert cs.NOT_FOUND.status == 404
    assert cs.UNAVAILABLE.status == 502


def test_read_ws_frame_errors() -> None:
    assert cs.read_ws_frame(io.BytesIO(b"")) is None
    assert cs.read_ws_frame(io.BytesIO(b"\x81\x85mask")) is None
    frame = cs.encode_ws_frame(cs.WS_TEXT, b"hello")
    payload = bytes(byte ^ b"abcd"[index % 4] for index, byte in enumerate(b"hello"))
    assert cs.read_ws_frame(io.BytesIO(b"\x81\x85abcd" + payload)) == (cs.WS_TEXT, b"hello")
    assert cs.read_ws_frame(io.BytesIO(frame)) == (cs.WS_TEXT, b"hello")
    medium = cs.encode_ws_frame(cs.WS_TEXT, b"x" * 200)
    assert cs.read_ws_frame(io.BytesIO(medium)) == (cs.WS_TEXT, b"x" * 200)
    large = cs.encode_ws_frame(cs.WS_TEXT, b"y" * 70000)
    assert cs.read_ws_frame(io.BytesIO(large)) == (cs.WS_TEXT, b"y" * 70000)
    assert struct.unpack(">H", medium[2:4])[0] == 200
