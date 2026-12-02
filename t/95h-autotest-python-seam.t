#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/..";
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '20';
use Test::MockModule;
use Test::Warnings ':report_warnings';
use Test::Output qw(combined_from);
use Cwd qw(abs_path);

our $MOCK_EXEC_FAILURE = 0;

BEGIN {
    *CORE::GLOBAL::exec = sub {
        if ($main::MOCK_EXEC_FAILURE) {
            $! = 2;
            return;
        }
        CORE::exec(@_);
    };
}

use bmwqemu;
use autotest;

$bmwqemu::topdir = abs_path("$Bin/..");

subtest 'implementation selection uses the registry value' => sub {
    local $ENV{OS_AUTOINST_IMPL_AUTOTEST};
    local $bmwqemu::vars{OS_AUTOINST_IMPL_AUTOTEST};
    is autotest::_autotest_implementation(), 'legacy', 'defaults to legacy';
    local $bmwqemu::vars{OS_AUTOINST_IMPL_AUTOTEST} = 'python';
    is autotest::_autotest_implementation(), 'python', 'vars.json selects python';
    local $ENV{OS_AUTOINST_IMPL_AUTOTEST} = 'legacy';
    is autotest::_autotest_implementation(), 'legacy', 'the environment wins';
};

subtest 'the exec failure is reported' => sub {
    local $MOCK_EXEC_FAILURE = 1;
    throws_ok { autotest::_exec_python_autotest() } qr/unable to exec Python autotest: No such file or directory/,
      'the child dies with the exec error';
};

subtest 'the python process is spawned and stopped' => sub {
    my $process;
    my $fd;
    combined_from {
        ($process, $fd) = autotest::start_python_process();
        print $fd "GO\n";
        close $fd;
        sleep 1;
        $process->stop;
    };
    ok $process, 'the python autotest process was started';
    ok !$process->is_running, 'the python autotest process was stopped';
};

done_testing;
