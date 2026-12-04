# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

"""Prove the generated forwarders carry calls and package variables to Python."""

import importlib
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import textwrap
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, needle, perl_forwarders, perl_host, testapi, testapi_screen, testapi_vars

MAIN_PM = textwrap.dedent(
    """
    use needle;
    use osutils;
    use noexport;
    use patterns;
    use reader;
    use reassign;
    use sample;
    use testapi;
    use utils;
    use var_module;
    use named_module;
    use autotest_module;
    use autotest_plain;

    my @gen_params;
    osutils::gen_params(\\@gen_params, 'name', 'a value');
    testapi::set_var('GEN_PARAMS', join('|', @gen_params));
    my @dd_params;
    osutils::dd_gen_params(\\@dd_params, 'name', 'b value');
    testapi::set_var('DD_GEN_PARAMS', join('|', @dd_params));
    my @named_params;
    osutils::gen_params(\\@named_params, 'c', '3', prefix => '+');
    testapi::set_var('GEN_PARAMS_NAMED', join('|', @named_params));
    testapi::set_var('prefix', 'a-plain-variable-name');
    testapi::set_var('PREFIX_VALUE', testapi::get_var('prefix'));
    testapi::set_var('FIND_BIN_NONE', defined osutils::find_bin('/bin', 'no-such-binary') ? 1 : 0);

    testapi::set_var('FIND_BIN', osutils::find_bin('/bin', 'no-such-binary', 'sh'));
    testapi::set_var('CLICK_POINT', needle::is_click_point_valid('center') ? 1 : 0);
    testapi::set_var('CACHE_SIZE', needle::image_cache_size());
    needle::clean_image_cache(5);
    testapi::set_var('CACHE_SIZE_AFTER', needle::image_cache_size());

    my ($status, $output) = osutils::runcmd_out('printf', 'from-perl');
    testapi::set_var('RUNC_VERSION', "$status:$output");
    testapi::set_var('QV_WORDS', join(',', osutils::qv(" one\\ttwo\\nthree ")));

    $needle::tags{probe} = 'value';
    testapi::set_var('TAG_PROBE_EXISTS', exists $needle::tags{probe} ? 1 : 0);
    testapi::set_var('TAG_KEYS', join(',', sort keys %needle::tags));
    delete $needle::tags{probe};
    testapi::set_var('TAG_PROBE_LEFT', exists $needle::tags{probe} ? 1 : 0);

    $needle::cleanuphandler = sub {
        testapi::set_var('NEEDLE_KEYS', scalar keys %needle::needles);
        my @found = @{needle::tags('cleanup')};
        testapi::set_var('CLEANUP_TAGS', scalar @found);
        $_->unregister('cleanup') for @found;
        testapi::set_var('CLEANUP_RAN', 1);
        return 'cleaned';
    };
    testapi::set_var('CLEANUP_ROUNDTRIP', needle::get_cleanuphandler() == $needle::cleanuphandler ? 1 : 0);
    testapi::set_var('CLEANUP_IS_CODE', ref $needle::cleanuphandler eq 'CODE' ? 1 : 0);
    1;
    """
).lstrip()

SAMPLE_PM = textwrap.dedent(
    """
    package sample;
    use feature 'signatures';
    use osutils;
    sub new ($class) { bless {}, $class }
    sub run ($self) { return {quote => osutils::quote('quoted value')} }
    1;
    """
).lstrip()

UTILS_PM = textwrap.dedent(
    """
    package utils;
    use feature 'signatures';
    use testapi qw(get_var :DEFAULT);
    use lockapi 'mutex_wait';
    sub run ($self) {
        testapi::set_var('IMPORTED_VAR', get_var('IMPORT_SEED'));
        return {
            default_export => (defined &assert_screen ? 1 : 0),
            named_export => (defined &get_var ? 1 : 0),
            other_module => (defined &mutex_wait ? 1 : 0),
            not_exported => (defined &is_serial_terminal ? 1 : 0),
        };
    }
    1;
    """
).lstrip()

