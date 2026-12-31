# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import json
from pathlib import Path

import pytest

from os_autoinst import vars
from os_autoinst.isotovideo import command_handler

FIXTURE = Path(__file__).parent / "data" / "isotovideo" / "command-transcript"
ANSWER = 2
CMD_SRV = 0
BACKEND = 1


class FakeBackend:
    def send_json(self, command: dict[str, object]) -> object:
        del command
        return {"tags": ["tag1", "tag2"]}

    def read_serial(self, position: int | None) -> tuple[str, int]:
        return "", int(position or 0)


def test_replay_perl_command_transcript(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    sent: dict[int, dict[str, object]] = {}

    def record(fd: int, message: dict[str, object]) -> str:
        sent[fd] = dict(message)
        return "token"

    monkeypatch.setattr(command_handler.ipc, "send_json", record)
    command_handler.set_backend(FakeBackend())
    vars.set_var("TEST_GIT_HASH", "c0ffee")
    vars.set_var("NEEDLES_GIT_HASH", "beef")
    handler = command_handler.CommandHandler(cmd_srv_fd=CMD_SRV, backend_fd=BACKEND, test_fd=ANSWER)
    records = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line]
    assert records
    for record_number, recorded in enumerate(records):
        sent.clear()
        handler.process_command(ANSWER, recorded["command"])
        assert sent.get(ANSWER) == recorded["reply"], f"reply differs at record {record_number}"
        assert sent.get(CMD_SRV) == recorded["cmd_srv"], f"command server message differs at record {record_number}"
