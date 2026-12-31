# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Differential acceptance checker for openQA job artifacts."""

# ruff: file-ignore[invalid-function-name, subprocess-without-shell-equals-true, suspicious-subprocess-import]
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "job-diff"
LOADER = importlib.machinery.SourceFileLoader("job_diff", str(TOOL))
SPEC = importlib.util.spec_from_loader("job_diff", LOADER)
assert SPEC
job_diff = importlib.util.module_from_spec(SPEC)
sys.modules["job_diff"] = job_diff
LOADER.exec_module(job_diff)


def write_snapshot(
    directory: Path,
    *,
    details,
    log="",
    variables=None,
    thumbs=None,
    artifacts=None,
):
    """Write one complete fixture snapshot."""
    directory.mkdir(parents=True)
    (directory / "details.json").write_text(json.dumps(details), encoding="utf-8")
    (directory / "autoinst-log.txt").write_text(log, encoding="utf-8")
    (directory / "vars.json").write_text(json.dumps(variables or {}), encoding="utf-8")
    (directory / "thumbs.json").write_text(json.dumps(thumbs or {}), encoding="utf-8")
    (directory / "artifacts.json").write_text(json.dumps(artifacts or {}), encoding="utf-8")


def write_fixtures(tmp_path, *, our, ref):
    """Write matching our/ref fixture trees and return their root."""
    write_snapshot(tmp_path / "our", **our)
    write_snapshot(tmp_path / "ref", **ref)
    return tmp_path


def result_for(results, check, key):
    """Return the one result with the requested check and key."""
    return next(result for result in results if result.check == check and result.key == key)


def artifact_statuses(**overrides):
    """Return HEAD statuses for every artifact, all present unless overridden."""
    statuses = dict.fromkeys(job_diff.ARTIFACTS, 200)
    statuses.update(overrides)
    return statuses


def test_extract_details_accepts_the_api_job_wrapper_and_bare_entries():
    job_response = {"job": {"testresults": [{"name": "boot", "details": [{"screenshot": "a.png"}]}]}}
    bare_entries = [{"screenshot": "a.png"}]

    assert job_diff.extract_details(job_response) == [{"name": "boot", "details": [{"screenshot": "a.png"}]}]
    assert job_diff.extract_details(bare_entries) == [{"name": "job", "details": bare_entries}]


def test_extract_details_rejects_a_response_without_modules():
    with pytest.raises(job_diff.JobDiffError, match="no modules"):
        job_diff.extract_details({"unrelated": []})


def test_timestamp_suffix_difference_is_a_diff():
    results = job_diff.compare_logs("[2026-01-01T00:00:00+00:00] x\n", "[2026-01-01T00:00:00Z] x\n")

    result = result_for(results, "log.timestamp", "timestamp-suffix")
    assert result.status == "diff"
    assert result.detail == "our=offset:1 ref=Z:1"


def test_equal_log_classes_pass():
    log = (
        "[2026-01-01T00:00:00Z] [debug] <<< testapi::foo\n"
        "[step:boot,1] tests/boot.pm:1 called utils::wait\n"
        "[warn] warning\n"
    )

    results = job_diff.compare_logs(log, log)

    assert all(result.status == "ok" for result in results)


def test_call_prefix_classes_are_compared():
    ours = "<<< os_autoinst.foo\n>>> os_autoinst.bar\n"
    reference = "<<< testapi::foo\n>>> testapi::bar\n"

    results = job_diff.compare_logs(ours, reference)

    assert result_for(results, "log.call-prefix", "testapi-in").status == "diff"
    assert result_for(results, "log.call-prefix", "os-autoinst-in").status == "diff"
    assert result_for(results, "log.call-prefix", "testapi-out").status == "diff"
    assert result_for(results, "log.call-prefix", "os-autoinst-out").status == "diff"


def test_broadcast_and_step_marker_counts_are_compared():
    ours = job_diff.BROADCAST + "\n" + job_diff.BROADCAST + "\n[step:boot,1]\n[step:boot,2]\n"
    reference = "[step:boot,1] tests/boot.pm:1 called utils::wait\n[step:boot,2] tests/boot.pm:2 called utils::wait\n"

    results = job_diff.compare_logs(ours, reference)

    assert result_for(results, "log.broadcast", "broadcast").status == "diff"
    assert result_for(results, "log.step-marker", "empty-step").status == "diff"
    assert result_for(results, "log.step-marker", "called-step").status == "diff"


