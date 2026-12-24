# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Perl host: run Perl test modules over JSON-RPC against the Python test API."""

from __future__ import annotations

import json
import os
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import tempfile
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

from os_autoinst import log_call, perl_forwarders
from os_autoinst import vars as autoinst_vars

if TYPE_CHECKING:
    from collections.abc import Callable

ERR_NOT_STARTED = "host not started"
ERR_DISCONNECTED = "perl host disconnected"

RUNNER = textwrap.dedent(
    r"""
    use feature 'signatures';
    use strict;
    use warnings;
    use IO::Handle;
    use JSON::PP;
    use OpenQA::Isotovideo::Interface;
    use bmwqemu;

    bmwqemu::load_vars();

    open(my $sock, "+<&=$ENV{OS_AUTOINST_PERL_HOST_FD}") or die "open socket: $!";
    $sock->autoflush(1);
    my $coder = JSON::PP->new->allow_blessed;

    for my $module (grep { length } split /,/, $ENV{OS_AUTOINST_PERL_HOST_FORWARDERS} // '') {
        (my $file = $module) =~ s{::}{/}g;
        require "$file.pm";
    }

    my %NAMED = map { $_ => 1 } qw(
      timeout no_wait max_interval wait_screen_change wait_still_screen similarity_level secret
      lf failok log_name public nocheck quiet output type_command proceed_on_failure check
      check_typing_cmd buffer_size no_regex record_output record_command capture_name
      internal_marker marker_pattern hold_duration button clicktime dclick mousehide point_id
      stilltime interval allow_regex name run_args reload_needles result resultname
      terminate_with fail_message die retry delay force_status);

    sub _split_args (@args) {
        my $count = scalar @args;
        for my $offset (0 .. $count) {
            next if ($count - $offset) % 2;
            my $named_ok = 1;
            for (my $i = $offset; $i < $count; $i += 2) {
                $named_ok = 0 unless $NAMED{$args[$i]};
            }
            next unless $named_ok;
            my @positional = $offset ? @args[0 .. $offset - 1] : ();
            my %named = $offset < $count ? @args[$offset .. $count - 1] : ();
            return (\@positional, \%named);
        }
        return (\@args, {});
    }

    sub _roundtrip ($payload) {
        print $sock $coder->encode($payload) . "\n";
        while (my $line = <$sock>) {
            my $msg = JSON::PP->new->decode($line);
            if ($msg->{cmd}) {
                my ($status, $message, $ret) = _handle_cmd($msg);
                print $sock $coder->encode(
                    {status => $status, message => $message, (defined $ret ? (ret => $ret) : ())}) . "\n";
                next;
            }
            return $msg;
        }
        die "os-autoinst host disconnected\n";
    }

    sub rpc_call ($module, $func, $args, $named = undef) {
        my ($positional, $split_named) = defined $named ? ($args, $named) : _split_args(@$args);
        my $casedir = $ENV{OS_AUTOINST_CASEDIR} // '';
        my @step_frames;
        for (my $i = 10; $i > 0; $i--) {
            my (undef, $filename, $line, $subroutine) = caller $i;
            next unless length $casedir && defined $filename && index($filename, $casedir) >= 0;
            (my $short = $filename) =~ s{\Q$casedir\E/?}{};
            my $frame = "$short:$line";
            $frame .= " called $subroutine" if $subroutine;
            push @step_frames, $frame;
        }
        return _roundtrip({cmd => 'call', module => $module, func => $func,
                args => $positional, named => $split_named, step_frames => \@step_frames});
    }

    sub loadtest ($script, @args) {
        my ($positional, $named) = _split_args(@args);
        return _roundtrip({cmd => 'loadtest', script => $script, args => $positional, named => $named});
    }

    my %loaded_modules;
    my %callbacks;
    my $next_callback = 0;

    sub _register_callback ($code) {
        $callbacks{++$next_callback} = $code;
        return $next_callback;
    }

    sub _release_callback ($handle) { delete $callbacks{$handle} }

    sub _lookup_callback ($handle) {
        die "unknown callback handle $handle\n" unless $callbacks{$handle};
        return $callbacks{$handle};
    }

    sub _load_perl_module ($script) {
        return unless $script =~ m{\.pm$};
        my $path;
        for my $inc (@INC) {
            my $candidate = "$inc/$script";
            if (-e $candidate) {
                $path = $candidate;
                last;
            }
        }
        die "Can't locate $script in \@INC\n" unless $path;
        return if $loaded_modules{$path}++;
        $script =~ m{([^/]+)\.pm$} or die "loadtest: script path '$script' does not match required pattern\n";
        my $name = $1;
        my $dir = $path;
        $dir =~ s{/[^/]+$}{};
        open my $fh, '<', $path or die "Unable to open $path: $!";
        my $module = do { local $/; <$fh> };
        close $fh;
        my $vars = main::rpc_call('testapi', 'get_var', ['ENABLE_MODERN_PERL_FEATURES']);
        my $strict = $vars->{ret} ? 'use Mojo::Base -strict, -signatures;' : '';
        # A required file inherits no pragmas from its caller, so the eval must not inherit RUNNER's strict.
        my $code = "package $name;\nuse lib '$dir';\nno warnings FATAL => 'all';\nuse warnings;\n"
          . "no strict;\n$strict\n# line 1 $path\n$module";
        {
            local $SIG{__WARN__};
            local $SIG{__DIE__};
            my $ok = eval $code;
            die "Failed to load $script: $@" unless $ok;
        }
        return 1;
    }

    package main;

    my $run_args;

    sub _new_test ($class, $req) {
        my $test = $class->can('new') ? $class->new() : bless {}, $class;
        $test->{name} = $req->{name} if defined $req->{name};
        $test->{category} = $req->{category} if defined $req->{category};
        $test->{script} = $req->{script} if defined $req->{script};
        return $test;
    }

    sub _handle_cmd ($req) {
        my $status = 'ok';
        my $message;
        my $ret;
        $run_args = $req->{run_args} if exists $req->{run_args};
        my $ok = eval {
            if ($req->{cmd} ne 'load_main' && $req->{class} && $req->{script}) {
                _load_perl_module($req->{script});
            }
            if ($req->{cmd} eq 'load_main') {
                require $req->{path};
                $ret = 1;
            }
            elsif ($req->{cmd} eq 'load_module') {
                _load_perl_module($req->{script});
                $ret = 1;
            }
            elsif ($req->{cmd} eq 'callback') {
                local $_ = $req->{topic} if exists $req->{topic};
                $ret = _lookup_callback($req->{handle})->(@{$req->{args} // []});
            }
            elsif ($req->{cmd} eq 'run_module') {
                my $test = _new_test($req->{class}, $req);
                $autotest::current_test = $test;
                $ret = defined $run_args ? $test->run($run_args) : $test->run();
            }
            elsif ($req->{cmd} eq 'test_flags') {
                my $test = _new_test($req->{class}, $req);
                $ret = $test->can('test_flags') ? $test->test_flags() : {};
            }
            elsif ($req->{cmd} eq 'is_applicable') {
                my $test = _new_test($req->{class}, $req);
                $ret = $test->can('is_applicable') ? $test->is_applicable() : 1;
            }
            elsif ($req->{cmd} eq 'post_fail_hook') {
                my $test = _new_test($req->{class}, $req);
                $autotest::current_test = $test;
                $ret = $test->can('post_fail_hook') ? $test->post_fail_hook() : 1;
            }
            elsif ($req->{cmd} eq 'sync_vars') {
                my $vars = $req->{vars} // {};
                $bmwqemu::vars{$_} = $vars->{$_} for keys %$vars;
                $ret = 1;
            }
            else {
                $status = 'unknown command';
                $message = $req->{cmd};
            }
            1;
        };
        if (!$ok) {
            $status = 'error';
            $message = "$@";
        }
        return ($status, $message, $ret);
    }

    while (my $line = <$sock>) {
        my $req = JSON::PP->new->decode($line);
        my ($status, $message, $ret) = _handle_cmd($req);
        print $sock $coder->encode(
            {status => $status, message => $message, (defined $ret ? (ret => $ret) : ())}) . "\n";
    }
    """
).lstrip()

