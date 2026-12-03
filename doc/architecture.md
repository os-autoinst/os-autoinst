# os-autoinst architecture

This document gives an overview of the multi-process architecture of os-autoinst. The engine is
implemented in Python; the image operations are implemented in Rust and exposed to Perl test code
through a thin C XS binding.

## Process tree

Once everything is running, the process tree looks like this:

* **isotovideo**: the Python CLI (`script/isotovideo` -> `python/os_autoinst/isotovideo/cli.py`),
  spawns the other processes, runs the IO loop for passing commands and performs cleanup
  - relevant files: `python/os_autoinst/isotovideo/{cli,runner,command_handler,driver,utils}.py`

    * **backend**: spawns and controls the backend (for example QEMU), handles the consoles and
      captures screenshots
      - relevant files: `python/os_autoinst/backend/*.py`, `python/os_autoinst/console/*.py`,
        `python/os_autoinst/qemu/*.py`

        * **qemu** (for instance)

        * **videoencoder**: encodes the Ogg Theora file
          - relevant files: `rust/crates/videoencoder/`

    * **autotest**: determines the test order, runs the test code and calls the test API
      - relevant files: `python/os_autoinst/autotest.py`, `python/os_autoinst/testapi*.py`,
        `python/os_autoinst/{basetest,distribution,needle}.py`

    * **Perl test-module host**: runs test modules written in Perl and forwards every test API call
      to the Python autotest process (`python/os_autoinst/perl_host.py`, `lua_host.py`); the
      `testapi`, `basetest`, `distribution`, `lockapi`, `mmapi`, `autotest`, `needle` and `osutils`
      Perl modules are generated into a temporary directory at host start
      - relevant files: `python/os_autoinst/perl_forwarders.py`

    * **command server**: provides GET/POST HTTP routes and the WebSocket API used by the worker
      - relevant files: `python/os_autoinst/commands*.py`

## Retained Perl modules

Six Perl modules stay live because their work has to happen inside the Perl process or cannot cross
the JSON-RPC boundary. They are host internals, not part of the forwarded test API:

- `bmwqemu.pm` — owns the tied `%vars`, the workdir JSON helpers and the one-shot state writer.
  Perl code reads `%vars` directly, so a forwarder would pay one RPC per read and would not expose
  the same tied hash.
- `cv.pm` — loads the compiled `tinycv` binding and adjusts `@INC` for the build or installed tree.
  Loading an XS library is a process-local operation.
- `log.pm` — formats and writes log lines and owns the callbacks on hot paths such as `testapi::diag`
  and distribution logging. Forwarding every line would add an RPC round trip per line.
- `myjsonrpc.pm` — is the FD-based JSON-RPC transport itself, including token matching and
  `SCM_RIGHTS`. Forwarding a transport call through that transport is circular, and file descriptors
  are not JSON values.
- `ocr.pm` — calls tesseract with a `tinycv`/`core.Image` object. Image objects do not cross JSON-RPC,
  so the OCR caller stays next to the image binding.
- `signalblocker.pm` — changes the POSIX signal mask of the current process. The Python process
  cannot change the mask of its Perl host on its behalf.

`OpenQA::Isotovideo::Interface` also stays: external distributions read its interface version.
`OpenQA::Benchmark::Stopwatch` stays with the surviving Perl tests and the benchmark helpers. The
modules that test distributions import (`testapi`, `basetest`, `distribution`, `lockapi`, `mmapi`,
`autotest`, `needle`, `osutils`) are generated at host start and are not tracked as Perl bodies.

## Image core

`ppmclibs/tinycv.xs` is a plain C XS shim over the `extern "C"` ABI of `rust/os-autoinst-core`. It
still provides the `cv::` helpers and the `tinycv::Image` methods that Perl test code uses, while
every image operation (decoding, matching, scaling, VNC framebuffer conversion) runs in Rust.

## Removed legacy implementation

The C++ image core, the Perl backends, consoles, orchestrator and test API bodies were removed once
their replacements were the default. `OS_AUTOINST_IMPL_*` remains accepted for two openQA release
cycles; selecting `legacy` logs one warning per component and runs the current implementation
(`python`, or `rust` for `VIDEOENCODER` and `SND2PNG`), so an existing job keeps running while the
variable is retired. Unknown values still fail with the documented registry error.
