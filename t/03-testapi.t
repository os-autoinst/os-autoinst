#!/usr/bin/perl ## no critic (Modules::ProhibitExcessMainComplexity)

use Test::Most;
use Mojo::Base -signatures;

use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '5';
use Test::Mock::Time;
use Test::MockObject;
use File::Temp;
use Mojo::File qw(path);
use Mojo::Util qw(b64_encode);
use Test::Output qw(combined_like stderr_like stderr_unlike);
use Test::Warnings qw(:all :report_warnings);
use Scalar::Util 'looks_like_number';

use OpenQA::Isotovideo::Interface;
use consoles::console;

use autotest;
use basetest;
use testapi qw(is_serial_terminal :DEFAULT);
use needle;

require bmwqemu;
require tinycv;

$bmwqemu::vars{WORKER_HOSTNAME} = 'localhost';

ok looks_like_number($OpenQA::Isotovideo::Interface::version), 'isotovideo version set (variable is considered part of test API)';

my $cmds;
use Test::MockModule;
my $mod = Test::MockModule->new('myjsonrpc');
my $fake_exit = 0;
my $fake_matched = 1;

# define variables for 'fake_read_json'
my $report_timeout_called = 0;
my $fake_pause_on_timeout = 0;
my $fake_needle_found = 1;
my $fake_needle_found_after_pause = 0;
my $fake_timeout = 0;
my $fake_similarity = 42;
my $fake_is_configured_to_pause_on_timeout = 0;
my @fake_extra_responses;

# define 'write_with_thumbnail' to fake image
sub write_with_thumbnail (@) { }

sub fake_send_json ($to_fd, $cmd) { push @$cmds, $cmd }

## no critic (Subroutines::ProhibitExcessComplexity)
sub fake_read_json ($fd) {
    my $lcmd = $cmds->[-1];
    my $cmd = $lcmd->{cmd};
    ## no critic (ControlStructures::ProhibitCascadingIfElse)
    if ($cmd eq 'backend_wait_serial') {
        my $str = $lcmd->{regexp};
        $str =~ s/\(\?\^.*?://;
        $str =~ s/\)$//;
        $str =~ s/\((.*?)\)/$1/g;
        $str =~ s,\\d\+(\\s\+\\S\+)?,$fake_exit,;
        $str =~ s/\\([^A-Za-z0-9])/$1/g;    # backend output contains the literal marker, not regex escapes
        return {ret => {matched => $fake_matched, string => $str}};
    }
    elsif ($cmd eq 'backend_select_console') {
        return {ret => {activated => 1}};
    }
    elsif ($cmd eq 'report_timeout') {
        $report_timeout_called += 1;
        push @$cmds, shift @fake_extra_responses if @fake_extra_responses;
        return {ret => 0} unless $fake_pause_on_timeout;
        $fake_pause_on_timeout = 0;    # only fake the pause once to prevent enless loop
        return {ret => 1};
    }
    elsif ($cmd eq 'backend_is_serial_terminal') {
        return {ret => {yesorno => 0}};
    }
    elsif ($cmd eq 'check_screen') {
        if ($fake_needle_found || ($fake_needle_found_after_pause && !$fake_pause_on_timeout)) {
            return {ret => {found => {needle => 1}}};
        }
        return {
            ret => {
                timeout => 1,
                tags => [qw(fake tags)],
                failed_screens => [{
                        image => 'fake image',
                        frame => 42,
                }],
            }
        };
    }
    elsif ($cmd eq 'backend_mouse_hide') {
        return {ret => 1};
    }
    elsif ($cmd eq 'backend_get_last_mouse_set') {
        return {ret => {x => 100, y => 100}};
    }
    elsif ($cmd eq 'backend_mouse_set') {
        return {ret => {x => 100, y => 100}};
    }
    elsif ($cmd eq 'backend_get_wait_still_screen_on_here_doc_input' || $cmd eq 'backend_set_reference_screenshot') {
        return {ret => 0};
    }
    elsif ($cmd eq 'backend_wait_screen_change' || $cmd eq 'backend_wait_still_screen') {
        return {ret => {sim => $fake_similarity, elapsed => 5, timed_out => $fake_timeout}};
    }
    elsif ($cmd eq 'backend_start_audiocapture') {
        return {ret => 0};
    }
    elsif ($cmd eq 'is_configured_to_pause_on_timeout') {
        return {ret => $fake_is_configured_to_pause_on_timeout};
    }
    elsif ($cmd eq 'after_report_timeout') {
        return {ret => {not => 'expected'}};
    }
    else {
        note "mock method not implemented \$cmd: $cmd\n";
    }
    return {};
}

# Simulate serial output for a mocked wait_serial call: derive the marker
# (including the monotonic counter) from the awaited pattern.
sub fake_wait_serial_result ($pattern, $exit, $body, $prefix = '', $suffix = '') {
    my $string = ref $pattern eq 'Regexp' ? "$pattern" : $pattern;
    $string =~ s/\\([^A-Za-z0-9])/$1/g;    # unescape quotemeta'ed marker characters
    my $marker = ($string =~ /(XXX\.\d+)/)[0] // 'XXX.0';
    return "$prefix$marker\n$body\nSCRIPT_FINISHED$marker-$exit-$suffix";
}

$mod->redefine(send_json => \&fake_send_json);
$mod->redefine(read_json => \&fake_read_json);

my $mock_basetest = Test::MockModule->new('basetest');
$mock_basetest->noop('_result_add_screenshot');
$autotest::current_test = basetest->new();
$autotest::isotovideo = 1;

# we have to mock out wait_screen_change for the type_string tests
# that use it, as it doesn't work with the fake send_json and read_json
my $mod2 = Test::MockModule->new('testapi');

my $mock_bmwqemu = Test::MockModule->new('bmwqemu');

subtest 'type_string' => sub {
    $mod2->redefine(wait_screen_change => sub : prototype(&@) {
            my ($callback, $timeout, %args) = @_;
            is $timeout, 30, 'expected timeout passed to wait_screen_change';
            ok $args{no_wait}, 'no_wait parameter passed to wait_screen_change';
            $callback->() if $callback;
    });

    stderr_like { type_string 'hallo' } qr/<<< testapi::type_string/, 'type_string log output';
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 250, text => 'hallo'}], 'type_string called';
    $cmds = [];

    stderr_like { type_string 'hallo', 4 } qr/<<< testapi::type_string.*interval=4/, 'type_string log output';
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 4, text => 'hallo'}];
    $cmds = [];

    # after we tested the log output in some calls we can switch it off for the
    # rest to reduce the noise
    $mock_bmwqemu->noop('log_call', 'diag', 'fctres');

    type_string 'hallo', secret => 1;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 250, text => 'hallo'}];
    $cmds = [];

    type_string 'hallo', secret => 1, max_interval => 10;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 10, text => 'hallo'}];
    $cmds = [];

    type_string 'hallo', wait_screen_change => 3;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 250, text => 'hal'}, {cmd => 'backend_type_string', max_interval => 250, text => 'lo'},];
    $cmds = [];

    type_string 'hallo', wait_screen_change => 2;
    is_deeply
      $cmds,
      [
        {cmd => 'backend_type_string', max_interval => 250, text => 'ha'},
        {cmd => 'backend_type_string', max_interval => 250, text => 'll'},
        {cmd => 'backend_type_string', max_interval => 250, text => 'o'},
      ];
    $cmds = [];

    type_string 'hallo', wait_screen_change => 3, max_interval => 10;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 10, text => 'hal'}, {cmd => 'backend_type_string', max_interval => 10, text => 'lo'},];
    $cmds = [];

    type_string 'true', lf => 1;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 250, text => "true\n"}];
    $cmds = [];

    $testapi::password = 'stupid';
    type_password;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 100, text => 'stupid'}];
    $cmds = [];

    type_password 'hallo';
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 100, text => 'hallo'}];
    $cmds = [];

    type_password 'hallo', max_interval => 5;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 5, text => 'hallo'}];
    $cmds = [];

    $fake_timeout = 1;
    throws_ok { type_password 'hallo', wait_still_screen => 1 }
    qr/wait_still_screen timed out after 30s/, 'dies if wait_still_screen times out';
    is_deeply $cmds, [
        {cmd => 'backend_type_string', max_interval => 100, text => 'hallo'},
        {cmd => 'backend_wait_still_screen', similarity_level => 47, stilltime => 1, timeout => 30},
    ] or always_explain $cmds;
    $cmds = [];
};

subtest 'wait_screen_change' => sub {
    my $callback_invoked = $fake_timeout = 0;
    ok wait_screen_change { $callback_invoked = 1 }, 'change found';
    ok $callback_invoked, 'callback invoked';
    my @expected_cmds = (
        {cmd => 'backend_set_reference_screenshot'},
        {cmd => 'backend_wait_screen_change', similarity_level => 50, timeout => 10},
    );
    is_deeply $cmds, \@expected_cmds, 'backend function wait_screen_change called (1)' or always_explain $cmds;
    $cmds = [];

    $fake_timeout = 1;
    $expected_cmds[1]->{timeout} = 1;
    $expected_cmds[1]->{similarity_level} = 51;
    ok !wait_screen_change(sub { $callback_invoked = 1 }, 1, similarity_level => 51), 'no change found';
    is_deeply $cmds, \@expected_cmds, 'backend function wait_screen_change called (2)' or always_explain $cmds;
    $cmds = [];
};

