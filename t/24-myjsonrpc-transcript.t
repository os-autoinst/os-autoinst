#!/usr/bin/perl
#
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/..";
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '5';
use File::Temp qw(tempdir);
use Cpanel::JSON::XS ();
use Socket;
use Test::Warnings qw(warnings :report_warnings);

use myjsonrpc;

my $tmpdir = tempdir(CLEANUP => 1);
my ($child, $isotovideo);
socketpair $child, $isotovideo, AF_UNIX, SOCK_STREAM, PF_UNSPEC;
$child->autoflush(1);
$isotovideo->autoflush(1);

subtest 'transcript inactive by default' => sub {
    delete $ENV{OS_AUTOINST_IPC_TRANSCRIPT};
    myjsonrpc::set_transcript_dir("$tmpdir/inactive");
    myjsonrpc::set_channel($child, 'testchan');
    myjsonrpc::set_channel($isotovideo, 'testchan');

    my $sent = {cmd => 'ping', json_cmd_token => 'tok1'};
    myjsonrpc::send_json($child, $sent);
    my $recv = myjsonrpc::read_json($isotovideo);
    is_deeply $recv, $sent, 'read message matches sent message';
    ok !-d "$tmpdir/inactive", 'transcript directory was not created when inactive';
};

subtest 'transcript active records send and recv' => sub {
    local $ENV{OS_AUTOINST_IPC_TRANSCRIPT} = '1';
    my $target_dir = "$tmpdir/active";
    myjsonrpc::set_transcript_dir($target_dir);
    myjsonrpc::set_channel($child, 'backend');
    myjsonrpc::set_channel($isotovideo, 'backend');

    is myjsonrpc::get_channel($child), 'backend', 'channel resolved correctly for child';
    is myjsonrpc::get_channel($isotovideo), 'backend', 'channel resolved correctly for isotovideo';

    my $sent = {cmd => 'run_test', param => 42};
    my $token = myjsonrpc::send_json($child, $sent);
    my $recv = myjsonrpc::read_json($isotovideo);
    is $recv->{cmd}, 'run_test', 'received payload matches';

    my $ndjson_file = "$target_dir/backend.ndjson";
    ok -f $ndjson_file, 'transcript file was created';

    open my $fh, '<', $ndjson_file or die "unable to open transcript: $!";
    my @lines = <$fh>;
    close $fh;

    is scalar @lines, 2, 'recorded exactly two transcript entries';

    my $cjx = Cpanel::JSON::XS->new->utf8;
    my $record_send = $cjx->decode($lines[0]);
    my $record_recv = $cjx->decode($lines[1]);

    is $record_send->{dir}, 'send', 'first record direction is send';
    is $record_send->{channel}, 'backend', 'first record channel is backend';
    ok $record_send->{ts} > 0, 'first record timestamp is present and positive';
    is $record_send->{msg}->{cmd}, 'run_test', 'first record message matches sent command';
    is $record_send->{msg}->{json_cmd_token}, $token, 'token in send record matches token';

    is $record_recv->{dir}, 'recv', 'second record direction is recv';
    is $record_recv->{channel}, 'backend', 'second record channel is backend';
    ok $record_recv->{ts} >= $record_send->{ts}, 'recv timestamp is at or after send timestamp';
    is $record_recv->{msg}->{cmd}, 'run_test', 'second record message matches received command';
};

subtest 'default channel and workdir fallback' => sub {
    local $ENV{OS_AUTOINST_IPC_TRANSCRIPT} = '1';
    myjsonrpc::set_transcript_dir(undef);
    my $fallback_dir = "$tmpdir/fallback_workdir";
    mkdir $fallback_dir;
    local $bmwqemu::vars{WORK_DIR} = $fallback_dir;

    my ($sock_a, $sock_b);
    socketpair $sock_a, $sock_b, AF_UNIX, SOCK_STREAM, PF_UNSPEC;
    $sock_a->autoflush(1);
    $sock_b->autoflush(1);

    local $ENV{OS_AUTOINST_IPC_CHANNEL} = 'autotest';
    is myjsonrpc::get_channel($sock_a), 'autotest', 'default channel matches environment override';

    myjsonrpc::send_json($sock_a, {ping => 1});
    myjsonrpc::read_json($sock_b);

    ok -f "$fallback_dir/ipc-transcript/autotest.ndjson", 'fallback to WORK_DIR created transcript';

    delete $ENV{OS_AUTOINST_IPC_CHANNEL};
    my ($sock_c, $sock_d);
    socketpair $sock_c, $sock_d, AF_UNIX, SOCK_STREAM, PF_UNSPEC;
    is myjsonrpc::get_channel($sock_c), 'channel', 'fallback to default channel string';

    close $sock_a;
    close $sock_b;
    close $sock_c;
    close $sock_d;
};

close $child;
close $isotovideo;

done_testing;
