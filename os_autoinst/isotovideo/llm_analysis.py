# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""LLM failure analysis ported from ``OpenQA/Isotovideo/LLMAnalysis.pm``."""

from __future__ import annotations

import json
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import urllib.error
import urllib.request
from pathlib import Path

from os_autoinst import log
from os_autoinst import vars as runtime_vars

MAX_PAYLOAD_SIZE = 8000
DEFAULT_URL = "http://localhost:8080/v1/chat/completions"
DEFAULT_MODEL = "gemma-4-26B-A4B-it"
ANALYSIS_FILE = "llm-failure-analysis.txt"
COMMAND_TIMEOUT = 300


def _get_file_tail(filename: str, result_dir: str | Path, max_lines: int) -> str:
    target = Path(filename)
    if not target.exists():
        target = Path(result_dir, filename)
    if not target.exists():
        return ""
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:])


def gather_context(result_dir: str | Path) -> dict[str, str] | None:
    """Collect failed test names and log tails for the analysis prompt."""
    failed_tests: list[str] = []
    for result_file in sorted(Path(result_dir).glob("result-*.json")):
        try:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or payload.get("result") != "fail":
            continue
        name = payload.get("name")
        if not name:
            name = result_file.stem.removeprefix("result-")
        if name:
            failed_tests.append(str(name))
    if not failed_tests:
        return None
    return {
        "failed_tests": ", ".join(failed_tests),
        "log_tail": _get_file_tail("autoinst-log.txt", result_dir, 200),
        "serial_tail": _get_file_tail("serial0", result_dir, 100),
        "distri": str(runtime_vars.get_var("DISTRI") or "unknown"),
        "version": str(runtime_vars.get_var("VERSION") or "unknown"),
        "arch": str(runtime_vars.get_var("ARCH") or "unknown"),
    }


def build_prompt(context: dict[str, str]) -> str:
    """Build the fixed analysis prompt with request-specific context."""
    log_tail = context["log_tail"]
    serial_tail = context["serial_tail"]
    if len(log_tail) > MAX_PAYLOAD_SIZE:
        log_tail = log_tail[-MAX_PAYLOAD_SIZE:]
    if len(serial_tail) > MAX_PAYLOAD_SIZE:
        serial_tail = serial_tail[-MAX_PAYLOAD_SIZE:]
    return (
        f"You are analyzing an automated test run of {context['distri']} {context['version']} {context['arch']}.\n"
        f"The following tests failed: {context['failed_tests']}.\n\n"
        f"Relevant log tail:\n{log_tail}\n\n"
        f"Serial output tail:\n{serial_tail}\n\n"
        "Provide exactly 2-3 sentences answering:\n"
        "1. Why did the tests fail?\n"
        "2. What should be done to prevent these failures?\n"
        "3. Is this likely a product regression or a test infrastructure problem\n"
        "   (false positive)?\n"
    )


def query_llm_api(prompt: str, url: str, model: str) -> str:
    """Post the prompt to an OpenAI-compatible chat completions endpoint."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.3}).encode()
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})  # ruff: ignore[suspicious-url-open-usage]
    try:
        with urllib.request.urlopen(request, timeout=COMMAND_TIMEOUT) as response:  # ruff: ignore[suspicious-url-open-usage]
            payload = json.loads(response.read())
    except urllib.error.HTTPError as err:
        return f"Error: HTTP API failed with status {err.code}"
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", None) or "Connection failed"
        return f"Error: {reason}"
    except json.JSONDecodeError:
        return "Error: Unexpected response format from LLM API."
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return "Error: Unexpected response format from LLM API."
    return str(content)


def query_llm_cmd(prompt: str, cmd: str) -> str:
    """Run an external command with the prompt on stdin."""
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            shlex.split(cmd),
            input=prompt,
            capture_output=True,
            text=True,
            check=False,
            timeout=COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return f"Error: Command failed - {err}"
    if completed.returncode != 0:
        return f"Error: Command exited with {completed.returncode << 8} - {completed.stderr or completed.stdout or ''}"
    return completed.stdout or completed.stderr or "Error: Command produced no output."


def run(result_dir: str | Path) -> None:
    """Analyze failed results and store the answer next to them."""
    context = gather_context(result_dir)
    if context is None:
        return
    log.diag("Starting LLM Analysis…")
    prompt = build_prompt(context)
    command = runtime_vars.get_var("LLM_FAILURE_ANALYSIS_CMD")
    if command:
        output = query_llm_cmd(prompt, str(command))
    else:
        url = str(runtime_vars.get_var("LLM_FAILURE_ANALYSIS_URL") or DEFAULT_URL)
        model = str(runtime_vars.get_var("LLM_FAILURE_ANALYSIS_MODEL") or DEFAULT_MODEL)
        output = query_llm_api(prompt, url, model)
    path = Path(result_dir, ANALYSIS_FILE)
    path.write_text(output, encoding="utf-8")
    log.diag(f"LLM Analysis:\n{output}\nSaved to {path}")