READER_PM = textwrap.dedent(
    """
    package reader;
    use feature 'signatures';
    use needle;
    use testapi;
    sub run ($self) {
        my @all = values %needle::needles;
        my $loaded = (grep { $_->has_tag('core') } @all)[0];
        testapi::set_var('NEEDLES_IDX', ((ref $loaded) || 'undef') . ':' . ($loaded ? 1 : 0));
        my $first = $needle::tags{core}[0];
        testapi::set_var('TAGS_ELEM', $first ? (ref $first) : 'undef');
        my $fresh = needle->new(testapi::get_var('PROBE_NEEDLE'));
        testapi::set_var('NEW_NEEDLE', ((ref $fresh) || 'undef') . ':' . ($fresh->has_tag('core') ? 1 : 0));
        $fresh->unregister('test-reason');
        $fresh->register();
        testapi::set_var('RE_REGISTERED', $fresh->has_tag('core') ? 1 : 0);
        return 1;
    }
    1;
    """
).lstrip()

PATTERNS_PM = textwrap.dedent(
    """
    package patterns;
    use feature 'signatures';
    use testapi;
    sub new ($class) { bless {}, $class }
    sub run ($self) {
        my $selected = check_screen([qw(current-pattern-selected on-category)], 0);
        testapi::set_var('SELECTED_REF', ref $selected->{needle});
        my $on_category = 0;
        if ($selected && $selected->{needle}->has_tag('on-category')) {
            $on_category = 1;
        }
        testapi::set_var('SELECTED_TAG', $on_category);
        testapi::set_var('SELECTED_TAGS', join(',', @{$selected->{needle}->{tags}}));
        testapi::set_var('SELECTED_NAME', $selected->{needle}->name);
        testapi::set_var('SELECTED_AREA_COUNT', scalar @{$selected->{needle}->area});
        my $on_pattern = assert_screen('on-pattern');
        testapi::set_var('ASSERT_REF', ref $on_pattern->{needle});
        testapi::set_var('MATCH_TAG', testapi::match_has_tag('on-category') ? 1 : 0);
        return 1;
    }
    1;
    """
).lstrip()

VAR_MODULE_PM = textwrap.dedent(
    """
    package var_module;
    use feature 'signatures';
    use testapi;
    sub run ($self) {
        testapi::set_var('SERIALDEV_BEFORE', defined $serialdev ? $serialdev : 'undef');
        $serialdev = 'sshserial';
        testapi::set_var('SERIALDEV_READ', $serialdev);
        testapi::set_var('SERIALDEV_GETTER', testapi::get_serialdev() // 'undef');
        my $cmd_key = 'probe';
        $cmd{$cmd_key} = 'cmd-value';
        testapi::set_var('CMD_PROBE', $cmd{$cmd_key} // 'undef');
        $password = 'new-password';
        testapi::set_var('PASSWORD_GETTER', testapi::get_password() // 'undef');
        testapi::set_var('REALNAME_DEFINED', defined $realname ? 1 : 0);
        return 1;
    }
    1;
    """
).lstrip()

NAMED_MODULE_PM = textwrap.dedent(
    """
    package named_module;
    use feature 'signatures';
    use testapi qw(send_key %cmd);
    sub run ($self) {
        my $cmd_key = 'from_named';
        $cmd{$cmd_key} = 'named-value';
        testapi::set_var('NAMED_CMD', $cmd{$cmd_key} // 'undef');
        return defined &send_key ? 1 : 0;
    }
    1;
    """
).lstrip()

AUTOTEST_MODULE_PM = textwrap.dedent(
    """
    package autotest_module;
    use feature 'signatures';
    use autotest qw(query_isotovideo $selected_console $last_milestone_console);
    use testapi;
    sub run ($self) {
        $selected_console = 'console-7';
        testapi::set_var('AUTOTEST_CONSOLE', $selected_console // 'undef');
        testapi::set_var('AUTOTEST_QUERY_DEFINED', defined &query_isotovideo ? 1 : 0);
        testapi::set_var('AUTOTEST_LOADTEST_IMPORTED', defined &loadtest ? 1 : 0);
        testapi::set_var('AUTOTEST_MILESTONE_DEFINED', defined $last_milestone_console ? 1 : 0);
        return 1;
    }
    1;
    """
).lstrip()

AUTOTEST_PLAIN_PM = textwrap.dedent(
    """
    package autotest_plain;
    use feature 'signatures';
    use autotest;
    sub run ($self) { return defined &loadtest ? 1 : 0 }
    1;
    """
).lstrip()

