# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

PROBE = """
import sys
assert "Inline" not in sys.modules, "a Perl binding was imported"
from os_autoinst import lockapi, mmapi, testapi

testapi.set_var("NATIVE", 42)
assert testapi.get_required_var("NATIVE") == 42
assert lockapi.get_retry_count() > 0
mmapi.set_app(None)
print("native", testapi.get_var("NATIVE"))
"""


def test_native_test_api_imports_without_binding() -> None:
    env = dict(os.environ, PYTHONPATH=str(REPO / "python"))
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, "-c", PROBE],
        env=env,
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "native 42" in result.stdout
