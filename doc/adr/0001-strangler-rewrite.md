# ADR 0001: Strangler rewrite

- **Status**: Accepted
- **Date**: 2026-12-03

## Context

The engine was a single C++/Perl program. Replacing it in one step would make every regression a
whole-engine regression, give reviewers one unreviewable diff and leave no way to compare old and new
behaviour in production. External test distributions already depend on the Perl test API and on
interface version 60.

## Decision

Replace the engine component by component behind the `OS_AUTOINST_IMPL_*` switch. Each seam gets a
Python or Rust implementation, a differential test against the still-installed legacy path, and a
gate package. A component becomes the default only after its gate is green; the switch remains a
temporary rollback path.

## Consequences

- Both implementations had to coexist long enough to compare them, which added temporary dispatch
  code and kept the legacy dependency set alive.
- Every seam had a named executable check instead of one all-or-nothing test run.
- The final step could delete the legacy code only after every default had flipped and no gate
  depended on it.
