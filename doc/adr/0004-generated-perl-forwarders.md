# ADR 0004: Generated Perl forwarders

- **Status**: Accepted
- **Date**: 2026-12-03

## Context

openSUSE and other distributions ship test modules written in Perl against `testapi`, `basetest`,
`distribution`, `lockapi`, `mmapi`, `autotest`, `needle` and `osutils`. Requiring every distribution
to rewrite its tests before the engine switch would block the migration. Keeping two live Perl
implementations would recreate the drift the rewrite removes.

## Decision

Generate the Perl modules at Perl-host start from `python/os_autoinst/perl_forwarders.py` into a
temporary directory placed first on `@INC`. Each generated module forwards calls over the existing
JSON-RPC channel, ties exported variables to the Python state, and registers coderef callbacks as
handles. Only modules that cannot cross that boundary stay as live host internals: `bmwqemu`,
`myjsonrpc`, `signalblocker`, `ocr` and `log`.

## Consequences

- The public Perl test API keeps working without duplicate bodies in the tree.
- The generated surface must track the Python API; `t/77-forwards.py` and `t/92-perl-host.py` guard it.
- Host-internal modules are deleted only with their last consumer, not replaced by a forwarder.
- Debugging a call may cross the Perl/Python boundary, so the RPC token and error message are part of
  the compatibility surface.