subtest 'enter_cmd' => sub {
    enter_cmd 'true';
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 250, text => "true\n"}];
    $cmds = [];
};

subtest 'eject_cd' => sub {
    eject_cd;
    eject_cd device => 'foo';
    is_deeply $cmds, [{cmd => 'backend_eject_cd'}, {cmd => 'backend_eject_cd', device => 'foo'}];
    $cmds = [];
};

subtest 'disconnect_usb' => sub {
    disconnect_usb;
    disconnect_usb device => 'foo';
    is_deeply $cmds, [{cmd => 'backend_disconnect_usb'}, {cmd => 'backend_disconnect_usb', device => 'foo'}];
    $cmds = [];
};

subtest 'switch_network' => sub {
    switch_network network_enabled => 0;
    is_deeply $cmds, [{cmd => 'backend_switch_network', network_enabled => 0}] or always_explain $cmds;
    $cmds = [];

    switch_network network_enabled => 1, network_link_name => 'bingo';
    is_deeply $cmds, [{cmd => 'backend_switch_network', network_enabled => 1, network_link_name => 'bingo'}] or always_explain $cmds;
    $cmds = [];
};

subtest 'type_string with wait_still_screen' => sub {
    my $wait_still_screen_called = 0;
    my $module = Test::MockModule->new('testapi');
    $module->redefine(wait_still_screen => sub { $wait_still_screen_called = 1; });
    type_string 'hallo', wait_still_screen => 1;
    is_deeply $cmds, [{cmd => 'backend_type_string', text => 'hallo', max_interval => 250}];
    $cmds = [];
    ok $wait_still_screen_called, 'wait still screen should have been called';
    type_string 'test2_adding_timeout', wait_still_screen => 1, timeout => 5, max_interval => 100;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 100, text => 'test2_adding_timeout'}];
    $cmds = [];
    ok $wait_still_screen_called, 'wait still screen should have been called';
    type_string 'test3_with_sim_level', wait_still_screen => 1, timeout => 5, similarity_level => 38, max_interval => 100;
    is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 100, text => 'test3_with_sim_level'}];
    $cmds = [];
    ok $wait_still_screen_called, 'wait still screen should have been called';
};


$testapi::password = 'stupid';
type_password;
is_deeply $cmds, [{cmd => 'backend_type_string', max_interval => 100, text => 'stupid'}];
$cmds = [];

send_key 'ret';
is_deeply $cmds, [{cmd => 'backend_send_key', key => 'ret'}], 'send_key with no default arguments' or always_explain $cmds;
$cmds = [];

send_key 'f12', hold_duration => 2;
is_deeply $cmds, [{cmd => 'backend_send_key', key => 'f12', hold_duration => 2}], 'send_key forwards hold_duration parameter' or always_explain $cmds;
$cmds = [];

$mock_bmwqemu->redefine(result_dir => File::Temp->newdir());

subtest 'send_key with wait_screen_change' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    my $wait_screen_change_called = 0;
    $mock_testapi->redefine(wait_screen_change => sub : prototype(&@) { shift->(); $wait_screen_change_called = 1 });
    send_key 'ret', wait_screen_change => 1;
    is scalar @$cmds, 1, 'send_key waits for screen change' or always_explain $cmds;
    $cmds = [];
    ok $wait_screen_change_called, 'wait_screen_change called by send_key';
};

subtest 'assert_screen_change' => sub {
    combined_like { testapi::assert_screen_change { say 'something' } } qr/something/, 'callback invoked';

    my $received_timeout = 'unset';
    my $mock_wsc = Test::MockModule->new('testapi');
    $mock_wsc->redefine(wait_screen_change => sub : prototype(&@) {
            my ($callback, $timeout, %args) = @_;
            $received_timeout = $timeout;
            $callback->() if $callback;
            return 1;
    });
    testapi::assert_screen_change(sub { }, 42);
    is $received_timeout, 42, 'timeout forwarded to wait_screen_change';

    $mock_wsc->redefine(wait_screen_change => 0);
    throws_ok { testapi::assert_screen_change(sub { }, 42) } qr/assert_screen_change failed to detect a screen change/, 'expected error message for no screen change';
};

is $autotest::current_test->{dents}, 0, 'no soft failures so far';
$mock_bmwqemu->unmock('log_call');
stderr_like { record_soft_failure('workaround for bug#1234') } qr/record_soft_failure.*reason=.*workaround for bug#1234.*/, 'soft failure with reason';
is $autotest::current_test->{dents}, 1, 'one more dent recorded';
is scalar @{$autotest::current_test->{details}}, 1, 'exactly one more detail added recorded';
my $details = $autotest::current_test->{details}[-1];
my $details_ok = is $details->{title}, 'Soft Failed', 'title for soft failure added';
$details_ok &= is $details->{result}, 'softfail', 'result correct';
$details_ok &= like $details->{text}, qr/basetest-[0-9]+.*txt/, 'file for soft failure added';
always_explain $details unless $details_ok;
$mock_bmwqemu->noop('log_call');

subtest console => sub {
    require distribution;
    testapi::set_distribution(distribution->new());
    $autotest::last_milestone = {};
    select_console('a-console');
    is console('a-console')->{console}, 'a-console';
    is_deeply $autotest::activated_consoles, ['a-console'], 'Current console is activated';
    is is_serial_terminal, 0, 'Not a serial terminal';
    is current_console, 'a-console', 'Current console is the a-console';
    is console('b-console')->{console}, 'b-console', 'new console created on the fly';

    $mod2->redefine(query_isotovideo => {error => 'on purpose'});
    throws_ok { select_console('dummy') } qr/on purpose/, 'select_console dies as expected';
    $mod2->unmock('query_isotovideo');
};

subtest 'script_run' => sub {
    local $bmwqemu::vars{PRETTY_SERIAL_MARKER} = 0;
    # just save ourselves some time during testing
    $mock_bmwqemu->noop('wait_for_one_more_screenshot');

    $testapi::serialdev = 'null';

    $mock_bmwqemu->unmock('fctres');
    stderr_like { is assert_script_run('true'), undef, 'nothing happens on success' } qr/wait_serial/, 'log';
    $mock_bmwqemu->noop('fctres');
    $fake_exit = 1;

    subtest 'failures (deprecated mode)' => sub {
        throws_ok { assert_script_run 'false', 42 } qr/command.*false.*failed/, 'with timeout option';
        throws_ok { assert_script_run 'false', 7, 'my custom fail message'; }
        qr/command.*false.*failed: my custom fail message/,
          'custom message on die';
        throws_ok { assert_script_run 'false', 42 } 'OpenQA::Exception::TestapiError', 'throws exception';
    };

    subtest failures => sub {
        throws_ok { assert_script_run 'false', 0; } qr/command.*false.*timed out/, 'exception message distinguishes failed/timed out';
        throws_ok { assert_script_run('false', fail_message => 'my custom fail message'); }
        qr/command.*false.*failed: my custom fail message/,
          'using named arguments';
        throws_ok { assert_script_run('false', timeout => 0, fail_message => 'my custom fail message'); }
        qr/command.*false.*timed out/,
          'using two named arguments; fail message does not apply on timeout';
        $fake_matched = 0;
        throws_ok { script_run('sleep 13', timeout => 10, quiet => 1) } qr/command.*timed out/, 'exception occurred on script_run() timeout';
        throws_ok { script_run('sleep 13', timeout => 10, quiet => 1) } qr/command.*timed out/, 'exception occurred on script_run() timeout';
        throws_ok { assert_script_run('sleep 13', timeout => 10, quiet => 1) } qr/command.*timed out/, 'exception occurs on assert_script_run() timeout by default';

        throws_ok { assert_script_run 'false', 0; } 'OpenQA::Exception::TestapiError', 'throws exception';
    };

    $fake_matched = 1;
    $fake_exit = 0;
    $cmds = [];
    is script_run('true'), '0', 'script_run with no check of success, returns exit code';
    like $cmds->[1]->{text}, qr/; echo /;
    $cmds = [];
    is script_run('true', output => 'foo'), '0', 'script_run with no check of success and output, returns exit code';
    like $cmds->[1]->{text}, qr/; echo .*Comment: foo/;
    $fake_exit = 1;
    is script_run('false'), '1', 'script_run with no check of success, returns exit code';
    is script_run('false', output => 'foo'), '1', 'script_run with no check of success and output, returns exit code';
    is script_run('false', 0), undef, 'script_run with no check of success, returns undef when not waiting';
    $fake_matched = 0;

    my $autotest_mock = Test::MockModule->new('autotest');
    my @diag_messages;
    $mock_bmwqemu->redefine(diag => sub ($msg) { push @diag_messages, $msg });
    $autotest_mock->redefine(pause_on_failure => {ignore_failure => 1});
    lives_ok { assert_script_run('sleep 13', timeout => 10, quiet => 1) } 'assert_script_run() timeout ignored if pausing on failure';
    is_deeply \@diag_messages, ["ignoring failure via developer mode: command 'sleep 13' timed out"], 'ignored failure logged'
      or always_explain \@diag_messages;

    $fake_matched = 1;
    $fake_exit = 1234;
    is background_script_run('sleep 10'), '1234', 'background_script_run returns a PID';
    is background_script_run('sleep 10', output => 'foo'), '1234', 'background_script_run with output returns valid PID';

    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(is_serial_terminal => 1);
    $mock_testapi->redefine(wait_serial => 'XXXfoo-SCRIPT_FINISHEDXXX');

    throws_ok { background_script_run('foo') } qr/PID marker not found/, 'dies without PID marker';
    $cmds = [];
    $mock_testapi->redefine(hashed_string => 'XXX');
    is assert_script_run('true', max_interval => 1), undef, 'nothing happens on success (slow typing)';
    my ($marker) = $cmds->[0]{text} =~ /echo (XXX\.\d+)-\$\?-$/;
    ok $marker, 'marker includes monotonic counter';
    is_deeply $cmds, [
        {
            text => '_OANM=1; true; echo ' . $marker . '-$?-',
            cmd => 'backend_type_string',
            max_interval => 1
        },
        {
            text => "\n",
            cmd => 'backend_type_string',
            max_interval => 1
        }
    ];
    $mock_testapi->unmock('wait_serial');
};

