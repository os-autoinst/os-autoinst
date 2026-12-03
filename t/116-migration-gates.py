# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""The migration gates may only name tests that exist and must cover the consoles."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATES = ROOT / "tools" / "migration-gates"

CONSOLE_TESTS = {
    "s4-vnc": [
        "t/104-vnc-base.py",
        "t/105-local-xvnc.py",
        "t/106-vnc.py",
        "t/106a-vnc-framebuffer.py",
        "t/106b-vnc-input.py",
    ],
    "s4-s3270": ["t/108-s3270-console.py"],
    "s4-ssh": [
        "t/108-ssh-serial.py",
        "t/109-ssh-xterm-vt.py",
        "t/110-ssh-xterm-ipmi.py",
        "t/111-ssh-iucvconn.py",
        "t/112-ssh-x3270.py",
        "t/113-tty-console.py",
        "t/114-network-console.py",
    ],
    "s4-video-stream": [
        "t/103-video-stream-console.py",
        "t/103a-video-stream-frames.py",
        "t/103b-video-stream-input.py",
    ],
    "s4-virtio-terminal": ["t/107-virtio-terminal.py"],
}


def _stanza(name: str) -> str:
    text = GATES.read_text(encoding="utf-8")
    match = re.search(rf"\n        {re.escape(name)}\)\n(.*?)\n            ;;", text, re.DOTALL)
    assert match, f"no stanza {name}"
    return match.group(1)


def test_gate_script_names_only_existing_tests():
    text = GATES.read_text(encoding="utf-8")
    names = sorted(set(re.findall(r"\bt/[A-Za-z0-9_.*-]+", text)))
    missing = [name for name in names if not (ROOT / name).exists()]
    assert missing == []


def test_console_stanzas_run_the_python_tests():
    for name, tests in CONSOLE_TESTS.items():
        stanza = _stanza(name)
        assert "perl_tests" not in stanza, name
        for test in tests:
            assert test in stanza, (name, test)


def test_s7_stanza_pins_the_retained_legacy_contract():
    stanza = _stanza("s7")
    for test in ("t/95i-isotovideo-cli.py", "t/95j-isotovideo-cli-dispatch.py"):
        assert test in stanza, test
