# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""HTTP routes and request handler of the command server."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import parse_qs, unquote

from os_autoinst import vars as runtime_vars
from os_autoinst.commands_app import serve_websocket
from os_autoinst.commands_protocol import (
    MSG_BROADCAST_INVALID,
    MSG_MISSING_UPLOAD,
    MSG_TOO_LARGE,
    NOT_FOUND,
    STATUS_BROADCAST_DONE,
    STATUS_BROADCAST_FAILED,
    UNAVAILABLE,
    WATCH_INTERVAL,
    Request,
    Response,
    emit,
    exceeds_limit,
    hashed_string,
    is_allowed_path,
    json_response,
    parse_multipart,
    serve_file,
    serve_path,
    text_response,
    websocket_accept_for,
)

if TYPE_CHECKING:
    from os_autoinst.commands_app import CommandApp


def _data_route(app: CommandApp, relpath: str | None) -> Response:
    if relpath is not None and not is_allowed_path(relpath):
        return NOT_FOUND
    base = Path(app.root, str(app.vars.get("CASEDIR", "")), "data")
    if relpath is not None:
        base /= relpath
    emit("info", f"Test data requested: {base}")
    return serve_path(base)


def _asset_route(app: CommandApp, assettype: str, assetname: str, relpath: str | None) -> Response:
    if not (is_allowed_path(assettype) and is_allowed_path(assetname)):
        return NOT_FOUND
    if relpath is not None and not is_allowed_path(relpath):
        return NOT_FOUND
    path = Path(app.root, assetname)
    if not path.is_file():
        path = Path(app.root, str(app.vars.get("ASSETDIR", ".")), assettype, assetname)
    if relpath is not None:
        path /= relpath
    emit("info", f"Asset requested: {path}")
    return serve_file(path)


def _temp_file_route(app: CommandApp, relpath: str) -> Response:
    return serve_file(app.root / hashed_string(relpath))


def _current_script_route(app: CommandApp) -> Response:
    return serve_file(app.root / "current_script")


def _vars_route(app: CommandApp) -> Response:
    runtime_vars.load_vars(app.root / "vars.json")
    return json_response({"vars": runtime_vars.to_dict()})


def _upload_route(app: CommandApp, kind: str, filename: str, request: Request) -> Response:
    if exceeds_limit(len(request.body), app.max_message_size):
        return text_response(MSG_TOO_LARGE, 400)
    fields, files = parse_multipart(request.content_type, request.body)
    upload = files.get("upload")
    if upload is None:
        return text_response(MSG_MISSING_UPLOAD, 400)
    default_target = "ulogs" if kind == "uploadlog" else "assets_private"
    target = app.root / (fields.get("target") or default_target)
    if not target.is_dir():
        try:
            target.mkdir()
        except OSError as err:
            return text_response(f"Unable to create directory for upload: {err}", 500)
    name = Path(fields.get("upname") or filename).name
    (target / name).write_bytes(upload)
    return text_response(f"OK: {name}\n")


def _broadcast_route(app: CommandApp, body: bytes) -> Response:
    try:
        message = json.loads(body) if body else None
    except json.JSONDecodeError:
        message = None
    if not message:
        return json_response({"error": MSG_BROADCAST_INVALID, "status": STATUS_BROADCAST_FAILED}, 400)
    emit("debug", f"cmdsrv: broadcasting message from API call to all ws clients: {message}")
    app.broadcast(message)
    return json_response({"status": STATUS_BROADCAST_DONE})


def _isotovideo_get(app: CommandApp, command: str, query: dict[str, str]) -> Response:
    if command != "version":
        return NOT_FOUND
    response = app.send_command({"cmd": command, "params": query})
    if response is None:
        return UNAVAILABLE
    return json_response(response)


RouteHandler = Callable[["CommandApp", "re.Match[str]", "Request"], Response]