sub assert_script_sudo_test ($waittime, $is_serial_terminal) {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->noop(qw(send_key enter_cmd));
    my $script_sudo = '';
    $mock_testapi->redefine(hashed_string => 'XXX');
    $mock_testapi->redefine(wait_serial => sub ($regexp, @) {
            my $string = ref $regexp eq 'Regexp' ? "$regexp" : $regexp;
            $string =~ s/\\([^A-Za-z0-9])/$1/g;
            my ($marker) = $string =~ /(XXX\.\d+)/;
            return defined $marker ? "$marker-0-" : 'XXX-0-';
    });
    $mock_testapi->redefine(is_serial_terminal => $is_serial_terminal);
    $mock_testapi->redefine(script_sudo => sub { $script_sudo = "$_[0]"; return 'XXX-0-' });
    is assert_script_sudo('echo foo', $waittime), undef, 'successful assertion of script_sudo (1)';
    is $script_sudo, 'echo foo', 'script_sudo called like expected(1)';
    is assert_script_sudo('bash', $waittime), undef, 'successful assertion of script_sudo (2)';
    is $script_sudo, 'bash', 'script_sudo called like expected(2)';
}

subtest 'assert_script_sudo' => sub {
    subtest 'Test assert_script_sudo', \&assert_script_sudo_test, 0, 0;
    subtest 'Test assert_script_sudo', \&assert_script_sudo_test, 0, 1;
    subtest 'Test assert_script_sudo', \&assert_script_sudo_test, 10, 0;
    subtest 'Test assert_script_sudo', \&assert_script_sudo_test, 10, 1;
};

is match_has_tag('foo'), undef, 'match_has_tag returns undef if no needle has matched yet';

my $dummy_image = b64_encode(path("$Bin/data/frame2.ppm")->slurp);

subtest 'handle found needle' => sub {
    needle::init("$Bin/data");
    my %needle = (name => 'frame2', area => [{}], tags => ['foo']);
    my %match = (similarity => 1, x => 0, y => 5, w => 10, h => 20, result => 'ok');
    my %found = (needle => \%needle, area => [\%match]);
    my %rsp = (frame => undef, image => $dummy_image);
    is testapi::_handle_found_needle(\%found, \%rsp, []), \%found, 'handle_found_needle returns found needle';
    $match{similarity} *= 100;    # similarity is expected to be converted to percent
    is ref($found{needle}), 'needle', 'passed needle was blessed';
    is_deeply $autotest::current_test->{details}->[-1]->{area}, [\%match], 'matched areas recorded';
    is match_has_tag('foo'), 1, 'match_has_tag now returns true for tag of matched needle';
};

subtest 'check_assert_screen' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(_handle_found_needle => sub { return $_[0] });

    my $mock_tinycv = Test::MockModule->new('tinycv');
    $mock_tinycv->redefine(from_ppm => sub : prototype($) { return bless {} => __PACKAGE__ });

    throws_ok { assert_screen('') } qr/no tags specified/, 'error if tag(s) is falsy scalar';
    throws_ok { assert_screen([]) } qr/no tags specified/, 'error if tag(s) is empty array';

    my $current_test = $autotest::current_test;
    $autotest::current_test = undef;
    throws_ok { assert_screen('foo', 1) } qr/current_test undefined/, 'error if current test undefined';
    $autotest::current_test = $current_test;

    $mock_bmwqemu->unmock('log_call');
    stderr_like {
        is_deeply assert_screen('foo', 1), {needle => 1}, 'expected and found MATCH reported'
      }
      qr/assert_screen(.*timeout=1)/;
    stderr_like { assert_screen('foo', 3, timeout => 2) } qr/timeout=2/, 'named over positional';
    stderr_like { assert_screen('foo') } qr/timeout=30/, 'default timeout';
    stderr_like { assert_screen('foo', no_wait => 1) } qr/no_wait=1/, 'no wait option';
    stderr_like { check_screen('foo') } qr/timeout=0/, 'check_screen with timeout of 0';
    stderr_like { check_screen('foo', 42) } qr/timeout=42/, 'check_screen with timeout variable';
    stderr_like { check_screen([qw(foo bar)], 42) } qr/timeout=42/, 'check_screen with multiple tags';
    $mock_bmwqemu->noop('log_call');

    $fake_needle_found = 0;
    is $report_timeout_called, 0, 'report_timeout not called yet';

    subtest 'handle check_screen timeout' => sub {
        $cmds = [];
        local $autotest::current_test->{test_count} = 0;
        $autotest::current_test->{details} = [];

        ok !check_screen('foo', 3, timeout => 2);
        is $report_timeout_called, 1, 'report_timeout called for check_screen';
        is_deeply $cmds, [{
                timeout => 2,
                no_wait => undef,
                check => 1,
                mustmatch => 'foo',
                cmd => 'check_screen',
            },
            {
                cmd => 'is_configured_to_pause_on_timeout',
                check => 1,
            },
            {
                check => 1,
                cmd => 'report_timeout',
                msg => 'match=fake,tags timed out after 2 (check_screen)',
                tags => [qw(fake tags)],
            }], 'RPC messages correct (especially check == 1)' or always_explain $cmds;
        is_deeply $autotest::current_test->{details}, [
            {
                result => 'unk',
                screenshot => 'basetest-1.png',
                frametime => [qw(1.75 1.79)],
                tags => [qw(fake tags)],
            }
          ], 'result (to create a new neede from) has been added'
          or always_explain $autotest::current_test->{details};
    };

    $report_timeout_called = 0;

    subtest 'module step logging' => sub {
        local $autotest::current_test->{test_count} = 0;
        local $autotest::current_test->{script} = 'dummy';
        local $autotest::current_test->{category} = 'cat';
        combined_like {
            throws_ok { assert_screen('foo', 3, timeout => 2) }
            qr/no candidate needle/,
              'error message like expeected';
        } qr{\Q[step:cat,basetest,2]\E.*called testapi::assert_screen}, 'module step logged in case of failed assert_screen';
    };

    subtest 'handle assert_screen timeout' => sub {
        $cmds = [];
        $report_timeout_called = 0;

        # simulate that we don't want to pause at all and just let it fail
        throws_ok { assert_screen('foo', 3, timeout => 2) }
        qr/no candidate needle with tag\(s\) \'foo\' matched/,
          'no candidate needle matched tags';
        is $report_timeout_called, 1, 'report_timeout called on timeout';
        is_deeply $cmds, [{
                timeout => 2,
                no_wait => undef,
                check => 0,
                mustmatch => 'foo',
                cmd => 'check_screen',
            },
            {
                cmd => 'is_configured_to_pause_on_timeout',
                check => 0,
            },
            {
                check => 0,
                cmd => 'report_timeout',
                msg => 'match=fake,tags timed out after 2 (assert_screen)',
                tags => [qw(fake tags)],
            }], 'RPC messages correct (especially check == 0)' or always_explain $cmds;

        # simulate that we want to pause after timeout in the first place but fail as usual on 2nd attempt
        $report_timeout_called = 0;
        $fake_pause_on_timeout = 1;
        throws_ok { assert_screen('foo', 3, timeout => 2) }
        qr/no candidate needle with tag\(s\) \'foo\' matched/,
          'no candidate needle matched tags';
        is $report_timeout_called, 2, 'report_timeout called once, and then again after pause';

        # simulate a match after pausing due to timeout
        $report_timeout_called = 0;
        $fake_pause_on_timeout = 1;
        $fake_needle_found_after_pause = 1;
        assert_screen('foo', 3, timeout => 2);
        is $report_timeout_called, 1, 'report_timeout called only once';
    };

    subtest 'mode-specific failure evidence recording' => sub {
        my @recorded;
        $mock_basetest->redefine(record_screenfail => sub ($self, %args) {
                push @recorded, \%args;
        });
        my @failed_screens = map {
            {image => $dummy_image, candidates => ["candidate-$_"], frame => $_}
        } 1 .. 3;
        my %multi_response = (timeout => 1, tags => [qw(fake tags)], failed_screens => \@failed_screens);

        testapi::_check_backend_response(\%multi_response, 1, 10, 'foo');
        is_deeply [map { [$_->{frame}, $_->{needles}, $_->{result}, $_->{overall}] } @recorded],
          [[3, ['candidate-3'], 'unk', undef]], 'check_screen records the final mismatch only';

        @recorded = ();
        throws_ok { testapi::_check_backend_response(\%multi_response, 0, 10, 'foo') }
        qr/no candidate needle with tag\(s\) 'foo' matched/,
          'assert_screen still throws after recording all failures';
        is_deeply [map { [$_->{frame}, $_->{needles}, $_->{result}, $_->{overall}] } @recorded],
          [
            [1, ['candidate-1'], 'unk', 'fail'],
            [2, ['candidate-2'], 'unk', 'fail'],
            [3, ['candidate-3'], 'fail', 'fail'],
          ],
          'assert_screen records all retained evidence in order';
        $mock_basetest->unmock('record_screenfail');
    };

    my @tags = qw(tag1 tag2 tag3);
    my %rsp = (timeout => 1, tags => \@tags, failed_screens => [{image => $dummy_image}]);
    my $detail_count = @{$autotest::current_test->{details}};

    subtest 'handle timeout when configured to pause_on timeout' => sub {
        $fake_is_configured_to_pause_on_timeout = 1;
        testapi::_check_backend_response(\%rsp, 1, 10, [qw(foo bar)]);
        cmp_ok @{$autotest::current_test->{details}}, '>', $detail_count, 'new details recorded';
        $detail_count = @{$autotest::current_test->{details}};
        my $recorded_detail = $autotest::current_test->{details}->[-1];
        is_deeply $recorded_detail->{result}, 'unk', 'mismatch with unknown result recorded' or always_explain $recorded_detail;
        is_deeply $recorded_detail->{tags}, \@tags, 'mismatch contains expected tags' or always_explain $recorded_detail;
    };

    subtest 'handling of stalled VNC connection when running into timeout' => sub {
        $rsp{failed_screens} = [];
        $rsp{stall} = 1;
        combined_like { testapi::_check_backend_response(\%rsp, 1, 10, [qw(foo bar)]) }
        qr/stall detected during check_screen failure/, 'stall logged during check screen';
        is scalar(@{$autotest::current_test->{details}}), $detail_count, 'no screenfail recorded if failed screens empty';

        throws_ok { combined_like { testapi::_check_backend_response(\%rsp, 0, 10, [qw(foo bar)]) }
            qr/ran into assert_screen timeout/, 'assert_screen timeout logged' }
          qr/no candidate needle with tag\(s\) 'foo, bar' matched/, 'exception thrown if no candidate matched';
        my $recorded_detail = $autotest::current_test->{details}->[-1];
        is $recorded_detail->{title}, 'Stall detected', 'stall recorded during assert screen';
        is $recorded_detail->{result}, 'fail', 'stall treated as failure during assert screen';
    };

    subtest 'recursive call for saveresult response, handling unexpected response' => sub {
        $rsp{saveresult} = 1;
        $rsp{stall} = 0;
        push @fake_extra_responses, {cmd => 'after_report_timeout'};
        throws_ok { combined_like { testapi::_check_backend_response(\%rsp, 0, 10, [qw(foo bar)]) }
            qr/ran into assert_screen timeout/, 'assert_screen timeout logged' }
          qr/unexpected response.*not.*expected/s, 'exception thrown on unexpected response';
    };
};

