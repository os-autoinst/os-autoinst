# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Needle git refspec checkout matching OpenQA::Isotovideo::Utils."""

from __future__ import annotations

from pathlib import Path

from os_autoinst import log, osutils
from os_autoinst import vars as autoinst_vars


def _read_git_url(dir_path: Path) -> str:
    """Return the origin remote url, or the Perl fallback text."""
    status, remotes_out = osutils.run("git", "-C", str(dir_path), "remote")
    remotes = remotes_out.splitlines() if status == 0 else []
    if "origin" not in remotes:
        return "UNKNOWN (origin remote not found)"
    status, url_out = osutils.run("git", "-C", str(dir_path), "remote", "get-url", "origin")
    return url_out.strip() if status == 0 else "UNKNOWN (error on git remote call)"


def checkout_git_refspec(
    directory: str | Path,
    refspec_var: str = "NEEDLES_GIT_REFSPEC",
) -> tuple[str | None, str | None]:
    """Check out git refspec in target directory and return remote url and commit hash."""
    dir_path = Path(directory)
    if not dir_path.is_dir():
        return None, None
    refspec = autoinst_vars.get_var(refspec_var)
    if refspec:
        log.diag(f"Checking out local git refspec '{refspec}' in '{dir_path}'")
        status, _ = osutils.run("git", "-C", str(dir_path), "checkout", "-q", str(refspec))
        if status != 0:
            msg = f"Failed to check out '{refspec}' in '{dir_path}'"
            raise RuntimeError(msg)

    if not (dir_path / ".git").exists() and not (dir_path / "FETCH_HEAD").exists():
        url: str | None = "UNKNOWN (no .git found)"
        git_hash: str | None = "UNKNOWN"
    else:
        status, hash_out = osutils.run("git", "-C", str(dir_path), "rev-parse", "HEAD")
        git_hash = hash_out.strip() if status == 0 else "UNKNOWN"
        url = _read_git_url(dir_path)

    log.diag(f"git hash in '{dir_path}': {git_hash}")
    log.diag(f"git url in '{dir_path}': \"{url}\"")
    return url, git_hash
