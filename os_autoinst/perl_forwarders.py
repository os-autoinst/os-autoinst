# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generate the Perl forwarder modules that marshal to the Python host."""

from __future__ import annotations

import inspect
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from os_autoinst.distribution import Distribution

TESTAPI_SUBS = ("get_distribution",)

DISTRIBUTION_GUARD = "pretty_serial_marker_guard"

DISTRIBUTION_METHODS = tuple(
    name for name, _member in inspect.getmembers(Distribution, inspect.isfunction) if not name.startswith("_")
)

DISTRIBUTION_CALLS = tuple(name for name in DISTRIBUTION_METHODS if name != DISTRIBUTION_GUARD)

NEEDLE_OBJECT_METHODS = frozenset({
    "area",
    "file",
    "get_image",
    "get_property_value",
    "has_property",
    "has_tag",
    "name",
    "png",
    "properties",
    "register",
    "tags",
    "to_json",
    "unregister",
    "unregistered",
})

BASETEST_METHODS = (
    "capture_filename",
    "compute_test_execution_time",
    "details",
    "done",
    "execution_time",
    "fail_if_running",
    "get_new_serial_output",
    "next_resultname",
    "parse_serial_output_qemu",
    "record_resultfile",
    "record_screenfail",
    "record_screenmatch",
    "record_serialresult",
    "record_soft_failure_result",
    "record_testresult",
    "register_extra_test_results",
    "remove_last_result",
    "result",
    "run_post_fail",
    "save_test_result",
    "search_for_expected_serial_failures",
    "skip_if_not_running",
    "start",
    "stop_audiocapture",
    "take_screenshot",
    "timeout_screenshot",
    "total_result_count",
    "verify_sound_image",
    "write_resultfile",
)

TESTAPI_EXPORTS = (
    "get_realname",
    "set_realname",
    "get_username",
    "set_username",
    "get_password",
    "set_password",
    "get_serialdev",
    "set_serialdev",
    "get_var",
    "get_required_var",
    "check_var",
    "set_var",
    "get_var_array",
    "check_var_array",
    "autoinst_url",
    "host_ip",
    "stash",
    "delete_stash",
    "debug_stash",
    "send_key",
    "send_key_until_needlematch",
    "type_string",
    "type_password",
    "enter_cmd",
    "hold_key",
    "release_key",
    "assert_screen",
    "check_screen",
    "assert_and_dclick",
    "save_screenshot",
    "assert_and_click",
    "mouse_hide",
    "mouse_set",
    "mouse_click",
    "mouse_dclick",
    "mouse_tclick",
    "match_has_tag",
    "click_lastmatch",
    "mouse_drag",
    "assert_script_run",
    "script_run",
    "background_script_run",
    "assert_script_sudo",
    "script_sudo",
    "script_output",
    "validate_script_output",
    "start_audiocapture",
    "assert_recorded_sound",
    "check_recorded_sound",
    "select_console",
    "console",
    "reset_consoles",
    "current_console",
    "upload_asset",
    "data_url",
    "check_shutdown",
    "assert_shutdown",
    "parse_junit_log",
    "parse_extra_log",
    "upload_logs",
    "wait_screen_change",
    "assert_screen_change",
    "wait_still_screen",
    "assert_still_screen",
    "wait_serial",
    "record_soft_failure",
    "record_info",
    "force_soft_failure",
    "become_root",
    "become_user",
    "x11_start_program",
    "ensure_installed",
    "eject_cd",
    "disconnect_usb",
    "power",
    "switch_network",
    "save_memory_dump",
    "freeze_vm",
    "resume_vm",
    "save_storage",
    "diag",
    "hashed_string",
    "save_tmp_file",
    "get_test_data",
)

LOCKAPI_EXPORTS = (
    "mutex_create",
    "mutex_lock",
    "mutex_unlock",
    "mutex_try_lock",
    "mutex_wait",
    "barrier_create",
    "barrier_wait",
    "barrier_try_wait",
    "barrier_destroy",
)

MMAPI_EXPORTS = (
    "get_children_by_state",
    "get_children",
    "get_parents",
    "get_job_info",
    "get_job_autoinst_url",
    "get_job_autoinst_vars",
    "wait_for_children",
    "wait_for_children_to_start",
    "api_call",
    "api_call_2",
    "handle_api_error",
    "get_current_job_id",
)