subtest 'upload_logs' => sub {
    $bmwqemu::vars{AUTOINST_URL_HOSTNAME} = 'localhost';
    $bmwqemu::vars{QEMUPORT} = '4242';
    $bmwqemu::vars{JOBTOKEN} = 'LookAtMeImAToken';
    $bmwqemu::vars{OFFLINE_SUT} = '1';
    $cmds = [];
    upload_logs '/var/log/messages';
    is_deeply $cmds, [];
    delete $bmwqemu::vars{OFFLINE_SUT};
    $cmds = [];
    upload_logs '/var/log/messages';
    my ($marker) = $cmds->[0]{text} =~ /echo (XXX\.\d+)-\$\?-$/;
    ok $marker, 'upload_logs marker includes monotonic counter';
    is_deeply $cmds, [
        {
            text => '_OANM=1; curl --form upload=@/var/log/messages --form upname=basetest-messages http://localhost:4243/LookAtMeImAToken/uploadlog/messages; echo ' . $marker . '-$?-',
            cmd => 'backend_type_string',
            max_interval => 250
        },
        {
            text => "\n",
            cmd => 'backend_type_string',
            max_interval => 250
        }
    ];
    $cmds = [];
    upload_logs '/var/log/messages', failok => 1;
    ($marker) = $cmds->[0]{text} =~ /echo (XXX\.\d+)-\$\?-$/;
    ok $marker, 'upload_logs failok marker includes monotonic counter';
    is_deeply $cmds, [
        {
            text => '_OANM=1; curl --form upload=@/var/log/messages --form upname=basetest-messages --max-time 90 http://localhost:4243/LookAtMeImAToken/uploadlog/messages; echo ' . $marker . '-$?-',
            cmd => 'backend_type_string',
            max_interval => 250
        },
        {
            text => "\n",
            cmd => 'backend_type_string',
            max_interval => 250
        }
    ];
    delete $bmwqemu::vars{AUTOINST_URL_HOSTNAME};
    $cmds = [];
};

subtest 'script_sudo' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(hashed_string => 'XXX');
    $mock_testapi->redefine(is_serial_terminal => 1);

    script_sudo 'rm /boot/grub/menu.lst';
    my ($marker) = $cmds->[0]{text} =~ /echo (XXX\.\d+)-\$\?-$/;
    ok $marker, 'script_sudo marker includes monotonic counter';
    is_deeply $cmds, [
        {
            cmd => 'backend_type_string',
            text => '_OANM=1; sudo rm /boot/grub/menu.lst; echo ' . $marker . '-$?-',
            max_interval => 250
        },
        {
            cmd => 'backend_type_string',
            text => "\n",
            max_interval => 250
        },
        {
            mustmatch => 'sudo-passwordprompt',
            cmd => 'check_screen',
            timeout => 3,
            check => 1,
            no_wait => undef
        },
        {
            cmd => 'backend_type_string',
            secret => 1,
            text => 'stupid',
            max_interval => 100
        }
    ];
    $cmds = [];
    script_sudo('ls /', 0);
    is $cmds->[0]{text}, 'sudo ls /', 'text argument of script_sudo matched';
    is_deeply $cmds->[0], {text => 'sudo ls /', cmd => 'backend_type_string', max_interval => 250}, 'sudo command is typed';
    ok $cmds->[2]{secret}, 'password is treated as secret';
    $cmds = [];
};

subtest 'parse_extra_log' => sub {
    my $mock_parser = Test::MockObject->new();
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->define(parser => sub { $mock_parser });
    my $i = 0;
    $mock_parser->fake_module('OpenQA::Parser', import => sub { $i++; });
    $mock_parser->mock(write_output => sub { $i++; });
    $mock_parser->mock(write_test_result => sub { $i++; });
    $mock_parser->mock(tests => sub { $mock_parser });
    $mock_parser->mock(each => sub($self, $cb) { $_ = $mock_parser; $cb->() });
    $mock_parser->mock(to_openqa => sub { return {name => 'foo'} });
    parse_junit_log 'foo.log';
    is $i, 3, 'Correct number of methods called';
    is_deeply $autotest::current_test->{extra_test_results}->[0], {name => 'foo', script => undef};
};

ok save_screenshot;

