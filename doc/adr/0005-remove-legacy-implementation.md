# ADR 0005: Remove the legacy implementation

- **Status**: Accepted
- **Date**: 2026-12-03

## Context

After every component defaulted to the Python or Rust implementation and the differential gates were
green, the legacy C++, Perl backends, consoles, orchestrator and test API bodies were still shipped.
Keeping them meant two implementations, twice the dependency surface and two places to fix a bug.

## Decision

Delete the legacy C++ and Perl implementations, their tests and their dead dependencies. Keep the
`OS_AUTOINST_IMPL_*` variable for two openQA release cycles, default it to `python` (or `rust` for
`VIDEOENCODER`/`SND2PNG`), and keep accepting `legacy` for that window: it logs one warning per
component and runs the current implementation, so existing jobs survive the upgrade. Remove the
variable after the window. Keep the Perl host internals, the generated forwarders,
`OpenQA::Isotovideo::Interface` and `OpenQA::Benchmark::Stopwatch`, and keep interface version 60
unchanged.

## Consequences

- There is no in-tree rollback to the removed implementation; the warning names the retained legacy
  selection and runs the maintained implementation instead of aborting.
- The dependency set, test tree and CI jobs shrink to the maintained implementation.
- External consumers that still set `legacy` keep working with a warning until the variable is
  removed after the two-cycle window.
- The compatibility surface is now the generated Perl forwarders plus the documented host internals.
