# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

from pathlib import Path

from os_autoinst import perl_host, testapi


def test_module_with_undeclared_package_global_loads_and_runs(tmp_path: Path) -> None:
    testapi.set_var("ENABLE_MODERN_PERL_FEATURES", None)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "package_global.pm").write_text(
        "use base 'basetest';\nuse testapi;\nsub run { $bridges = ['br0']; return {bridge => $bridges->[0]} }\n1;\n",
        encoding="utf-8",
    )
    (tests / "strict_package_global.pm").write_text(
        "use base 'basetest';\nuse strict;\nuse testapi;\nsub run { $bridges = ['br0'] }\n1;\n",
        encoding="utf-8",
    )
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        loaded = host.run_module("package_global", None, "tests/package_global.pm")
        assert loaded["status"] == "ok"
        assert loaded["ret"] == {"bridge": "br0"}

        rejected = host.run_module("strict_package_global", None, "tests/strict_package_global.pm")
        assert rejected["status"] == "error"
        assert 'Global symbol "$bridges" requires explicit package name' in str(rejected["message"])
    finally:
        host.close()
