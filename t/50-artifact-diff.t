#!/usr/bin/perl
#
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/..";
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '10';
use File::Temp qw(tempdir);
use File::Path qw(make_path);
use Test::Warnings qw(warnings :report_warnings);

my $tmpdir = tempdir(CLEANUP => 1);
my $script = "$Bin/../tools/artifact-diff";

subtest 'help option and error handling' => sub {
    my $out = qx{$^X $script --help 2>&1};
    is $? >> 8, 0, 'artifact-diff --help exits 0';
    like $out, qr/usage: tools\/artifact-diff/, 'help message contains usage';

    qx{$^X $script 2>&1};
    is $? >> 8, 2, 'missing directory arguments exits 2';
};

subtest 'matching artifacts after normalization' => sub {
    my $dir1 = "$tmpdir/run1";
    my $dir2 = "$tmpdir/run2";
    make_path("$dir1/testresults");
    make_path("$dir2/testresults");

    open my $fh1, '>', "$dir1/autoinst-log.txt" or die $!;
    print $fh1 "[2026-11-30T10:00:00+01:00] [10:00:00] pid=12344 worker 12344 git 1a2b3c4d5e6f7a8b /tmp/session1.sock starting\n";
    close $fh1;

    open my $fh2, '>', "$dir2/autoinst-log.txt" or die $!;
    print $fh2 "[2026-11-30T11:22:33+01:00] [11:22:33] pid=99999 worker 99999 git 9f8e7d6c5b4a3a2b /tmp/session2.sock starting\n";
    close $fh2;

    open my $fo1, '>', "$dir1/test_order.json" or die $!;
    print $fo1 '{"b": 2, "a": 1, "ts": 12345}' . "\n";
    close $fo1;

    open my $fo2, '>', "$dir2/test_order.json" or die $!;
    print $fo2 '{"a": 1, "ts": 99999, "b": 2}' . "\n";
    close $fo2;

    open my $fv1, '>', "$dir1/vars.json" or die $!;
    print $fv1 '{"DISTRI": "opensuse", "VERSION": "15.4"}' . "\n";
    close $fv1;

    open my $fv2, '>', "$dir2/vars.json" or die $!;
    print $fv2 '{"VERSION": "15.4", "DISTRI": "opensuse"}' . "\n";
    close $fv2;

    open my $fr1, '>', "$dir1/testresults/result.json" or die $!;
    print $fr1 '{"test": "boot", "duration": 42, "result": "ok"}' . "\n";
    close $fr1;

    open my $fr2, '>', "$dir2/testresults/result.json" or die $!;
    print $fr2 '{"result": "ok", "duration": 99, "test": "boot"}' . "\n";
    close $fr2;

    my $out = qx{$^X $script $dir1 $dir2 2>&1};
    is $? >> 8, 0, 'artifact-diff exits 0 when normalized artifacts match';
    like $out, qr/All compared artifacts match after normalization/, 'success message printed';
};

subtest 'detecting differences and missing artifacts' => sub {
    my $dir1 = "$tmpdir/run1";
    my $dir3 = "$tmpdir/run3";
    make_path("$dir3/testresults");

    open my $fh3, '>', "$dir3/autoinst-log.txt" or die $!;
    print $fh3 "[2026-11-30T10:00:00+01:00] completely different message\n";
    close $fh3;

    open my $fv3, '>', "$dir3/vars.json" or die $!;
    print $fv3 '{"DISTRI": "other"}' . "\n";
    close $fv3;

    my $out = qx{$^X $script $dir1 $dir3 2>&1};
    is $? >> 8, 1, 'artifact-diff exits 1 on content mismatch';
    like $out, qr/Difference in autoinst-log\.txt/, 'reports difference in log';
    like $out, qr/Difference in vars\.json/, 'reports difference in vars';
    like $out, qr/Artifact missing in .*: test_order\.json/, 'reports missing test_order';
};

done_testing;
