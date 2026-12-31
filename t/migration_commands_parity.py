# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Route table and normalisation for the command server parity tests.

Every route is driven against the legacy Perl server and the Python server, and
both answers are compared after normalisation.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from migration_commands_servers import DATA_DIR, JOB, http_request, workdir_vars

TOKEN_MARKER = "<TOKEN>"
UNSET = object()


def multipart_body(
    fields: dict[str, str],
    files: dict[str, tuple[str, bytes]],
) -> tuple[str, bytes]:
    """Build one multipart/form-data request body."""
    boundary = "----os-autoinst-parity-boundary"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode(),
            ],
        )
    for name, (filename, content) in files.items():
        chunks.extend(
            [
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode(),
            ],
        )
        chunks.extend((content, b"\r\n"))
    chunks.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def parse_cpio(data: bytes) -> dict[str, bytes]:
    """Return name to content for a newc CPIO archive."""
    entries: dict[str, bytes] = {}
    position = 0
    while position < len(data):
        header = data[position : position + 110]
        assert header[:6] == b"070701", header[:6]
        sizes = [int(header[6 + index * 8 : 14 + index * 8], 16) for index in range(13)]
        file_size, name_size = sizes[6], sizes[11]
        name = data[position + 110 : position + 109 + name_size].decode()
        position += 110 + name_size
        position += -position % 4
        content = data[position : position + file_size]
        position += file_size
        position += -position % 4
        if name == "TRAILER!!!":
            break
        entries[name] = content
    return entries


def expected_tree(base: Path) -> dict[str, bytes]:
    """Return the CPIO view of a directory."""
    entries = {}
    for path in sorted(base.rglob("*")):
        if path.is_file():
            entries[f"data/{path.relative_to(base).as_posix()}"] = path.read_bytes()
    return entries


def normalize_body(content_type: str, raw: bytes) -> object:
    """Normalise a response body for comparison."""
    if "application/json" in content_type:
        return replace_token(json.loads(raw))
    if "application/x-cpio" in content_type:
        return parse_cpio(raw)
    if "text/html" in content_type:
        text = raw.decode(errors="replace")
        if text.lstrip().startswith("<!DOCTYPE"):
            return "<html>"
        return normalize_message(text)
    if content_type.startswith("text/"):
        return normalize_message(raw.decode(errors="replace"))
    return raw


def normalize_message(text: str) -> object:
    """Normalise a text body that may carry a system error detail."""
    prefix = "Unable to create directory for upload: "
    if text.startswith(prefix):
        return f"{prefix}<error>"
    return text


def replace_token(value: object) -> object:
    """Replace command tokens everywhere in a decoded JSON value."""
    if isinstance(value, dict):
        return {key: TOKEN_MARKER if key == "json_cmd_token" else replace_token(item) for key, item in value.items()}
    if isinstance(value, list):
        return [replace_token(item) for item in value]
    return value


@dataclass
class HttpCase:
    """One row of the route table."""

    name: str
    method: str
    path: str
    status: int
    body: bytes | None = None
    form: tuple[dict[str, str], dict[str, tuple[str, bytes]]] | None = None
    created: tuple[str, ...] = ()
    expect_type: str | None = None
    expect_body: object = UNSET


@dataclass
class HttpResult:
    """Normalised answer of one implementation for one row."""

    status: int
    content_type: str
    body: object
    created: dict[str, bytes | None] = field(default_factory=dict)


