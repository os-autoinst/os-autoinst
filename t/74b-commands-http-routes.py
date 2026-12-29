# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import io
import json
from pathlib import Path

from os_autoinst import commands as cs
from os_autoinst import vars as runtime_vars
from os_autoinst.commands_protocol import MSG_TOO_LARGE, WebSocketClient


class _RecordingClient:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def send_json(self, message: dict[str, object]) -> None:
        self.messages.append(message)


def test_websocket_client_sends_json_text_frame() -> None:
    stream = io.BytesIO()
    client = WebSocketClient(stream)
    client.send_json({"message": "test"})
    assert cs.read_ws_frame(io.BytesIO(stream.getvalue())) == (cs.WS_TEXT, b'{"message": "test"}')


def test_http_routes_serve_data_assets_files_and_vars(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo", "CASEDIR": "case", "ASSETDIR": "assets"})
    data_dir = tmp_path / "case" / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "file.txt").write_text("data", encoding="utf-8")
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/data/file.txt", {}, "", b"")).body == b"data"
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/data", {}, "", b"")).content_type == "application/x-cpio"
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/data/../secret", {}, "", b"")).status == 404

    (tmp_path / cs.hashed_string("temp.txt")).write_text("temp", encoding="utf-8")
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/files/temp.txt", {}, "", b"")).body == b"temp"
    (tmp_path / "current_script").write_bytes(b"#!/bin/sh\n")
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/current_script", {}, "", b"")).body == b"#!/bin/sh\n"

    (tmp_path / "vars.json").write_text('{"VALUE": 1}', encoding="utf-8")
    response = cs.dispatch(app, cs.Request("GET", "/Hallo/vars", {}, "", b""))
    assert response.status == 200
    assert json.loads(response.body)["vars"]["VALUE"] == 1
    runtime_vars.clear_vars()

    (tmp_path / "root-asset").write_bytes(b"root")
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/assets/iso/root-asset", {}, "", b"")).body == b"root"
    asset_dir = tmp_path / "assets" / "iso"
    asset_dir.mkdir(parents=True)
    (asset_dir / "image.iso").write_bytes(b"image")
    relpath_dir = asset_dir / "disk"
    relpath_dir.mkdir()
    (relpath_dir / "extra.txt").write_bytes(b"extra")
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/assets/iso/image.iso", {}, "", b"")).body == b"image"
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/assets/iso/disk/extra.txt", {}, "", b"")).body == b"extra"
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/assets/../root-asset", {}, "", b"")).status == 404
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/assets/iso/disk/../secret", {}, "", b"")).status == 404


def multipart_upload(fields: dict[str, str], content: bytes, content_type: str = "text/plain") -> tuple[bytes, str]:
    boundary = "testboundary"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.extend([
        f'--{boundary}\r\nContent-Disposition: form-data; name="upload"; filename="upload.bin"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode()
        + content
        + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def test_upload_routes_create_files_and_report_errors(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo", "UPLOAD_MAX_MESSAGE_SIZE_GB": 1})
    body, content_type = multipart_upload({}, b"asset-data")
    app.max_message_size = 1
    response = cs.dispatch(app, cs.Request("POST", "/Hallo/upload_asset/custom.bin", {}, content_type, body))
    assert response == cs.text_response(MSG_TOO_LARGE, 400)
    app.max_message_size = None

    response = cs.dispatch(app, cs.Request("POST", "/Hallo/upload_asset/custom.bin", {}, content_type, body))
    assert response.status == 200
    assert (tmp_path / "assets_private" / "custom.bin").read_bytes() == b"asset-data"

    custom = tmp_path / "custom_logs"
    custom.mkdir()
    body, content_type = multipart_upload({"target": "custom_logs", "upname": "renamed.log"}, b"log-data")
    response = cs.dispatch(app, cs.Request("POST", "/Hallo/uploadlog/orig.log", {}, content_type, body))
    assert response.status == 200
    assert (custom / "renamed.log").read_bytes() == b"log-data"

    (tmp_path / "ulogs").write_text("blocker", encoding="utf-8")
    body, content_type = multipart_upload({}, b"log-data")
    response = cs.dispatch(app, cs.Request("POST", "/Hallo/uploadlog/orig.log", {}, content_type, body))
    assert response.status == 500
    assert response.body.startswith(b"Unable to create directory for upload:")


def test_broadcast_route_accepts_and_rejects_payloads(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo"})
    client = _RecordingClient()
    app.register_client(client)
    response = cs.dispatch(
        app,
        cs.Request("POST", "/Hallo/broadcast", {}, "application/json", json.dumps({"hello": "world"}).encode()),
    )
    assert response.status == 200
    assert client.messages == [{"hello": "world"}]
    for payload in (b"", b"not json", b"null"):
        response = cs.dispatch(app, cs.Request("POST", "/Hallo/broadcast", {}, "application/json", payload))
        assert response.status == 400


def test_isotovideo_get_rejects_unknown_command_and_returns_response(tmp_path: Path, monkeypatch) -> None:
    app = cs.CommandApp(tmp_path, None, {"JOBTOKEN": "Hallo"})
    assert cs.dispatch(app, cs.Request("GET", "/Hallo/isotovideo/status", {}, "", b"")).status == 404
    monkeypatch.setattr(app, "send_command", lambda message: {"command": message["cmd"], "params": message["params"]})
    response = cs.dispatch(app, cs.Request("GET", "/Hallo/isotovideo/version", {"x": "1"}, "", b""))
    assert response.status == 200
    assert json.loads(response.body) == {"command": "version", "params": {"x": "1"}}


def test_dispatch_without_jobtoken_runs_route(tmp_path: Path) -> None:
    app = cs.CommandApp(tmp_path, None, {})
    (tmp_path / "vars.json").write_text('{"VALUE": 2}', encoding="utf-8")
    response = cs.dispatch(app, cs.Request("GET", "/vars", {}, "", b""))
    assert response.status == 200
    assert json.loads(response.body)["vars"]["VALUE"] == 2
    runtime_vars.clear_vars()