NOEXPORT_PM = textwrap.dedent(
    """
    package noexport;
    use feature 'signatures';
    use needle;
    sub run ($self) {
        return {exported => (defined &init ? 1 : 0), qualified => (defined &needle::init ? 1 : 0)};
    }
    1;
    """
).lstrip()

REASSIGN_PM = textwrap.dedent(
    """
    package reassign;
    use feature 'signatures';
    use needle;
    use testapi;
    sub run ($self) {
        $needle::cleanuphandler = sub { return 'second' };
        my @calls;
        osutils::attempt({
            attempts => 1, condition => sub { 0 },
            cb => sub { push @calls, 'cb' }, or => sub { push @calls, 'or' },
        });
        testapi::set_var('ATTEMPT_CB', scalar @calls);
        testapi::set_var('HANDLER_CHANGED', needle::get_cleanuphandler() == $needle::cleanuphandler ? 1 : 0);
        return 1;
    }
    1;
    """
).lstrip()


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    needle.cleanuphandler = None
    needle.tags.clear()
    needle.set_needles_dir(None)


def _start_host(tmp_path: Path) -> perl_host.PerlHost:
    class_dir = tmp_path / "tests"
    class_dir.mkdir()
    sources = (
        ("sample", SAMPLE_PM),
        ("utils", UTILS_PM),
        ("reader", READER_PM),
        ("reassign", REASSIGN_PM),
        ("noexport", NOEXPORT_PM),
        ("autotest_module", AUTOTEST_MODULE_PM),
        ("autotest_plain", AUTOTEST_PLAIN_PM),
        ("var_module", VAR_MODULE_PM),
        ("named_module", NAMED_MODULE_PM),
        ("patterns", PATTERNS_PM),
    )
    for name, source in sources:
        (class_dir / f"{name}.pm").write_text(source, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path, productdir=class_dir)
    host.start()
    try:
        main_pm = tmp_path / "main.pm"
        main_pm.write_text(MAIN_PM, encoding="utf-8")
        assert host.load_main(main_pm)["status"] == "ok"
    except Exception:
        host.close()
        raise
    return host


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> perl_host.PerlHost:
    """Start a Perl child with the generated forwarders and load MAIN_PM.

    Yields:
        The running host, with MAIN_PM already loaded through the forwarders.

    """
    monkeypatch.setenv("OSUTILS_WAIT_ATTEMPT_INTERVAL", "0")
    host = _start_host(tmp_path)
    try:
        yield host
    finally:
        host.close()


def _needles(tmp_path: Path) -> Path:
    needles_dir = tmp_path / "needles"
    needles_dir.mkdir(exist_ok=True)
    for name, tags in (("probe", ["probe", "core"]), ("cleanup", ["cleanup"])):
        (needles_dir / f"{name}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (needles_dir / f"{name}.json").write_text(
            json.dumps({"tags": tags, "area": [{"type": "match"}]}), encoding="utf-8"
        )
    return needles_dir


def test_module_entries_registered() -> None:
    for module in ("osutils", "needle"):
        assert module in perl_host._DISPATCH_MODULES  # ruff: ignore[private-member-access]
        source = perl_forwarders.render(module)
        assert f"package {module};" in source
        assert "our @EXPORT" in source
        assert "main::rpc_call" in source


def test_log_stays_host_internal(tmp_path: Path) -> None:
    written = [path.name for path in perl_forwarders.write_all(tmp_path)]
    assert "log" not in perl_forwarders.FORWARDER_MODULES
    assert "log" not in perl_host._DISPATCH_MODULES  # ruff: ignore[private-member-access]
    assert "log.pm" not in written


def test_import_list_is_honoured(host: perl_host.PerlHost) -> None:
    testapi.set_var("IMPORT_SEED", "seed-value")
    result = host.run_module("utils")
    assert result["status"] == "ok"
    assert result["ret"] == {"default_export": 1, "named_export": 1, "other_module": 1, "not_exported": 0}
    assert testapi.get_var("IMPORTED_VAR") == "seed-value"


