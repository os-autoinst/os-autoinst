# Migration File Ownership & Frozen Interfaces

## Frozen Interfaces

The following interfaces are frozen in stage `s0`. Any subsequent modification
requires an explicit integration-worker pull request:

1. **Component Registry Variables & Values**:
   - Environment variables: `OS_AUTOINST_IMPL_<COMPONENT>`.
   - Allowed values: `python` (default); `rust` for `VIDEOENCODER` and `SND2PNG`.
   - Retained value: `legacy` is accepted for two openQA release cycles, logs one
     warning per component and runs the current implementation (`python`, or `rust`
     for `VIDEOENCODER` and `SND2PNG`); it never aborts.
   - Error behavior: Unrecognized values cause immediate fatal termination
     identifying both the variable and invalid value.
   - Persistence: Resolved component map logged and recorded in `vars.json`.

2. **IPC Transcript Recording**:
   - Activation flag: `OS_AUTOINST_IPC_TRANSCRIPT=1`.
   - Storage directory: `$workdir/ipc-transcript/`.
   - Channel file naming: `<channel>.ndjson` (e.g., `autotest.ndjson`, `backend.ndjson`, `commands.ndjson`).
   - Line format: Single-line NDJSON.
   - Schema:
     ```json
     {
       "ts": 1700000000.123456,
       "dir": "send" | "recv",
       "channel": "<channel_name>",
       "msg": { ... }
     }
     ```

3. **Differ Normalization Rules**:
   - Artifact differ `tools/artifact-diff`:
     - `autoinst-log.txt`: Timestamps masked to `[TIMESTAMP]`, process IDs masked
       to `[PID]`, random tokens/hashes masked.
     - `test_order.json` / `vars.json` / `testresults/*.json`: Key-sorted JSON
       comparison with volatile timestamp/path normalizations.
   - IPC replay differ `tools/ipc-replay`:
     - Token masking (`json_cmd_token`), volatile socket path masking.

4. **Gate Script Contract**:
   - CLI syntax: `tools/migration-gates --list | <package>...`.
   - Environment overrides: `GATES_DRY_RUN=1`, `COVERAGE_MIN=<percent>`.
   - Log location: `local/059-gates/<package>.log`.
   - Exit code: 0 only when all gates for all specified packages pass; non-zero
     on any failure.

5. **Package & Workspace Layout**:
   - Python root package: `python/os_autoinst/`.
   - Rust workspace: `rust/` containing top-level `Cargo.toml`.

---

## Work Package Ownership Map

To ensure conflict-free parallel development, each work package is restricted
to writing only within its assigned file domain:

| Package | Allowed Write Paths | Description |
|---|---|---|
| `integration` | `dependencies.yaml`, `os-autoinst.spec`, `CMakeLists.txt`, `README.md`, `doc/migration/` updates | Shared build & packaging definitions, repository rebases. |
| `s0` | `doc/migration/*`, `tools/migration-gates`, `tools/ipc-replay`, `tools/artifact-diff`, `myjsonrpc.pm` (transcript recorder only), `script/isotovideo` (component registry switch only), `python/os_autoinst/*` skeleton, `rust/*` skeleton, CMake wiring for Rust target | Strangler harness, switch, skeletons. |
| `s0b` | `python/os_autoinst/{bmwqemu,logging,osutils,fd,ipc}.py`, `t/*.py` | Python core runtime primitives. |
| `s1` | `rust/crates/videoencoder/*`, `rust/crates/snd2png/*`, `rust/crates/debugviewer/*` | Rust leaf CLI tools. |
| `s2a` | `rust/crates/tinycv/*`, `ppmclibs/*` | Tinycv C-ABI replacement shim. |
| `s2b` | `rust/crates/tinycv_core/*`, Python bindings, XS compatibility layer | Clean typed tinycv core. |
| `s3` | `python/os_autoinst/commands/*`, `python/t/test_commands.py` | Python command server and HTTP/WS routes. |
| `s4f` | `python/os_autoinst/backend/{base,driver,console}.py`, `python/t/test_backend_base.py` | Backend framework in Python. |
| `s4-qemu` | `python/os_autoinst/backend/qemu.py`, `python/t/test_backend_qemu.py` | QEMU backend port. |
| `s4-<backend>` | `python/os_autoinst/backend/<backend>.py` | Individual backend ports (svirt, ipmi, etc.). |
| `s5` | `python/os_autoinst/autotest/*`, `python/t/test_autotest.py` | Autotest, testapi, Perl/Lua host drivers. |
| `s6` | `python/os_autoinst/orchestrator/*`, `python/t/test_isotovideo.py` | Python isotovideo orchestrator. |
| `s7` | Legacy code removals, deprecations | Final cleanup and dead code removal. |