OSUTILS_EXPORTS = (
    "dd_gen_params",
    "find_bin",
    "gen_params",
    "qv",
    "quote",
    "runcmd",
    "runcmd_out",
    "run",
    "run_diag",
    "attempt",
    "port_details",
)

NEEDLE_EXPORTS = (
    "init",
    "default_needles_dir",
    "needles_dir",
    "set_needles_dir",
    "tags",
    "all",
    "clean_image_cache",
    "image_cache_size",
    "is_click_point_valid",
)


IMPORT_MARKER = "__IMPORT_BLOCK__"

IMPORT = """sub _export_packages ($class) {
    no strict 'refs';
    return ($class, @{"${class}::ISA"});
}

sub _export_scopes ($class) {
    my (@export, @export_ok);
    for my $package (_export_packages($class)) {
        no strict 'refs';
        push @export, @{"${package}::EXPORT"};
        push @export_ok, @{"${package}::EXPORT_OK"};
    }
    return (\\@export, \\@export_ok);
}

sub _export_owner ($class, $name) {
    no strict 'refs';
    (my $bare = $name) =~ s/^[\\$@%]//;
    my $is_variable = $name =~ /^[\\$@%]/;
    for my $package (_export_packages($class)) {
        my $stash = \\%{"${package}::"};
        return $package if $is_variable ? exists $stash->{$bare} : defined &{"${package}::$bare"};
    }
    return;
}

sub _export_symbol ($caller, $owner, $name) {
    no strict 'refs';
    (my $bare = $name) =~ s/^[\\$@%]//;
    *{"${caller}::$bare"} = $name =~ /^[\\$@%]/ ? \\*{"${owner}::$bare"} : \\&{"${owner}::$bare"};
}

sub import ($class, @args) {
{import_prelude}    my $caller = caller;
    my ($export, $export_ok) = _export_scopes($class);
    my %declared;
    @declared{@$export, @$export_ok} = ();
    my @wanted;
    if (@args) {
        for my $argument (@args) {
            if ($argument eq ':DEFAULT') { push @wanted, @$export }
            elsif ($argument eq ':ALL') { push @wanted, @$export, @$export_ok }
            else { push @wanted, $argument }
        }
    }
    else { @wanted = @$export }
    for my $name (@wanted) {
        my $owner = _export_owner($class, $name);
        die qq{"$name" is not exported by the $class module\\n} if !$owner && %declared;
        _export_symbol($caller, $owner, $name) if $owner;
    }
}
"""


DISTRI_RPC = """
sub _distri_rpc ($func, @args) {
    my $response = main::rpc_call('distribution', $func, [map { _wire($_) } @args]);
    die $response->{error} if ref $response eq 'HASH' && $response->{error};
    my $ret = ref $response eq 'HASH' ? $response->{ret} : $response;
    return $ret;
}

sub set_distribution (@args) {
    my ($target) = @args;
    my $response = main::rpc_call('testapi', 'set_distribution', [defined $target ? _wire($target) : undef]);
    die $response->{error} if ref $response eq 'HASH' && $response->{error};
    return $distri = undef unless defined $target;
    $distri = testapi::Distribution::_wrap($target);
    return $distri->init;
}
"""


DISTRI_PROXY = """
package testapi::Distribution;

use Scalar::Util ();

our $AUTOLOAD;
my %TARGET_CLASS;

sub _target_class ($self) {
    return unless ref $self;
    return $self->{__os_autoinst_target_class};
}

sub _wrap ($target) {
    return $target unless ref $target && Scalar::Util::reftype($target) eq 'HASH';
    return $target if ref $target eq __PACKAGE__;
    $target->{__os_autoinst_target_class} = ref $target;
    return bless $target, __PACKAGE__;
}

sub _dispatch ($self, $method, @args) {
    my $class = _target_class($self);
    my $override = $class ? $class->can($method) : undef;
    my $base = distribution->can($method);
    return $override->($self, @args)
      if $override && (!$base || Scalar::Util::refaddr($override) != Scalar::Util::refaddr($base));
    return testapi::_distri_rpc($method, @args);
}

sub AUTOLOAD ($self, @args) {
    my $method = (split /::/, our $AUTOLOAD)[-1];
    my $class = _target_class($self);
    my $override = $class ? $class->can($method) : undef;
    return $override->($self, @args) if $override;
    return testapi::_distri_rpc($method, @args);
}

sub DESTROY ($self) {
    my $class = _target_class($self);
    $class->DESTROY($self) if $class && $class->can('DESTROY');
}

sub can ($self, $method) {
    my $code = UNIVERSAL::can($self, $method);
    return $code if $code;
    my $class = _target_class($self);
    return $class ? $class->can($method) : undef;
}

sub isa ($self, $class) {
    return 1 if UNIVERSAL::isa($self, $class);
    my $target = _target_class($self);
    return $target ? $target->isa($class) : 0;
}

{methods}
package testapi;
"""


