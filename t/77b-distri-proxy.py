# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prove the Perl distribution proxy reaches the Python distribution."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from os_autoinst import autotest, distribution, perl_forwarders, perl_host
from os_autoinst import vars as autoinst_vars

if TYPE_CHECKING:
    from collections.abc import Iterator

DISTRI_ROOT = Path.home() / "local/os-autoinst"

FIXTURE_DISTRI = textwrap.dedent(
    r"""
    package fixturedistri;
    use Mojo::Base 'distribution', -signatures;

    sub perl_only ($self) { return 'perl:' . ($self->{marker} // '') }
    sub stale_capture ($self) {
        'installation' =~ m/^(\w+)-(console)/;
        return $1;
    }
    1;
    """
).lstrip()

OVERRIDE_DISTRI = textwrap.dedent(
    """
    package overridedistri;
    use Mojo::Base 'fixturedistri', -signatures;

    sub init ($self) { $self->{inited} = 1 }
    1;
    """
).lstrip()

PROXY_MAIN_PM = textwrap.dedent(
    """
    use testapi;
    use fixturedistri;
    use overridedistri;

    my $first = fixturedistri->new;
    testapi::set_distribution($first);
    die 'set_distribution did not assign the proxy' unless ref $testapi::distri eq 'testapi::Distribution';
    die 'proxy lost the distribution class' unless $testapi::distri->isa('fixturedistri');
    die 'proxy lost the inherited distribution class' unless $testapi::distri->isa('distribution');
    die 'proxy lost the Python surface' unless $testapi::distri->can('script_output');

    $testapi::distri->set_expected_serial_failures([{test => 'boot', type => 'soft'}]);
    my $output = $testapi::distri->script_output('uname -r');
    die "script_output did not return the Python value: $output" unless $output eq 'fake-output';
    $testapi::distri->set_pretty_serial_marker(0);
    die 'get_pretty_serial_marker is not the Python value' unless $testapi::distri->get_pretty_serial_marker == 0;
    my $guard = $testapi::distri->pretty_serial_marker_guard(1);
    die 'guard did not forward the override' unless $testapi::distri->get_pretty_serial_marker == 1;
    undef $guard;
    die 'guard did not restore the marker' unless $testapi::distri->get_pretty_serial_marker == 0;

    $testapi::distri->{serial_term_prompt} = '> ';
    die 'hash fields are not the distribution fields' unless $first->{serial_term_prompt} eq '> ';
    $testapi::distri->{marker} = 'changed';
    die 'Perl override did not see the proxy field' unless $testapi::distri->perl_only eq 'perl:changed';
    'previous-capture' =~ /(previous)/;
    die 'AUTOLOAD polluted Perl capture $1' unless $testapi::distri->stale_capture eq 'previous';

    my $second = overridedistri->new;
    testapi::set_distribution($second);
    die 'Perl init override did not run' unless $testapi::distri->{inited};
    die 'second proxy lost its class' unless $testapi::distri->isa('overridedistri');

    open my $marker, '>', $ENV{PROXY_MARKER} or die "open marker: $!";
    print $marker "loaded\\n";
    close $marker;
    1;
    """
).lstrip()

MODULE_MAIN_PM = textwrap.dedent(
    """
    use testapi;
    use autotest;
    use fixturedistri;

    my $distri = fixturedistri->new;
    testapi::set_distribution($distri);
    $testapi::distri->set_expected_serial_failures(create_serial_failures());
    autotest::loadtest 'tests/smoke/boot.pm';
    autotest::loadtest 'tests/smoke/shutdown.pm';

    sub create_serial_failures () { return [{test => 'boot', type => 'soft'}] }
    1;
    """
).lstrip()

SMOKE_MODULE = textwrap.dedent(
    """
    package smoke_module;
    use Mojo::Base 'basetest', -signatures;

    sub run ($self) { }
    1;
    """
).lstrip()