subtest 'assert_and_click' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    my @areas = ({x => 1, y => 2, w => 10, h => 20});
    $mock_testapi->redefine(assert_screen => {area => \@areas});

    $cmds = [];
    ok assert_and_click('foo');
    is_deeply $cmds, [
        {
            cmd => 'backend_get_last_mouse_set'
        },
        {
            cmd => 'backend_mouse_set',
            x => 6,
            y => 12
        },
        {
            bstate => 1,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            bstate => 0,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            cmd => 'backend_mouse_set',
            x => 100,
            y => 100
        },
    ], 'assert_and_click succeeds and move to old mouse set' or always_explain $cmds;

    $cmds = [];
    push @areas, {x => 50, y => 60, w => 22, h => 20, click_point => {xpos => 5, ypos => 7}};
    ok assert_and_click('foo');
    is_deeply $cmds->[1], {
        cmd => 'backend_mouse_set',
        x => 55,
        y => 67,
    }, 'assert_and_click clicks at the click point' or always_explain $cmds;

    $cmds = [];
    @areas = ({x => 50, y => 60, w => 22, h => 20, click_point => 'center'}, {x => 0, y => 0, w => 0, h => 0});
    ok assert_and_click('foo');
    is_deeply $cmds->[1], {
        cmd => 'backend_mouse_set',
        x => 61,
        y => 70,
    }, 'assert_and_click clicks at the click point specified as "center"' or always_explain $cmds;

    $cmds = [];
    @areas = ({x => 50, y => 60, w => 22, h => 20, click_point => {xpos => 5, ypos => 7, id => 'first'}}, {x => 0, y => 0, w => 10, h => 10, click_point => {xpos => 5, ypos => 7, id => 'second'}});
    ok assert_and_click('foo', point_id => 'first');
    is_deeply $cmds->[1], {
        cmd => 'backend_mouse_set',
        x => 55,
        y => 67,
    }, 'assert_and_click clicks at the click point with ID "first"' or always_explain $cmds;

    $cmds = [];
    @areas = ({x => 50, y => 60, w => 22, h => 20, click_point => {xpos => 5, ypos => 7, id => 'first'}}, {x => 0, y => 0, w => 10, h => 10, click_point => {xpos => 5, ypos => 7, id => 'second'}});
    ok assert_and_click('foo', point_id => 'second');
    is_deeply $cmds->[1], {
        cmd => 'backend_mouse_set',
        x => 5,
        y => 7,
    }, 'assert_and_click clicks at the click point with ID "second"' or always_explain $cmds;

    is_deeply $cmds->[-1], {cmd => 'backend_mouse_set', x => 100, y => 100}, 'assert_and_click succeeds and move to old mouse set';

    ok assert_and_click('foo', mousehide => 1);
    is_deeply $cmds->[-1], {cmd => 'backend_mouse_hide', border_offset => 0}, 'assert_and_click succeeds and hides mouse with mousehide => 1';

    ok assert_and_click('foo', button => 'right');
    is_deeply $cmds->[-2], {bstate => 0, button => 'right', cmd => 'backend_mouse_button'}, 'assert_and_click succeeds with right click';
    is_deeply $cmds->[-1], {cmd => 'backend_mouse_set', x => 100, y => 100}, 'assert_and_click succeeds and move to old mouse set';

    ok assert_and_click('foo', mousehide => -1);
    is_deeply $cmds->[-1], {cmd => 'backend_mouse_button', button => 'left', bstate => 0}, 'assert_and_click succeeds and keep mouse with mousehide => -1';
};

subtest 'assert_and_dclick' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(assert_screen => {area => [{x => 1, y => 2, w => 3, h => 4}]});
    ok assert_and_dclick('foo', mousehide => 1);
    for (-2, -4) {
        is_deeply $cmds->[$_], {bstate => 0, button => 'left', cmd => 'backend_mouse_button'}, 'assert_and_dclick succeeds with bstate => 0';
    }
    for (-3, -5) {
        is_deeply $cmds->[$_], {bstate => 1, button => 'left', cmd => 'backend_mouse_button'}, 'assert_and_dclick succeeds with bstate => 1';
    }
    is_deeply $cmds->[-1], {cmd => 'backend_mouse_hide', border_offset => 0}, 'assert_and_dclick succeeds and hides mouse with mousehide => 1';
};

subtest 'record_info' => sub {
    ok record_info('my title', "my output\nnext line"), 'simple call';
    ok record_info('my title', 'output', result => 'ok', resultname => 'foo'), 'all arguments';
    throws_ok { record_info('my title', 'output', result => 'not supported', resultname => 'foo') } qr/unsupported/, 'invalid result';
};

