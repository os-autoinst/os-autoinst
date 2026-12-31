# ADR 0003: Python orchestrator

- **Status**: Accepted
- **Date**: 2026-12-03

## Context

The Perl orchestrator combined process management, the command server, the test API and backends in
one language, with state spread across package variables and sockets. The rewrite needed a smaller
process tree, one implementation of the JSON-RPC framing and a testable CLI with the existing exit
codes and interface version 60.

## Decision

Implement `isotovideo`, the runner, the command handler, the command server, the backends and the
autotest driver in Python under `python/os_autoinst/`. `script/isotovideo` is the Python CLI. The
process tree, socket framing, command tokens, HTTP/WebSocket routes, workdir artifacts and exit codes
stay compatible with the Perl implementation.

## Consequences

- Python becomes a runtime dependency of the engine; the Perl test-module host remains for
  distributions that ship Perl tests.
- The orchestrator and its seams are testable with pytest, while the end-to-end behaviour stays
  covered by `t/99-full-stack.t`.
- The interface version and the version string are preserved for external consumers.
