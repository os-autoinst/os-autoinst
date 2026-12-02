#!/usr/bin/perl

# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use Mojo::File qw(tempdir path);
use Mojo::Util qw(scope_guard);
use FindBin '$Bin';
use lib "$Bin/..";
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '20';
use Test::MockModule;
use Test::MockObject;
use Test::Output qw(combined_from stderr_from);
use Test::Warnings qw(:all :report_warnings);
use Cwd qw(abs_path);
use Time::HiRes qw(sleep);
use bmwqemu;

# The driver's child process re-execs python, which discards the child's coverage and would
# leave the pipe duplication untested. The override lets one subtest stop the child right
# before the exec, while the others run a stub that answers over the real pipes.
use backend::python_driver;
use OpenQA::Isotovideo::Backend;

my $dir = tempdir("$FindBin::Script-XXXX", TMPDIR => 1);
chdir $dir;
my $cleanup = scope_guard sub { chdir $Bin; undef $dir };
$bmwqemu::topdir = abs_path("$Bin/..");

sub python_stub_code () {
    return <<'PYTHON';
import os
from os_autoinst import ipc
command_pipe = int(os.environ["OS_AUTOINST_BACKEND_CMDPIPE"])
response_pipe = int(os.environ["OS_AUTOINST_BACKEND_RSPPIPE"])
try:
    while True:
        command = ipc.read_json(command_pipe)
        if command is None:
            break
        ipc.send_json(response_pipe, {"rsp": 1, "json_cmd_token": command.get("json_cmd_token")})
except (OSError, ConnectionError):
    pass
PYTHON
}

sub python_quitting_code () {
    return 'import os, time; from os_autoinst import ipc; '
      . 'ipc.send_json(int(os.environ["OS_AUTOINST_BACKEND_RSPPIPE"]), {"QUIT": 1}); time.sleep(30)';
}

subtest 'the implementation comes from the frozen registry variable' => sub {
    is OpenQA::Isotovideo::Backend::backend_implementation({}, {}), 'legacy', 'defaults to legacy';
    is OpenQA::Isotovideo::Backend::backend_implementation({OS_AUTOINST_IMPL_BACKEND => 'python'}, {}), 'python',
      'the environment wins';
    is OpenQA::Isotovideo::Backend::backend_implementation({}, {OS_AUTOINST_IMPL_BACKEND => 'rust'}), 'rust',
      'vars.json is used without an environment override';
    is OpenQA::Isotovideo::Backend::backend_implementation({}, {}), 'legacy', 'unknown stays on the default';
};

subtest 'the old variable name still selects python and warns' => sub {
    my $implementation;
    my $output = combined_from {
        $implementation = OpenQA::Isotovideo::Backend::backend_implementation({OS_AUTOINST_PYTHON_BACKEND => 1}, {});
    };
    is $implementation, 'python', 'deprecated alias selects the python backend';
    like $output, qr/OS_AUTOINST_PYTHON_BACKEND is deprecated/, 'the deprecation is logged';
};

subtest 'the spawn code loads the python framework from vars.json' => sub {
    like backend::python_driver::_python_code(), qr/vars\.load_vars\("vars\.json"\).+Backend\(vars\.to_dict\(\)\)\.run/, 'spawn code';
    like backend::python_driver::_python_extract_code(), qr/vars\.load_vars\("vars\.json"\).+do_extract_assets/, 'extract code';
    like python_stub_code(), qr/ipc\.read_json/, 'the stub answers over the framework pipes';
    like python_quitting_code(), qr/"QUIT": 1/, 'the quitting stub sends the close message';
};

subtest 'collected orphans are reported with their exit status' => sub {
    my $process = Test::MockObject->new->set_always(pid => 4242)->set_always(exit_status => 7);
    my $output = combined_from { backend::python_driver::_collect_orphan(undef, $process) };
    like $output, qr/collected unknown process with pid 4242 .* exit status: 7/, 'orphan reported';
};

# The child body runs in a forked process that the framework replaces by exec, so its
# coverage never reaches the database. Calling the body in this process with the exec helper
# mocked executes the same lines; the real spawn below proves they work.
subtest 'the child prepares the pipes and hands over to python' => sub {
    my $executed;
    my $quiet = Test::MockModule->new('backend::python_driver');
    $quiet->redefine(diag => sub { });
    my $mock = Test::MockModule->new('backend::python_driver');
    $mock->redefine(_python_code => sub { 'the python program' });
    my $child = Test::MockModule->new('backend::python_driver_child');
    $child->redefine(exec_python => sub { $executed = shift });
    my $driver;
    combined_from { $driver = backend::python_driver->new('null') };
    ok $driver, 'the driver is created';
    local $0 = $0;
    local $ENV{PERL5LIB};
    combined_from { $driver->_exec_python($driver->process) };
    is $executed, 'the python program', 'the python program is executed';
    ok $ENV{OS_AUTOINST_BACKEND_CMDPIPE}, 'the command pipe was exported';
    ok $ENV{PYTHONPATH}, 'the python path was extended';
    combined_from { $driver->stop };
};