def test_warn_and_error_counts_are_compared():
    results = job_diff.compare_logs("[warn] one\n[error] two\n", "[warn] one\n")

    assert result_for(results, "log.warn", "warn").status == "ok"
    assert result_for(results, "log.error", "error").status == "diff"


def test_screenshot_cadence_is_reported_not_failed():
    ours = [{"name": "boot", "details": [{"screenshot": "a.png"}, {"screenshot": "b.png"}]}]
    reference = [{"name": "boot", "details": [{"screenshot": "a.png"}]}]

    result = result_for(job_diff.compare_details(ours, reference), "details.screenshot", "boot")

    assert result.status == "report"
    assert result.detail == "our=2 ref=1 delta=+1"


def test_text_and_needle_detail_counts_are_compared():
    ours = [{"name": "boot", "details": [{"text": "a.txt", "needles": [{"name": "n1"}, {"name": "n2"}]}]}]
    reference = [{"name": "boot", "details": [{"text": "a.txt", "needles": [{"name": "n1"}]}]}]

    results = job_diff.compare_details(ours, reference)

    assert result_for(results, "details.text", "boot").status == "ok"
    assert result_for(results, "details.needle", "boot").status == "diff"


def test_detail_field_set_delta_is_reported():
    ours = [{"name": "boot", "details": [{"screenshot": "a.png", "tags": ["x"]}]}]
    reference = [{"name": "boot", "details": [{"screenshot": "a.png", "tags": ["x"], "title": "wait_serial"}]}]

    result = result_for(job_diff.compare_details(ours, reference), "details.fields", "boot/title")

    assert result.status == "diff"
    assert result.detail == "our=absent ref=present"


def test_missing_and_extra_detail_modules_are_reported():
    ours = [{"name": "boot", "details": []}, {"name": "extra", "details": []}]
    reference = [{"name": "boot", "details": []}, {"name": "login", "details": []}]

    results = job_diff.compare_details(ours, reference)

    assert result_for(results, "details.module", "login").detail == "our=absent ref=present"
    assert result_for(results, "details.module", "extra").detail == "our=present ref=absent"


def test_missing_thumbnail_where_reference_has_it_is_a_diff():
    ours = [{"name": "boot", "details": [{"screenshot": "boot-1.png"}]}]
    reference = [{"name": "boot", "details": [{"screenshot": "boot-1.png"}]}]

    result = result_for(
        job_diff.check_thumbnails(ours, reference, {"boot-1.png": 404}, {"boot-1.png": 200}),
        "thumbnails.status",
        "boot-1.png",
    )

    assert result.status == "diff"
    assert "reference has it" in result.detail


def test_present_thumbnails_pass():
    modules = [{"name": "boot", "details": [{"screenshot": "boot-1.png"}]}]

    result = job_diff.check_thumbnails(modules, modules, {"boot-1.png": 200}, {"boot-1.png": 200})[0]

    assert result.status == "ok"
    assert result.key == "all"
    assert result.detail == "checked=1"


def test_thumbnail_missing_on_both_sides_is_still_a_diff():
    modules = [{"name": "boot", "details": [{"screenshot": "boot-1.png"}]}]

    result = job_diff.check_thumbnails(modules, modules, {}, {})[0]

    assert result.status == "diff"
    assert result.detail == "our=absent ref=absent"


def test_artifact_presence_differences_are_reported():
    ours = artifact_statuses(**{"serial0.txt": 200})
    reference = artifact_statuses(**{"serial0.txt": 404})

    results = job_diff.check_artifacts(ours, reference)

    assert result_for(results, "artifacts.presence", "serial0.txt").status == "diff"
    assert result_for(results, "artifacts.presence", "vars.json").status == "ok"


