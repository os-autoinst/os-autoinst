# Feature Parity Contract

Feature parity is a written contract, not "tests pass". Each clause group below
defines a required functional domain, the target interface version it applies
to, and an executable check that reviewers can run to verify compliance.

Target interface version: `OpenQA::Isotovideo::Interface::version` (v60).

The checks run against the Python implementation; the Perl and C++ implementation they were
originally written for was removed in seam F. `OpenQA::Isotovideo::Interface::version` stays in
Perl because external test distributions read it.

Every command below names a test that exists at `95f08d7cc`. The deleted Perl suites named in
the earlier draft (`t/14-isotovideo.t`, `t/01-test_needle.t`, `t/03-testapi.t`,
`t/05-distribution.t`, `t/17-basetest.t`, `t/30-mmapi.t`, `t/07-commands.t`,
`t/19-isotovideo-command-processing.t`, `t/18-backend-qemu.t`, `t/29-backend-driver.t`,
`t/26-video_stream.t`, `t/27-consoles-*`, `t/10-virtio_terminal.t`, `t/31-sshSerial.t` and
`t/45-vnctest.t`) have a replacement in the clause that used them. No clause depends on an
unrunnable path.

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
    make test-perl-testsuite TESTS="t/99-full-stack.t" \
      && python3 -m pytest -q t/95i-isotovideo-cli.py t/95j-isotovideo-cli-dispatch.py \
           t/95a-isotovideo-utils.py t/67-python-state.py
    ```
  - Expected Result: `make` prints `Result: PASS`, pytest reports no failures, exit code 0.
  - Replaced paths: `t/14-isotovideo.t` and `t/14-debugging-tools.t` were removed with the Perl
    orchestrator. `t/95i`/`t/95j` cover the CLI, exit codes and version dispatch,
    `t/99-full-stack.t` the end-to-end run, and `t/67-python-state.py` both state artifacts
    (`autoinst-status.json` and the legacy `base_state.json`). `tools/artifact-diff` remains
    the differential comparator for two run directories.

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
    make test-perl-testsuite TESTS="t/24-myjsonrpc.t t/24-myjsonrpc-debug.t t/24-myjsonrpc-debug-var.t t/24-myjsonrpc-transcript.t t/16-send_with_fd.t" \
      && python3 -m pytest -q t/64-python-ipc-parity.py t/95g-ipc-replay.py
    ```
  - Expected Result: `make` prints `Result: PASS`, pytest reports no failures, exit code 0.
  - No path in this clause was deleted. The Python IPC coverage is `t/64-python-ipc-parity.py`,
    not the removed `python/t/test_ipc.py`; `t/95g-ipc-replay.py` covers `tools/ipc-replay`.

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
    make test-perl-testsuite TESTS="t/01-image-search.t t/73-tinycv-differential.t" \
      && python3 -m pytest -q t/65-python-vars.py t/85-mmapi.py t/86-lockapi.py \
           t/87-needle.py t/88-basetest.py t/89-distribution.py t/90a-testapi-vars.py \
           t/90b-testapi-input.py t/90c-testapi-screen.py t/90d-testapi-mouse.py \
           t/90e-testapi-upload.py t/90f-testapi-vm.py t/90g-testapi-misc.py t/91-autotest.py
    ```
  - Expected Result: `make` prints `Result: PASS`, pytest reports no failures, exit code 0.
  - Replaced paths: the deleted `t/01-test_needle.t`, `t/03-testapi.t`, `t/05-distribution.t`,
    `t/17-basetest.t` and `t/30-mmapi.t` map to `t/87-needle.py`, `t/90*`,
    `t/89-distribution.py`, `t/88-basetest.py` and `t/85-mmapi.py`/`t/86-lockapi.py`.
    `t/01-image-search.t` and `t/73-tinycv-differential.t` keep the Rust needle-search corpus.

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
    python3 -m pytest -q t/74-commands-http.py t/75-commands-ws.py \
      t/76-commands-daemon.py t/95-isotovideo-command-handler.py t/95j-isotovideo-cli-dispatch.py
    ```
  - Expected Result: pytest reports no failures, exit code 0.
  - Replaced paths: the deleted `t/07-commands.t` and `t/19-isotovideo-command-processing.t`
    map to `t/74`-`t/76` and `t/95-isotovideo-command-handler.py`; the developer-mode
    dispatch is covered by `t/75-commands-ws.py` and `t/95j-isotovideo-cli-dispatch.py`.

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
    python3 -m pytest -q t/80*.py t/81*.py t/82*.py t/83*.py t/87*.py \
      t/95e-isotovideo-driver.py t/96-generalhw.py t/97*.py t/98-s390x.py \
      t/99-spvm.py t/100-pvm-hmc.py t/101-vagrant.py t/102-null.py \
      t/103*.py t/104*.py t/105*.py t/106*.py t/107*.py t/108*.py \
      t/109*.py t/110*.py t/111*.py t/112*.py t/113*.py t/114*.py t/115*.py
    ```
  - Expected Result: pytest reports no failures, exit code 0.
  - Replaced paths: the deleted `t/18-backend-qemu.t` maps to `t/82*`/`t/83*` and
    `t/95e-isotovideo-driver.py`; `t/29-backend-driver.t` to `t/95e`; the backend
    suites to `t/87*` and `t/96`-`t/102`; and the deleted console suites
    `t/26-video_stream.t`, `t/27-consoles-*`, `t/31-sshSerial.t`, `t/45-vnctest.t`
    and `t/10-virtio_terminal.t` to `t/103*`-`t/114*`. `tools/migration-gates
    s4f s4-qemu s4-svirt s4-generalhw s4-ipmi s4-s390x s4-spvm s4-pvm-hmc
    s4-vagrant s4-null s4-virt-defaults s4-vmware s4-s3270 s4-ssh
    s4-video-stream s4-vnc s4-virtio-terminal` runs the same suites with the
    per-backend coverage floor.

---

## Clause 6: Packaging & Integration

- **Target Interface Version**: v60
- **Scope**:
  - The `OS_AUTOINST_IMPL_*` switch contract: `python` (or `rust` for the leaf tools) is the
    default; `legacy` stays accepted for two openQA release cycles, logs one warning per component
    and runs the current implementation; unknown values fail with the documented error.
  - Dependency consistency declared in `dependencies.yaml`, spec file, and
    installed tree checks.
- **Executable Check**:
  - Command:
    ```sh
    make test-perl-testsuite TESTS="xt/27-make-update-deps.t" \
      && tools/check-installed-files \
      && tools/migration-gates s7
    ```
  - Expected Result: `make` prints `Result: PASS`, the installed-file check exits 0, and the
    gate prints `all requested packages passed`; exit code 0.
  - Replaced paths: `t/29a-backend-python-driver.t` was deleted with the Perl driver; the `s7`
    stanza covers the surviving switch contract, generated forwarders, dependency consistency
    and packaging, and it is the check a reviewer runs for this clause.
