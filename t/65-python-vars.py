# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[import-private-name]

import os
from pathlib import Path

import pytest

from os_autoinst.testapi_vars import _scale_timeout
from os_autoinst.vars import (
    Vars,
    asset_path,
    clear_vars,
    get_var,
    init_vars,
    load_relaxed_json,
    load_vars,
    parse_run_args,
    save_vars,
    set_var,
    to_dict,
)

PERL = "/usr/bin/perl"


def _run_perl(script: str) -> bytes:
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read_fd)
            os.dup2(write_fd, 1)
            os.execvp(PERL, [PERL, "-e", script])  # ruff: ignore[start-process-with-no-shell]
        finally:
            os._exit(127)
    os.close(write_fd)
    chunks: list[bytes] = []
    while chunk := os.read(read_fd, 65536):
        chunks.append(chunk)
    os.close(read_fd)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    return b"".join(chunks)


def test_save_vars_bytewise_parity_with_cpanel_json_xs(tmp_path: Path) -> None:
    test_data = {
        "ARCH": "x86_64",
        "BACKEND": "qemu",
        "DISKS": ["disk1.qcow2", "disk2.qcow2"],
        "NESTED": {"level1": {"count": 42, "enabled": True}},
        "QEMUCPUS": 4,
    }
    py_file = tmp_path / "vars_py.json"
    save_vars(py_file, vars_dict=test_data)
    py_bytes = py_file.read_bytes()

    perl_cmd = r"""
  use strict;
  use warnings;
use Cpanel::JSON::XS ();

my $data = {
    ARCH => "x86_64",
    BACKEND => "qemu",
    DISKS => ["disk1.qcow2", "disk2.qcow2"],
    NESTED => {level1 => {count => 42, enabled => $Cpanel::JSON::XS::true}},
    QEMUCPUS => 4,
};

print Cpanel::JSON::XS->new->pretty->canonical->encode($data);
"""
    assert py_bytes == _run_perl(perl_cmd)


def test_relaxed_json_decoding_and_roundtrip(tmp_path: Path) -> None:
    fixture_content = """{
  # Top line comment
  "DISTRI": "opensuse", // inline comment
  /* Multi-line
     block comment */
  "FLAVOR": "DVD",
  "EXTRA_ARGS": "string with # and // and /* not comment */",
  "TAGS": [
    "install",
    "boot",
  ],
}"""
    file_path = tmp_path / "relaxed_vars.json"
    file_path.write_text(fixture_content, encoding="utf-8")

    loaded = load_relaxed_json(file_path)
    assert loaded["DISTRI"] == "opensuse"
    assert loaded["FLAVOR"] == "DVD"
    assert loaded["EXTRA_ARGS"] == "string with # and // and /* not comment */"
    assert loaded["TAGS"] == ["install", "boot"]

    clear_vars()
    assert load_vars(file_path) is True
    assert get_var("DISTRI") == "opensuse"
    assert get_var("MISSING_KEY", "fallback") == "fallback"
    assert load_vars(tmp_path / "does_not_exist.json") is False


def test_relaxed_json_keeps_escaped_quotes_before_url_and_comment_markers(tmp_path: Path) -> None:
    content = r"""{
  "ISOTOVIDEO": "sed -i \"s|http://download.opensuse.org|https://cdn.opensuse.org|g\" /etc/repos",
  "COMMENTED": "value with // and # and /* markers"
}"""
    file_path = tmp_path / "escaped.json"
    file_path.write_text(content, encoding="utf-8")

    loaded = load_relaxed_json(file_path)

    assert loaded["ISOTOVIDEO"] == 'sed -i "s|http://download.opensuse.org|https://cdn.opensuse.org|g" /etc/repos'
    assert loaded["COMMENTED"] == "value with // and # and /* markers"


