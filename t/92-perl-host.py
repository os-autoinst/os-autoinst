# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable]

import json
import socket
import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, perl_forwarders, perl_host, state, testapi
from os_autoinst.isotovideo import utils

SAMPLE_PM = textwrap.dedent(
    """
    package sample;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        main::loadtest('tests/other.pm', name => 'other#1');
        main::loadtest('tests/another.pm');
        testapi::assert_screen(['a', 'b'], timeout => 30);
        testapi::record_info('Info', 'detail');
        testapi::set_var('FROM_PERL', 'perl_value');
        testapi::set_password('perl_pw');
        die 'accessor broken' unless testapi::get_password() eq 'perl_pw';
        die 'sample failed' if $run_args && $run_args->{fail};
        testapi::get_required_var('MISSING_VAR');
        return {result => 'ok'};
    }
    sub post_fail_hook ($self) { main::loadtest('tests/post.pm'); return 1 }
    1;
    """
).lstrip()

MAIN_PM = textwrap.dedent(
    """
    use sample;
    use testapi;
    testapi::set_var('MAIN_RAN', 1);
    die 'password not refreshed' unless $testapi::password eq 'from_python';
    die 'serialdev not refreshed' unless $testapi::serialdev eq 'ttyS9';
    die 'constant missing' unless testapi::DEFAULT_MAX_INTERVAL == 250;
    1;
    """
).lstrip()

DIRECT_SCALAR_PM = textwrap.dedent(
    """
    package credential;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        $testapi::password = 'direct_password';
        testapi::type_password();
        testapi::type_password('explicit_password', max_interval => 20);
        return {result => 'ok'};
    }
    1;
    """
).lstrip()


VARS_READER_PM = textwrap.dedent(
    """
    package vars_reader;
    use feature 'signatures';
    use bmwqemu;
    sub new ($class) { bless {}, $class }
    sub run ($self, $run_args = undef) {
        return {from_file => $bmwqemu::vars{FROM_VARS_JSON}, from_python => $bmwqemu::vars{FROM_SET_VAR}};
    }
    1;
    """
).lstrip()


@pytest.fixture(autouse=True)
def _clean_host_state() -> None:
    testapi.set_var("PERL_HOST_VAR", "from_python")


def test_load_main_sends_an_absolute_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main = tmp_path / "main.pm"
    main.write_text("1;\n", encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    sent: dict[str, object] = {}
    monkeypatch.setattr(host, "request", lambda payload: sent.update(payload) or {"status": "ok"})
    monkeypatch.chdir(tmp_path)
    assert host.load_main("main.pm") == {"status": "ok"}
    assert sent["path"] == str(main.resolve())


def test_start_keeps_the_harness_helper_modules_loadable(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[list[str]] = []

    class FakeProcess:
        pass

    monkeypatch.setattr(perl_host.subprocess, "Popen", lambda cmd, **_kwargs: recorded.append(cmd) or FakeProcess())
    host = perl_host.PerlHost(casedir="/cases")
    monkeypatch.setattr(host, "_include_paths", lambda _forwarders: [])
    host.start()
    host.process = None
    assert str(Path(perl_host.__file__).resolve().parents[1] / "t/lib") in recorded[0]


def test_host_start_loads_bmwqemu_vars_from_vars_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "vars.json").write_text(json.dumps({"FROM_VARS_JSON": "file_value"}), encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "vars_reader.pm").write_text(VARS_READER_PM, encoding="utf-8")

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        result = host.run_module("vars_reader", None, "tests/vars_reader.pm")
    finally:
        host.close()
    assert result["status"] == "ok", result.get("message")
    assert result["ret"]["from_file"] == "file_value"


def test_run_module_refreshes_bmwqemu_vars_after_python_set_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "vars_reader.pm").write_text(VARS_READER_PM, encoding="utf-8")

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        testapi.set_var("FROM_SET_VAR", "python_value")
        result = host.run_module("vars_reader", None, "tests/vars_reader.pm")
    finally:
        host.close()
    assert result["status"] == "ok", result.get("message")
    assert result["ret"]["from_python"] == "python_value"


