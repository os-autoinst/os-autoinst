# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import lua_host, testapi, vars


@pytest.fixture(autouse=True)
def _isolate_vars():
    vars.clear_vars()
    yield
    vars.clear_vars()


def test_lua_path_with_and_without_casedir(tmp_path: Path) -> None:
    assert f"{tmp_path}/lib/?.lua" in lua_host.LuaHost(tmp_path)._lua_path()
    assert str(lua_host.SHIM_DIR) in lua_host.LuaHost()._lua_path()


def test_dispatch_known_and_unknown() -> None:
    testapi.set_var("LUA_VAR", "lua_value")
    host = lua_host.LuaHost()
    assert host._dispatch_call("get_var", ["LUA_VAR"]) == "lua_value"
    assert host._dispatch_call("no_such_function", []) is None


def test_script_uses_shim_and_returns_string(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    testapi.set_var("LUA_DISTRI", "opensuse")
    testapi.set_var("LUA_TRIES", 3)
    script = tmp_path / "test_script.lua"
    script.write_text(
        """
local distri = get_var("LUA_DISTRI")
local tries = get_var("LUA_TRIES")
print("distri=" .. tostring(distri))
print("tries=" .. tostring(tries + 1))
if check_var("LUA_DISTRI", "opensuse") ~= true then
    os.exit(2)
end
if check_var("LUA_DISTRI", "other") ~= false then
    os.exit(3)
end
if distri ~= "opensuse" or tries ~= 3 then
    os.exit(1)
end
os.exit(0)
""",
        encoding="utf-8",
    )
    host = lua_host.LuaHost(casedir=tmp_path)
    result = host.run_script(script)
    assert result["status"] == "ok"
    assert result["exit_code"] == 0
    assert "distri=opensuse" in str(result["stdout"])
    assert "tries=4" in str(result["stdout"])
    assert host.process is None


def test_script_uses_shim_without_casedir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "plain.lua"
    script.write_text('print(get_var("LUA_MISSING"))\nos.exit(0)\n', encoding="utf-8")
    result = lua_host.LuaHost().run_script(script)
    assert result["status"] == "ok"
    assert "nil" in str(result["stdout"])


def test_failing_script_reports_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "broken.lua"
    script.write_text("error('script broke')\n", encoding="utf-8")
    result = lua_host.LuaHost().run_script(script)
    assert result["status"] == "error"
    assert result["exit_code"] != 0


class _Child:
    """Test double for a Lua child, so both cleanup paths are reachable."""

    def __init__(self, stubborn: bool) -> None:  # ruff: ignore[boolean-type-hint-positional-argument]
        self.stubborn = stubborn
        self.killed = False
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        if self.stubborn and timeout is not None:
            raise lua_host.subprocess.TimeoutExpired("lua", timeout)
        return -15


def test_close_terminates_and_escalates() -> None:
    host = lua_host.LuaHost()
    child = _Child(stubborn=False)
    host.process = child  # type: ignore[assignment]
    host.close()
    assert child.terminated
    assert not child.killed
    assert host.process is None

    stubborn = _Child(stubborn=True)
    host.process = stubborn  # type: ignore[assignment]
    host.close()
    assert stubborn.killed
    assert host.process is None

    host.close()


def test_shim_serialises_table_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    screen = MagicMock(return_value=None)
    monkeypatch.setattr(testapi, "assert_screen", screen)
    script = tmp_path / "tables.lua"
    script.write_text(
        """
assert_screen({"first", "second"})
os.exit(0)
""",
        encoding="utf-8",
    )
    assert lua_host.LuaHost().run_script(script)["status"] == "ok"
    assert screen.call_args.args == (["first", "second"],)


def test_serve_requires_process() -> None:
    with pytest.raises(RuntimeError, match="lua host disconnected"):
        lua_host.LuaHost()._serve()
