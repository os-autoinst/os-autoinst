# Feature Parity Contract

Feature parity is a written contract, not "tests pass". Each clause group below
defines a required functional domain, the target interface version it applies
to, and an executable check that reviewers can run to verify compliance.

Target interface version: `OpenQA::Isotovideo::Interface::version` (v60).

The checks run against the Python implementation; the Perl and C++ implementation they were
originally written for was removed in seam F. `OpenQA::Isotovideo::Interface::version` stays in
Perl because external test distributions read it.

---

## Clause 1: Worker/Engine

- **Target Interface Version**: v60
- **Scope**:
  - Command-line arguments: `-d`/`--debug`, `--workdir=PATH`, `--color=MODE`,
    `-h`/`--help`, `-v`/`--version`, `-e`/`--exit-status-from-test-results`.
  - Process exit codes: `0` (clean success), `1` (fatal execution error),
    `100` (API failure), `101` (test failure when `-e` is active).
  - Version string reporting: `--version` must match
    `Current version is <commit_or_UNKNOWN> [interface v<version>]`.
  - Workdir runtime artifacts: `vars.json`, `test_order.json`, `testresults/`,
    `base_state.json`, `autoinst-status.json`, `autoinst-log.txt` (in line format
    expected by openQA web parser), `serial0`, `video.*`, `ulogs/`.
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="t/14-isotovideo.t"
    ```
    (In stage S6, extended with `python3 -m pytest -q python/t/test_engine.py` and
    `tools/artifact-diff <legacy_run_dir> <python_run_dir>`.)
  - Expected Result: `Result: PASS`, exit code 0.

---

## Clause 2: Inter-Process Communication (IPC)

- **Target Interface Version**: v60
- **Scope**:
  - Every JSON-RPC message exchanged across the three primary seams:
    `isotovideo <-> autotest`, `isotovideo <-> backend`, and
    `isotovideo <-> commands`.
  - Framing: NDJSON on UNIX stream sockets, token-based request/response matching
    (`json_cmd_token`), token-less messages, multi-message incremental parsing,
    interleaved unsolicited events (`QUIT`, status updates), and file descriptor
    passing (`SCM_RIGHTS` via `send_with_fd`).
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="t/24-myjsonrpc.t t/24-myjsonrpc-debug.t t/24-myjsonrpc-debug-var.t t/16-send_with_fd.t"
    ```
    (In stage S0, validated via `tools/ipc-replay`; in stage S0b, Python IPC
    coverage via `python3 -m pytest -q python/t/test_ipc.py`.)
  - Expected Result: `Result: PASS`, exit code 0.

---

## Clause 3: Test API

- **Target Interface Version**: v60
- **Scope**:
  - `testapi`, `basetest`, and `distribution` execution semantics.
  - Needle format matching, tag matching, area definitions, and match tolerance
    calculations.
  - Shared lock and memory APIs (`lockapi`, `mmapi`), and runtime configuration
    variables (`bmwqemu::vars`).
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="t/01-test_needle.t t/03-testapi.t t/05-distribution.t t/17-basetest.t t/30-mmapi.t"
    ```
    (In stage S2c, the Rust FFT needle search is checked via
    `tools/migration-gates s2c` and its 82-check differential corpus. In stage S5,
    native Python test API parity checked via `python3 -m pytest -q python/t/test_testapi.py`.)
  - Expected Result: `Result: PASS`, exit code 0.

---

## Clause 4: Command Server

- **Target Interface Version**: v60
- **Scope**:
  - HTTP routes (`/`, `/status`, `/vars`, `/streaming/`, `/ws`).
  - WebSocket command handling, interactive debugging controls, and developer
    mode interface (`developer_mode_*_version`).
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="t/07-commands.t t/19-isotovideo-command-processing.t"
    ```
    (In stage S3, Python command server checked via `python3 -m pytest -q python/t/test_commands.py`.)
  - Expected Result: `Result: PASS`, exit code 0.

---

## Clause 5: Backend

- **Target Interface Version**: v60
- **Scope**:
  - Every backend configuration variable documented in `doc/backend_vars.md`
    for each respective engine (QEMU, s390x, IPMI, generalhw, svirt, spvm,
    pvm_hmc, vagrant, null, virt).
  - Virtual console multiplexing and selection (serial, VNC, SSH, s3270).
  - Multi-machine networking topologies (TAP, Open vSwitch), snapshotting, and
    rollback controls.
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="t/18-backend-qemu.t t/29-backend-driver.t"
    ```
    (In stages S4f and S4-qemu, the Python framework, console registry, QEMU
    command-line derivation and process plumbing are checked via
    `tools/migration-gates s4f`, its `t/80*`-`t/83*` suites including
    `t/83a-qemu-backend.py`, and `tools/migration-gates s4-qemu` for the
    full-stack slice.)
  - Expected Result: `Result: PASS`, exit code 0.

---

## Clause 6: Packaging & Integration

- **Target Interface Version**: v60
- **Scope**:
  - Dual implementation coexistence without regression.
  - Dependency consistency declared in `dependencies.yaml`, spec file, and
    installed tree checks.
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="xt/27-make-update-deps.t" && tools/check-installed-files
    ```
    (The backend implementation switch is checked by
    `t/29a-backend-python-driver.t` inside `tools/migration-gates s4f`. In stage S7,
    verified via `tools/migration-gates s7`.)
  - Expected Result: `Result: PASS`, exit code 0.