def test_vars_missing_and_extra_keys_are_reported():
    results = job_diff.check_vars({"A": 1, "C": 3}, {"A": 1, "B": 2})

    assert result_for(results, "vars.keys", "B").detail == "our=absent ref=present"
    assert result_for(results, "vars.keys", "C").detail == "our=present ref=absent"


def test_equal_vars_keys_pass():
    result = job_diff.check_vars({"A": 1}, {"A": 2})[0]

    assert result.status == "ok"
    assert result.detail == "common=1"


def test_non_strict_exits_zero_for_an_unexplained_difference(tmp_path, capsys):
    fixtures = write_fixtures(
        tmp_path,
        our={"details": [], "log": "[2026-01-01T00:00:00+00:00] x\n"},
        ref={"details": [], "log": "[2026-01-01T00:00:00Z] x\n"},
    )

    assert job_diff.main(["--our", "1", "--ref", "2", "--fixtures", str(fixtures)]) == 0
    output = capsys.readouterr().out
    assert "log.timestamp: diff key=timestamp-suffix" in output
    assert "Result: 1 unexplained difference(s)" in output


def test_strict_exits_one_for_an_unexplained_difference(tmp_path, capsys):
    fixtures = write_fixtures(
        tmp_path,
        our={"details": [], "log": "[2026-01-01T00:00:00+00:00] x\n"},
        ref={"details": [], "log": "[2026-01-01T00:00:00Z] x\n"},
    )

    assert job_diff.main(["--our", "1", "--ref", "2", "--fixtures", str(fixtures), "--strict"]) == 1
    assert "Result: 1 unexplained difference(s)" in capsys.readouterr().out


def test_allowlist_accepts_a_difference_by_check_and_key(tmp_path, capsys):
    fixtures = write_fixtures(
        tmp_path,
        our={"details": [], "log": "[2026-01-01T00:00:00+00:00] x\n"},
        ref={"details": [], "log": "[2026-01-01T00:00:00Z] x\n"},
    )
    allowlist = tmp_path / "allow.json"
    allowlist.write_text(json.dumps({"log.timestamp": ["timestamp-suffix"]}), encoding="utf-8")

    code = job_diff.main([
        "--our",
        "1",
        "--ref",
        "2",
        "--fixtures",
        str(fixtures),
        "--strict",
        "--allow",
        str(allowlist),
    ])

    assert code == 0
    output = capsys.readouterr().out
    assert "log.timestamp: allowed key=timestamp-suffix" in output
    assert "Result: matches reference" in output


def test_screenshot_cadence_never_trips_strict_mode(tmp_path):
    details = [{"name": "boot", "details": [{"screenshot": "a.png"}, {"screenshot": "b.png"}]}]
    reference = [{"name": "boot", "details": [{"screenshot": "a.png"}]}]
    fixtures = write_fixtures(
        tmp_path,
        our={"details": details, "thumbs": {"a.png": 200, "b.png": 200}},
        ref={"details": reference, "thumbs": {"a.png": 200}},
    )

    code = job_diff.main(["--our", "1", "--ref", "2", "--fixtures", str(fixtures), "--strict"])

    assert code == 0


def test_fixture_snapshot_reads_all_required_files(tmp_path):
    root = tmp_path / "fixtures"
    write_snapshot(
        root / "our",
        details=[{"name": "boot", "details": [{"screenshot": "a.png"}]}],
        log="our log",
        variables={"FOO": "bar"},
        thumbs={"a.png": 200},
        artifacts={"serial0.txt": 200},
    )

    snapshot = job_diff.load_snapshot("1", "http://unused", root, "our")

    assert snapshot.details == [{"name": "boot", "details": [{"screenshot": "a.png"}]}]
    assert snapshot.log == "our log"
    assert snapshot.variables == {"FOO": "bar"}
    assert snapshot.thumbs == {"a.png": 200}
    assert snapshot.artifacts == {"serial0.txt": 200}


def test_fixture_snapshot_reports_a_missing_file(tmp_path):
    directory = tmp_path / "our"
    directory.mkdir()
    (directory / "details.json").write_text("[]", encoding="utf-8")

    with pytest.raises(job_diff.JobDiffError, match=r"autoinst-log\.txt"):
        job_diff.load_snapshot("1", "http://unused", tmp_path, "our")


