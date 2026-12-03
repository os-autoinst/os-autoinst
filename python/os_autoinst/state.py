# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Component state serialisation with bmwqemu::serialize_state parity."""

import json
from pathlib import Path

from os_autoinst import log

STATUS_FILE = "autoinst-status.json"
ERR_REMOTE_TERMINATED = "myjsonrpc: remote end terminated"


def serialize_state(
    component: str,
    msg: str | None = None,
    *,
    error: bool = False,
    path: Path | str = STATUS_FILE,
) -> None:
    """Write one status record unless the status file already exists."""
    if msg is not None and error:
        log.fctwarn(msg)
    if msg is not None and ERR_REMOTE_TERMINATED in msg:
        return
    target = Path(path)
    if target.exists():
        return
    record: dict[str, object] = {"component": component}
    if msg is not None:
        record["msg"] = msg
    if error:
        record["error"] = True
    target.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
