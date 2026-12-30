#!/usr/bin/perl ## no critic (Modules::ProhibitExcessMainComplexity)

use Test::Most;
use Mojo::Base -signatures;

use Mojo::File 'path';
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '5';
use Test::Output qw(stderr_like combined_from output_like combined_like);
use Test::Warnings qw(:report_warnings warning);
use Test::MockModule;
use Test::MockObject;
use File::Basename ();
use File::Path 'rmtree';
use File::Temp qw(tempdir);

use autotest;
use bmwqemu;
use OpenQA::Test::RunArgs;

my $has_lua = eval { require Inline::Lua };

$bmwqemu::vars{CASEDIR} = File::Basename::dirname($0) . '/fake';
$bmwqemu::vars{ENABLE_MODERN_PERL_FEATURES} = 1;

throws_ok { autotest::runalltests } qr/ERROR: no tests loaded/, 'runalltests needs tests loaded first';
like warning {
    throws_ok { autotest::loadtest 'does/not/match' } qr/loadtest.*does not match required pattern/,
    'loadtest catches incorrect test script paths'
  },
  qr/loadtest needs a script below.*is not/,
  'loadtest outputs on stderr';

sub loadtest ($test, $msg = "loadtest($test)") {
    my $filename = $test =~ /\.(p[my]|lua)$/ ? $test : $test . '.pm';
    $test =~ s/\.(p[my]|lua)//;
    stderr_like { autotest::loadtest "tests/$filename" } qr@scheduling $test#?[0-9]* tests/$test|$test already scheduled@, $msg;
}

my @sent;    # array of messages sent with the fake json_send
my @reset_consoles;
my @selected_consoles;
sub fake_send ($target, $msg) { push @sent, $msg }

sub fake_read ($fd, $cmd_token = undef) {
    my $lcmd = $sent[-1];
    my $cmd = $lcmd->{cmd};

    if ($cmd eq 'backend_reset_console') {
        push @reset_consoles, $lcmd;
        return {};
    }
    elsif ($cmd eq 'backend_select_console') {
        push @selected_consoles, $lcmd;
        return {};
    }

    return {};
}

# find the (first) 'tests_done' message from the @sent array and
# return the 'died' and 'completed' values
sub get_tests_done () {
    for my $msg (@sent) {
        if (ref $msg eq 'HASH' && $msg->{cmd} eq 'tests_done') {
            @sent = ();
            return ($msg->{died}, $msg->{completed});
        }
    }
}

my $mock_jsonrpc = Test::MockModule->new('myjsonrpc');
$mock_jsonrpc->redefine(send_json => \&fake_send);
$mock_jsonrpc->redefine(read_json => \&fake_read);
my $mock_bmwqemu = Test::MockModule->new('bmwqemu');
my $vm_stopped = 0;
$mock_bmwqemu->noop('save_json_file');
$mock_bmwqemu->redefine(stop_vm => sub { $vm_stopped = 1 });
# stop `run_all` from calling `Devel::Cover::report()` and quitting at the end
# note: We are not calling `run_all` from a sub process here so the extra coverage collection must *not* run.

subtest 'load_test && run_all' => sub {
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    my ($died, $completed);
    like warning {
        stderr_like { autotest::run_all } qr/Sending tests_done/, 'tests_done sent';
    }, qr/ERROR: no tests loaded/, 'run_all outputs status on stderr';

    ($died, $completed) = get_tests_done;
    is $died, 1, 'run_all with no tests should catch runalltests dying';
    is $completed, 0, 'run_all with no tests should not complete';

    loadtest 'start';
    loadtest 'next';
    is keys %autotest::tests, 2, 'two tests have been scheduled';
    loadtest 'start', 'rescheduling same step later';
    is keys %autotest::tests, 3, 'three steps have been scheduled (one twice)' or always_explain %autotest::tests;
    is $autotest::tests{'tests-start1'}->{name}, 'start#1', 'handle duplicate tests';
    is $autotest::tests{'tests-start1'}->{fullname}, 'tests-start#1', 'duplicate test has correct fullname';
    is $autotest::tests{'tests-start1'}->{$_}, $autotest::tests{'tests-start'}->{$_}, "duplicate tests point to the same $_"
      for qw(script category class);

    like warning {
        stderr_like { autotest::run_all } qr/Sending tests_done/, 'tests_done sent';
    }, qr/isotovideo.*not initialized/, 'autotest methods need a valid isotovideo socket';

    @sent = ();
    $autotest::isotovideo = 1;
    stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'start+next+start should not die';
    is $completed, 1, 'start+next+start should complete';
};

# Test loading snapshots with always_rollback flag. Have to put it here, before loading
# runargs test module, as it fails.
my ($reverts_done, $snapshots_made) = (0, 0);
sub snapshot_subtest ($name, $sub) { subtest $name, $sub; $reverts_done = $snapshots_made = 0; @sent = () }

