# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

import re
from pathlib import Path

import pytest

from os_autoinst.osutils import (
    attempt,
    dd_gen_params,
    find_bin,
    gen_params,
    port_details,
    quote,
    qv,
    run,
    run_diag,
    runcmd,
    runcmd_out,
    wait_attempt,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 2 3", ["1", "2", "3"]),
        ("1\n            2\n            3", ["1", "2", "3"]),
        ("3 45 5", ["3", "45", "5"]),
        ("   ", []),
    ],
    ids=["plain", "indented-newlines", "words", "whitespace-only"],
)
def test_qv_splits_words(text: str, expected: list[str]) -> None:
    assert qv(text) == expected


@pytest.mark.parametrize(
    ("params", "argument", "parameter", "kwargs", "expected"),
    [
        (["-foo", "bar"], "test", "1", {}, ["-foo", "bar", "-test", "1"]),
        (["-foo", "bar"], "test", None, {}, ["-foo", "bar"]),
        (["-foo", "bar"], "test", "", {}, ["-foo", "bar"]),
        (["-foo", "bar"], "test", [1, 2, 3], {}, ["-foo", "bar", "-test", "1,2,3"]),
        (["!!foo", "bar"], "test", [1, 2, 3], {"prefix": "!!"}, ["!!foo", "bar", "!!test", "1,2,3"]),
        (
            ["-kernel", "vmlinuz"],
            "append",
            "ro root=/dev/sda1",
            {},
            ["-kernel", "vmlinuz", "-append", "'ro root=/dev/sda1'"],
        ),
        (
            ["-kernel", "vmlinuz"],
            "append",
            "ro root=/dev/sda1",
            {"no_quotes": True},
            ["-kernel", "vmlinuz", "-append", "ro root=/dev/sda1"],
        ),
        (
            ["-kernel", "vmlinuz"],
            "append",
            "ro root=/dev/sda1",
            {"no_quotes": True, "prefix": "--"},
            ["-kernel", "vmlinuz", "--append", "ro root=/dev/sda1"],
        ),
        (["-foo"], "test", "1", {"prefix": ""}, ["-foo", "-test", "1"]),
    ],
    ids=[
        "scalar",
        "falsy-none",
        "falsy-empty",
        "array",
        "custom-prefix",
        "quoted",
        "no-quotes",
        "no-quotes-prefix",
        "empty-prefix",
    ],
)
def test_gen_params(
    params: list[str],
    argument: str,
    parameter: object,
    kwargs: dict[str, object],
    expected: list[str],
) -> None:
    gen_params(params, argument, parameter, **kwargs)  # type: ignore[arg-type]
    assert params == expected


@pytest.mark.parametrize(
    ("params", "argument", "parameter", "expected"),
    [
        (["--foo", "bar"], "test", "1", ["--foo", "bar", "--test", "1"]),
        (["--foo", "bar"], "test", None, ["--foo", "bar"]),
        (["--foo", "bar"], "test", [1, 2, 3], ["--foo", "bar", "--test", "1,2,3"]),
    ],
    ids=["scalar", "falsy", "array"],
)
def test_dd_gen_params(params: list[str], argument: str, parameter: object, expected: list[str]) -> None:
    dd_gen_params(params, argument, parameter)
    assert params == expected


def test_find_bin_reports_executable_only(tmp_path: Path) -> None:
    target = tmp_path / "test"
    target.write_text("testfile", encoding="utf-8")
    target.chmod(0o755)
    assert find_bin(tmp_path, "test") == target

    plain = tmp_path / "test2"
    plain.write_text("testfile", encoding="utf-8")
    assert find_bin(tmp_path, "test2") is None
    assert find_bin(tmp_path, "test3") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("foo", "'foo'"), ("bar bar", "'bar bar'"), ("foobar bar", "'foobar bar'"), ("ha,geo,sdk", "'ha,geo,sdk'")],
    ids=["word", "space", "concatenated", "commas"],
)
def test_quote_wraps_single_quotes(value: str, expected: str) -> None:
    assert quote(value) == expected


def test_run_and_runcmd_report_status_and_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("echo", "hello") == (0, "hello")
    assert capsys.readouterr().err.count("running `echo hello`") == 1

    image = tmp_path / "image.qcow2"
    assert runcmd("touch", str(image)) == 0
    assert runcmd("rm", str(image)) == 0
    with pytest.raises(RuntimeError, match=r"runcmd 'ls .*' failed with exit code \d+.*No such file or directory"):
        runcmd("ls", str(image))


def test_runcmd_out_logs_output_and_returns_tuple(capsys: pytest.CaptureFixture[str]) -> None:
    assert runcmd_out("echo", "payload") == (0, "payload")
    assert runcmd("echo", "payload") == 0
    err = capsys.readouterr().err
    assert err.count("payload") >= 2


def test_runcmd_out_failure_without_output() -> None:
    with pytest.raises(RuntimeError, match=r"failed with exit code 1$"):
        runcmd_out("false")


def test_run_diag_returns_output_and_never_raises(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_diag("echo", "foo") == "foo"
    assert run_diag("echo foo 1>&2") == "foo"
    false_output = run_diag("false")
    assert false_output is not None
    assert len(false_output) == 0
    assert run_diag("/I_do_not_exists") is None
    assert re.fullmatch(r"foo\d+bar", run_diag('echo "foo$$bar"') or "")
    assert re.fullmatch(r"foo\d+bar", run_diag('echo "foo$$bar" 1>&2') or "")
    err = capsys.readouterr().err
    assert "Fatal error in command `/I_do_not_exists`" in err
    assert "terminated with 0\n  foo" in err


def test_wait_attempt_honours_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSUTILS_WAIT_ATTEMPT_INTERVAL", "0")
    wait_attempt()


def test_attempt_retries_positional(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSUTILS_WAIT_ATTEMPT_INTERVAL", "0")
    monkeypatch_value = {"value": 0}

    def condition() -> bool:
        return monkeypatch_value["value"] == 5

    def cb() -> None:
        monkeypatch_value["value"] += 1

    attempt(5, condition, cb)
    assert monkeypatch_value["value"] == 5
    assert "Waiting for 0 attempts" in capsys.readouterr().err


def test_attempt_accepts_named_arguments_and_fallback(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OSUTILS_WAIT_ATTEMPT_INTERVAL", "0")
    state = {"value": 0}
    attempt({
        "attempts": 6,
        "condition": lambda: state["value"] == 7,
        "cb": lambda: state.__setitem__("value", state["value"] + 1),
        "or": lambda: state.__setitem__("value", 42),
    })
    assert state["value"] == 42
    assert "Finished after 6 attempts" in capsys.readouterr().err


def test_attempt_skips_loop_when_condition_holds(capsys: pytest.CaptureFixture[str]) -> None:
    attempt(3, lambda: True, lambda: pytest.fail("callback must not run"))
    assert "Finished after 0 attempts" in capsys.readouterr().err


def test_port_details_reports_matching_lines(mocker) -> None:
    mocker.patch(
        "os_autoinst.osutils.subprocess.run",
        return_value=mocker.Mock(stdout=b"LISTEN 0 5 127.0.0.1:15222\nLISTEN 0 5 127.0.0.1:80\n"),
    )
    assert port_details(15222) == "LISTEN 0 5 127.0.0.1:15222\n"
    assert port_details(9999) == "no details found"
