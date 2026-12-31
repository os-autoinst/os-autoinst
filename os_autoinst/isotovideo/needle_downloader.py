# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Download missing needles from openQA, ported from ``OpenQA/Isotovideo/NeedleDownloader.pm``."""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from os_autoinst import log, needle
from os_autoinst import vars as runtime_vars

DEFAULT_DOWNLOAD_LIMIT = 150
SYNC_ASSETS_HOOK_SKIP = 32


def _openqa_url() -> str:
    raw = str(runtime_vars.get_var("OPENQA_URL") or "")
    host_variable = str(runtime_vars.get_var("OPENQA_HOSTNAME") or "")
    parsed = urlsplit(raw)
    if not parsed.hostname:
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) == 1:
            if parsed.scheme:
                host = parsed.scheme
                port = parts[0]
            else:
                host = parts[0]
                port = ""
            path = ""
        elif host_variable:
            host, port, path = host_variable, "", ""
        else:
            return "http:" + parsed.path
    else:
        host, port, path = parsed.hostname, parsed.port, parsed.path
    scheme = parsed.scheme if parsed.hostname else ""
    if not scheme:
        scheme = "http"
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((scheme, netloc, path, "", ""))


class NeedleDownloader:
    """Collect and fetch the needle JSON and image files missing locally."""

    def __init__(self) -> None:
        """Initialize an empty download list and the derived openQA URL."""
        self.files_to_download: list[dict[str, object]] = []
        self.openqa_url = _openqa_url()
        self.download_limit = DEFAULT_DOWNLOAD_LIMIT

    def _add_download(self, needle_data: dict[str, object], extension: str, path_param: str) -> None:
        needle_name = needle_data.get("name")
        latest_update = str(needle_data.get("t_updated") or "")
        needles_dir = needle.needles_dir()
        download_target = f"{needles_dir}/{needle_name}.{extension}"
        target = Path(download_target)
        if target.exists():
            target_last_modified = _format_timestamp(target.stat().st_mtime)
            if target_last_modified >= latest_update:
                log.diag(
                    f"skipping downloading new needle: {download_target} seems already up-to-date "
                    f"(last update: {target_last_modified} > {latest_update})"
                )
                return
        self.files_to_download.append({
            "target": download_target,
            "url": _join_url(self.openqa_url, str(needle_data.get(path_param) or "")),
        })

    @staticmethod
    def _download_file(download: dict[str, object]) -> None:
        download_url = str(download["url"])
        download_target = str(download["target"])
        log.diag(f"download new needle: {download_url} => {download_target}")
        try:
            with urllib.request.urlopen(download_url) as response:  # ruff: ignore[suspicious-url-open-usage]
                body = response.read()
        except urllib.error.HTTPError as err:
            log.diag(f"failed to download {download_url}, server returned {err.code}")
            return
        except (urllib.error.URLError, OSError) as err:
            log.fctinfo(f"internal error occurred when downloading {download_url}: {err}")
            return
        try:
            target = Path(download_target)
            if target.exists():
                target.unlink()
            target.write_bytes(body)
        except OSError as err:
            log.diag(f"unable to store download under {download_target}: {err}")

    def add_relevant_downloads(self, new_needles: list[dict[str, object]]) -> None:
        """Add downloads for needles whose local copy is missing or outdated."""
        for needle_data in new_needles:
            if len(self.files_to_download) >= self.download_limit:
                break
            self._add_download(needle_data, "json", "json_path")
            self._add_download(needle_data, "png", "image_path")

    def download(self) -> None:
        """Fetch every collected download."""
        for download in self.files_to_download:
            self._download_file(download)

    def download_missing_needles(self, new_needles: list[dict[str, object]] | None) -> None:
        """Run the sync hook when configured, then download the missing needles."""
        if new_needles and runtime_vars.get_var("SYNC_ASSETS_HOOK"):
            log.diag("Running SYNC_ASSETS_HOOK")
            return_code = subprocess.run(  # ruff: ignore[subprocess-popen-with-shell-equals-true]
                str(runtime_vars.get_var("SYNC_ASSETS_HOOK")), shell=True, check=False
            ).returncode
            if return_code == SYNC_ASSETS_HOOK_SKIP:
                return
        self.add_relevant_downloads(new_needles or [])
        self.download()


def _format_timestamp(timestamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


def _join_url(base: str, path: str) -> str:
    return base.rstrip("/") + path