_DISPATCH_MODULES: dict[str, str] = {
    "testapi": "testapi",
    "autotest": "autotest",
    "lockapi": "lockapi",
    "mmapi": "mmapi",
    "basetest": "basetest",
    "distribution": "distribution",
    "osutils": "osutils",
    "needle": "needle",
    "backend::svirt": "backend.perl_compat",
    "backend::qemu": "backend.perl_compat",
    "backend::console_proxy": "backend.perl_compat",
}

VARIABLE_CALLS = frozenset({
    "get_variable",
    "set_variable",
    "get_variable_key",
    "set_variable_key",
    "delete_variable_key",
    "variable_exists_key",
    "variable_keys",
    "variable_clear",
    "variable_size",
})


def _callback_payload(value: object) -> object:
    """Serialize a Perl callback proxy as the handle Perl registered for it."""
    return {"callback": value.handle} if isinstance(value, PerlCallback) else value


def _json_safe(value: object) -> object:
    """Convert host return values to JSON, dropping objects Perl cannot use."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return None


class PerlCallback:
    """A Python callable that runs a coderef registered in the Perl child."""

    def __init__(self, host: PerlHost, handle: int) -> None:
        """Remember the host and the handle the Perl side returned."""
        self.host = host
        self.handle = handle

    def __call__(self, *args: object, topic: object = None) -> object:
        """Run the Perl coderef through the host socket with positional arguments and an optional `$_`."""
        return self.host.call_perl_callback(self.handle, *args, topic=topic)


class PerlHost:
    """Perl child process that loads test modules and forwards the test API."""

    def __init__(self, casedir: str | Path | None = None, productdir: str | Path | None = None) -> None:
        """Initialize host paths, socket and process placeholders."""
        self.casedir = Path(casedir) if casedir else None
        self.productdir = Path(productdir) if productdir else None
        self.process: subprocess.Popen[bytes] | None = None
        self.sock: socket.socket | None = None
        self.forwarder_dir: tempfile.TemporaryDirectory[str] | None = None
        self._buffer = ""
        self._handles: dict[int, object] = {}
        self._next_handle = 0

    def _include_paths(self, forwarder_dir: str) -> list[str]:
        """Return @INC entries, forwarders first so they shadow the Perl bodies."""
        module_dir = Path(__file__).resolve()
        paths = [forwarder_dir, str(module_dir.parents[1])]
        if self.casedir:
            paths.insert(1, str(self.casedir))
            paths.insert(2, str(self.casedir / "lib"))
        if self.productdir:
            paths.insert(3, str(self.productdir))
        return paths

    def start(self) -> None:
        """Generate forwarders and spawn the Perl child with an inherited socket."""
        host_sock, child_sock = socket.socketpair()
        os.set_inheritable(child_sock.fileno(), True)  # ruff: ignore[boolean-positional-value-in-call]

        self.forwarder_dir = tempfile.TemporaryDirectory(prefix="os-autoinst-perl-host-")
        perl_forwarders.write_all(self.forwarder_dir.name)

        cmd = ["perl"]
        for path in self._include_paths(self.forwarder_dir.name):
            cmd.extend(["-I", path])
        cmd.extend(["-I", str(Path(__file__).resolve().parents[1] / "t/lib")])
        cmd.extend(["-e", RUNNER])

        env = dict(os.environ)
        env["OS_AUTOINST_PERL_HOST_FD"] = str(child_sock.fileno())
        env["OS_AUTOINST_PERL_HOST_FORWARDERS"] = ",".join(perl_forwarders.FORWARDER_MODULES)
        env["OS_AUTOINST_CASEDIR"] = str(self.casedir or "")
        self.process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            cmd,
            env=env,
            pass_fds=(child_sock.fileno(),),
        )
        child_sock.close()
        self.sock = host_sock
        self._sync_vars()

    def _sync_vars(self) -> None:
        """Mirror the Python runtime variables into the Perl child's %bmwqemu::vars."""
        self.request({"cmd": "sync_vars", "vars": _json_safe(autoinst_vars.to_dict())})

    def _request_with_vars(self, command: dict[str, object]) -> dict[str, object]:
        """Push the current runtime variables so Perl test code reads the Python state."""
        self._sync_vars()
        return self.request(command)

    def _dispatch_call(
        self,
        module: str,
        func: str,
        args: list[object],
        named: dict[str, object] | None = None,
    ) -> object:
        """Call one Python test API function named by the Perl side."""
        import importlib  # ruff: ignore[import-outside-top-level]

        target = _DISPATCH_MODULES.get(module)
        if target is None:
            msg = f"Can't locate {module}.pm in @INC"
            raise RuntimeError(msg)
        if module == "distribution":
            from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

            target_object = autotest.get_distri()
            fn = getattr(target_object, func, None)
            if not callable(fn):
                msg = f"Undefined subroutine &{module}::{func} called"
                raise RuntimeError(msg)
            args = [self._callable_args(value) for value in args]
            named = {key: self._callable_args(value) for key, value in (named or {}).items()}
            try:
                ret = fn(*args, **(named or {}))
            except RuntimeError as err:
                if func == "add_console" and "Can't locate consoles/" in str(err):
                    return None
                raise
            return self._export(module, ret)
        args = [self._callable_args(value) for value in args]
        named = {key: self._callable_args(value) for key, value in (named or {}).items()}
        if func in VARIABLE_CALLS:
            return self._variable_call(module, func, args)
        if func == "object_method":
            return self._object_call(module, args)
        mod = importlib.import_module(f"os_autoinst.{target}")
        fn: Callable[..., object] | None = getattr(mod, func, None)
        if not callable(fn) and module == "basetest":
            from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

            current = autotest.get_current_test()
            fn = getattr(current, func, None) if current is not None else None
        if not callable(fn):
            msg = f"Undefined subroutine &{module}::{func} called"
            raise RuntimeError(msg)  # ruff: ignore[type-check-without-type-error]
        return self._export(module, fn(*args, **(named or {})))

    def _variable_result(self, module: str, value: object) -> object:
        """Serialize one variable read: objects become handles, coderefs their handle."""
        return _callback_payload(self._export(module, value))

    def _object_call(self, module: str, args: list[object]) -> object:
        """Call one method on an object this host handed to Perl as a handle."""
        handle, method = int(args[0]), str(args[1])  # type: ignore[arg-type]
        if method not in perl_forwarders.OBJECT_METHODS.get(module, frozenset()):
            msg = f"object method &{module}::{method} is not forwarded"
            raise RuntimeError(msg)
        target = self._handles.get(handle)
        if target is None:
            msg = f"unknown &{module} object handle {handle}"
            raise RuntimeError(msg)
        member = getattr(target, method)
        if callable(member):
            return self._export(module, member(*args[2:]))
        return self._export(module, member)

    def _callable_args(self, value: object) -> object:
        """Turn registered Perl callback handles into callables, recursively."""
        if isinstance(value, dict):
            if set(value) == {"callback"}:
                return PerlCallback(self, int(value["callback"]))  # type: ignore[arg-type]
            return {key: self._callable_args(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._callable_args(item) for item in value]
        return value

    def _export(self, module: str, value: object) -> object:
        """Replace module objects with handles Perl can carry over JSON."""
        from os_autoinst.needle import Needle  # ruff: ignore[import-outside-top-level]

        if isinstance(value, (list, tuple)):
            return [self._export(module, item) for item in value]
        if isinstance(value, dict):
            return {str(key): self._export(module, item) for key, item in value.items()}
        if isinstance(value, Path):
            return str(value)
        if not isinstance(value, Needle):
            return value
        self._next_handle += 1
        self._handles[self._next_handle] = value
        payload = value.to_json()
        areas = payload.get("area")
        if isinstance(areas, list):
            payload["area"] = [
                {key: item for key, item in area.items() if key != "img"} if isinstance(area, dict) else area
                for area in areas
            ]
        return {**payload, "handle": self._next_handle}

    def _variable_call(
        self,
        module: str,
        func: str,
        args: list[object],
    ) -> object:
        """Read or write one package variable the generator declared for this module."""
        import importlib  # ruff: ignore[import-outside-top-level]

        name = str(args[0]) if args else ""
        if name not in perl_forwarders.VARIABLES.get(module, ()):
            msg = f"variable &{module}::{name} is not forwarded"
            raise RuntimeError(msg)
        holder = perl_forwarders.VARIABLE_MODULE.get(module, module)
        mod = importlib.import_module(f"os_autoinst.{holder}")
        attribute = perl_forwarders.VARIABLE_ATTRIBUTES.get(module, {}).get(name, name)
        value = getattr(mod, attribute)
        rest = args[1:]
        key = str(rest[0]) if rest else ""
        handlers: dict[str, Callable[[], object]] = {
            "get_variable": lambda: self._variable_result(module, value),
            "set_variable": lambda: setattr(mod, attribute, self._callable_args(rest[0])),
            "get_variable_key": lambda: self._variable_result(module, value.get(key)),
            "set_variable_key": lambda: value.__setitem__(key, self._callable_args(rest[1])),
            "delete_variable_key": lambda: self._variable_result(module, value.pop(key, None)),
            "variable_exists_key": lambda: key in value,
            "variable_keys": lambda: list(value),
            "variable_clear": lambda: value.clear(),  # ruff: ignore[unnecessary-lambda]
            "variable_size": lambda: len(value),
        }
        return handlers[func]()

    def _dispatch_loadtest(  # ruff: ignore[no-self-use]
        self,
        script: str,
        args: list[object],
        named: dict[str, object],
    ) -> object:
        """Register a test module with the Python scheduler."""
        from os_autoinst import autotest  # ruff: ignore[import-outside-top-level]

        test = autotest.loadtest(script, *args, **named)
        return test.name if test is not None else None

    def _reply(self, payload: dict[str, object]) -> None:
        """Send one JSON line back to the Perl child."""
        if self.sock is None:
            message = ERR_NOT_STARTED
            raise RuntimeError(message)
        self.sock.sendall((json.dumps(_json_safe(payload)) + "\n").encode())

    def request(self, command: dict[str, object]) -> dict[str, object]:
        """Send one command and service interleaved RPC calls until it is answered."""
        if self.sock is None:
            return {"status": "error", "message": ERR_NOT_STARTED}
        try:
            self.sock.sendall((json.dumps(command) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError):
            return {"status": "error", "message": ERR_DISCONNECTED}
        return self._await_response()

    def _await_response(self) -> dict[str, object]:
        """Read socket lines, servicing inbound RPC calls until a reply arrives."""
        while True:
            try:
                chunk = self.sock.recv(4096)  # type: ignore[union-attr]
            except (ConnectionResetError, BrokenPipeError):
                return {"status": "error", "message": ERR_DISCONNECTED}
            if not chunk:
                return {"status": "error", "message": ERR_DISCONNECTED}
            self._buffer += chunk.decode(errors="replace")
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                if not line.strip():
                    continue
                response = self._handle_message(json.loads(line))
                if response is not None:
                    return response

    def call_perl_callback(self, handle: int, *args: object, topic: object = None) -> object:
        """Run a coderef the Perl child registered under handle and return its value."""
        command: dict[str, object] = {"cmd": "callback", "handle": handle, "args": list(args)}
        if topic is not None:
            command["topic"] = topic
        response = self.request(command)
        if response.get("status") != "ok":
            msg = f"perl callback {handle} failed: {response.get('message')}"
            raise RuntimeError(msg)
        return response.get("ret")

    def _handle_message(self, message: dict[str, object]) -> dict[str, object] | None:
        """Answer one RPC message; a command result is returned, a reply is sent."""
        if message.get("cmd") == "call":
            self._reply(self._call_reply(message))
        elif message.get("cmd") == "loadtest":
            self._reply(self._loadtest_reply(message))
        else:
            return message
        return None

    def _call_reply(self, message: dict[str, object]) -> dict[str, object]:
        """Dispatch one test API call and build the reply payload."""
        frames = message.get("step_frames")
        token = log_call.set_step_frames([str(frame) for frame in frames] if isinstance(frames, list) else None)
        try:
            ret = self._dispatch_call(
                str(message["module"]),
                str(message["func"]),
                list(message.get("args") or []),  # type: ignore[arg-type]
                dict(message.get("named") or {}),  # type: ignore[arg-type]
            )
        except Exception as err:  # ruff: ignore[blind-except]
            return {"ret": None, "error": f"{type(err).__name__}: {err}"}
        finally:
            log_call.reset_step_frames(token)
        return {"ret": ret}

    def _loadtest_reply(self, message: dict[str, object]) -> dict[str, object]:
        """Register one test module and build the reply payload."""
        args = list(message.get("args") or [])  # type: ignore[arg-type]
        named = dict(message.get("named") or {})  # type: ignore[arg-type]
        try:
            ret = self._dispatch_loadtest(str(message["script"]), args, named)
        except Exception as err:  # ruff: ignore[blind-except]
            return {"ret": None, "error": f"{type(err).__name__}: {err}"}
        return {"ret": ret}

    def load_main(self, main_path: str | Path) -> dict[str, object]:
        """Load main.pm in the Perl child, running its loadtest calls over RPC."""
        path = Path(main_path)
        if path.is_file():
            path = path.resolve()
        return self._request_with_vars({"cmd": "load_main", "path": str(path)})

    def load_module(self, script: str) -> dict[str, object]:
        """Load and compile one Perl test module in the child."""
        return self._request_with_vars({"cmd": "load_module", "script": script})

    def run_module(
        self,
        class_name: str,
        run_args: object = None,
        script: str | None = None,
        *,
        category: str | None = None,
        name: str | None = None,
    ) -> dict[str, object]:
        """Instantiate and run one test module class in the Perl child."""
        return self._request_with_vars({
            "cmd": "run_module",
            "class": class_name,
            "run_args": run_args,
            "script": script,
            "category": category,
            "name": name,
        })

    def post_fail_hook(
        self,
        class_name: str,
        script: str | None = None,
        *,
        category: str | None = None,
        name: str | None = None,
    ) -> dict[str, object]:
        """Run post_fail_hook of one test module class in the Perl child."""
        return self._request_with_vars({
            "cmd": "post_fail_hook",
            "class": class_name,
            "script": script,
            "category": category,
            "name": name,
        })

    def test_flags(self, class_name: str, script: str | None = None) -> dict[str, object]:
        """Return the test flags of one Perl test module."""
        response = self._request_with_vars({"cmd": "test_flags", "class": class_name, "script": script})
        flags = response.get("ret")
        return flags if isinstance(flags, dict) else {}

    def is_applicable(self, class_name: str, script: str | None = None) -> bool:
        """Ask one Perl test module whether it applies to this job."""
        response = self._request_with_vars({"cmd": "is_applicable", "class": class_name, "script": script})
        if response.get("status") == "error":
            msg = f"error on {script or class_name}: {response.get('message')}"
            raise RuntimeError(msg)
        return bool(response.get("ret"))

    def close(self) -> None:
        """Close the socket, stop the child and remove the generated forwarders."""
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=5)
            self.process = None
        if self.forwarder_dir is not None:
            self.forwarder_dir.cleanup()
            self.forwarder_dir = None