def test_import_of_an_unknown_name_dies(tmp_path: Path) -> None:
    broken = tmp_path / "broken_import.pm"
    broken.write_text("use testapi 'no_such_export';\n1;\n", encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.load_main(broken)
        assert response["status"] == "error"
        assert '"no_such_export" is not exported by the testapi module' in str(response["message"])
    finally:
        host.close()


def test_non_json_objects_are_dropped_from_replies() -> None:
    assert perl_host._json_safe(object()) is None  # ruff: ignore[private-member-access]
    assert perl_host._json_safe([object(), 1]) == [None, 1]  # ruff: ignore[private-member-access]
    assert perl_host._json_safe({"object": object()}) == {"object": None}  # ruff: ignore[private-member-access]


def test_declared_variables_exist_on_the_python_side() -> None:
    for module, names in perl_forwarders.VARIABLES.items():
        if not names:
            continue
        holder = perl_forwarders.VARIABLE_MODULE.get(module, module)
        target = importlib.import_module(f"os_autoinst.{holder}")
        attributes = perl_forwarders.VARIABLE_ATTRIBUTES.get(module, {})
        for name in names:
            attribute = attributes.get(name, name)
            assert hasattr(target, attribute), f"{module}.{name} ({attribute}) is missing in Python"


def test_every_generated_forwarder_compiles(tmp_path: Path) -> None:
    for path in perl_forwarders.write_all(tmp_path):
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            ["perl", "-c", str(path)],  # ruff: ignore[start-process-with-partial-path]
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{path.name}: {result.stderr}"


def test_variable_allowlist_is_declared() -> None:
    assert perl_forwarders.VARIABLES["needle"] == ("needles", "tags", "cleanuphandler")
    assert perl_forwarders.VARIABLES["osutils"] == ()
    assert perl_forwarders.VARIABLES["testapi"] == ("realname", "username", "password", "serialdev", "cmd")
    assert perl_forwarders.VARIABLE_ATTRIBUTES["testapi"]["serialdev"] == "_serialdev"
    testapi_source = perl_forwarders.render("testapi")
    assert "tie $serialdev, 'testapi::Variable'" in testapi_source
    assert "tie %cmd, 'testapi::Variable'" in testapi_source
    assert "$serialdev %cmd" in testapi_source
    source = perl_forwarders.render("needle")
    assert "tie $cleanuphandler, 'needle::Variable'" in source
    assert "tie %tags, 'needle::Variable'" in source
    assert "sub set_cleanuphandler ($value)" in source
    assert "sub get_cleanuphandler ()" in source


def test_plain_scalar_accessor_is_generated() -> None:
    getter, setter = perl_forwarders._accessor("direct_output", "$", frozenset())  # ruff: ignore[private-member-access]
    assert getter == "sub get_direct_output () { _rpc('get_variable', 'direct_output') }\n"
    assert setter == "sub set_direct_output ($value) { _rpc('set_variable', 'direct_output', $value) }\n"


def test_load_module_command(host: perl_host.PerlHost) -> None:
    assert host.load_module("tests/sample.pm")["status"] == "ok"
    assert host.run_module("sample")["status"] == "ok"


def test_forwarded_call_reaches_python(host: perl_host.PerlHost) -> None:
    result = host.run_module("sample")
    assert result["status"] == "ok"
    assert result["ret"] == {"quote": "'quoted value'"}


def test_forwarded_subroutines_reach_python(host: perl_host.PerlHost) -> None:
    assert testapi.get_var("RUNC_VERSION") == "0:from-perl"
    assert testapi.get_var("QV_WORDS") == "one,two,three"
    assert testapi.get_var("GEN_PARAMS") == "-name|'a value'"
    assert testapi.get_var("DD_GEN_PARAMS") == "--name|'b value'"
    assert testapi.get_var("GEN_PARAMS_NAMED") == "+c|3"
    assert testapi.get_var("PREFIX_VALUE") == "a-plain-variable-name"
    assert testapi.get_var("FIND_BIN_NONE") == 0
    assert testapi.get_var("FIND_BIN") == "/bin/sh"
    assert testapi.get_var("CLICK_POINT") == 1
    assert testapi.get_var("CACHE_SIZE") == 0
    assert testapi.get_var("CACHE_SIZE_AFTER") == 0


def test_hash_variable_reads_writes_and_deletes(host: perl_host.PerlHost) -> None:
    assert testapi.get_var("TAG_PROBE_EXISTS") == 1
    assert testapi.get_var("TAG_KEYS") == "probe"
    assert testapi.get_var("TAG_PROBE_LEFT") == 0
    assert "probe" not in needle.tags


def test_variable_reads_carry_live_objects(host: perl_host.PerlHost, tmp_path: Path) -> None:
    needles_dir = _needles(tmp_path)
    testapi.set_var("PROBE_NEEDLE", str(needles_dir / "probe.json"))
    assert needle.init(str(needles_dir)) == str(needles_dir)
    result = host.run_module("reader")
    assert result["status"] == "ok"
    assert testapi.get_var("NEEDLES_IDX") == "needle::Object:1"
    assert testapi.get_var("TAGS_ELEM") == "needle::Object"
    assert testapi.get_var("NEW_NEEDLE") == "needle::Object:1"
    assert testapi.get_var("RE_REGISTERED") == 1


def test_screen_matches_are_blessed_needle_objects(host: perl_host.PerlHost, monkeypatch: pytest.MonkeyPatch) -> None:
    testapi_screen.last_matched_needle = None
    found = {
        "needle": {
            "name": "current-pattern-selected",
            "tags": ["current-pattern-selected", "on-category"],
            "properties": [{"name": "workaround", "value": "bsc#1"}],
            "area": [{"type": "match", "x": 1, "y": 2, "w": 3, "h": 4}],
            "file": "current-pattern-selected.json",
            "png": "/needles/current-pattern-selected.png",
            "unregistered": None,
        },
        "area": [{"x": 1, "y": 2, "w": 3, "h": 4, "result": "ok"}],
        "error": 0,
        "json": "current-pattern-selected.json",
    }
    monkeypatch.setattr(autotest, "query_isotovideo", lambda *_args, **_kwargs: {"found": found})
    result = host.run_module("patterns")
    assert result["status"] == "ok", result
    assert testapi.get_var("SELECTED_REF") == "needle::Object"
    assert testapi.get_var("SELECTED_TAG") == 1
    assert testapi.get_var("SELECTED_TAGS") == "current-pattern-selected,on-category"
    assert testapi.get_var("SELECTED_NAME") == "current-pattern-selected"
    assert testapi.get_var("SELECTED_AREA_COUNT") == 1
    assert testapi.get_var("ASSERT_REF") == "needle::Object"
    assert testapi.get_var("MATCH_TAG") == 1


def test_coderef_variable_is_called_back_into_perl(host: perl_host.PerlHost, tmp_path: Path) -> None:
    assert isinstance(needle.cleanuphandler, perl_host.PerlCallback)
    assert testapi.get_var("CLEANUP_ROUNDTRIP") == 1
    assert testapi.get_var("CLEANUP_IS_CODE") == 1

    assert needle.init(str(_needles(tmp_path))) == str(tmp_path / "needles")
    assert testapi.get_var("CLEANUP_RAN") == 1
    assert testapi.get_var("NEEDLE_KEYS") == 2
    assert testapi.get_var("CLEANUP_TAGS") == 1
    assert "cleanup" in needle.needles
    assert needle.needles["cleanup"].unregistered == "cleanup"
    assert "cleanup" not in needle.tags
    assert "probe" in needle.tags


def test_replaced_coderef_releases_the_old_handle(host: perl_host.PerlHost) -> None:
    previous = needle.cleanuphandler.handle
    assert host.run_module("reassign")["status"] == "ok"
    assert testapi.get_var("ATTEMPT_CB") == 2
    assert testapi.get_var("HANDLER_CHANGED") == 1
    assert needle.cleanuphandler.handle != previous
    with pytest.raises(RuntimeError, match=f"unknown callback handle {previous}"):
        host.call_perl_callback(previous)


def test_exported_variables_reach_python(host: perl_host.PerlHost) -> None:
    testapi.set_serialdev("ttyS0")
    testapi.set_password(None)
    result = host.run_module("var_module")
    assert result["status"] == "ok"
    assert testapi.get_var("SERIALDEV_BEFORE") == "ttyS0"
    assert testapi.get_var("SERIALDEV_READ") == "sshserial"
    assert testapi.get_var("SERIALDEV_GETTER") == "sshserial"
    assert testapi.get_serialdev() == "sshserial"
    assert testapi.get_var("CMD_PROBE") == "cmd-value"
    assert testapi_vars.cmd["probe"] == "cmd-value"
    assert testapi.get_var("PASSWORD_GETTER") == "new-password"
    assert testapi.get_password() == "new-password"
    assert testapi.get_var("REALNAME_DEFINED") == 1


def test_named_import_of_a_variable_reaches_python(host: perl_host.PerlHost) -> None:
    result = host.run_module("named_module")
    assert result["status"] == "ok"
    assert result["ret"] == 1
    assert testapi.get_var("NAMED_CMD") == "named-value"
    assert testapi_vars.cmd["from_named"] == "named-value"


def test_autotest_exports_match_the_perl_module(host: perl_host.PerlHost) -> None:
    source = perl_forwarders.render("autotest")
    assert "our @EXPORT = qw();" in source
    assert "our @EXPORT_OK = qw(loadtest query_isotovideo $selected_console $last_milestone_console);" in source
    result = host.run_module("autotest_module")
    assert result["status"] == "ok"
    assert testapi.get_var("AUTOTEST_QUERY_DEFINED") == 1
    assert testapi.get_var("AUTOTEST_LOADTEST_IMPORTED") == 0
    assert testapi.get_var("AUTOTEST_CONSOLE") == "console-7"
    assert autotest.selected_console == "console-7"
    assert testapi.get_var("AUTOTEST_MILESTONE_DEFINED") in {0, 1}
    plain = host.run_module("autotest_plain")
    assert plain["ret"] == 0


def test_testapi_does_not_export_distribution_helpers() -> None:
    source = perl_forwarders.render("testapi")
    assert "get_distribution set_distribution" not in source
    assert "sub get_distribution (@args)" in source
    assert "sub set_distribution (@args)" in source


def test_needle_exports_nothing_by_default(host: perl_host.PerlHost) -> None:
    result = host.run_module("noexport")
    assert result["status"] == "ok"
    assert result["ret"] == {"exported": 0, "qualified": 1}


def test_unknown_variable_is_refused() -> None:
    host = perl_host.PerlHost()
    with pytest.raises(RuntimeError, match="variable &needle::logger is not forwarded"):
        host._dispatch_call("needle", "get_variable", ["logger"])  # ruff: ignore[private-member-access]
    with pytest.raises(RuntimeError, match="variable &osutils::tags is not forwarded"):
        host._dispatch_call("osutils", "set_variable", ["tags", 1])  # ruff: ignore[private-member-access]
    with pytest.raises(RuntimeError, match="variable &osutils:: is not forwarded"):
        host._dispatch_call("osutils", "get_variable", [])  # ruff: ignore[private-member-access]


def test_perl_callback_failure_is_reported(host: perl_host.PerlHost) -> None:
    with pytest.raises(RuntimeError, match="perl callback 99 failed"):
        host.call_perl_callback(99)


def test_object_handles_are_guarded() -> None:
    host = perl_host.PerlHost()
    with pytest.raises(RuntimeError, match="object method &needle::init is not forwarded"):
        host._dispatch_call("needle", "object_method", [1, "init"])  # ruff: ignore[private-member-access]
    with pytest.raises(RuntimeError, match="unknown &needle object handle 7"):
        host._dispatch_call("needle", "object_method", [7, "unregister", "tag"])  # ruff: ignore[private-member-access]


def test_host_surface_helpers(host: perl_host.PerlHost) -> None:
    assert host.test_flags("sample") == {}
    assert host.is_applicable("sample") is True


def test_distribution_variables_are_not_forwarded() -> None:
    host = perl_host.PerlHost()
    distri = MagicMock(spec=["init", "add_console"])
    distri.init.return_value = None
    distri.add_console.return_value = None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(autotest, "get_distri", MagicMock(return_value=distri))
        assert host._dispatch_call("distribution", "init", []) is None  # ruff: ignore[private-member-access]
        distri.init.assert_called_once_with()
        distri.add_console.side_effect = RuntimeError("Can't locate consoles/foo.pm in @INC")
        assert host._dispatch_call("distribution", "add_console", ["foo"]) is None  # ruff: ignore[private-member-access]
        distri.add_console.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError, match="boom"):
            host._dispatch_call("distribution", "add_console", ["foo"])  # ruff: ignore[private-member-access]
        with pytest.raises(RuntimeError, match="Undefined subroutine &distribution::missing"):
            host._dispatch_call("distribution", "missing", [])  # ruff: ignore[private-member-access]
