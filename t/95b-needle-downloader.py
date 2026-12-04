# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import subprocess
import urllib.error
from pathlib import Path

import pytest

from os_autoinst import vars
from os_autoinst.isotovideo import needle_downloader

NEEDLES = [
    {
        "id": 1,
        "name": "foo",
        "json_path": "/needles/1/json",
        "image_path": "/needles/1/image",
        "t_updated": "2018-01-01T00:00:00Z",
    },
    {
        "id": 2,
        "name": "bar",
        "json_path": "/needles/2/json",
        "image_path": "/needles/2/image",
        "t_updated": "2018-01-01T00:00:00Z",
    },
]


@pytest.fixture(autouse=True)
def clean_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.clear_vars()
    monkeypatch.chdir(tmp_path)


def set_needles_dir(monkeypatch: pytest.MonkeyPatch, path: Path) -> Path:
    path.mkdir()
    monkeypatch.setattr(needle_downloader.needle, "needles_dir", lambda: str(path))
    return path


def test_openqa_url_variants() -> None:
    vars.set_var("OPENQA_URL", "https://openqa1-opensuse")
    assert needle_downloader._openqa_url() == "https://openqa1-opensuse"
    vars.set_var("OPENQA_URL", "not/a/proper/hostname")
    assert needle_downloader._openqa_url() == "http:not/a/proper/hostname"
    vars.set_var("OPENQA_HOSTNAME", "openqa1-opensuse")
    assert needle_downloader._openqa_url() == "http://openqa1-opensuse"
    vars.set_var("OPENQA_URL", "openqa")
    assert needle_downloader._openqa_url() == "http://openqa"
    vars.set_var("OPENQA_URL", "localhost:9526")
    assert needle_downloader._openqa_url() == "http://localhost:9526"
    vars.set_var("OPENQA_URL", None)
    vars.set_var("OPENQA_HOSTNAME", None)
    assert needle_downloader._openqa_url() == "http:"


def test_add_download_skips_and_appends(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    needles = set_needles_dir(monkeypatch, tmp_path / "needles")
    (needles / "foo.png").write_bytes(b"x")
    (needles / "foo.png").touch()
    (needles / "bar.png").write_bytes(b"x")
    (needles / "bar.png").touch()
    old = 1_514_764_800
    new = old - 1
    (needles / "foo.png").touch()
    (needles / "bar.png").touch()
    import os

    os.utime(needles / "foo.png", (old, old))
    os.utime(needles / "bar.png", (new, new))
    vars.set_var("OPENQA_URL", "openqa")
    downloader = needle_downloader.NeedleDownloader()
    downloader._add_download({"name": "foo", "json_path": "/needles/1/json"}, "png", "image_path")
    assert downloader.files_to_download == []
    downloader._add_download(
        {"name": "bar", "image_path": "/needles/2/image", "t_updated": "2018-01-01T00:00:00Z"}, "png", "image_path"
    )
    assert downloader.files_to_download == [
        {"target": str(needles / "bar.png"), "url": "http://openqa/needles/2/image"}
    ]
    downloader._add_download({"name": "new", "json_path": "/needles/3/json"}, "json", "json_path")
    assert downloader.files_to_download[-1]["url"] == "http://openqa/needles/3/json"


def test_add_relevant_downloads_and_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    set_needles_dir(monkeypatch, tmp_path / "needles")
    vars.set_var("OPENQA_URL", "openqa")
    downloader = needle_downloader.NeedleDownloader()
    assert downloader.download_limit == needle_downloader.DEFAULT_DOWNLOAD_LIMIT
    downloader.add_relevant_downloads(NEEDLES)
    assert [item["target"] for item in downloader.files_to_download] == [
        str(tmp_path / "needles" / "foo.json"),
        str(tmp_path / "needles" / "foo.png"),
        str(tmp_path / "needles" / "bar.json"),
        str(tmp_path / "needles" / "bar.png"),
    ]
    downloader.download_limit = 2
    downloader.files_to_download.clear()
    downloader.add_relevant_downloads(NEEDLES)
    assert len(downloader.files_to_download) == 2


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def test_download_file_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_bytes(b"old")
    monkeypatch.setattr(needle_downloader.urllib.request, "urlopen", lambda url: FakeResponse(b"new"))
    downloader = needle_downloader.NeedleDownloader()
    downloader._download_file({"url": "http://example.com/x", "target": str(target)})
    assert target.read_bytes() == b"new"


def test_download_file_http_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fail(url: str) -> object:
        raise urllib.error.HTTPError(url, 404, "missing", None, None)

    monkeypatch.setattr(needle_downloader.urllib.request, "urlopen", fail)
    downloader = needle_downloader.NeedleDownloader()
    downloader._download_file({"url": "http://example.com/x", "target": str(tmp_path / "missing")})


def test_download_file_url_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fail(url: str) -> object:
        raise urllib.error.URLError("down")

    monkeypatch.setattr(needle_downloader.urllib.request, "urlopen", fail)
    downloader = needle_downloader.NeedleDownloader()
    downloader._download_file({"url": "http://example.com/x", "target": str(tmp_path / "missing")})


def test_download_file_store_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(needle_downloader.urllib.request, "urlopen", lambda url: FakeResponse(b"new"))
    downloader = needle_downloader.NeedleDownloader()
    downloader._download_file({"url": "http://example.com/x", "target": str(tmp_path / "missing" / "target")})


def test_download_missing_needles(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    set_needles_dir(monkeypatch, tmp_path / "needles")
    vars.set_var("OPENQA_URL", "openqa")
    calls: list[str] = []
    monkeypatch.setattr(
        needle_downloader.urllib.request, "urlopen", lambda url: calls.append(url) or FakeResponse(b"x")
    )
    downloader = needle_downloader.NeedleDownloader()
    downloader.download_missing_needles(NEEDLES)
    assert len(calls) == 4

    monkeypatch.setattr(
        needle_downloader.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 32)
    )
    vars.set_var("SYNC_ASSETS_HOOK", "hook")
    downloader = needle_downloader.NeedleDownloader()
    downloader.download_missing_needles(NEEDLES)
    assert downloader.files_to_download == []

    monkeypatch.setattr(
        needle_downloader.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0)
    )
    downloader = needle_downloader.NeedleDownloader()
    downloader.download_missing_needles(NEEDLES)
    downloader = needle_downloader.NeedleDownloader()
    downloader.download_missing_needles([])
    assert downloader.files_to_download == []


def test_format_and_join_helpers() -> None:
    assert needle_downloader._format_timestamp(1_514_764_800) == "2018-01-01T00:00:00Z"
    assert needle_downloader._join_url("http://x/", "/path") == "http://x/path"
    assert needle_downloader._join_url("http://x", "path") == "http://xpath"
