# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prove a wheel clone reaches the Perl host through PERL5LIB."""

from contextlib import closing
from pathlib import Path

import pytest

from os_autoinst import perl_host
from os_autoinst.isotovideo import perl_include


def _load_main(main: Path) -> dict[str, object]:
    with closing(perl_host.PerlHost()) as host:
        host.start()
        return host.load_main(main)


def test_a_wheel_module_is_loadable_once_perl5lib_names_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clone = tmp_path / "wheel"
    (clone / "lib" / "OpenQA" / "Wheel").mkdir(parents=True)
    (clone / "lib" / "OpenQA" / "Wheel" / "Launcher.pm").write_text(
        "package OpenQA::Wheel::Launcher;\nsub answer () { 42 }\n1;\n", encoding="utf-8"
    )
    main_pm = tmp_path / "main.pm"
    main_pm.write_text("use OpenQA::Wheel::Launcher;\n1;\n", encoding="utf-8")
    monkeypatch.delenv("PERL5LIB", raising=False)

    missing = _load_main(main_pm)
    assert missing["status"] == "error"
    assert "Can't locate OpenQA/Wheel/Launcher.pm" in str(missing["message"])

    perl_include.extend_perl5lib(clone)
    assert _load_main(main_pm)["status"] == "ok"
