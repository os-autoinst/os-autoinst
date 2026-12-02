#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Runs the Rust differential corpus: every tinycv operation against the C++
# implementation in the same process, compared byte for byte.
use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '60';
use Test::Warnings ':report_warnings';
use IPC::Run qw(run);

my $root_dir = "$Bin/..";
my @command = (
    'cargo', 'test', '--offline',
    '--manifest-path', "$root_dir/rust/Cargo.toml",
    '-p', 'os-autoinst-core', '--lib',
    '--', '--nocapture', 'tests::corpus_runs'
);

my ($out, $err) = ('', '');
my $ok = run \@command, \undef, \$out, \$err;

ok $ok, 'differential corpus exits successfully' or diag "corpus output:\n$out\n$err";
like $out, qr/ALL 83 DIFFERENTIAL CHECKS PASSED/,
  'every differential check passed and none was skipped for a missing decoder';
unlike $out, qr/^SKIP /m, 'no corpus check was skipped';

done_testing();
