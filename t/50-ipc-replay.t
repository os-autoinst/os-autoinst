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
use Cpanel::JSON::XS ();
use IO::Socket::UNIX;
use Test::Warnings qw(warnings :report_warnings);
use myjsonrpc;

my $tmpdir = tempdir(CLEANUP => 1);
my $script = "$Bin/../tools/ipc-replay";

my @child_pids;
my $sock_path = "$tmpdir/mock_component.sock";

sub reap_children () {
    for my $p (@child_pids) {
        kill 'KILL', $p if $p;
        waitpid $p, 0 if $p;
    }
    @child_pids = ();
}

END {
    reap_children;
    unlink $sock_path if $sock_path && -e $sock_path;
}

subtest 'reap_children terminates and forgets registered children' => sub {
    my $pid = open my $fh, '-|', 'sleep', '60' or die "cannot spawn sleeping child: $!";
    push @child_pids, $pid;
    reap_children();
    is_deeply \@child_pids, [], 'registered children are forgotten after reaping';
    is waitpid($pid, 0), -1, 'reaped child no longer exists';
    close $fh;
};

subtest 'help option' => sub {
    my $out = qx{$^X $script --help 2>&1};
    is $? >> 8, 0, 'ipc-replay --help exits 0';
    like $out, qr/usage: tools\/ipc-replay/, 'help message contains usage';
};

subtest 'normalize mode' => sub {
    my $transcript = "$tmpdir/norm_test.ndjson";
    my $cjx = Cpanel::JSON::XS->new->utf8;
    open my $fh, '>', $transcript or die $!;
    print $fh $cjx->encode({
            ts => 123456.789,
            dir => 'send',
            channel => 'backend',
            msg => {
                cmd => 'status',
                json_cmd_token => 'secret_random_token_1234',
                path => '/tmp/arbitrary_session.sock',
            },
    }) . "\n";
    close $fh;

    my $out = qx{$^X $script --normalize $transcript 2>&1};
    is $? >> 8, 0, 'normalize exits 0';
    my $decoded = $cjx->decode($out);
    is $decoded->{ts}, 0, 'timestamp normalized to 0';
    is $decoded->{msg}->{json_cmd_token}, '[TOKEN]', 'token normalized to [TOKEN]';
    is $decoded->{msg}->{path}, '[SOCKET]', 'socket path normalized to [SOCKET]';
};

subtest 'diff mode' => sub {
    my $t1 = "$tmpdir/diff1.ndjson";
    my $t2 = "$tmpdir/diff2.ndjson";
    my $t3 = "$tmpdir/diff3.ndjson";
    my $cjx = Cpanel::JSON::XS->new->utf8;

    open my $fh1, '>', $t1 or die $!;
    print $fh1 $cjx->encode({ts => 10, dir => 'send', msg => {cmd => 'step', json_cmd_token => 'a'}}) . "\n";
    close $fh1;

    open my $fh2, '>', $t2 or die $!;
    print $fh2 $cjx->encode({ts => 99, dir => 'send', msg => {cmd => 'step', json_cmd_token => 'b'}}) . "\n";
    close $fh2;

    open my $fh3, '>', $t3 or die $!;
    print $fh3 $cjx->encode({ts => 10, dir => 'send', msg => {cmd => 'other', json_cmd_token => 'a'}}) . "\n";
    close $fh3;

    my $diff_ok = qx{$^X $script --diff $t1 $t2 2>&1};
    is $? >> 8, 0, 'diff of matching normalized records exits 0';

    my $diff_mismatch = qx{$^X $script --diff $t1 $t3 2>&1};
    is $? >> 8, 1, 'diff of mismatching records exits 1';
    like $diff_mismatch, qr/Difference at record 0/, 'reports record difference';
};

subtest 'replay over unix socket' => sub {
    my $transcript = "$tmpdir/replay.ndjson";
    my $cjx = Cpanel::JSON::XS->new->utf8;

    open my $tfh, '>', $transcript or die $!;
    print $tfh $cjx->encode({dir => 'send', msg => {cmd => 'ping', json_cmd_token => 'tokA'}}) . "\n";
    print $tfh $cjx->encode({dir => 'recv', msg => {res => 'pong', json_cmd_token => 'tokA'}}) . "\n";
    close $tfh;

    unlink $sock_path if -e $sock_path;
    my $server = IO::Socket::UNIX->new(
        Local => $sock_path,
        Type => SOCK_STREAM,
        Listen => 1,
    ) or die "Cannot create mock server: $!";

    my $pid = fork;
    die "fork failed: $!" unless defined $pid;

    if ($pid == 0) {
        local $SIG{ALRM} = sub { exit 1 };
        alarm 5;
        my $client = $server->accept;
        if ($client) {
            $client->autoflush(1);
            my $req = myjsonrpc::read_json($client);
            my $res = {res => 'pong', json_cmd_token => $req->{json_cmd_token}};
            myjsonrpc::send_json($client, $res);
            close $client;
        }
        close $server;
        exit 0;
    }

    close $server;
    push @child_pids, $pid;

    my $out = qx{$^X $script --socket $sock_path $transcript 2>&1};
    my $rc = $? >> 8;
    waitpid $pid, 0;
    @child_pids = grep { $_ != $pid } @child_pids;
    unlink $sock_path;

    is $rc, 0, 'replay against mock server exits 0';
    like $out, qr/Replay finished successfully: 1 response\(s\) verified/, 'success message reported';
};

done_testing;
