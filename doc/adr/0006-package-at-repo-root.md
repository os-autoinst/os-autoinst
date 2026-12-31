# ADR 0006: Python package at the repository root

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Plan 059 put the Python package under `python/os_autoinst/` while the rewrite coexisted with the
Perl implementation and the Rust workspace. After the legacy implementation was removed, the
`python/` level only lengthened every path, `PYTHONPATH`, coverage scope and install destination; the
import name never depended on it.

## Decision

Move the package to `os_autoinst/` at the repository root. `rust/` keeps its layout, including the
`rust/os-autoinst-core` and `rust/crates/*` split. The installed layout becomes
`lib/os-autoinst/os_autoinst`, and the entry points find it from their own directory. Do not
introduce a `src/` level.

## Consequences

- `PYTHONPATH=python` and `coverage --source=python/os_autoinst` disappear; the repository root is
  importable through `python3 -m pytest` and the entry points.
- The CMake install now ships the whole package directory instead of a hand-maintained file list, so
  the installed engine can import every module it needs.
- ADR 0003 and ADR 0004 keep their bodies as historical records; this ADR supersedes their path
  statements.
- A future move to `src/` would be a separate ADR and would extend the paths again.
