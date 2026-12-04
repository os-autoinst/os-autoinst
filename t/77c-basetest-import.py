# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prove the generated basetest import mirrors the upstream permissive importer."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from os_autoinst import perl_forwarders, perl_host

DISTRI_ROOT = Path.home() / "local/os-autoinst"

PARENT_PM = textwrap.dedent(
    """
    package fixtureparent;
    use base 'basetest';
    sub parent_helper () { return 'parent' }
    1;
    """
).lstrip()

SUBCLASS_PM = textwrap.dedent(
    """
    package fixturebase;
    use base 'fixtureparent';
    our $fixture_counter = 7;
    sub own_helper () { return 'own' }
    1;
    """
).lstrip()

EXPORT_MAIN_PM = textwrap.dedent(
    """
    use fixturebase qw(own_helper parent_helper $fixture_counter);

    die 'the named sub is not exported' unless own_helper() eq 'own';
    die 'the inherited sub is not exported' unless parent_helper() eq 'parent';
    die 'the named variable is not exported' unless $fixture_counter == 7;
    $fixture_counter = 11;
    die 'the exported variable is not aliased' unless $fixturebase::fixture_counter == 11;
    1;
    """
).lstrip()

PARTIAL_MAIN_PM = textwrap.dedent(
    """
    use fixturebase qw(own_helper);

    die 'the named sub is not exported' unless own_helper() eq 'own';
    die 'an unlisted sub leaked into the caller' if defined &parent_helper;
    1;
    """
).lstrip()

TOLERANT_MAIN_PM = textwrap.dedent(
    """
    use fixturebase qw(own_helper no_such_sub);

    die 'a resolvable name stopped being exported' unless own_helper() eq 'own';
    die 'an unresolvable name stopped being tolerated' if defined &no_such_sub;
    1;
    """
).lstrip()

SUPER_CONSTRUCTOR_PM = textwrap.dedent(
    """
    package fixturechild;
    use base 'basetest';

    sub new ($class, $args = undef) {
        my $self = $class->SUPER::new($args);
        $self->{in_wait_boot} = 0;
        return $self;
    }
    1;
    """
).lstrip()

STRICT_MAIN_PM = textwrap.dedent(
    """
    use fixturebase;

    $undeclared_global = 1;
    1;
    """
).lstrip()

ALL_MAIN_PM = textwrap.dedent(
    """
    use testapi qw(:ALL);

    die 'a default export is missing' unless defined &get_var;
    die 'an optional export is missing' unless defined &is_serial_terminal;
    1;
    """
).lstrip()

UNKNOWN_MAIN_PM = textwrap.dedent(
    """
    use testapi qw(no_such_export);
    1;
    """
).lstrip()


def _start_host(tmp_path: Path) -> perl_host.PerlHost:
    library = tmp_path / "lib"
    library.mkdir()
    (library / "fixtureparent.pm").write_text(PARENT_PM, encoding="utf-8")
    (library / "fixturebase.pm").write_text(SUBCLASS_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    return host


def _load(tmp_path: Path, source: str) -> dict[str, object]:
    main = tmp_path / "main.pm"
    main.write_text(source, encoding="utf-8")
    host = _start_host(tmp_path)
    try:
        return host.load_main(main)
    finally:
        host.close()


def test_import_mirrors_the_upstream_basetest_source() -> None:
    source = perl_forwarders.render("basetest")
    assert "strict->import;" in source
    assert "warnings->unimport('experimental::signatures');" in source
    assert "_export_owner" in source
    assert ":ALL" in perl_forwarders.render("testapi")


def test_subclass_import_exports_named_symbols_from_the_hierarchy(tmp_path: Path) -> None:
    response = _load(tmp_path, EXPORT_MAIN_PM)
    assert response["status"] == "ok", response.get("message")


def test_subclass_import_exports_only_the_named_symbols(tmp_path: Path) -> None:
    response = _load(tmp_path, PARTIAL_MAIN_PM)
    assert response["status"] == "ok", response.get("message")


def test_subclass_import_tolerates_unresolvable_names_like_upstream(tmp_path: Path) -> None:
    response = _load(tmp_path, TOLERANT_MAIN_PM)
    assert response["status"] == "ok", response.get("message")


def test_subclass_import_enables_strict_like_upstream(tmp_path: Path) -> None:
    response = _load(tmp_path, STRICT_MAIN_PM)
    assert response["status"] == "error"
    assert 'Global symbol "$undeclared_global" requires explicit package name' in str(response["message"])


def test_all_tag_exports_the_optional_symbols(tmp_path: Path) -> None:
    response = _load(tmp_path, ALL_MAIN_PM)
    assert response["status"] == "ok", response.get("message")


def test_unknown_name_still_dies_for_an_exporter_module(tmp_path: Path) -> None:
    response = _load(tmp_path, UNKNOWN_MAIN_PM)
    assert response["status"] == "error"
    assert '"no_such_export" is not exported by the testapi module' in str(response["message"])


@pytest.mark.parametrize("module", ["testapi", "autotest", "lockapi", "mmapi", "osutils", "needle", "basetest"])
def test_every_forwarder_renders_the_shared_importer(module: str) -> None:
    assert "sub _export_owner" in perl_forwarders.render(module)


def test_real_distri_module_imports_the_basetest_subclass() -> None:
    casedir = DISTRI_ROOT / "os-autoinst-distri-opensuse"
    script = "tests/installation/grub_test.pm"
    if not (casedir / "lib/opensusebasetest.pm").is_file():
        pytest.skip(f"{casedir} is not checked out")
    host = perl_host.PerlHost(casedir=casedir)
    host.start()
    try:
        response = host.load_module(script)
    finally:
        host.close()
    assert response["status"] == "ok", response.get("message")


def test_basetest_constructor_reaches_the_generated_parent(tmp_path: Path) -> None:
    library = tmp_path / "lib"
    library.mkdir()
    (library / "fixturechild.pm").write_text(SUPER_CONSTRUCTOR_PM, encoding="utf-8")
    host = perl_host.PerlHost(casedir=tmp_path)
    host.start()
    try:
        assert host.load_module("fixturechild.pm")["status"] == "ok"
        assert host.is_applicable("fixturechild") is True
    finally:
        host.close()
