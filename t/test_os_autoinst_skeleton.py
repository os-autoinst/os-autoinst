# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import json
from pathlib import Path

import os_autoinst
import pytest
from os_autoinst import log
from os_autoinst.ipc import decode_message, encode_message
from os_autoinst.osutils import find_bin, quote
from os_autoinst.state import serialize_state
from os_autoinst.vars import Vars


def test_init_version() -> None:
    assert os_autoinst.__version__ == "60"


def test_ipc_roundtrip() -> None:
    msg = {"cmd": "run", "count": 2}
    encoded = encode_message(msg)
    assert encoded == '{"cmd": "run", "count": 2}'
    decoded = decode_message(encoded)
    assert decoded == msg


def test_vars_manipulation(tmp_path: Path) -> None:
    v_empty = Vars()
    assert v_empty.to_dict() == {}

    v = Vars({"EXISTING": "val"})
    assert v.get("EXISTING") == "val"
    assert v.get("MISSING", "default") == "default"
    assert v.get("NONEXISTENT") is None

    v.set("NEW_KEY", 123)
    assert v.get("NEW_KEY") == 123
    assert v.to_dict() == {"EXISTING": "val", "NEW_KEY": 123}

    save_path = tmp_path / "vars.json"
    v.save(save_path)
    assert save_path.exists()

    loaded = Vars.load(save_path)
    assert loaded.to_dict() == v.to_dict()


def test_log_formatting(capsys: pytest.CaptureFixture[str]) -> None:
    log.fctinfo("test message", "skeleton")
    err = capsys.readouterr().err
    assert "[info] [pid:" in err
    assert "::: skeleton: test message" in err


def test_component_state(tmp_path: Path) -> None:
    status = tmp_path / "autoinst-status.json"
    serialize_state("backend", path=status)
    serialize_state("backend", "running", path=status)
    assert [json.loads(line) for line in status.read_text(encoding="utf-8").splitlines()] == [
        {"component": "backend"},
        {"component": "backend", "msg": "running"},
    ]


def test_osutils(tmp_path: Path) -> None:
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\n", encoding="utf-8")
    tool.chmod(0o755)
    assert find_bin(tmp_path, "tool") == tool
    assert find_bin(tmp_path, "absent") is None
    assert quote("a b") == "'a b'"