sub script_output_test ($is_serial_terminal) {
    my $mock_testapi = Test::MockModule->new('testapi');
    $testapi::serialdev = 'null';
    $mock_testapi->noop('type_string');
    $mock_testapi->noop('send_key');
    $mock_testapi->redefine(hashed_string => 'XXX');
    $mock_testapi->redefine(is_serial_terminal => sub { return $is_serial_terminal });

    $mock_testapi->redefine(wait_serial => sub { fake_wait_serial_result($_[0], 0, 'foo') });
    $bmwqemu::vars{OFFLINE_SUT} = 1;
    is script_output('echo foo'), 'foo', 'sucessfull retrieves output of script';
    $bmwqemu::vars{OFFLINE_SUT} = 0;

    $mock_testapi->redefine(wait_serial => sub { fake_wait_serial_result($_[0], 0, '') });
    is script_output('foo'), '', 'calling script_output does not fail if script returns with success';

    $mock_testapi->redefine(wait_serial => sub {
            fake_wait_serial_result($_[0], 0, 'foo', 'This is simulated output on the serial device\n', '\nand more here');
    });
    is script_output('echo foo'), 'foo', 'script_output return only the actual output of the script';

    $mock_testapi->redefine(wait_serial => sub { fake_wait_serial_result($_[0], 1, 'foo') });
    is script_output('echo foo', undef, proceed_on_failure => 1), 'foo', 'proceed_on_failure=1 retrieves retrieves output of script and do not die';

    $mock_testapi->redefine(wait_serial => sub { fake_wait_serial_result($_[0], 0, 'foo', 'login: ') });
    is script_output('echo foo'), 'foo', 'script_output handles pre-marker pending text correctly';

    $mock_testapi->redefine(wait_serial => sub {
            return 'none' unless $_[0] =~ /SCRIPT_FINISHEDXXX\\?\.\d+/;
            return;
    });
    throws_ok { script_output('timeout'); } qr/timeout/, 'die expected with timeout';

    subtest 'script_output check error codes' => sub {
        for my $ret ((1, 10, 100, 255)) {
            my $exit = $ret;
            $mock_testapi->redefine(wait_serial => sub { fake_wait_serial_result($_[0], $exit, 'foo') });
            throws_ok { script_output('false'); } qr/script failed/, "script_output die expected on exitcode $ret";
        }
    };

    my @wait_serial_args;
    $mock_testapi->redefine(wait_serial => sub ($regex, %args) {
            push @wait_serial_args, \%args;
            return fake_wait_serial_result($regex, 0, 'foo');
    });
    for my $t (
        {args => [30], timeout => 30, quiet => undef, msg => 'positional wait'},
        {args => [timeout => 30], timeout => 30, quiet => undef, msg => 'keyword timeout'},
        {args => [quiet => 1], timeout => undef, quiet => 1, msg => 'keyword quiet'}) {
        @wait_serial_args = ();
        is script_output('echo foo', $t->{args}->@*), 'foo', "$t->{msg}: returns expected output";
        is $wait_serial_args[-1]->{timeout}, $t->{timeout}, "$t->{msg}: correct timeout passed to final wait_serial call";
        # The final wait_serial (the actual command execution) should match the user-specified quiet value.
        is $wait_serial_args[-1]->{quiet}, $t->{quiet}, "$t->{msg}: correct quiet passed to final wait_serial call";
        # Earlier wait_serials are internal and must always be quiet.
        my @inconsistent_internal_quiet = grep { !$_->{quiet} } @wait_serial_args[0 .. $#wait_serial_args - 1];
        is_deeply \@inconsistent_internal_quiet, [], "$t->{msg}: internal wait_serial calls are always quiet";
    }
    $mock_testapi->redefine(wait_serial => sub {
            fake_wait_serial_result($_[0], 0, 'foo', 'This is a simulated output on the serial dev\n', '\nand more here');
    });
    is script_output('echo foo', type_command => 0), 'foo', 'script_output with type_command => 0 output in a file';
}

subtest 'script_output' => sub {
    subtest 'Test with is_serial_terminal==0', \&script_output_test, 0;
    subtest 'Test with is_serial_terminal==1', \&script_output_test, 1;
};

subtest 'validate_script_output' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(script_output => 'output');
    ok !validate_script_output('script', sub { m/output/ }), 'validating output with default timeout';
    ok !validate_script_output('script', qr/output/), 'validating output with regex and default timeout';
    ok !validate_script_output('script', sub { m/output/ }, 30), 'specifying timeout';
    throws_ok {
        validate_script_output('script', sub { m/error/ })
    } qr/output not validating/, 'Die on output not match';
    throws_ok {
        validate_script_output('script', qr/error/)
    } qr/output not validating/, 'Die on output not match for regex';
    throws_ok {
        validate_script_output('script', ['Invalid parameter'])
    } qr/Invalid use.*coderef or regexp/, 'Die on invalid parameter';
    throws_ok {
        validate_script_output('script', qr/error/, fail_message => 'foo bar')
    } qr/foo bar/, 'Die on output not match';

    my $arguments;
    my %script_output_defaults = (
        timeout => undef,
        proceed_on_failure => undef,
        quiet => 1,
        type_command => undef
    );

    $mock_testapi->redefine(script_output => sub ($script, @args) { $arguments = {@args}; return '' });
    my @exp_args_list = (
        [123, proceed_on_failure => 1, type_command => 1, fail_message => 'fail_message'] => {%script_output_defaults, timeout => 123, proceed_on_failure => 1, type_command => 1},
        [123, title => 'FOO'] => {%script_output_defaults, timeout => 123},
        [title => 'FOO', timeout => 123] => {%script_output_defaults, timeout => 123},
        [123] => {%script_output_defaults, timeout => 123},
        [fail_message => 'FOO'] => {%script_output_defaults},

    );
    while (@exp_args_list) {
        my $args = shift @exp_args_list;
        my $exp = shift @exp_args_list;
        validate_script_output('script', qr//, @$args);
        is_deeply $arguments, $exp, 'Arguments passed to script_output' or always_explain $arguments;
    }
};

subtest save_tmp_file => sub {
    my $expected = '<profile>Test</profile>';
    my $filename = save_tmp_file('autoyast/autoinst.xml', $expected);
    my $xml = path($filename);
    is $xml->slurp, $expected, 'Expected file contents written';
    $xml->remove;
};

subtest 'wait_still_screen & assert_still_screen' => sub {
    $fake_similarity = 999;
    $fake_timeout = 0;
    $mock_bmwqemu->noop('log_call');
    ok wait_still_screen, 'default arguments';
    ok wait_still_screen(3), 'still time specified';
    ok wait_still_screen(2, 4), 'still time and timeout';
    ok wait_still_screen(stilltime => 2, no_wait => 1), 'no_wait option can be specified';
    ok wait_still_screen(stilltime => 2, timeout => 5, no_wait => 1, similarity_level => 30), 'Add similarity_level & timeout';
    my $ret;
    stderr_like { wait_still_screen(timeout => 4, no_wait => 1) } qr/[warn].*wait_still_screen.*timeout.*below stilltime/, 'log';
    ok !$ret, 'two named args, with timeout below stilltime - which will always return false';
    ok wait_still_screen(1, 2, timeout => 3), 'named over positional';
    ok assert_still_screen, 'default arguments to assert_still_screen';
    my $testapi = Test::MockModule->new('testapi');
    $testapi->redefine(wait_still_screen => sub { die "wait_still_screen(@_)" });
    throws_ok { assert_still_screen similarity_level => 9999; } qr/wait_still_screen\(similarity_level 9999\)/,
      'assert_still_screen forwards arguments to wait_still_screen';
    $fake_timeout = 1;
    ok !wait_still_screen, 'falsy return value on timeout';

    $testapi->redefine(wait_still_screen => 0);
    throws_ok { assert_still_screen; } qr/assert_still_screen failed to detect a still screen/,
      'expeected error message for no still screen';
};

subtest 'test console::console argument settings' => sub {
    # test console's methods manually since promoting the commands is mocked in this test
    my $console = consoles::console->new('dummy-console', {tty => 3});
    is $console->{args}->{tty}, 3;
    $console->set_tty(42);
    is $console->{args}->{tty}, 42;
    $console->set_args(tty => 43, foo => 'bar');
    is $console->{args}->{tty}, 43;
    is $console->{args}->{foo}, 'bar';
};

subtest 'test console::console::screen throws if not implemented' => sub {
    throws_ok { consoles::console->new('dummy-console', {tty => 3})->screen } qr/needs to be implemented/, 'expected error message';
};

subtest 'check_assert_shutdown' => sub {
    # Test cases, when shutdown is finished before timeout is hit
    $mod->redefine(read_json => {ret => 1});
    ok check_shutdown, 'check_shutdown should return "true" if shutdown finished before timeout is hit';
    is assert_shutdown, undef, 'assert_shutdown should return "undef" if shutdown finished before timeout is hit';
    $mod->redefine(read_json => {ret => -1});
    ok check_shutdown, 'check_shutdown should return "true" if backend does not implement is_shutdown';
    is assert_shutdown, undef, 'assert_shutdown should return "undef" if backend does not implement is_shutdown';
    # Test cases, when shutdown is not finished if timeout is hit
    $mod->redefine(read_json => {ret => 0});
    is check_shutdown, 0, 'check_shutdown should return "false" if timeout is hit';
    throws_ok { assert_shutdown } qr/Machine didn't shut down!/, 'assert_shutdown should throw exception if timeout is hit';
    $mod->redefine(read_json => \&fake_read_json);
};

subtest 'compat_args' => sub {
    my %def_args = (a => 'X', b => 123, c => undef);
    is_deeply +{testapi::compat_args(\%def_args, [], a => 'X', b => 123)}, \%def_args, 'Check defaults 1';
    is_deeply +{testapi::compat_args(\%def_args, [], a => 'X')}, \%def_args, 'Check defaults 2';
    is_deeply +{testapi::compat_args(\%def_args, [])}, \%def_args, 'Check defaults 3';

    is_deeply +{testapi::compat_args(\%def_args, ['a'], a => 'X', b => 123)}, \%def_args, 'Check named parameter 1';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b'], a => 'X')}, \%def_args, 'Check named parameter 2';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b', 'c'])}, \%def_args, 'Check named parameter 3';

    is_deeply +{testapi::compat_args(\%def_args, [], a => 'Y', b => 666, c => 23)}, {a => 'Y', b => 666, c => 23}, 'Check named parameter 4';
    is_deeply +{testapi::compat_args(\%def_args, [], a => 'Y', b => 666)}, {a => 'Y', b => 666, c => $def_args{c}}, 'Check named parameter 5';
    is_deeply +{testapi::compat_args(\%def_args, [], a => 'Y')}, {a => 'Y', b => $def_args{b}, c => $def_args{c}}, 'Check named parameter 6';

    is_deeply +{testapi::compat_args(\%def_args, ['a'], 'Y', b => 666, c => 23)}, {a => 'Y', b => 666, c => 23}, 'Check mixed parameter 1';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b'], 'Y', 666, c => 23)}, {a => 'Y', b => 666, c => 23}, 'Check mixed parameter 2';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b', 'c'], 'Y', 666, 23)}, {a => 'Y', b => 666, c => 23}, 'Check mixed parameter 3';

    is_deeply +{testapi::compat_args(\%def_args, ['a'], 'Y', c => 23, b => 666)}, {a => 'Y', b => 666, c => 23}, 'Check mixed parameter 4';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b'], 'Y', undef, c => 23)}, {a => 'Y', b => $def_args{b}, c => 23}, 'Check mixed parameter 5';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b'], 'Y', undef, b => 23)}, {a => 'Y', b => 23, c => $def_args{c}}, 'Check mixed parameter 6';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b', 'c'], undef, 666, 23)}, {a => $def_args{a}, b => 666, c => 23}, 'Check mixed parameter 7';
    is_deeply +{testapi::compat_args(\%def_args, ['a', 'b', 'c'], undef, undef, 23)}, {a => $def_args{a}, b => $def_args{b}, c => 23}, 'Check mixed parameter 8';
    is_deeply +{testapi::compat_args(\%def_args, ['c', 'b', 'a'], undef, undef, 23)}, {a => 23, b => $def_args{b}, c => $def_args{c}}, 'Check mixed parameter 9';
    is_deeply +{testapi::compat_args(\%def_args, ['c', 'b', 'a'], 666, undef, 23)}, {a => 23, b => $def_args{b}, c => 666}, 'Check mixed parameter 10';

    is_deeply +{testapi::compat_args(\%def_args, ['a'], 'Y', c => undef, b => 666)}, {a => 'Y', b => 666, c => $def_args{c}}, 'Undef in parameter 1';
    is_deeply +{testapi::compat_args(\%def_args, ['a'], 'Y', c => undef, b => undef)}, {a => 'Y', b => $def_args{b}, c => $def_args{c}}, 'Undef in parameter 2';
    is_deeply +{testapi::compat_args(\%def_args, ['a'], undef, c => undef, b => undef)}, {a => $def_args{a}, b => $def_args{b}, c => $def_args{c}}, 'Undef in parameter 3';

    is_deeply +{testapi::compat_args(\%def_args, [], a => 'Y', b => 666, k => 5)}, {a => 'Y', b => 666, c => $def_args{c}, k => 5}, 'Additional parameter 1';
    is_deeply +{testapi::compat_args(\%def_args, [], k => 5)}, {a => $def_args{a}, b => $def_args{b}, c => $def_args{c}, k => 5}, 'Additional parameter 2';
    is_deeply +{testapi::compat_args(\%def_args, ['c'], k => 5)}, {a => $def_args{a}, b => $def_args{b}, c => $def_args{c}, k => 5}, 'Additional parameter - one fixed parameter';
    is_deeply +{testapi::compat_args(\%def_args, ['c'], 666, k => 5)}, {a => $def_args{a}, b => $def_args{b}, c => 666, k => 5}, 'Additional parameter 3';

    like warning { testapi::compat_args(\%def_args, [], a => 'Z', 'outch') }->[0], qr/^Odd number of arguments/, 'Warned on Odd number 1';
    like warning { testapi::compat_args(\%def_args, [], 'outch') }->[0], qr/^Odd number of arguments/, 'Warned on Odd number 2';

    is_deeply +{testapi::compat_args(\%def_args, ['a'], '^[invalid regex string')}, {%def_args, a => '^[invalid regex string'}, 'Check invalid regex string';
};

