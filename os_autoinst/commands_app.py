# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Client registry and isotovideo bridge of the command server."""

from __future__ import annotations

import json
import select
import threading
from pathlib import Path
from typing import IO, TYPE_CHECKING

from os_autoinst import ipc
from os_autoinst.commands_protocol import (
    COMMAND_ID_FIELD,
    DEFAULT_RESPONSE_TIMEOUT,
    STOP_PROCESSING,
    WATCH_INTERVAL,
    WS_CLOSE,
    WS_PING,
    WS_PONG,
    WS_TEXT,
    WebSocketClient,
    emit,
    max_message_size,
    read_ws_frame,
)

if TYPE_CHECKING:
    import socket


def _deliver(client: WebSocketClient, message: dict[str, object]) -> bool:
    """Send one broadcast message, returning False when the client is gone."""
    try:
        client.send_json(message)
    except OSError:
        return False
    return True


class CommandApp:
    """Route state: variables, the isotovideo pipe, clients and pending replies."""

    def __init__(
        self,
        root: Path | str,
        isotovideo: int | socket.socket | None,
        vars_dict: dict[str, object] | None = None,
    ) -> None:
        """Initialise the application state."""
        self.root = Path(root)
        self.vars: dict[str, object] = dict(vars_dict or {})
        self.isotovideo = isotovideo
        self.jobtoken = str(self.vars.get("JOBTOKEN", ""))
        self.max_message_size = max_message_size(self.vars)
        self.clients: dict[str, WebSocketClient] = {}
        self.pending: dict[str, tuple[threading.Event, list[dict[str, object]]]] = {}
        self.lock = threading.Lock()
        self.client_counter = 0

    def register_client(self, client: WebSocketClient) -> str:
        """Register a client and return its id."""
        self.client_counter += 1
        client_id = f"client-{self.client_counter}"
        with self.lock:
            self.clients[client_id] = client
        return client_id

    def unregister_client(self, client_id: str) -> None:
        """Forget a disconnected client."""
        with self.lock:
            self.clients.pop(client_id, None)

    def broadcast(self, message: dict[str, object]) -> None:
        """Send a message to every connected client, dropping broken ones."""
        with self.lock:
            clients = list(self.clients.items())
        stale = [client_id for client_id, client in clients if not _deliver(client, message)]
        for client_id in stale:
            self.unregister_client(client_id)

    def send_command(
        self, message: dict[str, object], timeout: float = DEFAULT_RESPONSE_TIMEOUT
    ) -> dict[str, object] | None:
        """Send one command to isotovideo and wait for the matching response."""
        if self.isotovideo is None:
            return None
        token = ipc.send_json(self.isotovideo, message)
        event = threading.Event()
        box: list[dict[str, object]] = []
        with self.lock:
            self.pending[token] = (event, box)
        if not event.wait(timeout):
            with self.lock:
                self.pending.pop(token)
            return None
        with self.lock:
            self.pending.pop(token)
        return box[0]

    def handle_isotovideo_message(self, message: dict[str, object]) -> None:
        """Broadcast one isotovideo message and fulfil a waiting command."""
        if message.get(STOP_PROCESSING):
            emit("debug", "cmdsrv: stop processing isotovideo commands")
            self.isotovideo = None
        token = message.get(COMMAND_ID_FIELD)
        if isinstance(token, str):
            with self.lock:
                entry = self.pending.get(token)
                if entry is not None:
                    entry[1].append(message)
                    entry[0].set()
        forwarded = dict(message)
        forwarded.pop(COMMAND_ID_FIELD, None)
        emit("debug", f"cmdsrv: broadcasting message from os-autoinst to all ws clients: {json.dumps(forwarded)}")
        self.broadcast(forwarded)

    def on_ws_message(self, payload: bytes) -> None:
        """Forward one WebSocket client message to isotovideo."""
        if self.isotovideo is None:
            emit("debug", "cmdsrv: not passing command from client to isotovideo; connection stopped")
            return
        try:
            decoded = json.loads(payload)
        except json.JSONDecodeError as err:
            emit("warn", f"cmdsrv: failed to decode message: {err}")
            return
        if not isinstance(decoded, dict):
            emit("warn", "cmdsrv: message from ws client is not a JSON object")
            return
        emit("debug", f"cmdsrv: passing command from client to isotovideo: {decoded}")
        ipc.send_json(self.isotovideo, decoded)


def serve_websocket(app: CommandApp, stream_in: IO[bytes], stream_out: IO[bytes]) -> None:
    """Serve one WebSocket connection until the client disconnects."""
    client = WebSocketClient(stream_out)
    client_id = app.register_client(client)
    emit("debug", f"cmdsrv: client connected: {client_id}")
    try:
        while True:
            frame = read_ws_frame(stream_in)
            if frame is None:
                break
            opcode, payload = frame
            if opcode == WS_CLOSE:
                break
            if opcode == WS_PING:
                client.send_frame(WS_PONG, payload)
                continue
            if opcode != WS_TEXT:
                continue
            app.on_ws_message(payload)
    finally:
        app.unregister_client(client_id)
        emit("debug", f"cmdsrv: client disconnected: {client_id}")


def watch_isotovideo(app: CommandApp, isotovideo: int | socket.socket, stop_event: threading.Event) -> None:
    """Broadcast isotovideo messages until the pipe closes or the server stops."""
    while not stop_event.is_set():
        try:
            readable, _, _ = select.select([isotovideo], [], [], WATCH_INTERVAL)
            if not readable:
                continue
            messages = ipc.read_json(isotovideo, multi=True)
        except OSError:
            stop_event.set()
            return
        if not messages:
            stop_event.set()
            return
        for message in messages:
            if isinstance(message, dict):
                app.handle_isotovideo_message(message)
