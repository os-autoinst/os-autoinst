# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# ruff: file-ignore[private-member-access]

from pathlib import Path

import pytest

from os_autoinst import needle, perl_host


def test_load_main_keeps_a_nonexistent_path_unresolved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host = perl_host.PerlHost(casedir=tmp_path)
    sent: dict[str, object] = {}
    monkeypatch.setattr(host, "request", lambda payload: sent.update(payload) or {"status": "ok"})
    monkeypatch.chdir(tmp_path)
    assert host.load_main("missing.pm") == {"status": "ok"}
    assert sent["path"] == "missing.pm"


def test_needle_export_keeps_non_list_area_payload() -> None:
    class WeirdNeedle(needle.Needle):
        name = "weird"

        def to_json(self) -> dict[str, object]:
            return {"name": self.name, "area": "unexpected"}

    host = perl_host.PerlHost()
    instance = object.__new__(WeirdNeedle)
    assert host._export("needle", instance) == {"name": "weird", "area": "unexpected", "handle": 1}