class FakeDistribution(distribution.Distribution):
    """Record the distribution calls that arrive from the Perl child."""

    def __init__(self) -> None:
        """Start with no calls and a controlled marker value."""
        super().__init__()
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.marker = 1

    def init(self) -> None:
        """Record initialization."""
        self.calls.append(("init", ()))

    def set_expected_serial_failures(self, failures: list[dict[str, object]]) -> None:
        """Record the serial failure table."""
        self.calls.append(("set_expected_serial_failures", (failures,)))

    def set_expected_autoinst_failures(self, failures: list[dict[str, object]]) -> None:
        """Record the autoinst failure table."""
        self.calls.append(("set_expected_autoinst_failures", (failures,)))

    def script_output(self, script: str, *_args: object, **_kwargs: object) -> str:
        """Return a marker instead of running a command."""
        self.calls.append(("script_output", (script,)))
        return "fake-output"

    def set_pretty_serial_marker(self, value: object) -> None:
        """Record the pretty marker value without touching a console."""
        self.calls.append(("set_pretty_serial_marker", (value,)))
        self.marker = value

    def get_pretty_serial_marker(self) -> object:
        """Return the marker value stored by set_pretty_serial_marker."""
        return self.marker


@pytest.fixture(autouse=True)
def _isolated_autotest_state() -> Iterator[None]:
    """Keep the global scheduler and host state from leaking between tests.

    Yields:
        Control with a clean scheduler and variable set.

    """
    autotest.close_perl_host()
    saved_vars = dict(autoinst_vars.to_dict())
    saved_tests = dict(autotest.tests)
    saved_order = list(autotest.testorder)
    saved_basenames = dict(autotest.scheduled_basenames)

    def restore() -> None:
        autotest.close_perl_host()
        autotest.tests.clear()
        autotest.tests.update(saved_tests)
        autotest.testorder[:] = saved_order
        autotest.scheduled_basenames.clear()
        autotest.scheduled_basenames.update(saved_basenames)
        autoinst_vars.clear_vars()
        for key, value in saved_vars.items():
            autoinst_vars.set_var(key, value)

    yield
    restore()


def test_proxy_renders_every_python_distribution_method() -> None:
    source = perl_forwarders.render("testapi")
    assert "package testapi::Distribution;" in source
    for name in perl_forwarders.DISTRIBUTION_CALLS:
        assert f"sub {name} ($self, @args)" in source
    assert "sub set_distribution (@args)" in source
    assert "testapi::Distribution::_wrap($target)" in source
    assert "our $AUTOLOAD =~ /::" not in source
    assert "our $AUTOLOAD =~ /::" not in perl_forwarders.render("needle")

    forwarder = perl_forwarders.render("distribution")
    assert "sub new ($class, @args) { return bless {}, $class }" in forwarder
    assert "package distribution::Guard;" in forwarder
    assert "sub pretty_serial_marker_guard" in forwarder


def test_set_distribution_assigns_a_forwarding_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    fake = FakeDistribution()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "fixturedistri.pm").write_text(FIXTURE_DISTRI, encoding="utf-8")
    (lib / "overridedistri.pm").write_text(OVERRIDE_DISTRI, encoding="utf-8")
    marker = tmp_path / "loaded"
    monkeypatch.setenv("PROXY_MARKER", str(marker))
    main = tmp_path / "main.pm"
    main.write_text(PROXY_MAIN_PM, encoding="utf-8")

    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        response = host.load_main(main)
    finally:
        host.close()

    assert response["status"] == "ok", response.get("message")
    assert marker.read_text(encoding="utf-8") == "loaded\n"
    assert fake.calls == [
        ("init", ()),
        ("set_expected_serial_failures", ([{"test": "boot", "type": "soft"}],)),
        ("script_output", ("uname -r",)),
        ("set_pretty_serial_marker", (0,)),
        ("set_pretty_serial_marker", (1,)),
        ("set_pretty_serial_marker", (0,)),
    ]