def _distribution_proxy() -> str:
    """Render the proxy class with one method per Python Distribution method."""
    methods = "\n".join(
        f"sub {name} ($self, @args) {{ testapi::Distribution::_dispatch($self, '{name}', @args) }}"
        for name in DISTRIBUTION_CALLS
    )
    return DISTRI_PROXY.replace("{methods}", methods)


BASETEST_CONSTRUCTOR = """
sub new ($class, $category = undef) {
    $category ||= 'unknown';
    my $self = {class => $class};
    $self->{lastscreenshot} = undef;
    $self->{details} = [];
    $self->{result} = undef;
    $self->{running} = 0;
    $self->{category} = $category;
    $self->{test_count} = 0;
    $self->{screen_count} = 0;
    $self->{wav_fn} = undef;
    $self->{recording_number} = 0;
    $self->{dents} = 0;
    $self->{post_fail_hook_running} = 0;
    $self->{timeoutcounter} = 0;
    $self->{name} = $class;
    $self->{serial_failures} = [];
    $self->{autoinst_failures} = [];
    $self->{fatal_failure} = 0;
    $self->{execution_time} = 0;
    $self->{test_start_time} = 0;
    return bless $self, $class;
}
"""

DISTRI_GUARD = """
sub new ($class, @args) { return bless {}, $class }

sub pretty_serial_marker_guard ($self, $value) {
    my $old = _rpc('get_pretty_serial_marker');
    _rpc('set_pretty_serial_marker', $value);
    return bless {old => $old}, 'distribution::Guard';
}

package distribution::Guard;

sub DESTROY ($self) {
    return if $self->{done}++;
    eval { distribution::_rpc('set_pretty_serial_marker', $self->{old}) };
}

package distribution;
"""


@dataclass(frozen=True)
class ModuleSpec:
    """One Perl module generated from its Python counterpart.

    ``variables`` lists package variables the Python side owns, as ``(sigil, name)`` pairs.
    Each one is exposed twice: as ``get_<name>``/``set_<name>`` accessors and as a tied
    variable under its original name, so existing ``$module::name`` code keeps working
    against the live Python value instead of a copy.
    """

    exports: tuple[str, ...] = ()
    export_ok: tuple[str, ...] = ()
    export_vars: tuple[str, ...] = ()
    subs: tuple[str, ...] = ()
    methods: tuple[str, ...] = ()
    variables: tuple[tuple[str, str], ...] = ()
    attributes: dict[str, str] = field(default_factory=dict)
    attributes_module: str = ""
    callbacks: frozenset[str] = frozenset()
    object_methods: frozenset[str] = frozenset()
    aliases: dict[str, str] = field(default_factory=dict)
    in_place: frozenset[str] = frozenset()
    named_tail: frozenset[str] = frozenset()
    block_form: frozenset[str] = frozenset()
    positional_only: bool = False
    accessors: bool = True
    prelude: str = ""
    import_prelude: str = ""
    list_returns: frozenset[str] = frozenset()
    extra: str = ""


