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

## Image core

`ppmclibs/tinycv.xs` is a plain C XS shim over the `extern "C"` ABI of `rust/os-autoinst-core`. It
still provides the `cv::` helpers and the `tinycv::Image` methods that Perl test code uses, while
every image operation (decoding, matching, scaling, VNC framebuffer conversion) runs in Rust.

## Removed legacy implementation

The C++ image core, the Perl backends, consoles, orchestrator and test API bodies were removed once
their replacements were the default. `OS_AUTOINST_IMPL_*` remains accepted for two openQA release
cycles; the removed `legacy` value is rejected with an error that names the removal and the accepted
values instead of falling back or warning.