def test_secret_hiding_parity(tmp_path: Path) -> None:
    clear_vars()
    set_var("CASEDIR", "/var/lib/openqa/tests")
    set_var("_SECRET_ROOT_PASSWORD", "supersecret1")
    set_var("MY_PASSWORD", "supersecret2")
    set_var("SNEAKY_PASSWORD_VAR", "supersecret3")
    set_var("SNEAKY_PARAM", "sneaky_val")
    set_var("PUBLIC_VAR", "public_val")

    save_target = tmp_path / "vars_no_secret.json"
    save_vars(save_target, no_secret=True)

    loaded = load_relaxed_json(save_target)
    assert "_SECRET_ROOT_PASSWORD" not in loaded
    assert "MY_PASSWORD" not in loaded
    assert "SNEAKY_PASSWORD_VAR" not in loaded
    assert loaded["PUBLIC_VAR"] == "public_val"
    assert loaded["SNEAKY_PARAM"] == "sneaky_val"

    set_var("_HIDE_SECRETS_REGEX", "^SNEAKY_")
    save_vars(save_target, no_secret=True)
    loaded_custom = load_relaxed_json(save_target)
    assert "SNEAKY_PARAM" not in loaded_custom
    assert loaded_custom["_HIDE_SECRETS_REGEX"] == "^SNEAKY_"
    assert loaded_custom["PUBLIC_VAR"] == "public_val"


@pytest.mark.parametrize(
    ("key", "json_val", "backend_val", "cli_arg", "expected"),
    [
        ("ARCH", "x86_64", "i586", "arch=aarch64", "aarch64"),
        ("QEMUCPUS", "2", "4", None, "2"),
        ("BACKEND", None, "qemu", None, "qemu"),
        ("MEMORY", None, "1024", "memory=2048", "2048"),
    ],
)
def test_cli_precedence_table(
    tmp_path: Path,
    key: str,
    json_val: str | None,
    backend_val: str | None,
    cli_arg: str | None,
    expected: str,
) -> None:
    clear_vars()
    file_vars: dict[str, object] = {}
    if json_val is not None:
        file_vars[key] = json_val

    vars_file = tmp_path / "vars.json"
    save_vars(vars_file, vars_dict=file_vars)

    backend_defaults = {key: backend_val} if backend_val is not None else {}
    cli_args = [cli_arg] if cli_arg is not None else []

    res = init_vars(args=cli_args, backend_defaults=backend_defaults, path=vars_file)
    assert res[key] == expected
    assert get_var(key) == expected


def test_vars_class_and_branches(tmp_path: Path) -> None:
    v = Vars({"INITIAL": 1})
    assert v.get("INITIAL") == 1
    assert v.get("NOT_FOUND", "def") == "def"
    v.set("UPDATED", 2)
    assert v.to_dict() == {"INITIAL": 1, "UPDATED": 2}

    p = tmp_path / "vars_class.json"
    v.save(p, no_secret=False)
    assert Vars.load(p).to_dict() == v.to_dict()

    malformed = tmp_path / "bad.json"
    malformed.write_text("not json at all", encoding="utf-8")
    with pytest.raises(ValueError, match=r"parse error in vars\.json:"):
        load_relaxed_json(malformed)

    top_level_list = tmp_path / "list.json"
    top_level_list.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(TypeError, match=r"top level must be a JSON object"):
        load_relaxed_json(top_level_list)

    assert parse_run_args(["--flag", "UPPER=1", "lower=2", "no_equal"]) == {"UPPER": "1", "LOWER": "2"}

    clear_vars()
    file_only = tmp_path / "vars_file_only.json"
    save_vars(file_only, vars_dict={"FROM_FILE": "yes"})
    assert init_vars(path=file_only) == {"FROM_FILE": "yes"}

    clear_vars()
    set_var("KEY", "VAL")
    assert to_dict() == {"KEY": "VAL"}


def test_asset_path_prefers_pool_copy_and_falls_back(tmp_path: Path) -> None:
    (tmp_path / "cached.pm").write_text("pool", encoding="utf-8")
    assert asset_path("other", "cached.pm", root=tmp_path) == tmp_path / "cached.pm"
    assert (
        asset_path("other", "missing.pm", root=tmp_path, assetdir="assets")
        == tmp_path / "assets" / "other" / "missing.pm"
    )
    assert asset_path("other", "sub/missing.pm", root=tmp_path, assetdir="assets") == (
        tmp_path / "assets" / "other" / "sub" / "missing.pm"
    )
    assert asset_path("other", "missing.pm", root=tmp_path).as_posix() == (tmp_path / "other" / "missing.pm").as_posix()


def test_scale_timeout_with_and_without_timeout_scale() -> None:
    clear_vars()
    assert _scale_timeout(30) == 30
    assert _scale_timeout(7.5) == pytest.approx(7.5)
    set_var("TIMEOUT_SCALE", 2)
    assert _scale_timeout(30) == 60
    set_var("TIMEOUT_SCALE", "2.5")
    assert _scale_timeout(10) == pytest.approx(25)
    clear_vars()
