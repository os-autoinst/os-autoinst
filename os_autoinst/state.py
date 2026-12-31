# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Component state serialisation with bmwqemu::serialize_state parity."""

import json
from pathlib import Path

from os_autoinst import log

STATUS_FILE = "autoinst-status.json"
BASE_STATE_FILE = "base_state.json"
ERR_REMOTE_TERMINATED = "myjsonrpc: remote end terminated"


def serialize_state(
    component: str,
    msg: str | None = None,
    *,
    error: bool = False,
    path: Path | str = STATUS_FILE,
) -> None:
    """Write one status record and its legacy base_state.json counterpart.

    The legacy Perl writer consumed ``error`` as a log flag, so the base state
    record carries only the fields openQA reads back: component and message.
    """
    if msg is not None and error:
        log.fctwarn(msg)
    if msg is not None and ERR_REMOTE_TERMINATED in msg:
        return
    record: dict[str, object] = {"component": component}
    if msg is not None:
        record["msg"] = msg
    if error:
        record["error"] = True
    _write_once(Path(path), record)
    base_state = {key: value for key, value in record.items() if key != "error"}
    _write_once(Path(path).with_name(BASE_STATE_FILE), base_state)


def _write_once(target: Path, record: dict[str, object]) -> None:
    """Write the record unless that file already holds the first failure."""
    if target.exists():
        return
    target.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
