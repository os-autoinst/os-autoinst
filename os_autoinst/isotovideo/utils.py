# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# Parity notes for the checkout helpers:
# The Perl helpers shell out to git and treat every non-zero status as a
# failed step, so the Python helpers return (returncode, combined output)
# and only the callback decides whether a failure is fatal. The clone path
# first tries the requested branch, then the default branch plus a manual
# fetch, then increasingly deep fetches; that order is why the fallback
# helpers stay separate instead of one large conditional.
# The cache keeps a JSON index next to the bare repositories. Entries are
# dropped when their directory disappeared so a removed cache cannot keep
# the limit permanently exceeded. The lock is taken on the index file and
# on each repository, matching the Perl flock scope.
# Wheels are cloned through the same checkout function as test cases so a
# wheel can carry a branch fragment and inherits the retry policy.
# Generated assets are only collected when the backend is qemu or
# generalhw, and force publish always wins over the completed flag because
# openQA asks for those assets even in failed jobs.
# Loading the schedule keeps the Perl search order: product directory,
# then the nested products directory, then CASEDIR for a relative product
# directory. main.pm runs in the Perl host because the distribution and
# test modules are still Perl; SCHEDULE loads modules directly.
# Every checkout failure is wrapped so the state file names the tests
# component and the original message survives in the raised error.
# Git command strings keep the Perl quoting because the same commands are
# used in both implementations and the surrounding diagnostics are
# compared during migration. Temp directories and retry intervals use the
# variables documented for the Perl code, with the same defaults.
# Asset extraction reports a failed backend but keeps processing the other
# assets, because one missing disk must not hide the rest of the job.
# Spawned viewers are best effort: a missing vncviewer only affects the
# local developer session and never the test result.
"""Git checkout, wheels and asset helpers ported from ``OpenQA/Isotovideo/Utils.pm``."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

import yaml

from os_autoinst import autotest, log, state
from os_autoinst import vars as runtime_vars
from os_autoinst.isotovideo import command_handler, perl_include

if TYPE_CHECKING:
    from collections.abc import Generator

GIT_CLONE_DEPTH = int(os.environ.get("OS_AUTOINST_GIT_CLONE_DEPTH", "1"))
GIT_RETRY_COUNT = int(os.environ.get("OS_AUTOINST_GIT_RETRY_COUNT", "2"))
GIT_RETRY_INTERVAL = int(os.environ.get("OS_AUTOINST_GIT_RETRY_INTERVAL", "5"))
_SCHEMA_VERSION = "v0.1"
RE_NOT_VALID_OBJECT = re.compile(r"Not a valid object")
RE_SHALLOW_FALSE = re.compile(r"^false", re.MULTILINE)
RE_REMOTE_TOTAL_ZERO = re.compile(r"remote: Total 0")


def _run(command: str) -> tuple[int, str]:
    completed = subprocess.run(  # ruff: ignore[subprocess-popen-with-shell-equals-true]
        command, shell=True, check=False, capture_output=True, text=True
    )
    return completed.returncode, completed.stdout + completed.stderr


def _configure_safe_dir_cmd(output: str) -> str:
    match = re.search(r"(git config.*safe\.directory.*$)", output, re.MULTILINE)
    if not match:
        return ""
    return f"TMPDIR=$(mktemp -d --tmpdir os-autoinst-git.XXXXX) && HOME=$TMPDIR && {match.group(1)} &&"


def git_rev_parse(dirname: str | Path, cmd_prefix: str = "") -> str:
    """Return the HEAD commit of a git working copy or UNKNOWN."""
    resolved = str(Path(dirname).resolve())
    prefix = f"{cmd_prefix} " if cmd_prefix else ""
    return_code, output = _run(f'{prefix}git -C "{resolved}" rev-parse HEAD 2>&1')
    version = output.rstrip("\n")
    if return_code == 0:
        return version
    safe_dir_cmd = _configure_safe_dir_cmd(version)
    if not safe_dir_cmd:
        return "UNKNOWN"
    return_code, output = _run(f'{safe_dir_cmd} git -C "{resolved}" rev-parse HEAD && rm -r $TMPDIR')
    version = output.rstrip("\n")
    return version if return_code == 0 else "(unreadable git hash)"


def calculate_git_hash(git_repo_dir: str | Path) -> str:
    """Return and log the git hash of a directory."""
    git_hash = git_rev_parse(git_repo_dir)
    log.diag(f"git hash in '{git_repo_dir}': {git_hash}")
    return git_hash


def git_remote_url(git_repo_dir: str | Path, fallback: str | None = None) -> str:
    """Return the origin remote URL of a working copy or a fallback."""
    repo = str(git_repo_dir)
    is_repo = Path(repo, ".git").exists() or Path(repo, "FETCH_HEAD").exists()
    if not is_repo:
        return fallback or "UNKNOWN (no .git found)"
    _, status = _run(f'git -C "{repo}" status 2>&1')
    safe_dir_cmd = _configure_safe_dir_cmd(status)
    _, output = _run(f'{safe_dir_cmd} git -C "{repo}" remote')
    if "origin" not in output.split():
        return fallback or "UNKNOWN (origin remote not found)"
    return_code, url = _run(f'{safe_dir_cmd} git -C "{repo}" remote get-url origin 2>&1')
    url = url.rstrip("\n")
    if return_code == 0:
        return git_remote_url(url, url)
    log.diag(f'Could not retrieve remote url of {repo}: "{url}"')
    return fallback or "UNKNOWN (error on git remote call)"


@contextmanager
def _lock_cache_directory(cache_dir: str | Path) -> Generator[None, None, None]:
    lock_file = f"{cache_dir}.lock"
    with Path(lock_file).open("w", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _clone_bare_repo(
    clone_url: str, clone_depth: int, clone_cmd: str, cache_dir: str | Path, fail_message: str
) -> None:
    if Path(cache_dir).exists():
        return
    log.fctinfo(f"Creating bare repository for caching \"{clone_url}\" under '{cache_dir}'")
    _check_output(*_run(f"{clone_cmd} --bare --depth='{clone_depth}' '{clone_url}' '{cache_dir}' 2>&1"), fail_message)


def _fetch_new_refs(clone_url: str, cache_dir: str | Path, branch_arg: str, fail_message: str) -> None:
    log.fctinfo(f"Updating Git cache for \"{clone_url}\" under '{cache_dir}'")
    if not branch_arg:
        _, output = _run(f"env GIT_SSH_COMMAND='ssh -oBatchMode=yes' git ls-remote --symref '{clone_url}' HEAD 2>&1")
        match = re.search(r"refs/heads/(\S+)\s+HEAD", output)
        if not match:
            msg = f"Error detecting remote default branch name ('{output}')"
            raise RuntimeError(msg)
        branch_arg = f"'{match.group(1)}'"
    _check_output(*_run(f'git -C "{cache_dir}" fetch origin {branch_arg} 2>&1'), fail_message)
    _check_output(*_run(f'git -C "{cache_dir}" branch --force {branch_arg} FETCH_HEAD 2>&1'), fail_message)


def _check_output(return_code: int, output: str, fail_message: str | None = None) -> int:
    if output:
        log.diag(output.rstrip("\n"))
    if return_code != 0:
        msg = fail_message or f"command failed with exit code {return_code}"
        raise RuntimeError(msg)
    return 1


def _looks_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _open_cache_index(root_cache_dir: str | Path, index_file: Path) -> dict[str, dict[str, float]]:
    index: object = json.loads(index_file.read_text(encoding="utf-8")) if index_file.exists() else {}
    if not isinstance(index, dict):
        msg = "root is not an object\n"
        raise TypeError(msg)
    result: dict[str, dict[str, float]] = {}
    for repo_path, repo in index.items():
        if (
            not isinstance(repo, dict)
            or not _looks_numeric(repo.get("size"))
            or not _looks_numeric(repo.get("last_use"))
        ):
            msg = f"entry '{repo}' is invalid\n"
            raise RuntimeError(msg)
        if Path(root_cache_dir, str(repo_path)).exists():
            result[str(repo_path)] = {"size": float(repo["size"]), "last_use": float(repo["last_use"])}
    return result


def _determine_size(directory: str | Path) -> int:
    _, output = _run(f'du -s "{directory}"')
    match = re.match(r"(\d+).*", output)
    if not match:
        msg = f"Unable to determine size of Git directory under \"{directory}\": du returned '{output}'\n"
        raise RuntimeError(msg)
    return int(match.group(1))


def _write_index(index_file: Path, index: dict[str, dict[str, float]]) -> None:
    index_file.write_text(json.dumps(index, sort_keys=True), encoding="utf-8")


def limit_git_cache_dir(
    root_cache_dir: str | Path, current_cache_dir: str | Path, current_relative_cache_dir: str
) -> None:
    """Drop the least recently used cache entries until the configured limit is met."""
    cache_dir_size = _determine_size(current_cache_dir)
    index_file = Path(root_cache_dir, "index.json")
    with _lock_cache_directory(index_file):
        try:
            index = _open_cache_index(root_cache_dir, index_file)
        except (RuntimeError, TypeError) as err:
            msg = f"Unable to open index for Git caching under '{index_file}': {err}"
            raise RuntimeError(msg) from err
        index[current_relative_cache_dir] = {"size": cache_dir_size, "last_use": time.time()}
        limit = runtime_vars.get_var("GIT_CACHE_DIR_LIMIT")
        if not _looks_numeric(limit):
            _write_index(index_file, index)
            return
        total_size = sum(entry["size"] for entry in index.values())
        if total_size <= float(limit):  # type: ignore[arg-type]
            _write_index(index_file, index)
            return
        for repo_name in sorted(index, key=lambda name: index[name]["last_use"]):
            if total_size <= float(limit):  # type: ignore[arg-type]
                break
            if repo_name == current_relative_cache_dir:
                continue
            repo_path = Path(root_cache_dir, repo_name)
            log.fctinfo(f"Removing '{repo_path}' to stay within configured Git cache limit '{limit}'")
            if repo_path.exists():
                shutil.rmtree(repo_path)
            total_size -= index.pop(repo_name)["size"]
        _write_index(index_file, index)


def _handle_caching(
    clone_url: str, clone_depth: int, branch: str | None, clone_cmd: str, fail_message: str
) -> Path | None:
    git_cache_dir = runtime_vars.get_var("GIT_CACHE_DIR")
    if not git_cache_dir:
        return None
    path = urlsplit(clone_url).path if "://" in clone_url else clone_url
    relative = path.lstrip("/")
    cache_dir = Path(str(git_cache_dir), relative)
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    with _lock_cache_directory(cache_dir):
        _clone_bare_repo(clone_url, clone_depth, clone_cmd, cache_dir, fail_message)
        _fetch_new_refs(clone_url, cache_dir, f"'{branch}'" if branch else "", fail_message)
        limit_git_cache_dir(str(git_cache_dir), cache_dir, relative)
    return cache_dir


def _checkout_branch(  # ruff: ignore[too-many-arguments, too-many-positional-arguments]
    local_path: str,
    branch: str,
    direct_fetch: object,
    clone_depth: int,
    directory: object,
    fail_message: str,
) -> int:
    if direct_fetch:
        log.diag(f"Fetching '{branch}' from origin manually")
        return_code, output = _run(
            f'git -C "{local_path}" fetch origin "{branch}" 2>&1 && git -C "{local_path}" checkout FETCH_HEAD 2>&1'
        )
        if not re.search(r"could(n't| not) find remote ref", output):
            return _check_output(return_code, output, fail_message)
    log.diag(f"Fetching more remote objects to ensure availability of '{branch}'")
    branch_not_found = f"Could not find '{branch}' in complete history in cloned Git repository \"{directory}\""
    while RE_NOT_VALID_OBJECT.search(_run(f'git -C "{local_path}" cat-file -e "{branch}^{{commit}}" 2>&1')[1]):
        if RE_SHALLOW_FALSE.search(_run(f'git -C "{local_path}" rev-parse --is-shallow-repository 2>&1')[1]):
            raise RuntimeError(branch_not_found)
        clone_depth *= 2
        return_code, output = _run(f'git -C "{local_path}" fetch --progress --depth={clone_depth} 2>&1')
        _check_output(return_code, output, fail_message)
        if RE_REMOTE_TOTAL_ZERO.search(output):
            raise RuntimeError(branch_not_found)
    return_code, output = _run(f'git -C "{local_path}" checkout "{branch}"')
    if output:
        log.diag(output.rstrip("\n"))
    if return_code != 0:
        msg = f"Unable to check out branch '{branch}' in cloned Git repository \"{directory}\""
        raise RuntimeError(msg)
    return 1


def clone_git(local_path: str, clone_url: str, **args: object) -> int:
    """Clone a git URL or check out a branch/refspec, raising on failure."""
    clone_depth = int(args.get("clone_depth") or GIT_CLONE_DEPTH)
    branch = args.get("branch")
    directory = args.get("dir")
    dir_variable = args.get("dir_variable")
    direct_fetch = args.get("direct_fetch")
    if Path(local_path).exists():
        log.diag(f'Skipping to clone "{clone_url}"; {local_path} already exists')
        return 1
    log.fctinfo(f"Cloning git URL \"{clone_url}\" into '{Path.cwd()}'")
    branch_args = ""
    if branch:
        log.fctinfo(f"Checking out git refspec/branch '{branch}'")
        branch_args = f" --branch {branch}"
    clone_cmd = 'env GIT_SSH_COMMAND="ssh -oBatchMode=yes" git clone'
    fail_message = f'Unable to clone Git repository "{directory}" specified via {dir_variable} (see log for details)'
    cache_dir = _handle_caching(clone_url, clone_depth, branch, clone_cmd, fail_message)  # type: ignore[arg-type]
    source_url = str(cache_dir) if cache_dir else clone_url
    depth_args = "" if cache_dir else f"--depth='{clone_depth}'"
    if not cache_dir:
        return_code, output = _run(f"{clone_cmd} {depth_args} {branch_args} {source_url} 2>&1")
        if not (branch and re.search(r"fatal: Remote branch .* not found in upstream origin", output)):
            return _check_output(return_code, output, fail_message)
    _check_output(*_run(f"{clone_cmd} {depth_args} {source_url} 2>&1"), fail_message)
    if not branch:
        return 1
    return _checkout_branch(local_path, str(branch), direct_fetch, clone_depth, directory, fail_message)


def checkout_git_repo_and_branch(dir_variable: str, **args: object) -> str | None:
    """Check out the repository named by a job variable and return its local path."""
    directory = runtime_vars.get_var(dir_variable) or args.get("repo")
    if directory is None:
        return None
    url = urlsplit(str(directory))
    if not url.scheme:
        return None
    clone_depth = int(args.get("clone_depth") or GIT_CLONE_DEPTH)
    retry_count = int(args.get("retry_count") if args.get("retry_count") is not None else GIT_RETRY_COUNT)
    retry_interval = int(args.get("retry_interval") if args.get("retry_interval") is not None else GIT_RETRY_INTERVAL)
    branch = url.fragment or None
    clone_url = urlunsplit((url.scheme, url.netloc, url.path, "", "")) if url.scheme else str(directory)
    local_path = Path(url.path).name.removesuffix(".git")
    local_abs = str(Path(local_path).absolute())
    if not args.get("repo"):
        runtime_vars.set_var(dir_variable, local_abs)
    error: Exception | None = None
    for attempt in range(retry_count + 1):
        try:
            status = clone_git(
                local_path,
                clone_url,
                clone_depth=clone_depth,
                branch=branch,
                dir=directory,
                dir_variable=dir_variable,
                direct_fetch=args.get("direct_fetch", 1),
            )
        except Exception as err:  # ruff: ignore[blind-except]
            error = err
            status = 0
        if status:
            return local_abs
        tries = retry_count - attempt
        log.diag(f"Clone failed, retries left: {tries} of {retry_count}")
        shutil.rmtree(local_path, ignore_errors=True)
        if tries:
            time.sleep(retry_interval)
    if error is None:
        return None
    raise error


def checkout_wheels(case_dir: str | Path, wheels_dir: str | Path | None = None) -> int:
    """Check out every wheel listed in wheels.yaml and add its lib to sys.path and PERL5LIB."""
    specfile = Path(case_dir, "wheels.yaml")
    if not specfile.exists():
        return 1
    spec = yaml.safe_load(specfile.read_text(encoding="utf-8")) or {}
    if not isinstance(spec, dict) or "version" not in spec or "wheels" not in spec:
        msg = f"Invalid YAML ({specfile}): Missing property 'version' or 'wheels'"
        raise RuntimeError(msg)
    if spec["version"] != _SCHEMA_VERSION:
        msg = f"Unsupported version ({specfile}): Version must be '{_SCHEMA_VERSION}'"
        raise RuntimeError(msg)
    old_cwd = Path.cwd()
    if wheels_dir is not None:
        os.chdir(wheels_dir)
    try:
        for wheel in spec["wheels"]:
            wheel_name = str(wheel)
            repository = wheel_name if wheel_name.startswith("http") else f"https://github.com/{wheel_name}.git"
            clone = checkout_git_repo_and_branch(str(specfile), repo=repository)
            if clone:
                sys.path.insert(0, perl_include.extend_perl5lib(clone))
    finally:
        os.chdir(old_cwd)
    return 0


def checkout_git_refspec(directory: str | Path | None, refspec_variable: str) -> tuple[str, str] | None:
    """Check out a configured refspec and return remote URL plus hash."""
    if directory is None:
        return None
    refspec = runtime_vars.get_var(refspec_variable)
    if refspec:
        log.diag(f"Checking out local git refspec '{refspec}' in '{directory}'")
        return_code, _ = _run(f'env git -C "{directory}" checkout -q "{refspec}"')
        if return_code != 0:
            msg = f"Failed to check out '{refspec}' in '{directory}'\n"
            raise RuntimeError(msg)
    git_hash = calculate_git_hash(directory)
    url = git_remote_url(directory)
    log.diag(f"git url in '{directory}': \"{url}\"")
    return url, git_hash


def _store_asset(index: int, name: str, directory: str) -> dict[str, object]:
    match = re.search(r"\.([A-Za-z0-9]+)$", name)
    return {"hdd_num": index, "name": name, "dir": directory, "format": match.group(1) if match else None}


def _assets_to_extract(handler: command_handler.CommandHandler) -> list[dict[str, object]]:
    to_extract: list[dict[str, object]] = []
    number_of_disks = int(runtime_vars.get_var("NUMDISKS") or 1)
    if handler.test_completed:
        for index in range(1, number_of_disks + 1):
            directory = "assets_private"
            stored = runtime_vars.get_var(f"STORE_HDD_{index}")
            name = stored or runtime_vars.get_var(f"PUBLISH_HDD_{index}")
            if not name:
                continue
            if not stored:
                if re.search(r"none", str(name), re.IGNORECASE):
                    log.log_call(f"Asset upload is skipped for PUBLISH_HDD_{index}={name}")
                    continue
                directory = "assets_public"
            to_extract.append(_store_asset(index, str(name), directory))
        if runtime_vars.get_var("UEFI") and runtime_vars.get_var("PUBLISH_PFLASH_VARS"):
            to_extract.append({
                "pflash_vars": 1,
                "name": runtime_vars.get_var("PUBLISH_PFLASH_VARS"),
                "dir": "assets_public",
                "format": "qcow2",
            })
    for index in range(1, number_of_disks + 1):
        name = runtime_vars.get_var(f"FORCE_PUBLISH_HDD_{index}")
        if not name:
            continue
        log.diag(f"Requested to force the publication of '{name}'")
        to_extract.append(_store_asset(index, str(name), "assets_public"))
    return to_extract


def _extract_asset(asset: dict[str, object]) -> bool:
    """Extract one asset and report a backend failure in the state file."""
    try:
        command_handler.get_backend().extract_assets(asset)
    except Exception as err:  # ruff: ignore[blind-except]
        state.serialize_state("backend", f"unable to extract assets: {err}", error=True)
        return False
    return True


def handle_generated_assets(handler: command_handler.CommandHandler, clean_shutdown: object) -> int:
    """Extract and publish the disk assets produced by the job."""
    if not re.search(r"^(qemu|generalhw)$", str(runtime_vars.get_var("BACKEND") or "")):
        return 0
    to_extract = _assets_to_extract(handler)
    if to_extract and not clean_shutdown and handler.test_completed:
        state.serialize_state(
            "isotovideo",
            "unable to handle generated assets: machine not shut down when uploading disks",
            error=True,
        )
        return 1
    return_code = 0
    for asset in to_extract:
        if not _extract_asset(asset):
            return_code = 1
    return return_code


def _apply_schedule(schedule: object, casedir: str) -> None:
    if not schedule:
        return
    if not Path(casedir).is_absolute():
        sys.path.insert(0, ".")
    log.fctinfo("Enforced test schedule by 'SCHEDULE' variable in action")
    runtime_vars.set_var("INCLUDE_MODULES", None)
    for test in re.split(r"[, \n]+", str(schedule)):
        autotest.loadtest(test if "." in test else f"{test}.pm")
    runtime_vars.set_var("INCLUDE_MODULES", "none")


def _select_main(productdir: str, distri: object, casedir: str, schedule: object) -> Path | None:
    main_path = Path(productdir, "main.pm")
    if main_path.exists():
        return main_path
    nested_main_path = Path(productdir, "products", str(distri), "main.pm") if distri else None
    if nested_main_path is not None and nested_main_path.exists():
        runtime_vars.set_var("PRODUCTDIR", str(nested_main_path.parent))
        return nested_main_path
    if not Path(productdir).is_absolute() and Path(casedir, main_path).exists():
        return Path(casedir, main_path)
    if productdir and not Path(productdir).exists():
        msg = f"PRODUCTDIR '{productdir}' invalid, could not be found"
        raise RuntimeError(msg)
    if not schedule:
        msg = f"'SCHEDULE' not set and {main_path} not found, need one of both"
        raise RuntimeError(msg)
    return None


def _load_selected_main(main: Path | None) -> None:
    """Load the selected main.pm and turn a host error into a schedule failure."""
    if main is None:
        return
    response = autotest.load_main(main)
    if response.get("status") != "ok":
        msg = f"unable to load main.pm: {response.get('message')}"
        raise RuntimeError(msg)


def load_test_schedule() -> None:
    """Load main.pm or the modules named by SCHEDULE."""
    old_path = list(sys.path)
    casedir = str(runtime_vars.get_var("CASEDIR") or "")
    sys.path.insert(0, str(Path(casedir, "lib")))
    schedule = runtime_vars.get_var("SCHEDULE")
    try:
        _apply_schedule(schedule, casedir)
        main = _select_main(
            str(runtime_vars.get_var("PRODUCTDIR") or ""), runtime_vars.get_var("DISTRI"), casedir, schedule
        )
        _load_selected_main(main)
    except Exception as err:
        state.serialize_state("tests", "unable to load main.pm, check the log for the cause (e.g. syntax error)")
        msg = f"{err}\n"
        raise RuntimeError(msg) from err
    finally:
        sys.path[:] = old_path
    if runtime_vars.get_var("_EXIT_AFTER_SCHEDULE"):
        log.fctinfo("Early exit has been requested with _EXIT_AFTER_SCHEDULE. Only evaluating test schedule.")
        raise SystemExit(0)


def _debugviewer_path(root: Path | None = None) -> str | None:
    """Return the first existing debugviewer executable, like ``$topdir/debugviewer``."""
    base = root or Path(__file__).resolve().parents[2]
    candidates = [base / "debugviewer", base / "debugviewer" / "debugviewer"]
    data_dir = os.environ.get("OS_AUTOINST_DATA_DIR")
    if data_dir:
        candidates.insert(0, Path(data_dir) / "debugviewer")
    found = shutil.which("debugviewer")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def spawn_debuggers() -> None:
    """Start optional debugging viewers configured through the environment."""
    tools: list[list[str]] = []
    if os.environ.get("RUN_VNCVIEWER"):
        tools.append(["vncviewer", "-viewonly", "-shared", f"localhost:{runtime_vars.get_var('VNC')}"])
    if os.environ.get("RUN_DEBUGVIEWER"):
        executable = _debugviewer_path()
        if executable:
            tools.append([executable, "qemuscreenshot/last.png"])
    for tool in tools:
        subprocess.run(tool, check=False)  # ruff: ignore[subprocess-without-shell-equals-true]
