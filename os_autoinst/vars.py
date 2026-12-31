# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runtime variables management with bmwqemu parity."""

import fcntl
import json
import re
from collections.abc import Mapping
from pathlib import Path

_VARS: dict[str, object] = {}
ERR_PARSE_VARS = "parse error in vars.json:\n"


def _skip_to_eol(s: str, start: int, n: int) -> int:
    i = start
    while i < n and s[i] != "\n":
        i += 1
    return i


def _skip_block_comment(s: str, start: int, n: int) -> int:
    i = start
    while i + 1 < n and not (s[i] == "*" and s[i + 1] == "/"):
        i += 1
    return i + 2


def strip_relaxed_json(s: str) -> str:
    """Strip shell-style and C-style comments and trailing commas from JSON string."""
    tokens: list[str] = []
    i = 0
    n = len(s)
    in_string = False
    escape = False
    while i < n:
        c = s[i]
        if in_string:
            tokens.append(c)
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            i += 1
        elif c == '"':
            in_string = True
            tokens.append(c)
            i += 1
        elif c == "#":
            i = _skip_to_eol(s, i, n)
        elif c == "/" and i + 1 < n and s[i + 1] == "/":
            i = _skip_to_eol(s, i + 2, n)
        elif c == "/" and i + 1 < n and s[i + 1] == "*":
            i = _skip_block_comment(s, i + 2, n)
        else:
            tokens.append(c)
            i += 1
    cleaned = "".join(tokens)
    return re.sub(r",\s*([\]}])", r"\1", cleaned)


def load_relaxed_json(path: Path | str) -> dict[str, object]:
    """Read and decode relaxed JSON file with comments and trailing commas."""
    p = Path(path)
    content = p.read_text(encoding="utf-8")
    cleaned = strip_relaxed_json(content)
    try:
        data: object = json.loads(cleaned)
    except json.JSONDecodeError as err:
        msg = f"{ERR_PARSE_VARS}{err}"
        raise ValueError(msg) from err
    if not isinstance(data, dict):
        msg = f"{ERR_PARSE_VARS}top level must be a JSON object"
        raise TypeError(msg)
    return data


def load_vars(path: Path | str = "vars.json") -> bool:
    """Load variables from JSON file into global storage using relaxed decoding."""
    p = Path(path)
    if not p.is_file():
        return False
    data = load_relaxed_json(p)
    _VARS.clear()
    _VARS.update(data)
    return True


def save_vars(
    path: Path | str = "vars.json",
    vars_dict: Mapping[str, object] | None = None,
    *,
    no_secret: bool = False,
) -> None:
    """Save variables to JSON file with flock, truncate, and canonical 3-space indentation."""
    source = _VARS if vars_dict is None else vars_dict
    write_vars = dict(source)

    if no_secret:
        hide_re = r"^_SECRET_|_PASSWORD"
        extra = source.get("_HIDE_SECRETS_REGEX")
        if extra and isinstance(extra, str):
            hide_re += f"|{extra}"
        pattern = re.compile(hide_re)
        write_vars = {k: v for k, v in write_vars.items() if not pattern.search(k)}

    payload = json.dumps(write_vars, indent=3, sort_keys=True, separators=(",", " : ")) + "\n"
    target = Path(path)
    with target.open("w", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.truncate(0)
            f.write(payload)
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def get_var(key: str, default: object = None) -> object:
    """Get variable value by key from global storage."""
    return _VARS.get(key, default)


def asset_path(asset_type: str, asset_name: str, *, root: Path | str = ".", assetdir: object = None) -> Path:
    """Return where a job asset is expected, preferring a copy in the pool directory."""
    if "/" not in asset_name:
        pool_path = Path(root, asset_name)
        if pool_path.is_file():
            return pool_path
    directory = "." if assetdir is None else str(assetdir)
    return Path(root, directory, asset_type, asset_name)


def set_var(key: str, value: object) -> None:
    """Set variable key and value in global storage."""
    _VARS[key] = value


def to_dict() -> dict[str, object]:
    """Return a shallow copy of the global variables dictionary."""
    return dict(_VARS)


def clear_vars() -> None:
    """Clear all global variables."""
    _VARS.clear()


def parse_run_args(args: list[str]) -> dict[str, str]:
    """Parse key=value CLI arguments into a dict with uppercase keys."""
    res: dict[str, str] = {}
    for arg in args:
        m = re.match(r"^([a-zA-Z0-9_\[\]\.]+)=(.*)$", arg)
        if m:
            res[m.group(1).upper()] = m.group(2)
    return res


def merge_backend_defaults(defaults: Mapping[str, object]) -> None:
    """Merge backend default variables for keys not already set."""
    for key, val in defaults.items():
        if key not in _VARS:
            _VARS[key] = val


def init_vars(
    args: list[str] | None = None,
    backend_defaults: Mapping[str, object] | None = None,
    path: Path | str = "vars.json",
) -> dict[str, object]:
    """Initialize variables: load file, merge backend defaults, then apply CLI overrides."""
    load_vars(path)
    if backend_defaults:
        merge_backend_defaults(backend_defaults)
    if args:
        _VARS.update(parse_run_args(args))
    return dict(_VARS)


class Vars:
    """Storage for runtime configuration variables."""

    def __init__(self, initial: Mapping[str, object] | None = None) -> None:
        """Initialize variables dictionary."""
        self._data: dict[str, object] = dict(initial or {})

    def get(self, key: str, default: object = None) -> object:
        """Get variable by key."""
        return self._data.get(key, default)

    def set(self, key: str, value: object) -> None:
        """Set variable key and value."""
        self._data[key] = value

    def to_dict(self) -> dict[str, object]:
        """Return shallow copy of variables."""
        return dict(self._data)

    def save(self, path: Path | str = "vars.json", *, no_secret: bool = False) -> None:
        """Save variables as JSON file."""
        save_vars(path, vars_dict=self._data, no_secret=no_secret)

    @classmethod
    def load(cls, path: Path | str = "vars.json") -> "Vars":
        """Load variables from JSON file."""
        data = load_relaxed_json(path)
        return cls(data)
