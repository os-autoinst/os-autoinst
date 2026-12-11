# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""The isotovideo bridge broadcasts without logging every message."""

from pathlib import Path

import pytest

from os_autoinst import commands as cs
from os_autoinst import log


class _Client:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    def send_json(self, message: dict[str, object]) -> None:
        self.messages.append(message)


def test_isotovideo_message_does_not_log_a_broadcast(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_path = tmp_path / "autoinst-log.txt"
    monkeypatch.setattr(log.logger, "path", log_path)
    app = cs.CommandApp(tmp_path, None)
    client = _Client()
    app.register_client(client)
    app.handle_isotovideo_message({"answer": 1})
    app.handle_isotovideo_message({"stop_processing_isotovideo_commands": 1})
    assert client.messages == [{"answer": 1}, {"stop_processing_isotovideo_commands": 1}]
    logged = log_path.read_text(encoding="utf-8")
    assert "cmdsrv: stop processing isotovideo commands" in logged
    assert "broadcasting message" not in logged