sub retry_subtest ($mock_autotest, $name, $tests, $sub) {
    snapshot_subtest $name, sub {
        local %autotest::tests = ();
        local @autotest::testorder = ();
        local %autotest::scheduled_basenames = ();
        local $autotest::last_milestone = undef;
        local $autotest::last_milestone_active_consoles = [];
        local $autotest::activated_consoles = [];
        local $autotest::last_milestone_console = undef;

        loadtest $_ for @$tests;

        $mock_autotest->redefine(query_isotovideo => sub ($command, $arguments) {
                return 1 if $command eq 'backend_can_handle' && $arguments->{function} eq 'snapshots';
                return {snapshot_done => 1} if $command eq 'backend_make_snapshot';
                return {};
        });

        $sub->(@autotest::testorder);
    };
}

subtest 'test always_rollback flag' => sub {
    my $mock_basetest = Test::MockModule->new('basetest');
    $mock_basetest->noop('_result_add_screenshot');
    $mock_basetest->redefine(test_flags => {milestone => 1});
    $mock_basetest->noop('record_resultfile');
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    # uncoverable statement count:2
    $mock_autotest->redefine(load_snapshot => sub { $reverts_done++ });
    $mock_autotest->redefine(make_snapshot => sub { $snapshots_made++ });
    $mock_autotest->redefine(query_isotovideo => 0);
    my ($died, $completed);
    snapshot_subtest 'no rollback is triggered when flag is not explicitly set to true' => sub {
        stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'start+next+start should not die when always_rollback flag is set';
        is $completed, 1, 'start+next+start should complete when always_rollback flag is set';
        is $reverts_done, 0, 'no snapshots loaded when flag is not explicitly set to true';
        is $snapshots_made, 0, 'no snapshots made if snapshots are not supported';
    };
    snapshot_subtest 'no rollback is triggered if snapshots are not supported' => sub {
        $mock_basetest->redefine(test_flags => {always_rollback => 1, milestone => 1});
        $mock_autotest->redefine(query_isotovideo => 0);
        local $bmwqemu::vars{FAIL_ON_ALWAYS_ROLLBACK_NOT_SUPPORTED} = 0;
        stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'start+next+start should not die when always_rollback flag is set';
        is $completed, 1, 'start+next+start should complete when always_rollback flag is set';
        is $reverts_done, 0, 'no snapshots loaded if snapshots are not supported';
        is $snapshots_made, 0, 'no snapshots made if snapshots are not supported';
    };
    snapshot_subtest 'snapshot loading triggered even when tests successful' => sub {
        $mock_basetest->redefine(test_flags => {always_rollback => 1});
        $mock_autotest->redefine(query_isotovideo => 1);
        stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'start+next+start should not die when always_rollback flag is set';
        is $completed, 1, 'start+next+start should complete when always_rollback flag is set';
        is $reverts_done, 0, 'no snapshots loaded if not test with milestone flag';
        is $snapshots_made, 0, 'no snapshots made if snapshots are not supported';
    };
    snapshot_subtest 'snapshot loading with milestone flag' => sub {
        $mock_basetest->redefine(test_flags => {always_rollback => 1, milestone => 1});
        stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'start+next+start should not die when always_rollback flag is set';
        is $completed, 1, 'start+next+start should complete when always_rollback flag is set';
        is $reverts_done, 1, 'snapshots are loaded even when tests succeed';
        is $snapshots_made, 2, 'milestone snapshots are made for all except the last';
    };
    snapshot_subtest 'snapshot loading with milestone flag and fatal test' => sub {
        $mock_basetest->redefine(test_flags => {milestone => 1, fatal => 1});
        stderr_like { autotest::run_all } qr/finished/, 'run_all outputs status on stderr';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'start+next+start should not die as fatal milestones';
        is $completed, 1, 'start+next+start should complete as fatal milestones';
        is $reverts_done, 0, 'no rollbacks done';
        is $snapshots_made, 0, 'no snapshots made as no test needed them';
    };
    snapshot_subtest 'stopping overall test execution early due to fatal test failure' => sub {
        $mock_basetest->redefine(runtest => sub { die "test died\n" });
        $vm_stopped = 0;
        $bmwqemu::vars{DUMP_MEMORY_ON_FAIL} = 1;
        stderr_like { autotest::run_all } qr/.*stopping overall test execution after a fatal test failure.*/, 'reason logged';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'tests still not considered died if only a test module failed';
        is $completed, 0, 'tests not considered completed';
        is $reverts_done, 0, 'no rollbacks done';
        is $snapshots_made, 0, 'no snapshots made';
        ok $vm_stopped, 'VM has been stopped';
    };
    snapshot_subtest 'stopping overall test execution early due to snapshotting not available' => sub {
        $mock_basetest->redefine(test_flags => {milestone => 1});
        $mock_autotest->redefine(query_isotovideo => 0);
        stderr_like { autotest::run_all } qr/.*stopping overall test execution because snapshotting is disabled.*/, 'reason logged';
    };
    snapshot_subtest 'stopping overall test execution early due to TESTDEBUG' => sub {
        $bmwqemu::vars{TESTDEBUG} = 1;
        stderr_like { autotest::run_all } qr/.*stopping overall test execution because TESTDEBUG has been set.*/, 'reason logged (TESTDEBUG)';
        delete $bmwqemu::vars{TESTDEBUG};
    };
    retry_subtest $mock_autotest, 'always_run flag ensures execution after fatal failure', [qw(fatal start next)], sub ($fatal_test, $normal_test, $cleanup_test) {
        $mock_basetest->redefine(test_flags => sub ($self) {
                return {fatal => 1} if $self == $fatal_test;
                return {always_run => 1} if $self == $cleanup_test;
                return {};
        });
        $mock_basetest->redefine(runtest => sub ($self) {
                die "fatal failure\n" if $self == $fatal_test;
                return 1;
        });

        $vm_stopped = 0;
        my $output = combined_from { autotest::run_all };
        like $output, qr/skipping tests-start#?[0-9]* \(after fatal failure\)/, 'skipped normal test';
        like $output, qr{starting next tests/next\.pm}, 'executed always_run cleanup test';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'tests not considered died';
        is $completed, 0, 'tests did not complete successfully';
        ok $vm_stopped, 'VM was stopped eventually';
        is $reverts_done, 0, 'no snapshots loaded after fatal failure';
        is $snapshots_made, 0, 'no snapshots made after fatal failure';
    };
    snapshot_subtest 'fails by default if snapshots are not supported and always_rollback is requested' => sub {
        $mock_basetest->redefine(test_flags => {always_rollback => 1});
        $mock_autotest->redefine(query_isotovideo => sub { 0 });
        my $w;
        stderr_like { $w = warning { autotest::run_all } } qr/Snapshots are not supported/, 'run_all outputs on stderr';
        like $w, qr/always_rollback requested but snapshots are not supported by the backend/, 'fails with explicit error message';
    };
    retry_subtest $mock_autotest, 'test retry flag', [qw(start next)], sub ($milestone_test, $retry_test) {
        $mock_basetest->redefine(test_flags => sub ($self) {
                return {milestone => 1} if $self == $milestone_test;
                return {retry => 2} if $self == $retry_test;
                return {};
        });

        my $retry_runs = 0;
        $mock_basetest->redefine(runtest => sub ($self) {
                if ($self == $retry_test) {
                    $retry_runs++;
                    die "retryable failure\n" if $retry_runs < 3;
                }
                return 1;
        });

        my $rollbacks = 0;
        $mock_autotest->redefine(load_snapshot => sub { $rollbacks++ });

        stderr_like { autotest::run_all } qr/Retrying next after failure \(attempt 1\/2\)/, 'logged first retry';
        is $retry_runs, 3, 'test run total of 3 times (initial + 2 retries)';
        is $rollbacks, 2, 'two rollbacks triggered';
        ($died, $completed) = get_tests_done;
        is $died, 0, 'tests not considered died';
        is $completed, 1, 'tests completed after successful retry';
    };
    retry_subtest $mock_autotest, 'test retry flag with all attempts failing', [qw(start next)], sub ($milestone_test, $retry_test) {
        $mock_basetest->redefine(test_flags => sub ($self) {
                return {milestone => 1} if $self == $milestone_test;
                return {retry => 1} if $self == $retry_test;
        });

        my $retry_runs = 0;
        $mock_basetest->redefine(runtest => sub ($self) {
                if ($self == $retry_test) {
                    $retry_runs++;
                    die "permanent failure\n";
                }
                return 1;
        });

        my $rollbacks = 0;
        $mock_autotest->redefine(load_snapshot => sub { $rollbacks++ });

        stderr_like { autotest::run_all } qr/Retrying next after failure \(attempt 1\/1\)/, 'logged retry';
        is $retry_runs, 2, 'test run total of 2 times (initial + 1 retry)';
        is $rollbacks, 1, 'one rollback triggered';
        ($died, $completed) = get_tests_done;
        is $completed, 1, 'tests completed (even if one module failed, as it was not fatal)';
    };
    undef $mock_autotest;
    undef $mock_basetest;
};