def test_autotest_forwarder_routes_loadtest() -> None:
    source = perl_forwarders.render("autotest")
    assert "package autotest;" in source
    assert "_rpc('loadtest'" in source


def test_include_paths_contains_the_checkout_root(tmp_path: Path) -> None:
    paths = perl_host.PerlHost()._include_paths(str(tmp_path))
    assert str(Path(perl_host.__file__).resolve().parents[1]) in paths


def test_request_reports_a_dead_host() -> None:
    host = perl_host.PerlHost()
    parent, child = socket.socketpair()
    host.sock = parent
    child.close()
    try:
        response = host.request({"cmd": "ping"})
        assert response["status"] == "error"
        assert "disconnect" in response["message"]
    finally:
        parent.close()


def test_run_module_requires_the_lazy_test_module(tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "lazy.pm").write_text(
        "package lazy;\nsub new { bless {}, shift }\nsub run { return {result => 'ok'} }\n1;\n",
        encoding="utf-8",
    )
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("lazy", None, "tests/lazy.pm")["status"] == "ok"
    finally:
        host.close()


def test_forwarder_render_and_write(tmp_path: Path) -> None:
    for module in perl_forwarders.FORWARDER_MODULES:
        source = perl_forwarders.render(module)
        assert f"package {module};" in source
        assert "main::rpc_call" in source

    testapi_source = perl_forwarders.render("testapi")
    assert "our @EXPORT = qw(get_realname" in testapi_source
    assert "our @EXPORT_OK = qw(is_serial_terminal);" in testapi_source
    assert "sub assert_screen (@args)" in testapi_source
    assert "sub is_serial_terminal (@args)" in testapi_source
    assert "use constant DEFAULT_MAX_INTERVAL => 250;" in testapi_source
    assert "use constant DEFAULT_TIMEOUT => 90;" in testapi_source
    assert "our $password;" in testapi_source
    assert "our $serialdev;" in testapi_source
    assert "our %cmd;" in testapi_source
    assert "our $distri;" in testapi_source
    assert "tie $password, 'testapi::Variable', 'testapi', 'password';" in testapi_source
    assert "tie %cmd, 'testapi::Variable', 'testapi', 'cmd';" in testapi_source
    assert "$serialdev %cmd" in testapi_source
    assert "die $response->{error}" in testapi_source
    assert "sub mutex_create (@args)" in perl_forwarders.render("lockapi")
    assert "our @EXPORT = qw();" in perl_forwarders.render("basetest")

    with pytest.raises(ValueError, match="no forwarder for module unknown"):
        perl_forwarders.render("unknown")

    written = perl_forwarders.write_all(tmp_path / "forwarders")
    assert [str(p.relative_to(tmp_path / "forwarders")) for p in written] == [
        f"{m.replace('::', '/')}.pm" for m in perl_forwarders.FORWARDER_MODULES
    ]
    assert all(p.is_file() for p in written)


def test_request_before_start() -> None:
    host = perl_host.PerlHost()
    assert host.request({"cmd": "echo"}) == {"status": "error", "message": "host not started"}
    with pytest.raises(RuntimeError, match="host not started"):
        host._reply({"ret": 1})


def test_loadtest_failure_returns_error_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "serialize_state", MagicMock())
    host = perl_host.PerlHost()
    reply = host._loadtest_reply({"cmd": "loadtest", "script": "tests/absent.pm", "args": [], "named": {"name": "x"}})
    assert reply["ret"] is None
    assert str(reply["error"]).startswith("RuntimeError: error on tests/absent.pm")


def test_unknown_module_and_function_dies_like_perl() -> None:
    host = perl_host.PerlHost()
    with pytest.raises(RuntimeError, match=r"Can't locate no_such_module\.pm in @INC"):
        host._dispatch_call("no_such_module", "anything", [])
    with pytest.raises(RuntimeError, match=r"Undefined subroutine &testapi::no_such_function"):
        host._dispatch_call("testapi", "no_such_function", [])