HTTP_CASES: list[HttpCase] = [
    HttpCase("unknown path without token", "GET", "/NEVEREVER", 404, expect_type="text/html;charset=UTF-8"),
    HttpCase("unknown path with wrong token", "GET", "/nope/vars", 404, expect_type="text/html;charset=UTF-8"),
    HttpCase(
        "isotovideo version",
        "GET",
        f"/{JOB}/isotovideo/version?answer=42",
        200,
        expect_type="application/json;charset=UTF-8",
        expect_body={
            "VERSION": "COOL",
            "params": {"answer": "42"},
            "json_cmd_token": TOKEN_MARKER,
        },
    ),
    HttpCase(
        "isotovideo get unknown command", "GET", f"/{JOB}/isotovideo/bogus", 404, expect_type="text/html;charset=UTF-8"
    ),
    HttpCase(
        "isotovideo post is not allowed",
        "POST",
        f"/{JOB}/isotovideo/stop_processing_isotovideo_commands",
        404,
        expect_type="text/html;charset=UTF-8",
    ),
    HttpCase(
        "test data as cpio",
        "GET",
        f"/{JOB}/data",
        200,
        expect_type="application/x-cpio",
        expect_body=expected_tree(DATA_DIR / "tests" / "data"),
    ),
    HttpCase(
        "test data subdirectory",
        "GET",
        f"/{JOB}/data/mod1",
        200,
        expect_type="application/x-cpio",
        expect_body=expected_tree(DATA_DIR / "tests" / "data" / "mod1"),
    ),
    HttpCase("test data missing", "GET", f"/{JOB}/data/mod1/not/present", 404, expect_type="text/html;charset=UTF-8"),
    HttpCase(
        "test data single file",
        "GET",
        f"/{JOB}/data/mod1/test1.txt",
        200,
        expect_type="text/plain;charset=UTF-8",
        expect_body="TEST_FILE_1",
    ),
    HttpCase(
        "test data xml file",
        "GET",
        f"/{JOB}/data/autoinst.xml",
        200,
        expect_type="application/xml",
    ),
    HttpCase(
        "test data path traversal", "GET", f"/{JOB}/data/../vars.json", 404, expect_type="text/html;charset=UTF-8"
    ),
    HttpCase(
        "asset from working directory",
        "GET",
        f"/{JOB}/assets/other/01377524-autoinst.xml",
        200,
        expect_type="application/xml",
    ),
    HttpCase(
        "asset from ASSETDIR",
        "GET",
        f"/{JOB}/assets/other/01377523-autoinst.xml",
        200,
        expect_type="application/xml",
    ),
    HttpCase("asset missing", "GET", f"/{JOB}/assets/other/01377522-autoinst.xml", 404),
    HttpCase("asset missing with relpath", "GET", f"/{JOB}/assets/assettype/assetname/01377522-autoinst.xml", 404),
    HttpCase("asset parent directory", "GET", f"/{JOB}/assets/../accept-ssh-host-key.png", 404),
    HttpCase("asset deeper parent directory", "GET", f"/{JOB}/assets/other/../../accept-ssh-host-key.png", 404),
    HttpCase("asset with parent relpath", "GET", f"/{JOB}/assets/other/01377524-autoinst.xml/../../etc/passwd", 404),
    HttpCase(
        "upload without content",
        "POST",
        f"/{JOB}/upload_asset/foo",
        400,
        expect_type="text/html;charset=UTF-8",
        expect_body="Upload file content missing",
    ),
    HttpCase(
        "upload target cannot be created",
        "POST",
        f"/{JOB}/upload_asset/foo",
        500,
        form=({"target": "a-file"}, {"upload": ("up.txt", b"hello")}),
        expect_type="text/html;charset=UTF-8",
        expect_body="Unable to create directory for upload: <error>",
    ),
    HttpCase(
        "upload exceeds message limit",
        "POST",
        f"/{JOB}/upload_asset/big",
        400,
        form=({}, {"upload": ("big.bin", b"x" * 5000)}),
        expect_type="text/html;charset=UTF-8",
        expect_body="Maximum message size exceeded",
    ),
    HttpCase(
        "upload private asset",
        "POST",
        f"/{JOB}/upload_asset/private-asset",
        200,
        form=({}, {"upload": ("private-asset", b"private-content")}),
        created=("assets_private/private-asset",),
        expect_type="text/html;charset=UTF-8",
        expect_body="OK: private-asset\n",
    ),
    HttpCase(
        "upload into existing asset directory",
        "POST",
        f"/{JOB}/upload_asset/second-private-asset",
        200,
        form=({}, {"upload": ("second-private-asset", b"second-content")}),
        created=("assets_private/second-private-asset",),
        expect_type="text/html;charset=UTF-8",
        expect_body="OK: second-private-asset\n",
    ),
    HttpCase(
        "upload public asset",
        "POST",
        f"/{JOB}/upload_asset/public-asset",
        200,
        form=({"target": "assets_public"}, {"upload": ("public-asset", b"public-content")}),
        created=("assets_public/public-asset",),
        expect_type="text/html;charset=UTF-8",
        expect_body="OK: public-asset\n",
    ),
    HttpCase(
        "upload log with rename",
        "POST",
        f"/{JOB}/uploadlog/log.txt",
        200,
        form=({"upname": "renamed"}, {"upload": ("log.txt", b"log-content")}),
        created=("ulogs/renamed",),
        expect_type="text/html;charset=UTF-8",
        expect_body="OK: renamed\n",
    ),
    HttpCase(
        "temporary file missing",
        "GET",
        f"/{JOB}/files/non-existing-file.txt",
        404,
        expect_type="text/html;charset=UTF-8",
    ),
    HttpCase(
        "temporary file present",
        "GET",
        f"/{JOB}/files/some-temp",
        200,
        expect_type="application/octet-stream",
        expect_body=b"TEMP_CONTENT",
    ),
    HttpCase(
        "variables",
        "GET",
        f"/{JOB}/vars",
        200,
        expect_type="application/json;charset=UTF-8",
        expect_body={"vars": workdir_vars()},
    ),
    HttpCase(
        "current script",
        "GET",
        f"/{JOB}/current_script",
        200,
        expect_type="application/octet-stream",
        expect_body=b"SCRIPT",
    ),
    HttpCase("unknown token route", "GET", f"/{JOB}/", 404),
    HttpCase("unknown post route", "POST", f"/{JOB}/unknown", 404),
    HttpCase(
        "broadcast without message",
        "POST",
        f"/{JOB}/broadcast",
        400,
        expect_type="application/json;charset=UTF-8",
        expect_body={"error": "JSON message to be boradcasted missing or invalid", "status": "boradcast failed"},
    ),
    HttpCase(
        "broadcast with invalid json",
        "POST",
        f"/{JOB}/broadcast",
        400,
        body=b"not json",
        expect_type="application/json;charset=UTF-8",
        expect_body={"error": "JSON message to be boradcasted missing or invalid", "status": "boradcast failed"},
    ),
    HttpCase(
        "broadcast without clients",
        "POST",
        f"/{JOB}/broadcast",
        200,
        body=b'{"stopping_test_execution":"foo"}',
        expect_type="application/json;charset=UTF-8",
        expect_body={"status": "boradcast done"},
    ),
]


def run_http_cases(port: int, workdir: Path) -> list[HttpResult]:
    """Drive the full route table against one server and normalise the answers."""
    results = []
    for case in HTTP_CASES:
        headers: dict[str, str] = {}
        body = case.body
        if case.form is not None:
            content_type, body = multipart_body(*case.form)
            headers["Content-Type"] = content_type
        status, content_type, raw = http_request(port, case.method, case.path, body, headers)
        created = {}
        for relative in case.created:
            path = workdir / relative
            created[relative] = path.read_bytes() if path.is_file() else None
        results.append(HttpResult(status, content_type, normalize_body(content_type, raw), created))
    return results