subtest run_args => sub {
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    my ($died, $completed);
    my $targs = OpenQA::Test::RunArgs->new();
    stderr_like {
        autotest::loadtest('tests/run_args.pm', name => 'alt_name', run_args => $targs)
    }
    qr@scheduling alt_name tests/run_args.pm@;
    stderr_like { autotest::run_all } qr/finished alt_name tests/, 'dynamic scheduled alt_name shows up';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'run_args test should not die';
    is $completed, 1, 'run_args test should complete';

    stderr_like { autotest::loadtest('tests/run_args.pm', name => 'alt_name') } qr@scheduling alt_name tests/run_args.pm@;
    stderr_like { autotest::run_all } qr/Snapshots are not supported/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'run_args test should not die if there is no run_args';
    is $completed, 0, 'run_args test should not complete if there is no run_args';

    throws_ok { autotest::loadtest('tests/run_args.pm', name => 'alt_name', run_args => {foo => 'bar'}) } qr/The run_args must be a sub-class of OpenQA::Test::RunArgs/, 'error message mentions RunArgs';
};

# now let's make the tests fail...but so far none is fatal. We also
# have to mock query_isotovideo so we think snapshots are supported.
# we cause the failure by mocking runtest rather than using a test
# which dies, as runtest does a whole bunch of stuff when the test
# dies that we may not want to run into here
my $enable_snapshots = 1;