def test_main_pm_loadtest_and_run_over_rpc(tmp_path: Path) -> None:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "sample.pm").write_text(SAMPLE_PM, encoding="utf-8")
    main_pm = tmp_path / "main.pm"
    main_pm.write_text(MAIN_PM, encoding="utf-8")

    registered: list[tuple[str, dict[str, object]]] = []

    def fake_loadtest(script: str, **kwargs: object) -> MagicMock:
        registered.append((script, kwargs))
        test = MagicMock()
        test.name = script
        return test

    screen = MagicMock(return_value={"needle": "bootmenu"})
    info = MagicMock(return_value=None)

    host = perl_host.PerlHost(casedir=tmp_path, productdir=class_dir)
    host.start()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(autotest, "loadtest", fake_loadtest)
            patch.setattr(testapi, "assert_screen", screen)
            patch.setattr(testapi, "record_info", info)
            testapi.set_var("FROM_PERL", None)
            testapi.set_password("from_python")
            testapi.set_serialdev("ttyS9")

            assert host.load_main(main_pm)["status"] == "ok"
            assert testapi.get_var("MAIN_RAN") == 1

            result = host.run_module("sample")
            assert result["status"] == "error"
            assert "MISSING_VAR" in str(result["message"])
            assert screen.call_args.args == (["a", "b"],)
            assert screen.call_args.kwargs == {"timeout": 30}
            assert info.call_args.args == ("Info", "detail")
            assert testapi.get_password() == "perl_pw"
            assert testapi.get_var("FROM_PERL") == "perl_value"
            assert [script for script, _ in registered] == ["tests/other.pm", "tests/another.pm"]
            assert registered[0][1] == {"name": "other#1"}

            registered.clear()
            assert host.post_fail_hook("sample")["status"] == "ok"
            assert [script for script, _ in registered] == ["tests/post.pm"]

            failed = host.run_module("sample", {"fail": 1})
            assert failed["status"] == "error"
            assert "sample failed" in str(failed["message"])
    finally:
        host.close()
    assert host.sock is None
    assert host.process is None
    assert host.forwarder_dir is None
    host.close()


def test_perl_package_scalars_reach_the_python_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    (class_dir / "credential.pm").write_text(DIRECT_SCALAR_PM, encoding="utf-8")
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(autotest, "query_isotovideo", lambda cmd, args: calls.append((cmd, args)))

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.run_module("credential", None, "tests/credential.pm")["status"] == "ok"
    finally:
        host.close()
    assert calls == [
        ("backend_type_string", {"text": "direct_password", "max_interval": 100}),
        ("backend_type_string", {"text": "explicit_password", "max_interval": 20}),
    ]
    assert testapi.get_password() == "direct_password"


def test_unknown_command_and_disconnect(tmp_path: Path) -> None:
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        unknown = host.request({"cmd": "no_such_command"})
        assert unknown == {"status": "unknown command", "message": "no_such_command"}

        assert host.process is not None
        host.process.kill()
        host.process.wait()
        assert host.request({"cmd": "load_main", "path": "x"}) == {
            "status": "error",
            "message": "perl host disconnected",
        }
    finally:
        if host.process is not None and host.process.returncode is None:
            host.process.kill()
            host.process.wait()
        if host.sock is not None:
            host.sock.close()
            host.sock = None
        host.close()


def test_broken_main_pm_reports_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pm"
    broken.write_text("this is not perl;\n", encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.load_main(broken)
        assert response["status"] == "error"
        assert response["message"]
    finally:
        host.close()


def test_rpc_payload_roundtrip_is_json() -> None:
    host = perl_host.PerlHost()
    host.start()
    try:
        assert host.sock is not None
        host.sock.sendall((json.dumps({"cmd": "no_such_command"}) + "\n").encode())
        assert json.loads(host.sock.recv(4096).decode())["status"] == "unknown command"
    finally:
        host.close()


class _Wire:
    """Test double for the socket wire, so every framing branch is reachable."""

    def __init__(self, replies: list[bytes | Exception]) -> None:
        self.replies = list(replies)
        self.sent: list[bytes] = []

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, _size: int) -> bytes:
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_framing_branches() -> None:
    host = perl_host.PerlHost()
    host.sock = _Wire([ConnectionResetError()])  # type: ignore[assignment]
    assert host.request({"cmd": "x"}) == {"status": "error", "message": "perl host disconnected"}

    host.sock = _Wire([b""])  # type: ignore[assignment]
    assert host.request({"cmd": "x"}) == {"status": "error", "message": "perl host disconnected"}

    host.sock = _Wire([b"\n", b'{"status":"done"}\n'])  # type: ignore[assignment]
    assert host.request({"cmd": "x"}) == {"status": "done"}


