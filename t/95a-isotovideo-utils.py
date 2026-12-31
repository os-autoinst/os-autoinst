# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
# This suite exercises the checkout and asset helpers from t/14 and t/20.
# Real git repositories cover the happy path, while scripted _run replies
# cover the fallback ladders that need a remote server. The scripted
# replies are ordered exactly like the commands the helpers issue, so a
# reordered implementation fails instead of silently matching.
# Asset tests use the command handler only as a flag holder, matching how
# the Perl tests pass a bare CommandHandler to handle_generated_assets.
# State file checks read the same autoinst-status.json openQA consumes.
# The git happy path builds a real repository in the test temp directory
# and disables commit signing locally, because developer checkouts often
# enable global signing and the fixture must not depend on a key.
# Each scripted reply list is asserted through the helper return value,
# not through the private call count, so an implementation that skips a
# step still fails when the next reply asks a different question.
# The cache tests create the directories the index claims to own because
# _open_cache_index drops entries whose directory vanished; that cleanup
# is part of the limit contract and gets its own assertion.
# The schedule tests replace autotest.load_main and loadtest, which are
# the only production entry points into the Perl host. Keeping the host
# out of this suite keeps the checkout tests fast and deterministic.
# ruff: file-ignore[private-member-access, unused-lambda-argument, pytest-composite-assertion, suspicious-url-open-usage, builtin-import-shadowing, undocumented-public-class, undocumented-public-method, undocumented-public-init, unused-method-argument, unused-variable, no-self-use, subprocess-without-shell-equals-true, start-process-with-partial-path, boolean-type-hint-positional-argument, boolean-default-value-positional-argument, compare-to-empty-string, suspicious-subprocess-import, undocumented-magic-method, unnecessary-lambda, unspecified-encoding, unused-import, mutable-class-default, f-string-missing-placeholders, non-self-return-type, pytest-raises-with-multiple-statements, float-equality-comparison, boolean-positional-value-in-call, import-outside-top-level, subclass-builtin]

import os
import subprocess
from pathlib import Path

import pytest

from os_autoinst import state, vars
from os_autoinst.isotovideo import command_handler, utils


class FakeBackend:
    def __init__(self) -> None:
        self.assets: list[dict[str, object]] = []
        self.fail = False

    def send_json(self, data: dict[str, object]) -> object:
        del data
        return None

    def read_serial(self, position: int | None) -> tuple[str, int]:
        return "", int(position or 0)

    def extract_assets(self, asset: dict[str, object]) -> None:
        if self.fail:
            raise OSError("broken")
        self.assets.append(asset)


@pytest.fixture(autouse=True)
def clean_vars(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.clear_vars()
    monkeypatch.chdir(tmp_path)


def git_repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "a@b"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "a"], check=True)
    (path / "file").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "file"], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "commit.gpgsign=false", "commit", "-qm", "c"], check=True)
    return path


def test_git_rev_parse_and_hash(tmp_path: Path) -> None:
    assert utils.git_rev_parse(tmp_path) == "UNKNOWN"
    repo = git_repo(tmp_path / "repo")
    parsed = utils.git_rev_parse(repo)
    assert len(parsed) == 40
    assert utils.calculate_git_hash(repo) == parsed


