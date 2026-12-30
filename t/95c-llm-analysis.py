# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

from os_autoinst import vars
from os_autoinst.isotovideo import llm_analysis


@pytest.fixture(autouse=True)
def clean_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.clear_vars()
    monkeypatch.chdir(tmp_path)


def write_results(directory: Path, results: list[object]) -> None:
    directory.mkdir(exist_ok=True)
    for old in directory.glob("result-*.json"):
        old.unlink()
    for index, result in enumerate(results, start=1):
        if isinstance(result, str):
            (directory / f"result-{index}.json").write_text(result, encoding="utf-8")
        else:
            (directory / f"result-{index}.json").write_text(json.dumps(result), encoding="utf-8")


def test_gather_context(tmp_path: Path) -> None:
    results = tmp_path / "testresults"
    write_results(results, [{"name": "first", "result": "fail"}, {"name": "second", "result": "ok"}])
    assert llm_analysis.gather_context(results) is not None
    write_results(results, [{"name": "first", "result": "fail"}, {"name": "second", "result": "fail"}])
    context = llm_analysis.gather_context(results)
    assert context is not None
    assert context["failed_tests"] == "first, second"
    assert context["distri"] == "unknown"

    write_results(results, [{"result": "fail"}])
    (results / "result-1.json").write_text('{"result": "fail"}', encoding="utf-8")
    context = llm_analysis.gather_context(results)
    assert context is not None
    assert context["failed_tests"] == "1"

    (results / "result-broken.json").write_text("not json", encoding="utf-8")
    (results / "result-not-a-dict.json").write_text("[]", encoding="utf-8")
    assert llm_analysis.gather_context(results) is not None

    (results / "result-.json").write_text('{"result": "fail"}', encoding="utf-8")
    assert llm_analysis.gather_context(results) is not None
    write_results(results, [{"name": "only", "result": "ok"}])
    assert llm_analysis.gather_context(results) is None


def test_gather_context_tails_and_truncation(tmp_path: Path) -> None:
    results = tmp_path / "testresults"
    write_results(results, [{"name": "first", "result": "fail"}])
    (results / "autoinst-log.txt").write_text("\n".join(f"L{i}" for i in range(300)), encoding="utf-8")
    (results / "serial0").write_text("\n".join(f"S{i}" for i in range(150)), encoding="utf-8")
    context = llm_analysis.gather_context(results)
    assert context is not None
    assert len(context["log_tail"].split("\n")) == 200
    assert len(context["serial_tail"].split("\n")) == 100

    (results / "autoinst-log.txt").write_text("", encoding="utf-8")
    context = llm_analysis.gather_context(results)
    assert context is not None
    assert context["log_tail"] == ""