FORWARDER_MODULES: dict[str, ModuleSpec] = {
    "testapi": ModuleSpec(
        exports=TESTAPI_EXPORTS,
        subs=tuple(
            name
            for name in (*TESTAPI_EXPORTS, *TESTAPI_SUBS, "is_serial_terminal")
            if name not in ("select_console", "console")
        ),
        export_ok=("is_serial_terminal",),
        export_vars=("$realname", "$username", "$password", "$serialdev", "%cmd"),
        variables=(("$", "realname"), ("$", "username"), ("$", "password"), ("$", "serialdev"), ("%", "cmd")),
        attributes_module="testapi_vars",
        attributes={
            "realname": "_realname",
            "username": "_username",
            "password": "_password",
            "serialdev": "_serialdev",
        },
        accessors=False,
        block_form=frozenset({"wait_screen_change", "assert_screen_change"}),
        object_methods=NEEDLE_OBJECT_METHODS,
        extra=(
            "sub _console_proxy ($testapi_console) {\n"
            "    if (!exists $testapi_console_proxies{$testapi_console}) {\n"
            "        require backend::console_proxy;\n"
            "        $testapi_console_proxies{$testapi_console} = backend::console_proxy->new($testapi_console);\n"
            "    }\n"
            "    return $testapi_console_proxies{$testapi_console};\n"
            "}\n"
            "sub console ($testapi_console = undef) {\n"
            "    $testapi_console ||= current_console();\n"
            "    bmwqemu::log_call(testapi_console => $testapi_console);\n"
            "    return _console_proxy($testapi_console);\n"
            "}\n"
            "sub select_console {\n"
            "    my ($console, @args) = @_;\n"
            "    my $response = _rpc('select_console', $console, @args);\n"
            "    die $response->{error} if ref $response eq 'HASH' && $response->{error};\n"
            "    $autotest::selected_console = $console;\n"
            "    if (ref $response eq 'HASH' && $response->{activated}) {\n"
            "        $testapi::distri->reset_serial_marker($console) if $testapi::distri->can('reset_serial_marker');\n"
            "        $testapi::distri->activate_console($console, @args);\n"
            "    }\n"
            "    $testapi::distri->console_selected($console, @args);\n"
            "    return _console_proxy($console);\n"
            "}\n"
            "sub wait_screen_change : prototype(&@) {\n"
            "    my ($code, $timeout, %args) = @_;\n"
            "    my @rpc = ($code);\n"
            "    if (defined $args{similarity_level}) {\n"
            "        push @rpc, (defined $timeout ? $timeout : 10), $args{similarity_level};\n"
            "    }\n"
            "    elsif (defined $timeout) {\n"
            "        push @rpc, $timeout;\n"
            "    }\n"
            "    _rpc('wait_screen_change', @rpc);\n"
            "}\n"
            "sub assert_screen_change : prototype(&@) {\n"
            "    my ($code, $timeout, %args) = @_;\n"
            "    my @rpc = ($code);\n"
            "    if (defined $args{similarity_level}) {\n"
            "        push @rpc, (defined $timeout ? $timeout : 10), $args{similarity_level};\n"
            "    }\n"
            "    elsif (defined $timeout) {\n"
            "        push @rpc, $timeout;\n"
            "    }\n"
            "    _rpc('assert_screen_change', @rpc);\n"
            "}\n"
            "sub compat_args ($def_args, $fix_keys, @args) {\n"
            "    my %ret;\n"
            "    if (@$fix_keys == 1) {\n"
            "        $ret{$fix_keys->[0]} = shift @args if ((@args % 2) != 0);\n"
            "    }\n"
            "    else {\n"
            "        for my $key (@{$fix_keys}) {\n"
            "            $ret{$key} = shift @args\n"
            "              if (@args >= 1 && (!defined($args[0]) || !exists $def_args->{$args[0]}));\n"
            "        }\n"
            "    }\n"
            "    require Carp;\n"
            "    Carp::carp('Odd number of arguments') unless ((@args % 2) == 0);\n"
            "    %ret = (%{$def_args}, %ret, @args);\n"
            "    map { $ret{$_} //= $def_args->{$_} } keys %{$def_args};\n"
            "    return %ret;\n"
            "}\n" + DISTRI_RPC + _distribution_proxy()
        ),
        prelude=(
            "\nour $distri;\nour %testapi_console_proxies;\n\n"
            "use constant DEFAULT_MAX_INTERVAL => 250;\nuse constant DEFAULT_TIMEOUT => 90;\n"
        ),
    ),
    "autotest": ModuleSpec(
        export_ok=("loadtest", "query_isotovideo", "$selected_console", "$last_milestone_console"),
        subs=("loadtest", "query_isotovideo"),
        variables=(("$", "selected_console"), ("$", "last_milestone_console")),
    ),
    "lockapi": ModuleSpec(exports=LOCKAPI_EXPORTS),
    "mmapi": ModuleSpec(exports=MMAPI_EXPORTS),
    "basetest": ModuleSpec(
        methods=BASETEST_METHODS,
        import_prelude=(
            "    strict->import;\n    warnings->import;\n    warnings->unimport('experimental::signatures');\n"
        ),
        extra=BASETEST_CONSTRUCTOR,
    ),
    "distribution": ModuleSpec(
        methods=DISTRIBUTION_CALLS,
        extra=DISTRI_GUARD,
    ),
    "osutils": ModuleSpec(
        export_ok=OSUTILS_EXPORTS,
        subs=(*OSUTILS_EXPORTS, "wait_attempt"),
        positional_only=True,
        list_returns=frozenset({"qv", "run", "runcmd_out"}),
        in_place=frozenset({"gen_params", "dd_gen_params"}),
        named_tail=frozenset({"gen_params"}),
    ),
    "needle": ModuleSpec(
        subs=NEEDLE_EXPORTS,
        positional_only=True,
        variables=(("%", "needles"), ("%", "tags"), ("$", "cleanuphandler")),
        callbacks=frozenset({"cleanuphandler"}),
        object_methods=NEEDLE_OBJECT_METHODS,
        aliases={"tags": "tags_search", "all": "all_needles"},
        extra="sub new ($class, @args) { _rpc('Needle', @args) }\n",
        list_returns=frozenset({"all"}),
    ),
    "backend::svirt": ModuleSpec(
        exports=(
            "SERIAL_CONSOLE_DEFAULT_PORT",
            "SERIAL_CONSOLE_DEFAULT_DEVICE",
            "SERIAL_TERMINAL_DEFAULT_PORT",
            "SERIAL_TERMINAL_DEFAULT_DEVICE",
            "SERIAL_USER_TERMINAL_DEFAULT_PORT",
            "SERIAL_USER_TERMINAL_DEFAULT_DEVICE",
            "SERIAL_TERMINAL_LOG_PATH",
        ),
        block_form=frozenset({
            "SERIAL_CONSOLE_DEFAULT_PORT",
            "SERIAL_CONSOLE_DEFAULT_DEVICE",
            "SERIAL_TERMINAL_DEFAULT_PORT",
            "SERIAL_TERMINAL_DEFAULT_DEVICE",
            "SERIAL_USER_TERMINAL_DEFAULT_PORT",
            "SERIAL_USER_TERMINAL_DEFAULT_DEVICE",
            "SERIAL_TERMINAL_LOG_PATH",
        }),
        methods=(
            "do_start_vm",
            "do_stop_vm",
            "stop_vm",
            "is_shutdown",
            "can_handle",
            "do_extract_assets",
            "get_ssh_credentials",
        ),
        aliases={
            "do_start_vm": "svirt_do_start_vm",
            "do_stop_vm": "svirt_do_stop_vm",
            "stop_vm": "svirt_stop_vm",
            "is_shutdown": "svirt_is_shutdown",
            "can_handle": "svirt_can_handle",
            "do_extract_assets": "svirt_do_extract_assets",
            "get_ssh_credentials": "svirt_get_ssh_credentials",
        },
        prelude=(
            "\nuse constant SERIAL_CONSOLE_DEFAULT_PORT => 0;\n"
            "use constant SERIAL_CONSOLE_DEFAULT_DEVICE => 'console';\n"
            "use constant SERIAL_TERMINAL_DEFAULT_PORT => 1;\n"
            "use constant SERIAL_TERMINAL_DEFAULT_DEVICE => 'console';\n"
            "use constant SERIAL_USER_TERMINAL_DEFAULT_PORT => 2;\n"
            "use constant SERIAL_USER_TERMINAL_DEFAULT_DEVICE => 'console';\n"
            "use constant SERIAL_TERMINAL_LOG_PATH => 'serial_terminal.txt';\n"
        ),
        extra="sub new ($class, @args) { _rpc('svirt_new', @args); return bless {}, $class }\n",
    ),
    "backend::qemu": ModuleSpec(
        exports=("LONG_MAX", "VM_SNAPSHOTS_DIR"),
        block_form=frozenset({"LONG_MAX", "VM_SNAPSHOTS_DIR"}),
        methods=(
            "do_start_vm",
            "do_stop_vm",
            "stop_vm",
            "is_shutdown",
            "can_handle",
            "do_extract_assets",
        ),
        aliases={
            "do_start_vm": "qemu_do_start_vm",
            "do_stop_vm": "qemu_do_stop_vm",
            "stop_vm": "qemu_stop_vm",
            "is_shutdown": "qemu_is_shutdown",
            "can_handle": "qemu_can_handle",
            "do_extract_assets": "qemu_do_extract_assets",
        },
        prelude="\nuse constant LONG_MAX => (~0 >> 1);\nuse constant VM_SNAPSHOTS_DIR => 'vm-snapshots';\n",
        extra="sub new ($class, @args) { _rpc('qemu_new', @args); return bless {}, $class }\n",
    ),
    "backend::console_proxy": ModuleSpec(
        prelude="\nour $AUTOLOAD;\n",
        extra=(
            "sub new ($class, $console) { return bless {console => $console}, $class }\n"
            "sub DESTROY () { }\n"
            "sub AUTOLOAD {\n"
            "    my $function = our $AUTOLOAD;\n"
            "    $function =~ s/.*:://;\n"
            "    no strict 'refs';\n"
            "    *$AUTOLOAD = sub {\n"
            "        my $self = shift;\n"
            "        my $ret = _rpc('console_call', $self->{console}, $function, [@_], wantarray ? 1 : 0);\n"
            "        return wantarray ? (ref $ret eq 'ARRAY' ? @$ret : ($ret)) : $ret;\n"
            "    };\n"
            "    goto &$AUTOLOAD;\n"
            "}\n"
        ),
    ),
}

