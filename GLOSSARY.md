# Glossary

Engine-facing terms as used in this repository. The migration documents and ADRs use these
meanings.

- **isotovideo**: the engine entry point (`script/isotovideo` -> `python/os_autoinst/isotovideo/`).
  It parses the command line, prepares the workdir, starts the child processes, relays commands and
  performs cleanup.
- **backend**: the component that creates, starts, controls and stops the machine under test and
  owns the consoles. Examples are QEMU, svirt, s390x, IPMI and the null backend.
- **console**: a channel to the machine under test, such as VNC, video_stream, virtio-terminal,
  SSH, s3270 or a serial terminal. Consoles are registered by the backend and selected by test code.
- **autotest**: the component that loads the test schedule, runs test modules and mediates
  `testapi` calls. It runs in the engine process tree next to the backend.
- **testapi**: the stable Perl/Python API used by test modules (`assert_screen`, `send_key`,
  `select_console`, `type_string`, ...). The Python implementation lives in `testapi*.py`; the Perl
  module is generated as a forwarder.
- **needle**: a reference image plus match areas, tags and metadata used by screen assertions.
  Needle search is implemented in the Rust image core.
- **job**: one engine run with one workdir, one `vars.json`, one test schedule and one result set.
  A job may contain several test modules.
- **distribution**: a test distribution: the `main.pm`/`main.py` entry point, test modules, needles
  and distribution defaults supplied by a product repository.
- **forwarder**: a Perl module generated at Perl-host start from `perl_forwarders.py` that represents
  a Python module (`testapi`, `basetest`, `distribution`, ...) and forwards calls over JSON-RPC.
- **host**: the Perl process that runs a test module written in Perl (or the Lua host for a Lua
  module). It loads the module, provides the generated forwarders and returns test results to
  autotest.