_GET_ROUTES: tuple[tuple[str, RouteHandler], ...] = (
    (r"/data", lambda app, _match, _request: _data_route(app, None)),
    (r"/data/(?P<relpath>.+)", lambda app, match, _request: _data_route(app, match["relpath"])),
    (r"/current_script", lambda app, _match, _request: _current_script_route(app)),
    (r"/files/(?P<relpath>.+)", lambda app, match, _request: _temp_file_route(app, match["relpath"])),
    (
        r"/assets/(?P<assettype>[^/]+)/(?P<assetname>[^/]+)",
        lambda app, match, _request: _asset_route(app, match["assettype"], match["assetname"], None),
    ),
    (
        r"/assets/(?P<assettype>[^/]+)/(?P<assetname>[^/]+)/(?P<relpath>.+)",
        lambda app, match, _request: _asset_route(app, match["assettype"], match["assetname"], match["relpath"]),
    ),
    (r"/vars", lambda app, _match, _request: _vars_route(app)),
    (
        r"/isotovideo/(?P<command>[^/]+)",
        lambda app, match, request: _isotovideo_get(app, match["command"], request.query),
    ),
)

_POST_ROUTES: tuple[tuple[str, RouteHandler], ...] = (
    (
        r"/uploadlog/(?P<filename>[^/]+)",
        lambda app, match, request: _upload_route(app, "uploadlog", match["filename"], request),
    ),
    (
        r"/upload_asset/(?P<filename>[^/]+)",
        lambda app, match, request: _upload_route(app, "upload_asset", match["filename"], request),
    ),
    (r"/broadcast", lambda app, _match, request: _broadcast_route(app, request.body)),
    (r"/isotovideo/(?P<command>[^/]+)", lambda _app, _match, _request: NOT_FOUND),
)


def dispatch(app: CommandApp, request: Request) -> Response:
    """Route one request to its handler."""
    path = unquote(request.path)
    prefix = f"/{app.jobtoken}"
    if app.jobtoken and app.jobtoken != "None":
        if not path.startswith(prefix + "/"):
            return NOT_FOUND
        route = path[len(prefix) :]
    else:
        route = path
    routes = _GET_ROUTES if request.method == "GET" else _POST_ROUTES
    for pattern, handler in routes:
        match = re.fullmatch(pattern, route)
        if match:
            return handler(app, match, request)
    return NOT_FOUND


def parse_query(query: str) -> dict[str, str]:
    """Return the last value of every query parameter like Mojo::Parameters."""
    return {key: values[-1] for key, values in parse_qs(query).items()}


class CommandServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying the application state."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], app: CommandApp) -> None:
        """Bind the server and attach the application."""
        self.app = app
        self.timeout = WATCH_INTERVAL
        super().__init__(address, CommandHandler)


class CommandHandler(BaseHTTPRequestHandler):
    """Request handler for the plain HTTP routes and the WebSocket route."""

    protocol_version = "HTTP/1.1"
    server: ClassVar[CommandServer]

    @staticmethod
    def log_message(format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing]
        """Log access records through the ported logger."""
        emit("debug", f"cmdsrv: {format % args}")

    def do_GET(self) -> None:
        """Serve a GET request."""
        self._dispatch("GET")

    def do_POST(self) -> None:
        """Serve a POST request."""
        self._dispatch("POST")

    def _read_body(self) -> bytes:
        header = self.headers.get("Content-Length")
        if header is None:
            return b""
        return self.rfile.read(int(header))

    def _respond(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        self.wfile.write(response.body)

    def _dispatch(self, method: str) -> None:
        app = self.server.app
        path, _, query = self.path.partition("?")
        if path == f"/{app.jobtoken}/ws" or (not app.jobtoken and path == "/ws"):
            self._serve_websocket(app)
            return
        body = self._read_body()
        request = Request(method, path, parse_query(query), self.headers.get("Content-Type", ""), body)
        self._respond(dispatch(app, request))

    def _serve_websocket(self, app: CommandApp) -> None:
        accept = websocket_accept_for(self.headers)
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        serve_websocket(app, self.rfile, self.wfile)
        self.close_connection = True