OBJECT_METHODS: dict[str, frozenset[str]] = {
    module: spec.object_methods for module, spec in FORWARDER_MODULES.items() if spec.object_methods
}

VARIABLES: dict[str, tuple[str, ...]] = {
    module: tuple(name for _sigil, name in spec.variables) for module, spec in FORWARDER_MODULES.items()
}

VARIABLE_ATTRIBUTES: dict[str, dict[str, str]] = {
    module: spec.attributes for module, spec in FORWARDER_MODULES.items() if spec.attributes
}

VARIABLE_MODULE: dict[str, str] = {
    module: spec.attributes_module for module, spec in FORWARDER_MODULES.items() if spec.attributes_module
}

TEMPLATE = textwrap.dedent(
    """
    # Copyright SUSE LLC
    # SPDX-License-Identifier: GPL-2.0-or-later
    # Generated by perl_forwarders.py; every call is marshalled to the Python host.
    package {module};

    use feature 'signatures';
    use strict;
    use warnings;
    {prelude}{declarations}
    our @EXPORT = qw({exports});
    our @EXPORT_OK = qw({export_ok});

    __IMPORT_BLOCK__

    sub _wire ($value) {{
        return {{callback => main::_register_callback($value)}} if ref $value eq 'CODE';
        return "$value" if ref $value eq 'Regexp';
        return [map {{ _wire($_) }} @$value] if ref $value eq 'ARRAY';
        return {{map {{ $_ => _wire($value->{{$_}}) }} keys %$value}} if ref $value eq 'HASH';
        return $value;
    }}

    sub _rpc ($func, @args) {{
        my $response = main::rpc_call('{module}', $func, [map {{ _wire($_) }} @args]{named_suffix});
        die $response->{{error}} if ref $response eq 'HASH' && $response->{{error}};
        my $ret = ref $response eq 'HASH' ? $response->{{ret}} : $response;
        {rpc_return}
    }}

    sub _rpc_named ($func, $positional, $named) {{
        my $response = main::rpc_call('{module}', $func, [map {{ _wire($_) }} @$positional],
            {{map {{ $_ => _wire($named->{{$_}}) }} keys %$named}});
        die $response->{{error}} if ref $response eq 'HASH' && $response->{{error}};
        my $ret = ref $response eq 'HASH' ? $response->{{ret}} : $response;
        {rpc_return}
    }}
    {subs}{object_block}{tie_class}{tie_blocks}
    1;
    """
).lstrip()