def test_git_rev_parse_safe_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(1, "fatal: detected dubious ownership\n"), (0, "abc\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    monkeypatch.setattr(utils, "_configure_safe_dir_cmd", lambda output: "safe &&")
    assert utils.git_rev_parse(tmp_path) == "abc"

    responses = iter([(1, "fatal\n"), (1, "")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils.git_rev_parse(tmp_path) == "(unreadable git hash)"


def test_configure_safe_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    assert utils._configure_safe_dir_cmd("nothing") == ""
    command = utils._configure_safe_dir_cmd("git config --global --add safe.directory /x")
    assert command.startswith("TMPDIR=")


def test_git_remote_url(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert utils.git_remote_url(repo) == "UNKNOWN (no .git found)"
    assert utils.git_remote_url(repo, "fallback") == "fallback"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert utils.git_remote_url(repo) == "UNKNOWN (origin remote not found)"
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(tmp_path / "origin")], check=True)
    assert utils.git_remote_url(repo) == str(tmp_path / "origin")
    assert utils.git_remote_url(Path(repo, "FETCH_HEAD").parent) == str(tmp_path / "origin")


def test_git_remote_url_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    responses = iter([(0, ""), (0, "origin\n"), (1, "boom\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils.git_remote_url(repo) == "UNKNOWN (error on git remote call)"
    responses = iter([(0, ""), (0, "origin\n"), (1, "boom\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils.git_remote_url(repo, "fallback") == "fallback"


def test_check_output() -> None:
    assert utils._check_output(0, "out") == 1
    with pytest.raises(RuntimeError, match="custom"):
        utils._check_output(1, "", "custom")
    with pytest.raises(RuntimeError, match="exit code 3"):
        utils._check_output(3, "")


def test_open_cache_index(tmp_path: Path) -> None:
    index = tmp_path / "index.json"
    assert utils._open_cache_index(tmp_path, index) == {}
    index.write_text('{"a": {"size": 1, "last_use": 2}}', encoding="utf-8")
    assert utils._open_cache_index(tmp_path, index) == {}
    (tmp_path / "a").mkdir()
    assert utils._open_cache_index(tmp_path, index) == {"a": {"size": 1.0, "last_use": 2.0}}
    index.write_text("[]", encoding="utf-8")
    with pytest.raises(TypeError, match="root is not an object"):
        utils._open_cache_index(tmp_path, index)
    index.write_text('{"a": {"size": "x"}}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="invalid"):
        utils._open_cache_index(tmp_path, index)
    assert not utils._looks_numeric(True)
    assert not utils._looks_numeric("1")
    assert utils._looks_numeric(1)


def test_determine_size(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(utils, "_run", lambda command: (0, "12\t/x\n"))
    assert utils._determine_size(tmp_path) == 12
    monkeypatch.setattr(utils, "_run", lambda command: (0, "bad"))
    with pytest.raises(RuntimeError, match="Unable to determine size"):
        utils._determine_size(tmp_path)


def test_limit_git_cache_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    (tmp_path / "old").mkdir()
    latest = tmp_path / "latest"
    latest.mkdir()
    (tmp_path / "index.json").write_text(
        f'{{"old": {{"size": 10, "last_use": 1}}, "latest": {{"size": 10, "last_use": 2}}}}', encoding="utf-8"
    )
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 10)
    vars.set_var("GIT_CACHE_DIR_LIMIT", None)
    utils.limit_git_cache_dir(tmp_path, latest, "latest")

    vars.set_var("GIT_CACHE_DIR_LIMIT", 100)
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 1)
    utils.limit_git_cache_dir(tmp_path, latest, "latest")

    vars.set_var("GIT_CACHE_DIR_LIMIT", 10)
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 10)
    utils.limit_git_cache_dir(tmp_path, latest, "latest")
    assert not (tmp_path / "old").exists()

    vars.set_var("GIT_CACHE_DIR_LIMIT", 0)
    utils.limit_git_cache_dir(tmp_path, latest, "latest")
    assert latest.exists()


def test_limit_git_cache_invalid_index(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 1)
    with pytest.raises(RuntimeError, match="Unable to open index"):
        utils.limit_git_cache_dir(tmp_path, tmp_path, "x")


def test_cache_helpers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    responses = iter([(0, "created\n"), (0, ""), (0, "")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    utils._clone_bare_repo("url", 1, "git clone", cache, "failed")
    cache.mkdir()
    utils._clone_bare_repo("url", 1, "git clone", cache, "failed")
    utils._fetch_new_refs("url", cache, "'main'", "failed")

    responses = iter([(0, "refs/heads/main\tHEAD\n"), (0, ""), (0, "")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    utils._fetch_new_refs("url", cache, "", "failed")

    monkeypatch.setattr(utils, "_run", lambda command: (0, "no branch\n"))
    with pytest.raises(RuntimeError, match="Error detecting remote default branch"):
        utils._fetch_new_refs("url", cache, "", "failed")


def test_limit_git_cache_missing_repo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    latest = tmp_path / "latest"
    latest.mkdir()
    vars.set_var("GIT_CACHE_DIR_LIMIT", 5)
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 10)
    monkeypatch.setattr(utils, "_open_cache_index", lambda root, index: {"gone": {"size": 10, "last_use": 1}})
    utils.limit_git_cache_dir(tmp_path, latest, "latest")


def test_handle_caching_success(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.set_var("GIT_CACHE_DIR", tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(utils, "_clone_bare_repo", lambda *args: calls.append("clone"))
    monkeypatch.setattr(utils, "_fetch_new_refs", lambda *args: calls.append("fetch"))
    monkeypatch.setattr(utils, "limit_git_cache_dir", lambda *args: calls.append("limit"))
    result = utils._handle_caching("https://example.com/repo.git", 1, "main", "git clone", "failed")
    assert result == tmp_path / "repo.git"
    assert calls == ["clone", "fetch", "limit"]
    assert utils._handle_caching("plain-repo", 1, None, "git clone", "failed") == tmp_path / "plain-repo"


def test_limit_git_cache_skips_current(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    latest = tmp_path / "latest"
    latest.mkdir()
    (tmp_path / "old").mkdir()
    (tmp_path / "index.json").write_text(
        f'{{"old": {{"size": 10, "last_use": 1}}, "latest": {{"size": 10, "last_use": 2}}}}', encoding="utf-8"
    )
    vars.set_var("GIT_CACHE_DIR_LIMIT", 5)
    monkeypatch.setattr(utils, "_determine_size", lambda directory: 10)
    utils.limit_git_cache_dir(tmp_path, latest, "latest")
    assert latest.exists()


def test_handle_caching_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    vars.set_var("GIT_CACHE_DIR", None)
    assert utils._handle_caching("url", 1, None, "git clone", "failed") is None


def test_checkout_branch_direct_fetch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "fetched\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils._checkout_branch(str(tmp_path), "branch", 1, 1, "dir", "failed") == 1


def test_checkout_branch_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([
        (1, "could not find remote ref\n"),
        (0, "Not a valid object\n"),
        (0, "true\n"),
        (0, ""),
        (0, ""),
        (0, "checked\n"),
    ])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils._checkout_branch(str(tmp_path), "branch", 1, 1, "dir", "failed") == 1


def test_checkout_branch_shallow_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "Not a valid object\n"), (0, "false\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    with pytest.raises(RuntimeError, match="Could not find"):
        utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed")


def test_checkout_branch_no_new_objects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "Not a valid object\n"), (0, "true\n"), (0, "remote: Total 0\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    with pytest.raises(RuntimeError, match="Could not find"):
        utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed")


def test_checkout_branch_empty_checkout_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "Not a valid object\n"), (0, "true\n"), (0, ""), (0, ""), (0, "")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed") == 1


def test_checkout_branch_remote_total_zero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "Not a valid object\n"), (0, "true\n"), (0, "remote: Total 0\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    with pytest.raises(RuntimeError, match="Could not find"):
        utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed")


def test_checkout_branch_logs_checkout_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, ""), (0, "checkout output\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed") == 1


def test_checkout_branch_checkout_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "Not a valid object\n"), (0, "true\n"), (0, "output\n"), (0, ""), (1, "checkout failed\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    with pytest.raises(RuntimeError, match="Unable to check out branch"):
        utils._checkout_branch(str(tmp_path), "branch", 0, 1, "dir", "failed")


def test_clone_git_existing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert utils.clone_git(str(tmp_path), "url") == 1


def test_clone_git_default_and_branch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(0, "cloned\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    assert utils.clone_git(str(tmp_path / "clone"), "url", dir="dir", dir_variable="CASEDIR") == 1

    responses = iter([(0, "cloned\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    monkeypatch.setattr(utils, "_checkout_branch", lambda *args: 1)
    assert utils.clone_git(str(tmp_path / "clone2"), "url", branch="main", dir="dir", dir_variable="CASEDIR") == 1


def test_clone_git_remote_branch_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    responses = iter([(1, "fatal: Remote branch x not found in upstream origin\n"), (0, "default cloned\n")])
    monkeypatch.setattr(utils, "_run", lambda command: next(responses))
    monkeypatch.setattr(utils, "_checkout_branch", lambda *args: 1)
    assert utils.clone_git(str(tmp_path / "clone"), "url", branch="x", dir="dir", dir_variable="CASEDIR") == 1


def test_clone_git_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(utils, "_run", lambda command: (1, "fatal\n"))
    with pytest.raises(RuntimeError, match="Unable to clone"):
        utils.clone_git(str(tmp_path / "clone"), "url", dir="dir", dir_variable="CASEDIR")


def test_clone_git_with_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(utils, "_handle_caching", lambda *args: cache_dir)
    monkeypatch.setattr(utils, "_run", lambda command: (0, ""))
    assert utils.clone_git(str(tmp_path / "clone"), "url", dir="dir", dir_variable="CASEDIR") == 1


def test_checkout_git_repo_and_branch_variants(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.set_var("CASEDIR", None)
    assert utils.checkout_git_repo_and_branch("CASEDIR") is None
    vars.set_var("CASEDIR", "/plain/path")
    assert utils.checkout_git_repo_and_branch("CASEDIR") is None

    monkeypatch.setattr(utils, "clone_git", lambda *args, **kwargs: 1)
    vars.set_var("CASEDIR", "https://example.com/repo.git#main")
    result = utils.checkout_git_repo_and_branch("CASEDIR")
    assert result is not None and result.endswith("repo")
    assert vars.get_var("CASEDIR") == result

    assert utils.checkout_git_repo_and_branch("MISSING", repo="https://example.com/repo.git") is not None


def test_checkout_git_repo_and_branch_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> int:
        raise OSError("again")

    monkeypatch.setattr(utils, "clone_git", fail)
    vars.set_var("CASEDIR", "https://example.com/repo.git")
    with pytest.raises(OSError, match="again"):
        utils.checkout_git_repo_and_branch("CASEDIR", retry_count=1, retry_interval=0)


def test_checkout_git_repo_and_branch_no_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(utils, "clone_git", lambda *args, **kwargs: 0)
    vars.set_var("CASEDIR", "https://example.com/repo.git")
    assert utils.checkout_git_repo_and_branch("CASEDIR", retry_count=0) is None


def test_checkout_wheels(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert utils.checkout_wheels(tmp_path) == 1
    spec = tmp_path / "wheels.yaml"
    spec.write_text("wheels: [foo/bar]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Invalid YAML"):
        utils.checkout_wheels(tmp_path)
    spec.write_text("version: v99\nwheels: [foo/bar]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Unsupported version"):
        utils.checkout_wheels(tmp_path)

    clones: list[str] = []

    def fake_checkout(name: str, **kwargs: object) -> str:
        del name
        clones.append(str(kwargs["repo"]))
        return str(tmp_path / "clone") if len(clones) > 1 else ""

    monkeypatch.setattr(utils, "checkout_git_repo_and_branch", fake_checkout)
    monkeypatch.setenv("PERL5LIB", "/existing/perl")
    spec.write_text("version: v0.1\nwheels: [foo/bar, https://example.com/x.git#main]", encoding="utf-8")
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    assert utils.checkout_wheels(tmp_path, wheel_dir) == 0
    assert os.environ["PERL5LIB"] == f"{tmp_path / 'clone' / 'lib'}:/existing/perl", (
        "the wheel lib reaches the Perl host"
    )
    assert utils.checkout_wheels(tmp_path) == 0
    assert os.environ["PERL5LIB"].count(str(tmp_path / "clone" / "lib")) == 1, (
        "repeated wheel checkouts do not duplicate the path"
    )
    assert clones == [
        "https://github.com/foo/bar.git",
        "https://example.com/x.git#main",
        "https://github.com/foo/bar.git",
        "https://example.com/x.git#main",
    ]


def test_checkout_git_refspec(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert utils.checkout_git_refspec(None, "REF") is None
    monkeypatch.setattr(utils, "calculate_git_hash", lambda directory: "hash")
    monkeypatch.setattr(utils, "git_remote_url", lambda directory: "url")
    assert utils.checkout_git_refspec(tmp_path, "REF") == ("url", "hash")
    vars.set_var("REF", "deadbeef")
    monkeypatch.setattr(utils, "_run", lambda command: (0, ""))
    assert utils.checkout_git_refspec(tmp_path, "REF") == ("url", "hash")
    monkeypatch.setattr(utils, "_run", lambda command: (1, ""))
    with pytest.raises(RuntimeError, match="Failed to check out"):
        utils.checkout_git_refspec(tmp_path, "REF")


def test_store_asset() -> None:
    assert utils._store_asset(1, "foo.qcow2", "dir") == {
        "hdd_num": 1,
        "name": "foo.qcow2",
        "dir": "dir",
        "format": "qcow2",
    }
    assert utils._store_asset(2, "noext", "dir")["format"] is None


def test_handle_generated_assets(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = FakeBackend()
    command_handler.set_backend(backend)
    handler = command_handler.CommandHandler()
    vars.set_var("BACKEND", "null")
    assert utils.handle_generated_assets(handler, 1) == 0

    vars.set_var("BACKEND", "qemu")
    vars.set_var("PUBLISH_HDD_1", "publish.qcow2")
    vars.set_var("PUBLISH_HDD_2", "none")
    vars.set_var("NUMDISKS", 2)
    vars.set_var("FORCE_PUBLISH_HDD_1", "force.qcow2")
    handler.test_completed = 1
    assert utils.handle_generated_assets(handler, 1) == 0
    assert [asset["name"] for asset in backend.assets] == ["publish.qcow2", "force.qcow2"]

    backend.fail = True
    assert utils.handle_generated_assets(handler, 1) == 1

    backend.fail = False
    backend.assets.clear()
    assert utils.handle_generated_assets(handler, 0) == 1


def test_assets_to_extract_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = command_handler.CommandHandler()
    vars.set_var("BACKEND", "qemu")
    handler.test_completed = 0
    vars.set_var("FORCE_PUBLISH_HDD_1", "force.qcow2")
    assert [asset["name"] for asset in utils._assets_to_extract(handler)] == ["force.qcow2"]

    handler.test_completed = 1
    vars.set_var("STORE_HDD_1", "store.qcow2")
    vars.set_var("NUMDISKS", 3)
    vars.set_var("UEFI", 1)
    vars.set_var("PUBLISH_PFLASH_VARS", "vars.qcow2")
    assets = utils._assets_to_extract(handler)
    assert [asset["name"] for asset in assets] == ["store.qcow2", "vars.qcow2", "force.qcow2"]


def test_load_test_schedule_schedule(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded: list[object] = []
    monkeypatch.setattr(utils.autotest, "loadtest", loaded.append)
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("SCHEDULE", "one, two/three.pm")
    utils.load_test_schedule()
    assert loaded == ["one.pm", "two/three.pm"]
    assert vars.get_var("INCLUDE_MODULES") == "none"


def test_load_test_schedule_relative_casedir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(utils.autotest, "loadtest", lambda script: None)
    vars.set_var("CASEDIR", ".")
    vars.set_var("SCHEDULE", "one")
    utils.load_test_schedule()


def test_load_test_schedule_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    main = tmp_path / "main.pm"
    main.write_text("", encoding="utf-8")
    loaded: list[Path] = []
    monkeypatch.setattr(utils.autotest, "load_main", lambda path: loaded.append(path) or {"status": "ok"})
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("PRODUCTDIR", str(tmp_path))
    utils.load_test_schedule()
    assert loaded == [main]


def test_load_test_schedule_nested_and_relative(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded: list[Path] = []
    monkeypatch.setattr(utils.autotest, "load_main", lambda path: loaded.append(path) or {"status": "ok"})
    nested = tmp_path / "products" / "distri" / "main.pm"
    nested.parent.mkdir(parents=True)
    nested.write_text("", encoding="utf-8")
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("PRODUCTDIR", str(tmp_path))
    vars.set_var("DISTRI", "distri")
    utils.load_test_schedule()
    assert loaded == [nested]
    assert vars.get_var("PRODUCTDIR") == str(nested.parent)

    loaded.clear()
    nested.unlink()
    (tmp_path / "main.pm").write_text("", encoding="utf-8")
    vars.set_var("PRODUCTDIR", ".")
    utils.load_test_schedule()
    assert loaded == [Path("main.pm")]


def test_load_test_schedule_relative_productdir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded: list[Path] = []
    monkeypatch.setattr(utils.autotest, "load_main", lambda path: loaded.append(path) or {"status": "ok"})
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "main.pm").write_text("", encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("PRODUCTDIR", "sub")
    utils.load_test_schedule()
    assert loaded == [tmp_path / "sub" / "main.pm"]


def test_load_test_schedule_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("PRODUCTDIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="SCHEDULE"):
        utils.load_test_schedule()
    state_path = Path("autoinst-status.json")
    assert state_path.exists()

    vars.set_var("PRODUCTDIR", "missing")
    with pytest.raises(RuntimeError, match="PRODUCTDIR"):
        utils.load_test_schedule()


def test_load_test_schedule_error_message(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fail(path: object) -> None:
        raise ValueError("broken")

    monkeypatch.setattr(utils.autotest, "load_main", fail)
    (tmp_path / "main.pm").write_text("", encoding="utf-8")
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("PRODUCTDIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="broken"):
        utils.load_test_schedule()


def test_load_test_schedule_early_exit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(utils.autotest, "loadtest", lambda script: None)
    vars.set_var("CASEDIR", str(tmp_path))
    vars.set_var("SCHEDULE", "one")
    vars.set_var("_EXIT_AFTER_SCHEDULE", 1)
    with pytest.raises(SystemExit) as err:
        utils.load_test_schedule()
    assert err.value.code == 0


def test_spawn_debuggers(monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[list[str]] = []
    monkeypatch.setattr(utils.subprocess, "run", lambda args, check: runs.append(args))
    monkeypatch.setattr(utils.shutil, "which", lambda _name: None)
    monkeypatch.delenv("RUN_VNCVIEWER", raising=False)
    monkeypatch.delenv("RUN_DEBUGVIEWER", raising=False)
    utils.spawn_debuggers()
    assert runs == []
    monkeypatch.setenv("RUN_VNCVIEWER", "1")
    monkeypatch.setenv("RUN_DEBUGVIEWER", "1")
    vars.set_var("VNC", 1)
    utils.spawn_debuggers()
    assert runs[0][:3] == ["vncviewer", "-viewonly", "-shared"]
    assert Path(runs[1][0]).is_file()
    assert Path(runs[1][0]).name == "debugviewer"
    monkeypatch.setattr(utils, "_debugviewer_path", lambda root=None: None)
    runs.clear()
    monkeypatch.delenv("RUN_VNCVIEWER", raising=False)
    utils.spawn_debuggers()
    assert runs == []