subtest 'check quiet option on script runs' => sub {
    $bmwqemu::vars{_QUIET_SCRIPT_CALLS} = 1;
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->redefine(script_output => 'output');
    $mock_testapi->redefine(wait_serial => sub ($regex, %args) {
            is $args{quiet}, 1, 'Check default quiet argument';
            return fake_wait_serial_result($regex, 0, 'foo');
    });
    is script_output('echo foo', 30), 'foo', 'script_output with _QUIET_SCRIPT_CALLS=1 expects command output';
    is script_run('true'), '0', 'script_run with _QUIET_SCRIPT_CALLS=1';
    is assert_script_run('true'), undef, 'assert_script_run with _QUIET_SCRIPT_CALLS=1';
    ok !validate_script_output('script', sub { m/output/ }), 'validate_script_output with _QUIET_SCRIPT_CALLS=1';

    $mock_testapi->redefine(wait_serial => sub ($regex, %args) {
            my $reg_str = ref $regex eq 'Regexp' ? "$regex" : $regex;
            my $is_final = $args{capture_name} && $args{capture_name} eq 'Exit code' && $reg_str =~ /\\d\+/;
            is $args{quiet}, ($is_final ? 0 : 1), 'Check default quiet argument';
            return fake_wait_serial_result($regex, 0, 'foo');
    });
    is script_output('echo foo', quiet => 0), 'foo', 'script_output with _QUIET_SCRIPT_CALLS=1 and quiet=>0';
    is script_run('true', quiet => 0), '0', 'script_run with _QUIET_SCRIPT_CALLS=1 and quiet=>0';
    is assert_script_run('true', quiet => 0), undef, 'assert_script_run with _QUIET_SCRIPT_CALLS=1 and quiet=>0';
    ok !validate_script_output('script', sub { m/output/ }, quiet => 0), 'validate_script_output with _QUIET_SCRIPT_CALLS=1 and quiet=>0';
    delete $bmwqemu::vars{_QUIET_SCRIPT_CALLS};
    $mock_testapi->unmock('wait_serial');
};

subtest 'host_ip, autoinst_url' => sub {
    $bmwqemu::vars{QEMUPORT} = 0;
    $bmwqemu::vars{JOBTOKEN} = '';
    $bmwqemu::vars{WORKER_HOSTNAME} = 'my_worker_host';
    is autoinst_url('foo'), 'http://my_worker_host:1/foo', 'autoinst_url returns reasonable URL based on WORKER_HOSTNAME';
    is testapi::host_ip, 'my_worker_host', 'host_ip has sane default';
    $bmwqemu::vars{BACKEND} = 'qemu';
    is autoinst_url('foo'), 'http://10.0.2.2:1/foo', 'autoinst_url returns static IP for qemu';
    is testapi::host_ip, '10.0.2.2', 'host_ip has sane default for qemu';
    $bmwqemu::vars{QEMU_HOST_IP} = '192.168.42.1';
    is autoinst_url('foo'), 'http://192.168.42.1:1/foo', 'autoinst_url returns configured static IP';
    $bmwqemu::vars{AUTOINST_URL_HOSTNAME} = 'localhost';
    is autoinst_url('foo'), 'http://localhost:1/foo', 'we can configure the hostname that autoinst_url returns';
    is autoinst_url('foo', {bar => 'baz', abc => 123}), 'http://localhost:1/foo?abc=123&bar=baz', 'autoinst_url formats query string correctly';
};

subtest 'data_url' => sub {
    like data_url('foo'), qr{localhost.*data/foo}, 'data_url returns local data reference by default';
    $bmwqemu::vars{ASSET_3} = 'foo.xml';
    like data_url('ASSET_3'), qr{other/foo.xml}, 'data_url returns local data reference by default';
};

subtest '_calculate_clickpoint' => sub {
    my %fake_needle = (
        area => [{x => 10, y => 10, w => 20, h => 30}],
    );
    my %fake_needle_area = (x => 100, y => 100, w => 50, h => 40);
    my %fake_click_point = (xpos => 20, ypos => 10);

    # A needle without click point.
    my %simple_needle = (
        area => [{x => 10, y => 10, w => 20, h => 30}],
    );
    my ($x, $y) = testapi::_calculate_clickpoint(\%simple_needle);
    is $x, 20, 'clickpoint x from needle';
    is $y, 25, 'clickpoint y from needle';

    # A needle with an explicit click point.
    my %explicit_clickpoint_needle = (
        area => [{x => 10, y => 10, w => 20, h => 30, click_point => {xpos => 2, ypos => 3}}],
    );
    ($x, $y) = testapi::_calculate_clickpoint(\%explicit_clickpoint_needle);
    is $x, 12, 'clickpoint x from area';
    is $y, 13, 'clickpoint y from area';

    # A needle with a centered click point.
    my %centered_clickpoint_needle = (
        area => [{x => 10, y => 10, w => 20, h => 30, click_point => 'center'}],
    );
    ($x, $y) = testapi::_calculate_clickpoint(\%centered_clickpoint_needle);
    is $x, 20, 'clickpoint x from area';
    is $y, 25, 'clickpoint y from area';

    # A needle with many areas and an explicit click point.
    my %full_clickpoint_needle = (
        area => [
            {x => 10, y => 10, w => 20, h => 30, click_point => {id => 'nr1', xpos => 2, ypos => 3}},
            {x => 30, y => 40, w => 20, h => 30, click_point => {id => 'nr2', xpos => 2, ypos => 3}},
            {x => 50, y => 80, w => 20, h => 30, click_point => {id => 'nr3', xpos => 2, ypos => 3}},
        ],
    );
    ($x, $y) = testapi::_calculate_clickpoint(\%full_clickpoint_needle, 'nr2');
    is $x, 32, 'clickpoint x from area nr2';
    is $y, 43, 'clickpoint y from area nr2';
};