OBJECT_CLASS = """
package needle::Object;

our $AUTOLOAD;

sub new ($class, $value) { bless {%$value}, $class }
sub DESTROY ($self) { }
sub AUTOLOAD ($self, @args) {
    my $method = (split /::/, $AUTOLOAD)[-1];
    return needle::_rpc('object_method', $self->{handle}, $method, @args);
}
"""

OBJECT_HELPERS = (
    "sub _object ($value) {\n"
    "    return $value unless ref $value eq 'HASH' && exists $value->{handle};\n"
    "    require needle;\n"
    "    return needle::Object->new($value);\n"
    "}\n"
    "sub _objects ($value) {\n"
    "    return [map { _objects($_) } @$value] if ref $value eq 'ARRAY';\n"
    "    return {map { $_ => _objects($value->{$_}) } keys %$value}\n"
    "      if ref $value eq 'HASH' && !exists $value->{handle};\n"
    "    return _object($value);\n"
    "}\n"
)

TIE_CLASS = """
package __MODULE__::Variable;

sub TIESCALAR ($class, $module, $name) { bless {module => $module, name => $name, kind => 'scalar'}, $class }
sub TIEHASH ($class, $module, $name) { bless {module => $module, name => $name, kind => 'hash'}, $class }

sub _fetch ($self, @args) {
    my $ret = __MODULE__::_rpc($self->{kind} eq 'hash' ? 'get_variable_key' : 'get_variable', $self->{name}, @args);
    return ref $ret eq 'HASH' && exists $ret->{callback} ? main::_lookup_callback($ret->{callback}) : $ret;
}

sub FETCH ($self, @args) { _fetch($self, @args) }
sub STORE ($self, @args) {
    my $value = pop @args;
    my $previous = $self->{handle};
    my $payload = __MODULE__::_wire($value);
    $self->{handle} = ref $payload eq 'HASH' ? $payload->{callback} : undef;
    __MODULE__::_rpc($self->{kind} eq 'hash' ? 'set_variable_key' : 'set_variable', $self->{name}, @args, $payload);
    main::_release_callback($previous) if defined $previous && $previous != ($self->{handle} // -1);
    return $value;
}
sub DELETE ($self, @args) { __MODULE__::_rpc('delete_variable_key', $self->{name}, @args) }
sub EXISTS ($self, @args) { __MODULE__::_rpc('variable_exists_key', $self->{name}, @args) }
sub CLEAR ($self) { __MODULE__::_rpc('variable_clear', $self->{name}) }
sub SCALAR ($self) { __MODULE__::_rpc('variable_size', $self->{name}) }

sub FIRSTKEY ($self) {
    my $keys = __MODULE__::_rpc('variable_keys', $self->{name}) // [];
    $self->{iter} = {map { $_ => 1 } @$keys};
    return each %{$self->{iter}};
}
sub NEXTKEY ($self, $lastkey = undef) { scalar each %{$self->{iter}} }
"""