def test_get_file_tail(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("a\nb\nc\n", encoding="utf-8")
    assert llm_analysis._get_file_tail("file", tmp_path, 2) == "b\nc"
    assert llm_analysis._get_file_tail(str(tmp_path / "file"), tmp_path, 1) == "c"
    assert llm_analysis._get_file_tail("missing", tmp_path, 1) == ""


def test_build_prompt_truncation() -> None:
    context = {
        "distri": "D",
        "version": "V",
        "arch": "A",
        "failed_tests": "F",
        "log_tail": "L",
        "serial_tail": "S",
    }
    prompt = llm_analysis.build_prompt(context)
    assert "D V A" in prompt
    assert "F" in prompt and "L" in prompt and "S" in prompt

    long = "A" * 10_000
    context["log_tail"] = long
    context["serial_tail"] = long
    prompt = llm_analysis.build_prompt(context)
    assert len(prompt) < 17_000
    assert "sentences answering" in prompt


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def test_query_llm_api(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
    monkeypatch.setattr(llm_analysis.urllib.request, "urlopen", lambda request, timeout: FakeResponse(body))
    assert llm_analysis.query_llm_api("p", "http://example.com", "m") == "OK"

    monkeypatch.setattr(
        llm_analysis.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(urllib.error.HTTPError("u", 500, "bad", None, None)),
    )
    assert "status 500" in llm_analysis.query_llm_api("p", "http://example.com", "m")

    monkeypatch.setattr(
        llm_analysis.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(urllib.error.URLError("timeout")),
    )
    assert llm_analysis.query_llm_api("p", "http://example.com", "m") == "Error: timeout"

    monkeypatch.setattr(
        llm_analysis.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(urllib.error.URLError(None)),
    )
    assert llm_analysis.query_llm_api("p", "http://example.com", "m") == "Error: Connection failed"

    monkeypatch.setattr(
        llm_analysis.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(b"not json"),
    )
    assert (
        llm_analysis.query_llm_api("p", "http://example.com", "m") == "Error: Unexpected response format from LLM API."
    )

    for payload in ({"choices": []}, {"malformed": 1}, {"choices": [{"message": {}}]}):
        monkeypatch.setattr(
            llm_analysis.urllib.request,
            "urlopen",
            lambda request, timeout, payload=payload: FakeResponse(json.dumps(payload).encode()),
        )
        assert (
            llm_analysis.query_llm_api("p", "http://example.com", "m")
            == "Error: Unexpected response format from LLM API."
        )


def test_query_llm_cmd(monkeypatch: pytest.MonkeyPatch) -> None:
    def complete(stdout: str = "", stderr: str = "", code: int = 0) -> object:
        return subprocess.CompletedProcess("cmd", code, stdout, stderr)

    monkeypatch.setattr(llm_analysis.subprocess, "run", lambda *args, **kwargs: complete("Out"))
    assert llm_analysis.query_llm_cmd("p", "c") == "Out"

    monkeypatch.setattr(llm_analysis.subprocess, "run", lambda *args, **kwargs: complete("", "", 1))
    assert "exited with 256" in llm_analysis.query_llm_cmd("p", "c")

    monkeypatch.setattr(llm_analysis.subprocess, "run", lambda *args, **kwargs: complete("Out", "Err", 1))
    assert "Err" in llm_analysis.query_llm_cmd("p", "c")

    monkeypatch.setattr(llm_analysis.subprocess, "run", lambda *args, **kwargs: complete("", ""))
    assert llm_analysis.query_llm_cmd("p", "c") == "Error: Command produced no output."

    monkeypatch.setattr(llm_analysis.subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("dead")))
    assert "Command failed - dead" in llm_analysis.query_llm_cmd("p", "c")

    monkeypatch.setattr(
        llm_analysis.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("cmd", 1)),
    )
    assert "Command failed" in llm_analysis.query_llm_cmd("p", "c")


def test_run_routes_and_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    results = tmp_path / "testresults"
    write_results(results, [{"name": "first", "result": "fail"}])
    monkeypatch.setattr(llm_analysis, "build_prompt", lambda context: "P")
    monkeypatch.setattr(llm_analysis, "query_llm_api", lambda prompt, url, model: "api")
    monkeypatch.setattr(llm_analysis, "query_llm_cmd", lambda prompt, cmd: "cmd")

    vars.set_var("LLM_FAILURE_ANALYSIS_CMD", None)
    llm_analysis.run(results)
    assert (results / "llm-failure-analysis.txt").read_text() == "api"

    vars.set_var("LLM_FAILURE_ANALYSIS_CMD", "c")
    llm_analysis.run(results)
    assert (results / "llm-failure-analysis.txt").read_text() == "cmd"

    monkeypatch.setattr(llm_analysis, "gather_context", lambda directory: None)
    llm_analysis.run(results)


def test_run_writes_analysis_as_utf8(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    results = tmp_path / "testresults"
    write_results(results, [{"name": "first", "result": "fail"}])
    monkeypatch.setattr(llm_analysis, "build_prompt", lambda context: "P")
    monkeypatch.setattr(llm_analysis, "query_llm_api", lambda prompt, url, model: "Grüße — 日本語")
    vars.set_var("LLM_FAILURE_ANALYSIS_CMD", None)
    llm_analysis.run(results)
    assert (results / "llm-failure-analysis.txt").read_bytes().decode("utf-8") == "Grüße — 日本語"


def test_run_uses_configured_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    results = tmp_path / "testresults"
    write_results(results, [{"name": "first", "result": "fail"}])
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        llm_analysis, "query_llm_api", lambda prompt, url, model: calls.append((prompt, url, model)) or "x"
    )
    vars.set_var("LLM_FAILURE_ANALYSIS_URL", "http://example.com")
    vars.set_var("LLM_FAILURE_ANALYSIS_MODEL", "model")
    llm_analysis.run(results)
    assert calls[0][1:] == ("http://example.com", "model")

    calls.clear()
    vars.set_var("LLM_FAILURE_ANALYSIS_URL", None)
    vars.set_var("LLM_FAILURE_ANALYSIS_MODEL", None)
    llm_analysis.run(results)
    assert calls[0][1:] == (llm_analysis.DEFAULT_URL, llm_analysis.DEFAULT_MODEL)