def test_allowlist_accepts_object_string_and_list_entries(tmp_path):
    path = tmp_path / "allow.json"
    path.write_text(json.dumps({"a": {"key": "why"}, "b": "value", "c": ["x"]}), encoding="utf-8")

    assert job_diff.load_allowlist(path) == {"a": {"key"}, "b": {"value"}, "c": {"x"}}


def test_allowlist_rejects_a_non_object(tmp_path):
    path = tmp_path / "allow.json"
    path.write_text("[]", encoding="utf-8")

    with pytest.raises(job_diff.JobDiffError, match="must contain an object"):
        job_diff.load_allowlist(path)


def test_cli_tool_runs_as_a_script(tmp_path):
    fixtures = write_fixtures(tmp_path, our={"details": []}, ref={"details": []})

    completed = subprocess.run(
        [str(TOOL), "--our", "1", "--ref", "2", "--fixtures", str(fixtures)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0
    assert "Result: matches reference" in completed.stdout


def respond_to_job(handler):
    """Answer one request for the test job."""
    path = handler.path
    if path == "/api/v1/jobs/42":
        handler.send_json({"job": {"id": 42}})
    elif path == "/api/v1/jobs/42/details":
        handler.send_json({
            "job": {
                "id": 42,
                "testresults": [{"name": "boot", "details": [{"screenshot": "boot-1.png", "result": "ok"}]}],
            }
        })
    elif path == "/tests/42/file/autoinst-log.txt":
        handler.send_text("reference log")
    elif path == "/tests/42/file/vars.json":
        handler.send_json({"FOO": "bar"})
    elif path.startswith(("/tests/42/images/thumb/", "/tests/42/file/")):
        handler.send_status(200)
    else:
        handler.send_status(404)


def make_job_handler(requests):
    """Build a request handler that records into the given list."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(("GET", self.path))
            respond_to_job(self)

        def do_HEAD(self):
            requests.append(("HEAD", self.path))
            respond_to_job(self)

        def send_json(self, payload):
            self.send_text(json.dumps(payload), "application/json")

        def send_text(self, text, content_type="text/plain"):
            body = text.encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_status(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture
def job_server():
    """Serve one openQA job with real HTTP and record every request.

    Yields:
        The host URL and the recorded request list.

    """
    requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_job_handler(requests))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requests
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_fetch_live_reads_the_api_details_files_and_head_checks(job_server):
    host, requests = job_server

    snapshot = job_diff.load_snapshot("42", host, None, "our")

    assert snapshot.details[0]["name"] == "boot"
    assert snapshot.log == "reference log"
    assert snapshot.variables == {"FOO": "bar"}
    assert snapshot.thumbs == {"boot-1.png": 200}
    assert snapshot.artifacts == dict.fromkeys(job_diff.ARTIFACTS, 200)
    expected = {
        ("GET", "/api/v1/jobs/42"),
        ("GET", "/api/v1/jobs/42/details"),
        ("GET", "/tests/42/file/autoinst-log.txt"),
        ("GET", "/tests/42/file/vars.json"),
        ("HEAD", "/tests/42/images/thumb/boot-1.png"),
        ("HEAD", "/tests/42/file/serial0.txt"),
    }
    assert expected <= set(requests)


def test_fetch_live_reports_a_failed_get(job_server):
    host, _requests = job_server

    with pytest.raises(job_diff.JobDiffError, match="GET /api/v1/jobs/404 returned 404"):
        job_diff.load_snapshot("404", host, None, "our")


def test_head_returns_error_status_without_raising(job_server):
    host, _requests = job_server

    assert job_diff.Fetcher(host).head("/missing") == 404


def test_fetcher_sends_user_agent_and_accept_headers():
    headers = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            headers.append(self.headers)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host = f"http://127.0.0.1:{server.server_address[1]}"
        job_diff.Fetcher(host).request("GET", "/tests/42/file/vars.json")
    finally:
        server.shutdown()
        thread.join()
        server.server_close()

    assert headers[0].get("User-Agent") == "os-autoinst-job-diff/1"
    assert headers[0].get("Accept") == "*/*"