def test_distri_style_main_pm_reaches_the_module_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    fake = FakeDistribution()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "fixturedistri.pm").write_text(FIXTURE_DISTRI, encoding="utf-8")
    smoke = tmp_path / "tests" / "smoke"
    smoke.mkdir(parents=True)
    (smoke / "boot.pm").write_text(SMOKE_MODULE, encoding="utf-8")
    (smoke / "shutdown.pm").write_text(SMOKE_MODULE, encoding="utf-8")
    main = tmp_path / "main.pm"
    main.write_text(MODULE_MAIN_PM, encoding="utf-8")
    autoinst_vars.set_var("CASEDIR", str(tmp_path))
    autoinst_vars.set_var("PRODUCTDIR", str(tmp_path))

    response = autotest.load_main(main)

    assert response["status"] == "ok", response.get("message")
    assert {"smoke-boot", "smoke-shutdown"} <= set(autotest.tests)
    assert [test.name for test in autotest.testorder] == ["boot", "shutdown"]
    assert fake.calls == [("init", ()), ("set_expected_serial_failures", ([{"test": "boot", "type": "soft"}],))]


def test_real_distri_main_pm_schedules_consoletests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    casedir = DISTRI_ROOT / "os-autoinst-distri-opensuse"
    main = casedir / "products/opensuse/main.pm"
    if not main.is_file():
        pytest.skip(f"{casedir} is not checked out")
    monkeypatch.chdir(tmp_path)
    fake = FakeDistribution()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    autoinst_vars.set_var("CASEDIR", str(casedir))
    autoinst_vars.set_var("PRODUCTDIR", str(casedir / "products/opensuse"))
    autoinst_vars.set_var("DISTRI", "opensuse")
    autoinst_vars.set_var("DESKTOP", "minimalx")
    autoinst_vars.set_var("FLAVOR", "NET")
    autoinst_vars.set_var("ISO_MAXSIZE", "737280000")
    autoinst_vars.set_var("VERSION", "Tumbleweed")
    response = autotest.load_main(main)
    assert response["status"] == "ok", response.get("message")
    names = [test.name for test in autotest.testorder]
    assert "isosize" in names
    assert "consoletest_setup" in names
    assert "sshd" in names
    assert "consoletest_finish" in names


@pytest.mark.parametrize(
    ("distri", "extra_vars", "expected_modules"),
    [
        ("opensuse", {"DISTRI": "opensuse"}, 60),
        ("example", {}, 1),
        ("openQA", {"DISTRI": "openqa", "HDD_1": "dummy.qcow2"}, 10),
    ],
)
def test_real_distri_main_pm_reaches_the_module_list(
    distri: str,
    extra_vars: dict[str, str],
    expected_modules: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    casedir = DISTRI_ROOT / f"os-autoinst-distri-{distri}"
    main = casedir / "main.pm" if distri != "opensuse" else casedir / "products/opensuse/main.pm"
    if not main.is_file():
        pytest.skip(f"{casedir} is not checked out")

    monkeypatch.chdir(tmp_path)
    fake = FakeDistribution()
    monkeypatch.setattr(autotest, "get_distri", lambda: fake)
    loaded: list[str] = []

    def record_loadtest(script: str, *_args: object, **_kwargs: object) -> MagicMock:
        loaded.append(script)
        return MagicMock()

    monkeypatch.setattr(autotest, "loadtest", record_loadtest)
    autoinst_vars.set_var("CASEDIR", str(casedir))
    autoinst_vars.set_var("PRODUCTDIR", str(casedir / "products/opensuse" if distri == "opensuse" else casedir))
    for key, value in extra_vars.items():
        autoinst_vars.set_var(key, value)

    response = autotest.load_main(main)

    assert response["status"] == "ok", response.get("message")
    assert len(loaded) >= expected_modules
    if distri == "example":
        assert fake.calls == []
    elif distri == "opensuse":
        assert fake.calls[0] == ("init", ())
        assert "set_expected_serial_failures" in [name for name, _args in fake.calls]
    else:
        assert fake.calls == [("init", ())]