subtest 'the python implementation spawns the framework and writes the artifacts' => sub {
    my $quiet = Test::MockModule->new('backend::python_driver');
    $quiet->redefine(diag => sub { });
    local $ENV{OS_AUTOINST_IMPL_BACKEND} = 'python';
    local $ENV{OS_AUTOINST_PYTHON_BACKEND};
    local $bmwqemu::vars{BACKEND} = 'null';
    my $mock = Test::MockModule->new('backend::python_driver');
    $mock->redefine(_python_code => \&python_stub_code);

    combined_from { OpenQA::Isotovideo::Backend->new };
    is path('os-autoinst.pid')->slurp, "$$", 'the pid file names this process';
    like path('backend.run')->slurp, qr/"backend"\s*:\s*"null"/, 'backend.run names the backend';
    combined_from { $bmwqemu::backend->stop };
    ok !$bmwqemu::backend->process->is_running, 'the framework is stopped';
    undef $bmwqemu::backend;
};

subtest 'the driver keeps the pipe contract and stops the framework' => sub {
    my $quiet = Test::MockModule->new('backend::python_driver');
    $quiet->redefine(diag => sub { });
    my $mock = Test::MockModule->new('backend::python_driver');
    $mock->redefine(_python_code => \&python_stub_code);

    my $driver;
    combined_from { $driver = backend::python_driver->new('null') };
    ok $driver, 'the driver is created';
    isa_ok $driver->process, 'Mojo::IOLoop::ReadWriteProcess', 'the framework process is exposed';
    ok $driver->process->is_running, 'the python framework process is running';

    my $assets = Test::MockObject->new->set_always(do_extract_assets => 1);
    $driver->{backend} = $assets;
    ok $driver->extract_assets('foo'), 'extract_assets is forwarded to the framework';
    ok $assets->called('do_extract_assets'), 'the framework method is called';

    combined_from { $driver->mouse_hide(3) };
    my $started = eval { $driver->start_vm };
    ok $started, 'start_vm answers';
    like path('backend.run')->slurp, qr/"backend"\s*:\s*"null"/, 'backend.run names the backend';

    combined_from { $driver->stop };
    ok !$driver->process->is_running, 'stopping terminates the python framework process';
    ok !-e 'backend.run', 'stopping removes backend.run';
    combined_from { $driver->stop };
};

subtest 'stopping survives a framework that closed its pipe first' => sub {
    my $quiet = Test::MockModule->new('backend::python_driver');
    $quiet->redefine(diag => sub { });
    my $mock = Test::MockModule->new('backend::python_driver');
    $mock->redefine(_python_code => \&python_stub_code);
    my $driver;
    combined_from { $driver = backend::python_driver->new('null') };
    my $dying = Test::MockModule->new('backend::python_driver');
    $dying->redefine(stop_backend => sub { die "myjsonrpc: remote end terminated connection, stopping\n" });
    my $survived = eval { $driver->stop; 1 };
    ok $survived, 'stop survives a framework that closed its pipe' or diag $@;
    ok !$driver->process->is_running, 'the framework process is terminated anyway';
};

subtest 'read_serial bridges to the child' => sub {
    my $driver = bless {}, 'backend::python_driver';
    {
        no warnings 'redefine';
        ## no critic (Variables::ProtectPrivateVars)
        local *backend::python_driver::_send_json = sub ($self, $cmd) { return ['serial data', 5] };
        ## use critic
        my @serial = $driver->read_serial(2);
        is_deeply \@serial, ['serial data', 5], 'read_serial returns the child reply';
    }
    {
        no warnings 'redefine';
        ## no critic (Variables::ProtectPrivateVars)
        local *backend::python_driver::_send_json = sub ($self, $cmd) { return undef };
        ## use critic
        my @serial = $driver->read_serial(undef);
        is_deeply \@serial, ['', 0], 'an empty reply falls back to an empty serial';
    }
};
subtest 'asset extraction does not need the stopped framework' => sub {
    path('vars.json')->spew('{"BACKEND":"null"}');
    my $driver = bless {}, 'backend::python_driver';
    lives_ok { $driver->do_extract_assets({name => 'foo.qcow2', dir => 'assets_public'}) } 'extraction uses the saved state';
};
subtest 'asset extraction reports a failing one-shot process' => sub {
    path('vars.json')->spew('{"BACKEND":"nonexistent"}');
    my $driver = bless {}, 'backend::python_driver';
    my $error = '';
    my $failed;
    combined_from {
        $failed = !eval { $driver->do_extract_assets({name => 'foo.qcow2', dir => 'assets_public'}); 1 };
        $error = $@;
    };
    ok $failed, 'the extraction fails';
    like $error, qr/asset extraction failed with exit status [1-9][0-9]*/, 'the exit status is reported';
};

subtest 'a framework that already exited is reported instead of blocking' => sub {
    my $quiet = Test::MockModule->new('backend::python_driver');
    $quiet->redefine(diag => sub { });
    my $mock = Test::MockModule->new('backend::python_driver');
    $mock->redefine(_python_code => \&python_quitting_code);
    my $driver;
    combined_from { $driver = backend::python_driver->new('null') };
    sleep .5;
    my $answer;
    combined_from { $answer = eval { $driver->_send_json({cmd => 'mouse_hide'}) } };
    is $answer, undef, 'a framework that quits is reported instead of blocking';
    ok !$driver->process->is_running, 'the framework is gone';
};

subtest 'sending to a driver without a process fails loudly' => sub {
    my $bare = bless {backend_process => Mojo::IOLoop::ReadWriteProcess->new}, 'backend::python_driver';
    throws_ok { $bare->_send_json({cmd => 'start_vm'}) } qr/no backend running/, 'send without a channel croaks';
};

done_testing;