subtest 'failing tests' => sub {
    my $mock_basetest = Test::MockModule->new('basetest');
    $mock_basetest->noop('_result_add_screenshot');
    $mock_basetest->redefine(test_flags => {milestone => 1});
    $mock_basetest->noop('record_resultfile');
    $mock_basetest->redefine(runtest => sub { die 'oh noes!' });
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    $mock_autotest->redefine(query_isotovideo => sub ($command, $arguments) {
            $command eq 'backend_can_handle' && $arguments->{function} eq 'snapshots' ? $enable_snapshots : 1;
    });
    my ($died, $completed);
    my $record_resultfile_called;
    $mock_basetest->redefine(record_resultfile => sub { ++$record_resultfile_called });
    stderr_like { autotest::run_all } qr/oh noes/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'non-fatal test failure should not die';
    is $completed, 1, 'non-fatal test failure should complete';
    is $record_resultfile_called, 4, 'record_resultfile was called';

    # now let's add an ignore_failure test
    loadtest 'ignore_failure';
    stderr_like { autotest::run_all } qr/oh noes/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'unimportant test failure should not die';
    is $completed, 1, 'unimportant test failure should complete';

    # unmock runtest, to fail in search_for_expected_serial_failures
    $mock_basetest->unmock('runtest');
    # mock reading of the serial output
    $mock_basetest->redefine(search_for_expected_serial_failures => sub ($self) {
            $self->{fatal_failure} = 1;
            die 'Got serial hard failure';
    });

    $bmwqemu::vars{MAKETESTSNAPSHOTS} = 1;
    stderr_like { autotest::run_all } qr/Snapshots are supported/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'fatal serial failure test should not die';
    is $completed, 0, 'fatal serial failure test should not complete';
    $bmwqemu::vars{MAKETESTSNAPSHOTS} = 0;
    # make the serial failure non-fatal
    $mock_basetest->unmock('search_for_expected_serial_failures');
    $mock_basetest->redefine(search_for_expected_serial_failures => sub ($self) {
            $self->{fatal_failure} = 0;
            die 'Got serial hard failure';
    });

    $autotest::current_test = Test::MockObject->new->set_true('record_resultfile');
    stderr_like { autotest::run_all } qr/Snapshots are supported/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'non-fatal serial failure test should not die';
    is $completed, 1, 'non-fatal serial failure test should complete';

    # disable snapshots and clean last milestone from previous testrun (with had snapshots enabled)
    $enable_snapshots = 0;
    $autotest::last_milestone = undef;

    my $output = combined_from(sub { autotest::run_all });
    like $output, qr/Snapshots are not supported/, 'snapshots actually disabled';
    unlike $output, qr/Loading a VM snapshot/, 'no attempt to load VM snapshot';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'non-fatal serial failure test should not die';
    is $completed, 0, 'non-fatal serial failure test should not complete by default without snapshot support';

    $mock_basetest->redefine(test_flags => {fatal => 0});
    $output = combined_from(sub { autotest::run_all });
    like $output, qr/Snapshots are not supported/, 'snapshots actually disabled';
    unlike $output, qr/Loading a VM snapshot/, 'no attempt to load VM snapshot';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'non-fatal serial failure test should not die';
    is $completed, 1, 'non-fatal serial failure test should complete with {fatal => 0} and not snapshot support';

    # Revert mock for runtest and remove mock for search_for_expected_serial_failures
    $mock_basetest->unmock('search_for_expected_serial_failures');
    $mock_basetest->unmock('test_flags');
    $mock_basetest->redefine(runtest => sub { die "oh noes!\n"; });

    # now let's add a fatal test
    loadtest 'fatal';
    stderr_like { autotest::run_all } qr/oh noes/, 'run_all outputs status on stderr';
    ($died, $completed) = get_tests_done;
    is $died, 0, 'fatal test failure should not die';
    is $completed, 0, 'fatal test failure should not complete';

    loadtest 'fatal', 'rescheduling same step later' for 1 .. 10;
    my @opts = qw(script fullname category class);
    is @{$autotest::tests{'tests-fatal'}}{@opts}, @{$autotest::tests{'tests-fatal' . $_}}{@opts}, "tests-fatal$_ share same options with tests-fatal"
      and is $autotest::tests{'tests-fatal' . $_}->{name}, 'fatal#' . $_
      for 1 .. 10;

};

