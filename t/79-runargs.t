#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use Test::Warnings ':report_warnings';

use OpenQA::Test::RunArgs;

package distri_run_args;
use Mojo::Base 'OpenQA::Test::RunArgs', -signatures;

package main;

subtest 'a fresh object carries no test context' => sub {
    my $run_args = OpenQA::Test::RunArgs->new();
    isa_ok $run_args, 'OpenQA::Test::RunArgs', 'run args object';
    is_deeply $run_args, {}, 'no attributes set';
};

subtest 'tests store their context as hash entries' => sub {
    my $run_args = OpenQA::Test::RunArgs->new();
    $run_args->{phase} = 'pre';
    is $run_args->{phase}, 'pre', 'phase survives on the object';
};

subtest 'a distribution subclass shares the base constructor' => sub {
    my $run_args = distri_run_args->new();
    isa_ok $run_args, 'distri_run_args', 'subclass object';
    isa_ok $run_args, 'OpenQA::Test::RunArgs', 'subclass inherits the base object';
};

done_testing();