CONVERT_CALLBACK = (
    "my $ret = _rpc('get_variable', 'NAME'); "
    "return ref $ret eq 'HASH' && exists $ret->{callback} ? main::_lookup_callback($ret->{callback}) : $ret"
)


def _accessor(name: str, sigil: str, callbacks: frozenset[str]) -> tuple[str, str]:
    """Render the get_/set_ accessor pair for one package variable."""
    if sigil == "%":
        return (
            f"sub get_{name} (@args) {{ _rpc('get_variable_key', '{name}', @args) }}\n",
            f"sub set_{name} (@args) {{ _rpc('set_variable_key', '{name}', @args) }}\n",
        )
    if name in callbacks:
        handle = f"my ${name}_handle;\n"
        getter = f"sub get_{name} () {{ {CONVERT_CALLBACK.replace('NAME', name)} }}\n"
        setter = (
            f"{handle}sub set_{name} ($value) {{\n"
            f"    my $payload = _wire($value);\n"
            f"    my $previous = ${name}_handle;\n"
            f"    ${name}_handle = ref $payload eq 'HASH' ? $payload->{{callback}} : undef;\n"
            f"    _rpc('set_variable', '{name}', $payload);\n"
            f"    main::_release_callback($previous) if defined $previous && $previous != (${name}_handle // -1);\n"
            f"    return;\n"
            f"}}\n"
        )
        return getter, setter
    return f"sub get_{name} () {{ _rpc('get_variable', '{name}') }}\n", (
        f"sub set_{name} ($value) {{ _rpc('set_variable', '{name}', $value) }}\n"
    )