subtest 'mouse_drag' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    my @area = ({x => 100, y => 100, w => 20, h => 20, click_point => {xpos => 2, ypos => 3}});
    $mock_testapi->redefine(assert_screen => {area => \@area});

    my ($startx, $starty) = (0, 0);
    my ($endx, $endy) = (200, 200);
    my $button = 'left';
    $cmds = [];
    # Startpoint from a needle. Endpoint coordinates.
    mouse_drag(startpoint => 'foo', endx => $endx, endy => $endy, button => $button, timeout => 30);
    is_deeply $cmds, [
        {
            cmd => 'backend_mouse_set',
            x => 102,
            y => 103
        },
        {
            bstate => 1,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            cmd => 'backend_mouse_set',
            x => 200,
            y => 200
        },
        {
            bstate => 0,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
    ], 'mouse drag (startpoint defined by a needle)' or always_explain $cmds;

    # Startpoint from coordinates, endpoint from a needle.
    $cmds = [];
    mouse_drag(endpoint => 'foo', startx => $startx, starty => $starty, button => $button, timeout => 30);
    is_deeply $cmds, [
        {
            cmd => 'backend_mouse_set',
            x => 0,
            y => 0
        },
        {
            bstate => 1,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            cmd => 'backend_mouse_set',
            x => 102,
            y => 103
        },
        {
            bstate => 0,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
    ], 'mouse drag (endpoint defined by a needle)' or always_explain $cmds;

    # Using coordinates only.
    $cmds = [];
    mouse_drag(endx => $endx, endy => $endy, startx => $startx, starty => $starty, button => $button, timeout => 30);
    is_deeply $cmds, [
        {
            cmd => 'backend_mouse_set',
            x => 0,
            y => 0
        },
        {
            bstate => 1,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            cmd => 'backend_mouse_set',
            x => 200,
            y => 200
        },
        {
            bstate => 0,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
    ], 'mouse drag (start and endpoints defined by coordinates)' or always_explain $cmds;

    # Both needle and coordinates provided for startpoint (coordinates should win).
    $cmds = [];
    mouse_drag(startpoint => 'foo', endx => $endx, endy => $endy, startx => $startx, starty => $starty, button => $button, timeout => 30);
    is_deeply $cmds, [
        {
            cmd => 'backend_mouse_set',
            x => 0,
            y => 0
        },
        {
            bstate => 1,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
        {
            cmd => 'backend_mouse_set',
            x => 200,
            y => 200
        },
        {
            bstate => 0,
            button => 'left',
            cmd => 'backend_mouse_button'
        },
    ], 'mouse drag (redundant definition by a needle)' or always_explain $cmds;
    throws_ok { mouse_drag(endx => $endx, endy => $endy) } qr/starting.*point.*not.*provided/, 'faile for no start';
    throws_ok { mouse_drag(startx => $endx, starty => $endy) } qr/ending.*point.*not.*provided/, 'faile for no end';
};

subtest 'show_curl_progress_meter' => sub {
    $testapi::serialdev = 'ttyS0';
    $bmwqemu::vars{UPLOAD_METER} = 1;
    is testapi::show_curl_progress_meter(), '-o /dev/ttyS0 ', 'show_curl_progress_meter returns curl output parameter pointing to /dev/ttyS0';
    $bmwqemu::vars{UPLOAD_METER} = 0;
    is testapi::show_curl_progress_meter(), '', 'show_curl_progress_meter returns "0" when UPLOAD_METER is not set';
};

subtest 'get_wait_still_screen_on_here_doc_input' => sub {
    is testapi::backend_get_wait_still_screen_on_here_doc_input != 42, 1, 'Sanity check, that wait_still_screen_on_here_doc_input returns not 42!';
    testapi::set_var(_WAIT_STILL_SCREEN_ON_HERE_DOC_INPUT => 42);
    is testapi::backend_get_wait_still_screen_on_here_doc_input, 42, 'The variable `_WAIT_STILL_SCREEN_ON_HERE_DOC_INPUT` has precedence over backend value!';
};

subtest init => sub {
    testapi::init;
    is $testapi::serialdev, 'ttyS0', 'init sets default serial device';
    set_var('OFW', 1);
    testapi::init;
    is $testapi::serialdev, 'hvc0', 'init sets serial device for OFW/PPC';
    set_var('OFW', 0);
    set_var('ARCH', 's390x');
    set_var('BACKEND', 'qemu');
    testapi::init;
    is $testapi::serialdev, 'ttysclp0', 'init sets serial device for s390x on QEMU backend';
    set_var('ARCH', '');
    set_var('BACKEND', '');
    set_var('SERIALDEV', 'foo');
    testapi::init;
    is $testapi::serialdev, 'foo', 'custom serial device can be set';
};

lives_ok { force_soft_failure('boo#42') } 'can call force_soft_failure';

subtest 'get_var' => sub {
    throws_ok { get_required_var 'NOT HERE' } qr/Could not retrieve required variable NOT HERE/, 'get_required_var dies with expected message';
};

subtest 'set_var' => sub {
    $cmds = [];
    lives_ok { set_var('FOO', 'BAR', reload_needles => 1) } 'can call set_var with reload_needles';
    is_deeply $cmds, [{cmd => 'backend_reload_needles'}], 'reload_needles called' or always_explain $cmds;
};

subtest 'get_var_array and check_var_array' => sub {
    set_var('MY_ARRAY', '1,2,FOO');
    ok check_var_array('MY_ARRAY', 'FOO'), 'can check for value in array';
    ok !check_var_array('MY_ARRAY', '4'), 'not present entry returns false';
};

throws_ok { x11_start_program 'true' } qr/implement x11_start_program/, 'x11_start_program needs specific implementation';

subtest 'send_key_until_needlematch' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');

    $mock_testapi->redefine(wait_screen_change => sub : prototype(&@) {
            my ($callback, $timeout) = @_;
            $callback->() if $callback;
    });
    $mock_testapi->redefine(_handle_found_needle => sub { return $_[0] });
    $mock_testapi->redefine(assert_screen => sub { die 'assert_screen reached' });

    my $mock_tinycv = Test::MockModule->new('tinycv');
    $mock_tinycv->redefine(from_ppm => sub : prototype($) { return bless {} => __PACKAGE__ });

    # Check immediate needle match
    $fake_needle_found = 1;
    $cmds = [];
    send_key_until_needlematch('tag', 'esc');
    is scalar @$cmds, 1, 'needle matches immediately, no key sent' or always_explain $cmds;
    is $cmds->[-1]->{cmd}, 'check_screen';
    is $cmds->[-1]->{timeout}, 0;

    # Needle never matches
    $mock_testapi->unmock('send_key');
    $fake_needle_found = $fake_needle_found_after_pause = 0;
    $cmds = [];
    throws_ok { send_key_until_needlematch('tag', 'esc', 3) } qr/assert_screen reached/, 'no candidate needle matched tags';

    my $count_send_key = 0;
    # Skip the first check_screen
    shift @$cmds;
    for my $cmd (@$cmds) {
        is $cmd->{timeout}, 1, 'timeout for other check_screen is nonzero' if $cmd->{cmd} eq 'check_screen';
        $count_send_key++ if $cmd->{cmd} eq 'backend_send_key';
    }
    is $count_send_key, 3, 'tried to send_key three times' or always_explain $cmds;
    $cmds = [];

    $fake_needle_found = 1;
};

subtest 'mouse click' => sub {
    $cmds = [];
    mouse_click();
    is $cmds->[0]{button}, 'left', 'mouse_click called with default button' or always_explain $cmds;
    $cmds = [];
    mouse_dclick();
    is $cmds->[0]{button}, 'left', 'mouse_dclick called with default button' or always_explain $cmds;
    $cmds = [];
    mouse_tclick();
    is $cmds->[0]{button}, 'left', 'mouse_tclick called with default button' or always_explain $cmds;
};

$bmwqemu::vars{CASEDIR} = 'foo';
is get_test_data('foo'), undef, 'get_test_data can be called';
$bmwqemu::vars{CASEDIR} = 't';
like get_test_data('console.ref.json'), qr/area/, 'get_test_data can be called';
$fake_exit = 0;
lives_ok { become_root } 'become_root can be called';
lives_ok { become_user('geeko') } 'become_user can be called';
lives_ok { hold_key('ret') } 'hold_key can be called';
lives_ok { release_key('ret') } 'release_key can be called';
lives_ok { reset_consoles } 'reset_consoles can be called';

subtest 'assert/check recorded sound' => sub {
    $cmds = [];
    lives_ok { start_audiocapture } 'start_audiocapture can be called';
    like $cmds->[0]->{filename}, qr/captured\.wav/, 'audiocapture started with expected args' or always_explain $cmds;
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->noop('_snd2png');
    $mock_basetest->noop('verify_sound_image');
    ok assert_recorded_sound('foo'), 'assert_recorded_sound can be called';
    dies_ok { check_record_sound('foo') } 'second evaluation of the same recording is rejected';
    lives_ok { start_audiocapture } 'start_audiocapture can be called for a second recording';
    ok check_recorded_sound('foo'), 'check_recorded_sound can be called';
};

lives_ok { power('on') } 'power can be called';
lives_ok { save_memory_dump } 'save_memory_dump can be called';
lives_ok { save_storage } 'save_storage can be called';
lives_ok { freeze_vm } 'freeze_vm can be called';
lives_ok { resume_vm } 'resume_vm can be called';

subtest 'upload_asset and parse_junit_log' => sub {
    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->noop('assert_script_run');
    ok upload_asset('foo'), 'upload_asset can be called';
    ok upload_asset('foo', nocheck => 1), 'upload_asset can be called with nocheck';
    $bmwqemu::vars{OFFLINE_SUT} = '1';
    is upload_asset('foo'), undef, 'upload_asset can be called offline (but does nothing)';
    delete $bmwqemu::vars{OFFLINE_SUT};
    $mock_testapi->redefine(upload_logs => sub { die 'foo' });
    throws_ok { parse_junit_log('foo') } qr/foo/, 'parse_junit_log calls upload_logs';
};

subtest 'ensure_installed test' => sub {
    throws_ok { ensure_installed } qr/implement.*for your distri/, 'ensure_installed can be called';

    my $mock_testapi = Test::MockModule->new('testapi');
    $mock_testapi->noop('x11_start_program', 'wait_still_screen');
    $bmwqemu::vars{DISTRI} = 'fedora';
    ensure_installed(['openQA', 'os-autoinst-devel']);
    $bmwqemu::vars{DISTRI} = 'debian';
    ensure_installed(['openQA', 'os-autoinst-devel']);
};

subtest 'retrieve and change various global variables' => sub {
    my $new = 'new value';
    for my $func (qw(username realname password serialdev)) {
        ok my $getter = testapi->can("get_$func"), "get_$func exists" or next;
        ok my $setter = testapi->can("set_$func"), "set_$func exists" or next;
        $setter->($new);
        is $getter->(), $new, "get/set $func works";
    }
};

subtest 'wait_serial record_command' => sub {
    my $mock_test = Test::MockModule->new('basetest');
    my $recorded_cmd;
    $mock_test->redefine(record_serialresult => sub ($self, $ref, $res, $string, %args) {
            $recorded_cmd = $args{command};
    });
    wait_serial('regex', record_command => 'my_command');
    is $recorded_cmd, 'my_command', 'command passed to record_serialresult';
};

subtest stash => sub {
    my @diag;
    $mock_bmwqemu->redefine(diag => sub ($msg) { push @diag, $msg });
    my $hash = bless {key => 23}, 'Some::Class';
    stash somename => $hash;
    my $stored = stash 'somename';
    is $stored->{key}, 23, 'retrieving values via stash() works';

    @diag = ();
    debug_stash;
    is $diag[0], <<~'EOM', 'debug_stash() works';
    testapi stash:
    ---
    somename: !perl/hash:Some::Class
      key: 23
    EOM

    delete_stash 'somename';
    $stored = stash 'somename';
    is $stored, undef, 'delete_stash() values works';
};

done_testing;

END {
    unlink 'vars.json';
}