subtest 'exceptions' => sub {
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    $mock_autotest->redefine(query_isotovideo => sub { {} });
    %autotest::tests = ();
    @autotest::testorder = ();
    %autotest::scheduled_basenames = ();
    my $stepinfo = qr{\[step:tests,exc,1\] tests/exception.pm:\d+ called exception::something -> tests/exception.pm:\d+ called .*throw};
    my $stack = qr{Test died: ON PURPOSE\n.*--- \# stack trace\n.*throw.*called at tests/exception.pm line \d+\n.*exception::something at tests/exception.pm line \d+};
    subtest 'exception' => sub {
        local $ENV{THROW_EXCEPTION} = 1;
        stderr_like { autotest::loadtest('tests/exception.pm', name => 'exc'); autotest::run_all } qr{$stack.*$stepinfo}s, 'OpenQA::Exception::TestapiError produces step info and stack trace';
    };
    subtest 'perl die' => sub {
        $stepinfo = qr{\[step:tests,exc,1\] tests/exception.pm:\d+};

        $stack = qr{Test died: Illegal division by zero.*\n.*--- \# stack trace\n.*tests/exception.pm line \d+}s;
        local $ENV{PERL_DIE} = 1;
        stderr_like { autotest::loadtest('tests/exception.pm', name => 'exc'); autotest::run_all } qr{$stack.*$stepinfo}s, 'perl internal error produces step info and stack trace';
    };
};

subtest 'scheduling rules' => sub {
    %autotest::tests = ();
    @autotest::testorder = ();
    %autotest::scheduled_basenames = ();

    $bmwqemu::vars{EXCLUDE_MODULES} = 'start';
    autotest::loadtest('tests/start.pm');
    is scalar @autotest::testorder, 0, 'exclude by name works';

    $bmwqemu::vars{EXCLUDE_MODULES} = 'tests-next';
    autotest::loadtest('tests/next.pm');
    is scalar @autotest::testorder, 0, 'exclude by fullname works';

    $bmwqemu::vars{EXCLUDE_MODULES} = '';
    $bmwqemu::vars{INCLUDE_MODULES} = 'start';
    loadtest 'start';
    is scalar @autotest::testorder, 1, 'include by name works';
    autotest::loadtest('tests/next.pm');
    is scalar @autotest::testorder, 1, 'include excludes others';

    $bmwqemu::vars{INCLUDE_MODULES} = '';
    $bmwqemu::vars{EXIT_AFTER_MODULE} = 'next';
    loadtest 'next';
    is scalar @autotest::testorder, 2, 'exit_after_module does not exclude itself';
    autotest::loadtest('tests/fatal.pm');
    is scalar @autotest::testorder, 2, 'exit_after_module excludes subsequent modules';

    $bmwqemu::vars{EXIT_AFTER_MODULE} = '';
    @autotest::testorder = ();
};


subtest 'test scheduling test modules at test runtime' => sub {
    my $mock_basetest = Test::MockModule->new('basetest');
    $mock_basetest->noop('_result_add_screenshot');
    $mock_basetest->noop('record_resultfile');

    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    $mock_autotest->redefine(query_isotovideo => sub ($command, $arguments) {
            $command eq 'backend_can_handle' && $arguments->{function} eq 'snapshots' ? $enable_snapshots : 1;
    });
    $autotest::tests_running = 0;
    @autotest::testorder = ();
    %autotest::tests = ();
    %autotest::scheduled_basenames = ();

    my %json_data;
    my $json_filename = bmwqemu::result_dir . '/test_order.json';
    my @testorder = (
        {name => 'scheduler', category => 'tests', flags => {}, script => 'tests/scheduler.pm'},
        {name => 'next', category => 'tests', flags => {}, script => 'tests/next.pm'}
    );

    $mock_bmwqemu->redefine(save_json_file => sub ($data, $filename) { $json_data{$filename} = $data });

    loadtest 'scheduler';
    ok !defined $json_data{$json_filename}, 'loadtest should not create test_order.json before tests started';

    stderr_like { autotest::run_all } qr#scheduling next tests/next\.pm#, 'new test module gets scheduled at runtime';
    is scalar @autotest::testorder, 2, 'loadtest adds new modules at runtime';
    is_deeply $json_data{$json_filename}, \@testorder, 'loadtest updates test_order.json at test runtime';

    $mock_bmwqemu->noop('save_json_file');
};

my $sharedir = '/home/tux/.local/lib/openqa/share';
is autotest::parse_test_path("$sharedir/tests/sle/tests/x11/firefox.pm"), 'x11';
is autotest::parse_test_path("$sharedir/tests/sle/tests/x11/toolkits/motif.pm"), 'x11/toolkits';
is autotest::parse_test_path("$sharedir/factory/other/sysrq.pm"), 'other';

subtest 'load test successfully when CASEDIR is a relative path' => sub {
    path($bmwqemu::vars{CASEDIR}, 'tests/start.pm')->copy_to(path('foo/tests')->make_path->child('start2.pm'));
    local $bmwqemu::vars{CASEDIR} = 'foo';
    loadtest 'start2';
};

my $has_python = eval { require Inline::Python };

subtest python => sub {
    plan skip_all => 'Inline::Python is not available' unless $has_python;

    combined_like {
        lives_ok { autotest::loadtest('tests/pythontest.py') } 'can load test module'
    } qr{Using python version.*scheduling pythontest tests/pythontest}s, 'python pythontest module referenced';

    %autotest::tests = ();
    %autotest::scheduled_basenames = ();

    loadtest 'pythontest.py';
    loadtest 'morepython.py';
    my $p1 = $autotest::tests{'tests-pythontest'};
    my $p2 = $autotest::tests{'tests-morepython'};
    stderr_like { $p1->runtest } qr{This is pythontest.py}, 'Expected output from pythontest.py';
    stderr_like { $p2->runtest } qr{This is morepython.py}, 'Expected output from morepython.py';
    is $bmwqemu::vars{HELP}, 'I am a python script trapped in a perl script!', 'set_var() works';

    stderr_like {
        warning {
            throws_ok { autotest::loadtest 'tests/faulty.py' } qr/py_eval raised an exception/, 'dies on Python exception';
        }
    } qr/Traceback.*No module named.*thismoduleshouldnotexist.*/s, 'Python traceback logged';
};

subtest 'python run_args' => sub {
    plan skip_all => 'Inline::Python is not available' unless $has_python;

    %autotest::tests = ();
    %autotest::scheduled_basenames = ();
    my $targs = OpenQA::Test::RunArgs->new();
    $targs->{data} = 23;

    throws_ok { autotest::loadtest('tests/pythontest_with_runargs.py', run_args => $targs) } qr/run_args is not supported in Python test modules/, 'error message mentions run_args and python';
};

subtest 'python with bad run method' => sub {
    my $mock_basetest = Test::MockModule->new('basetest');
    $mock_basetest->noop('record_resultfile');

    plan skip_all => 'Inline::Python is not available' unless $has_python;

    %autotest::tests = ();
    %autotest::scheduled_basenames = ();
    my $targs = OpenQA::Test::RunArgs->new();
    $targs->{data} = 23;

    my @msg;
    $mock_bmwqemu->mock(diag => sub ($message) { push @msg, $message });
    autotest::loadtest('tests/pythontest_with_bad_run_fn.py');
    is $msg[0], 'scheduling pythontest_with_bad_run_fn tests/pythontest_with_bad_run_fn.py', 'debug message from autotest';
    $mock_bmwqemu->unmock('diag');

    loadtest 'pythontest_with_bad_run_fn.py';
    my $p1 = $autotest::tests{'tests-pythontest_with_bad_run_fn'};

    stderr_like {
        throws_ok { $p1->runtest } qr{test pythontest_with_bad_run_fn died}, 'expected failure on python side';
    } qr{TypeError: run\(\) takes 0 positional arguments but 1 was given}, 'Expected output from pythontest_with_bad_runargs.py';
    is $bmwqemu::vars{PY_SUPPORT_FN_NOT_CALLED}, undef, 'set_var() was never called';
};

subtest 'pausing on failure' => sub {
    my $autotest_mock = Test::MockModule->new('autotest');
    my %isotovideo_rsp = (ignore_failure => 1);
    my @isotovideo_calls;
    $autotest_mock->redefine(query_isotovideo => sub (@args) { push @isotovideo_calls, \@args; \%isotovideo_rsp });
    my $rsp = autotest::pause_on_failure('some reason', 'relevant command');
    is_deeply $rsp, \%isotovideo_rsp, 'response from isotovideo returned';
    is $isotovideo_calls[0]->[0], 'pause_test_execution', 'isotovideo called to pause test execution';
    autotest::pause_on_failure('some reason');
    is scalar @isotovideo_calls, 2, 'isotovideo called again just after failing command because failure was ignored';
    undef $isotovideo_rsp{ignore_failure};
    autotest::pause_on_failure('another reason', 'relevant command');
    is scalar @isotovideo_calls, 3, 'isotovideo called again after a command failed';
    autotest::pause_on_failure('another reason');
    is scalar @isotovideo_calls, 3, 'isotovideo not called after tests died because previous command failure was not ignored';
};

subtest rollback_activated_consoles => sub {
    subtest 'console is not in the last milestone active consoles (it should be reset)' => sub {
        @reset_consoles = @selected_consoles = ();
        $autotest::activated_consoles = ['activated_console'];
        $autotest::last_milestone_active_consoles = ['different_console'];
        $autotest::last_milestone_console = 'last_milestone_console';
        autotest::rollback_activated_consoles();
        is scalar(@$autotest::activated_consoles), 0, 'activated consoles cleared';
        is_deeply \@reset_consoles, [{cmd => 'backend_reset_console', testapi_console => 'activated_console'}], 'activated consoles reset';
        is_deeply \@selected_consoles, [{cmd => 'backend_select_console', testapi_console => 'last_milestone_console'}], 'last milestone console selected';
    };
    subtest 'console is in the last milestone active consoles (it should NOT be reset)' => sub {
        @reset_consoles = @selected_consoles = ();
        $autotest::activated_consoles = ['keep_console'];
        $autotest::last_milestone_active_consoles = ['keep_console'];
        $autotest::last_milestone_console = 'last_milestone_console';
        autotest::rollback_activated_consoles();
        is scalar(@$autotest::activated_consoles), 0, 'activated consoles cleared (second run)';
        is_deeply \@reset_consoles, [], 'no consoles reset because it was in last milestone';
        is_deeply \@selected_consoles, [{cmd => 'backend_select_console', testapi_console => 'last_milestone_console'}], 'last milestone console selected (second run)';
    };
};

subtest find_script => sub {
    my $override_path = 0;
    my $expected_override_path = Cwd::getcwd . '/t/data/assets/other/start.pm';
    $bmwqemu::vars{WHEELS_DIR} = '';    # overwrite WHEELS_DIR and set it empty
    $bmwqemu::vars{ASSETDIR} = 't/data/assets';
    $bmwqemu::vars{CASEDIR} = File::Basename::dirname($0) . '/fake';
    stderr_like {
        $override_path = autotest::find_script('start.pm');
    } qr/Found asset test module for/, 'Using Override Path';
    is $override_path, $expected_override_path, 'find script successful';
    my $code = autotest::_make_test_code_to_eval($override_path, 'start.pm', 'start', \my $is_python);
    like $code, qr{\Q$expected_override_path\E}, 'absolute path embedded in generated module code';
};

subtest 'test module provided as asset in the pool directory' => sub {
    local %autotest::tests = ();
    local @autotest::testorder = ();
    local %autotest::scheduled_basenames = ();
    local $autotest::tests_running = 0;
    local $bmwqemu::vars{ASSETDIR} = path('t/data/assets')->to_abs->to_string;
    require basetest;
    my $pool = tempdir(CLEANUP => 1);
    my $module = 'custom_test_123456789abc.pm';
    path($pool, $module)->spew("use base 'basetest';\nsub run { }\n1;\n");
    local $bmwqemu::vars{CASEDIR} = path($pool, 'os-autoinst-distri-example')->make_path->to_string;
    my $cwd = Cwd::getcwd;
    chdir $pool or die "Unable to change into $pool: $!";
    my $script_path;
    stderr_like { $script_path = autotest::find_script($module) } qr/Found asset test module for/,
      'asset module found in the pool directory';
    is $script_path, path($pool, $module)->to_abs->to_string, 'asset found in the pool directory';
    is_deeply [autotest::parse_test_path($script_path)], ['custom_test_123456789abc', 'other'],
      'asset scheduled with category other';
    is_deeply [autotest::parse_test_path('custom_test_5d9b62fc7364.py')], ['custom_test_5d9b62fc7364', 'other'],
      'python asset scheduled by basename resolves to category other';
    stderr_like { autotest::loadtest($module) } qr{scheduling custom_test_123456789abc $module},
      'asset test module scheduled by basename';
    ok exists $autotest::tests{'other-custom_test_123456789abc'}, 'module registered under category other';
    chdir $cwd or die "Unable to change back to $cwd: $!";
};

subtest make_snapshot => sub {
    my $rsp = 0;
    my $autotest_mock = Test::MockModule->new('autotest');
    my %isotovideo_rsp = (snapshot_done => 1);
    my @isotovideo_calls;
    $autotest_mock->redefine(query_isotovideo => sub (@args) { push @isotovideo_calls, \@args; \%isotovideo_rsp });
    stderr_like {
        $rsp = autotest::make_snapshot('test-snapshot');
    } qr/Creating a VM snapshot test-snapshot/, 'Snapshot Successful';
    is_deeply $rsp, \%isotovideo_rsp, 'response from isotovideo returned';
    $autotest_mock->unmock('query_isotovideo');
};

subtest loadtestdir => sub {
    my $autotest_mock = Test::MockModule->new('autotest');
    $autotest_mock->redefine(loadtest => sub ($script, @args) {
            # skip module containing non-strict code as provoking this kind of error is not helpful in this subtest
            return ($script =~ m/non_strict/) || $autotest_mock->original('loadtest')->($script, @args);
    });
    $bmwqemu::vars{CASEDIR} = 't/data/tests';
    stderr_like { autotest::loadtestdir('tests') } qr/debug.*scheduling/, 'loadtestdir is scheduling successfully (perl)';
    ok exists $autotest::tests{'tests-boot'}, 'boot.pm loaded';
    if ($has_lua) {
        my $w = warning { stderr_like {
                autotest::loadtestdir('luatests');
        } qr/debug.*scheduling/, 'loadtestdir is scheduling successfully (lua)'; };
        like $w, qr{'testfunc37' is not exported by 'testlib'}, 'Warn about requesting not-exported method';
        ok exists $autotest::tests{'luatests-unittest_lua'}, 'unittest_lua.lua loaded';
    }
    if ($has_python) {
        stderr_like {
            autotest::loadtestdir('pythontests');
        } qr/debug.*scheduling/, 'loadtestdir is scheduling successfully (python)';
        ok exists $autotest::tests{'pythontests-pre_boot'}, 'pre_boot.py loaded';
    }
};

subtest croak => sub {
    my $autotest_mock = Test::MockModule->new('autotest');
    my %isotovideo_rsp = (ignore_failure => 0);
    my @isotovideo_calls;
    $autotest_mock->redefine(query_isotovideo => sub (@args) { push @isotovideo_calls, \@args; \%isotovideo_rsp });
    throws_ok { autotest::croak('ls', 'test error from croak') } qr/test error from croak/, 'Croak test error caught';
    $autotest_mock->unmock('query_isotovideo');
};

subtest 'test skipping tests' => sub {
    $bmwqemu::vars{SKIPTO} = 'pythontest.py';
    stderr_like { autotest::runalltests } qr/skipping/, 'Skipping Test Run';
};

subtest 'modules with same filename' => sub {
    local %autotest::tests = ();
    local @autotest::testorder = ();
    local %autotest::scheduled_basenames = ();
    local $bmwqemu::vars{CASEDIR} = "$Bin/data/collision";
    stderr_like { autotest::loadtest('tests/dir1/collision.pm') } qr{scheduling collision tests/dir1/collision\.pm}, 'dir1/collision.pm scheduled';
    throws_ok { autotest::loadtest('tests/dir2/collision.pm') } qr{The test module basename 'collision' is already used by '.*tests/dir1/collision\.pm', but you tried to load it from '.*tests/dir2/collision\.pm'}, 'collision detected';

    ok exists $autotest::tests{'dir1-collision'}, 'dir1/collision scheduled';
    ok !exists $autotest::tests{'dir2-collision'}, 'dir2/collision not scheduled after collision';
};

subtest 'python modules with same filename' => sub {
    plan skip_all => 'Inline::Python is not available' unless $has_python;

    local %autotest::tests = ();
    local @autotest::testorder = ();
    local %autotest::scheduled_basenames = ();
    local $bmwqemu::vars{CASEDIR} = "$Bin/data/collision";
    stderr_like { autotest::loadtest('pythontests/dir1/collision.py') } qr{scheduling collision pythontests/dir1/collision\.py}, 'dir1/collision.py scheduled';
    throws_ok { autotest::loadtest('pythontests/dir2/collision.py') } qr{The test module basename 'collision' is already used by '.*pythontests/dir1/collision\.py', but you tried to load it from '.*pythontests/dir2/collision\.py'}, 'collision detected';

    ok exists $autotest::tests{'dir1-collision'}, 'dir1/collision.py scheduled';
    ok !exists $autotest::tests{'dir2-collision'}, 'dir2/collision.py not scheduled after collision';
};

subtest 'start_process' => sub {
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    my $fh = path(\'fake-file')->open('<');
    $autotest::isotovideo = $fh;
    # Test the start_process subroutine
    my ($process, $child) = autotest::start_process();

    isa_ok $process, 'HASH', 'start_process returns a HASH reference';
    isa_ok $child, 'GLOB', '$child is a GLOB reference';

    ok $child->autoflush, 'autoflush was called on child handle';
    ok $fh->autoflush, 'autoflush was called on isotovideo handle';
    $fh = path(\'fake-file')->open('<');
    $autotest::isotovideo = $fh;
    stderr_like { $process->{code}->(); } qr/Snapshots are not supported/, 'run_all outputs status on stderr';
};

subtest 'lua_use' => sub {
    my $mock_autotest = Test::MockModule->new('autotest', no_auto => 1);
    $mock_autotest->noop('_terminate');
    my $lua_vars = {};
    $mock_autotest->mock('lua_set' => sub ($k, $v) { $lua_vars->{$k} = $v; });
    autotest::_lua_use('testapi');
    is $lua_vars->{realname}, 'Bernhard M. Wiedemann', 'Check importing strings';
    is ref($lua_vars->{assert_script_run}), 'CODE', 'Check importing functions';

    autotest::_lua_use('testlib');
    is $lua_vars->{testfunc1}(), 42, 'Exported function is imported';
    is $lua_vars->{testfunc2}, undef;
    autotest::_lua_use('testlib', ['testfunc2']);
    is $lua_vars->{testfunc2}(), 43, 'Explicit imports of non-exported functions';
    is_deeply $lua_vars->{testarray}, [1, 2, 3], 'Import Array';
    is_deeply $lua_vars->{testhash}, {foo => 'bar'}, 'Import Hash';

    throws_ok { autotest::_lua_use('nonexistent_perl_module_xyz') } qr/Could not load 'nonexistent_perl_module_xyz'/, 'throws error if module cannot be loaded';
};

subtest 'lua_runtest' => sub {
    plan skip_all => 'Inline::Lua is not available' unless $has_lua;

    my $luatest = $autotest::tests{'luatests-unittest_lua'};
    my $out = combined_from { $luatest->runtest() };
    like $out, qr{testfunc1\ntestfunc2\ntestfunc3}, 'function calls work';
    like $out, qr{testarray:\t1,2,3}, 'arrays work';
    like $out, qr{foo = bar}, 'hashes work';
};

done_testing();

END {
    unlink qw(vars.json base_state.json);
    rmtree $_ for qw(testresults foo);
}