def _accessors(variables: tuple[tuple[str, str], ...], callbacks: frozenset[str]) -> str:
    """Render the get_/set_ accessor pairs for every declared package variable."""
    return "".join("".join(_accessor(name, sigil, callbacks)) for sigil, name in variables)


def _subs(spec: ModuleSpec) -> str:
    """Render one forwarding subroutine per declared sub name, method or accessor."""
    subs = []
    for name in spec.subs or (*spec.exports, *spec.export_ok):
        if name in spec.block_form:
            continue
        remote = spec.aliases.get(name, name)
        call = f"_rpc('{remote}', @args)"
        if name in spec.named_tail:
            subs.append(
                f"sub {name} ($params, $argument, $parameter = undef, %args) {{\n"
                f"    my $ret = _rpc_named('{remote}', [$params, $argument, $parameter], {{%args}});\n"
                f"    @$params = @{{$ret // []}};\n"
                f"}}\n"
            )
            continue
        if name in spec.in_place:
            inner = call.replace("@args", "$params, @args")
            subs.append(f"sub {name} ($params, @args) {{ @$params = @{{{inner} // []}}; return }}\n")
            continue
        if name in spec.list_returns:
            subs.append(f"sub {name} (@args) {{ my $ret = {call}; return wantarray ? @{{$ret // []}} : $ret }}\n")
        else:
            subs.append(f"sub {name} (@args) {{ {call} }}\n")
    subs.extend(
        f"sub {name} ($self, @args) {{ _rpc('{spec.aliases.get(name, name)}', @args) }}\n" for name in spec.methods
    )
    accessors = _accessors(spec.variables, spec.callbacks) if spec.accessors else ""
    return "".join(subs) + spec.extra + accessors


def _declarations(variables: tuple[tuple[str, str], ...]) -> str:
    """Render the ``our`` declarations for the tied package variables."""
    if not variables:
        return ""
    return "\n" + "".join(f"our {sigil}{name};\n" for sigil, name in variables)


def _tie_blocks(module: str, variables: tuple[tuple[str, str], ...]) -> str:
    """Render the tie statements that bind the package variables to the Python values."""
    if not variables:
        return ""
    ties = "".join(f"\ntie {sigil}{name}, '{module}::Variable', '{module}', '{name}';" for sigil, name in variables)
    return "\n" + ties + "\n"


def render(module: str) -> str:
    """Render the forwarder source for one module name."""
    spec = FORWARDER_MODULES.get(module)
    if spec is None:
        message = f"no forwarder for module {module}"
        raise ValueError(message)
    source = TEMPLATE.format(
        module=module,
        prelude=spec.prelude,
        import_block=IMPORT_MARKER,
        declarations=_declarations(spec.variables),
        exports=" ".join([*spec.exports, *spec.export_vars]),
        export_ok=" ".join(spec.export_ok),
        named_suffix=", {}" if spec.positional_only else "",
        subs=_subs(spec),
        rpc_return="return _objects($ret);" if spec.object_methods else "return $ret;",
        object_block=(OBJECT_HELPERS + (OBJECT_CLASS if module == "needle" else "") if spec.object_methods else ""),
        tie_class=TIE_CLASS.replace("__MODULE__", module) if spec.variables else "",
        tie_blocks=_tie_blocks(module, spec.variables),
    )
    import_block = IMPORT.replace("{import_prelude}", spec.import_prelude)
    return source.replace(f"{IMPORT_MARKER}\n", import_block)


def write_all(directory: str | Path) -> list[Path]:
    """Write every forwarder as <module>.pm into directory and return the paths."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for module in FORWARDER_MODULES:
        path = target.joinpath(*module.split("::")).with_suffix(".pm")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(module), encoding="utf-8")
        written.append(path)
    return written
