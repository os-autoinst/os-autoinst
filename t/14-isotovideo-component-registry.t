#!/usr/bin/perl
#
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/..";
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '15';
use Test::Warnings qw(warnings :report_warnings);
use File::Temp qw(tempdir);
use Cwd qw(abs_path);
use Cpanel::JSON::XS ();

my $abs_script = abs_path("$Bin/../script/isotovideo");
my $data_dir = abs_path("$Bin/data/tests");

subtest 'invalid component implementation fails loudly' => sub {
    my $workdir = tempdir(CLEANUP => 1);
    local $ENV{OS_AUTOINST_IMPL_BACKEND} = 'bogus';
    my $out = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" 2>&1};
    my $rc = $? >> 8;
    isnt $rc, 0, 'isotovideo exits with non-zero status on invalid implementation';
    like $out, qr/FATAL: Invalid implementation for OS_AUTOINST_IMPL_BACKEND: 'bogus'/, 'error message names variable and invalid value';
};

subtest 'valid component implementation resolution' => sub {
    my $workdir = tempdir(CLEANUP => 1);
    delete $ENV{OS_AUTOINST_IMPL_BACKEND};
    delete $ENV{OS_AUTOINST_IMPL_COMMANDS};
    local $ENV{OS_AUTOINST_IMPL_BACKEND} = 'python';
    local $ENV{OS_AUTOINST_IMPL_COMMANDS} = 'rust';
    my $out = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" CASEDIR="$data_dir" BACKEND=null _EXIT_AFTER_SCHEDULE=1 2>&1};

    like $out, qr/Component registry: OS_AUTOINST_IMPL_BACKEND=python/, 'backend logged as python';
    like $out, qr/Component registry: OS_AUTOINST_IMPL_COMMANDS=rust/, 'commands logged as rust';
    like $out, qr/Component registry: OS_AUTOINST_IMPL_AUTOTEST=legacy/, 'autotest logged as default legacy';
    like $out, qr/Component registry: OS_AUTOINST_IMPL_ISOTOVIDEO=legacy/, 'isotovideo logged as default legacy';

    my $vars_file = "$workdir/vars.json";
    ok -f $vars_file, 'vars.json created in workdir';

    my $cjx = Cpanel::JSON::XS->new->utf8;
    open my $fh, '<:raw', $vars_file or die "Cannot open $vars_file: $!";
    local $/;
    my $vars = $cjx->decode(<$fh>);
    close $fh;

    is $vars->{OS_AUTOINST_IMPL_BACKEND}, 'python', 'backend resolved to python in vars.json';
    is $vars->{OS_AUTOINST_IMPL_COMMANDS}, 'rust', 'commands resolved to rust in vars.json';
    is $vars->{OS_AUTOINST_IMPL_AUTOTEST}, 'legacy', 'autotest defaults to legacy in vars.json';
    is $vars->{OS_AUTOINST_IMPL_ISOTOVIDEO}, 'legacy', 'isotovideo defaults to legacy in vars.json';
};

subtest 'leaf tool implementations default to rust and python' => sub {
    my $workdir = tempdir(CLEANUP => 1);
    my $out = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" CASEDIR="$data_dir" BACKEND=null _EXIT_AFTER_SCHEDULE=1 2>&1};
    like $out, qr/Component registry: OS_AUTOINST_IMPL_VIDEOENCODER=rust/, 'videoencoder defaults to rust';
    like $out, qr/Component registry: OS_AUTOINST_IMPL_SND2PNG=rust/, 'snd2png defaults to rust';
    like $out, qr/Component registry: OS_AUTOINST_IMPL_DEBUGVIEWER=python/, 'debugviewer defaults to python';
};

subtest 'component implementation passed as job variable' => sub {
    my $workdir = tempdir(CLEANUP => 1);
    my $out = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" OS_AUTOINST_IMPL_SND2PNG=rust CASEDIR="$data_dir" BACKEND=null _EXIT_AFTER_SCHEDULE=1 2>&1};
    like $out, qr/Component registry: OS_AUTOINST_IMPL_SND2PNG=rust/, 'job variable resolves to rust';
};

subtest 'leaf tool implementations reject foreign values' => sub {
    my $workdir = tempdir(CLEANUP => 1);
    local $ENV{OS_AUTOINST_IMPL_DEBUGVIEWER} = 'legacy';
    my $out = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" 2>&1};
    isnt $?, 0, 'debugviewer rejects the legacy implementation';
    like $out, qr/Invalid implementation for OS_AUTOINST_IMPL_DEBUGVIEWER: 'legacy'.*python/, 'error names the allowed values';

    local $ENV{OS_AUTOINST_IMPL_DEBUGVIEWER} = 'python';
    my $accepted = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" CASEDIR="$data_dir" BACKEND=null _EXIT_AFTER_SCHEDULE=1 2>&1};
    like $accepted, qr/OS_AUTOINST_IMPL_DEBUGVIEWER=python/, 'debugviewer accepts python';
    like $accepted, qr/OS_AUTOINST_IMPL_SND2PNG=rust/, 'snd2png keeps its rust default';

    local $ENV{OS_AUTOINST_IMPL_SND2PNG} = 'python';
    my $rejected = qx{$^X -Ilib -I. "$abs_script" --workdir "$workdir" 2>&1};
    isnt $?, 0, 'snd2png rejects the python implementation';
    like $rejected, qr/Invalid implementation for OS_AUTOINST_IMPL_SND2PNG: 'python'.*rust/, 'error names the allowed values';
};

done_testing;