def test_non_strict_probe_keeps_the_scheduled_modules(tmp_path: Path) -> None:
    casedir = tmp_path / "case"
    tests = casedir / "tests"
    tests.mkdir(parents=True)
    (tests / "non_strict_module.pm").write_text(
        "use base 'basetest';\nuse testapi;\nsub run ($) { my $test = FOO; }\n1;\n", encoding="utf-8"
    )
    names = ("first", "second", "third", "fourth", "fifth")
    for name in names:
        (tests / f"{name}.pm").write_text(
            f"use base 'basetest';\nuse testapi;\nsub run ($) {{ diag '{name}' }}\n1;\n", encoding="utf-8"
        )
    modules = "\n".join(f"autotest::loadtest 'tests/{name}.pm';" for name in names)
    (casedir / "main.pm").write_text(
        "use testapi;\n"
        "set_var(ENABLE_MODERN_PERL_FEATURES => 1);\n"
        "eval { autotest::loadtest 'tests/non_strict_module.pm' };\n"
        "die 'was able to load module violating strictness' unless my $error = $@;\n"
        'die "unexpected error: $error" unless $error =~ m{Bareword.*FOO.*non_strict_module\\.pm};\n'
        f"{modules}\n"
        "1;\n",
        encoding="utf-8",
    )
    testapi.set_var("CASEDIR", str(casedir))
    autotest.testorder.clear()
    autotest.tests.clear()
    autotest.scheduled_basenames.clear()
    host = perl_host.PerlHost(casedir=casedir)
    host.start()
    try:
        autotest._perl_host = host
        assert autotest.load_main(casedir / "main.pm")["status"] == "ok"
        assert [test.name for test in autotest.testorder] == list(names)
        assert "non_strict_module" not in autotest.tests
    finally:
        autotest._perl_host = None
        host.close()
        autotest.testorder.clear()
        autotest.tests.clear()
        autotest.scheduled_basenames.clear()


def test_unguarded_broken_module_fails_the_schedule_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    casedir = tmp_path / "case"
    tests = casedir / "tests"
    tests.mkdir(parents=True)
    (tests / "broken.pm").write_text("sub run {\n", encoding="utf-8")
    (casedir / "main.pm").write_text("use testapi;\nautotest::loadtest 'tests/broken.pm';\n1;\n", encoding="utf-8")
    messages: list[tuple[object, object]] = []

    def record(component: object, message: object, **_kwargs: object) -> None:
        messages.append((component, message))

    monkeypatch.setattr(state, "serialize_state", record)
    testapi.set_var("CASEDIR", str(casedir))
    testapi.set_var("PRODUCTDIR", str(casedir))
    testapi.set_var("SCHEDULE", None)
    autotest.testorder.clear()
    autotest.tests.clear()
    autotest.scheduled_basenames.clear()
    host = perl_host.PerlHost(casedir=casedir)
    host.start()
    try:
        autotest._perl_host = host
        with pytest.raises(RuntimeError, match=r"unable to load main\.pm"):
            utils.load_test_schedule()
    finally:
        autotest._perl_host = None
        host.close()
        autotest.testorder.clear()
        autotest.tests.clear()
        autotest.scheduled_basenames.clear()
    assert autotest.testorder == []
    assert messages == [("tests", "unable to load main.pm, check the log for the cause (e.g. syntax error)")]
