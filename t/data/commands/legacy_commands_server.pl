#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# Start the legacy command server and act as the isotovideo process on its
# pipe. Used only by the command server parity tests.

use Mojo::Base -strict, -signatures;

use lib $ENV{OS_AUTOINST_ROOT};
use lib "$ENV{OS_AUTOINST_ROOT}/external/os-autoinst-common/lib";
use Mojo::JSON qw(false);
use OpenQA::Isotovideo::Interface;
use bmwqemu;
use commands;
use myjsonrpc;

my ($port, $workdir) = @ARGV;
chdir $workdir or die "cmdsrv helper: cannot chdir to $workdir: $!";
bmwqemu::load_vars();

my %status_answer = (
    tags => ['foo', 'bar'],
    running => 'welcome',
    current_test_full_name => 'installation-welcome',
    current_api_function => undef,
    pause_test_name => 'foo',
    pause_on_screen_mismatch => false,
    pause_on_next_command => 0,
    pause_on_failure => 0,
    test_execution_paused => 0,
    devel_mode_major_version => $OpenQA::Isotovideo::Interface::developer_mode_major_version,
    devel_mode_minor_version => $OpenQA::Isotovideo::Interface::developer_mode_minor_version,
    version => $OpenQA::Isotovideo::Interface::version,
);

sub fake_replies ($msg) {
    my $cmd = $msg->{cmd} // '';
    return ({VERSION => 'COOL', params => $msg->{params}, json_cmd_token => $msg->{json_cmd_token}})
      if $cmd eq 'version';
    return ({%status_answer}) if $cmd eq 'status';
    return ({stop_processing_isotovideo_commands => 1}) if $cmd eq 'stop_processing_isotovideo_commands';
    return ({batch => 1, json_cmd_token => $msg->{json_cmd_token}}, {batch => 2, json_cmd_token => $msg->{json_cmd_token}})
      if $cmd eq 'multi_broadcast';
    my %reply = %$msg;
    delete $reply{params};
    $reply{response_for} = $cmd;
    return (\%reply);
}

my ($process, $child) = commands::start_server($port);
$SIG{TERM} = $SIG{INT} = sub { eval { $process->stop }; exit 0 };
print "READY\n";
STDOUT->flush;

while (1) {
    my $msg = myjsonrpc::read_json($child);
    last unless defined $msg;
    myjsonrpc::send_json($child, $_) for fake_replies($msg);
}
$process->stop;
