#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later


use Test::Most;
use Mojo::Base -signatures;

use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '300';
use Test::Warnings ':report_warnings';
use File::Basename;
use Cwd 'abs_path';
use Mojo::JSON 'decode_json';
use Mojo::File qw(path tempdir);
use Mojo::Util qw(scope_guard);

my $dir = $ENV{OS_AUTOINST_FULL_STACK_TEST_DIR} // tempdir("$FindBin::Script-XXXX", TMPDIR => 1);
my $toplevel_dir = "$Bin/..";
my $data_dir = "$Bin/data/";
my $pool_dir = "$dir/pool/";
mkdir $pool_dir;

note "data dir: $data_dir";
note "pool dir: $pool_dir";

$ENV{OS_AUTOINST_STORAGE_KEEP_FREE_RATIO} = 0;

# The full-stack run exercises the Perl components; the Python subtest below and the
# L2 matrix cover the Python stack.
$ENV{OS_AUTOINST_IMPL_AUTOTEST} //= 'legacy';
$ENV{OS_AUTOINST_IMPL_BACKEND} //= 'legacy';
$ENV{OS_AUTOINST_IMPL_COMMANDS} //= 'legacy';
$ENV{OS_AUTOINST_IMPL_ISOTOVIDEO} //= 'legacy';

chdir $pool_dir;
my $cleanup = scope_guard sub { chdir $Bin; undef $dir };

my $casedir = path($data_dir, 'tests');
my $qemu_port = 20000 + int rand 20000;
my $vnc_port = 100 + int rand 900;
path('vars.json')->spew(<<"EOV");
{
   "ARCH" : "i386",
   "BACKEND" : "qemu",
   "QEMUPORT" : $qemu_port,
   "VNC" : $vnc_port,
   "QEMU" : "i386",
   "QEMU_NO_TABLET" : "1",
   "QEMU_NO_FDC_SET" : "1",
   "CASEDIR" : "$casedir",
   "ISO" : "$data_dir/Core-7.2.iso",
   "PRETTY_SERIAL_MARKER" : "1",
   "CDMODEL" : "ide-cd",
   "HDDMODEL" : "ide-hd",
   "VERSION" : "1",
   "FAST_TYPING" : "@{[ $ENV{OS_AUTOINST_FAST_TYPING} // 0 ]}",
   "SSH_CONNECT_RETRY"  : "2",
   "SSH_CONNECT_RETRY_INTERVAL"  : ".001",
   "VNC_CONNECT_SLEEP" : "0",
   "VNC_CONNECT_TIMEOUT_LOCAL" : "0.001",
   "VNC_CONNECT_TIMEOUT_REMOTE" : "0.001",
   "NAME" : "00001-1-i386@32bit",
   "TEST_NON_STRICT_MODULE": "1"
}
EOV
# create screenshots
path('live_log')->touch;
system "cd $toplevel_dir && perl $toplevel_dir/isotovideo --workdir $pool_dir -d 2>&1 | tee $pool_dir/autoinst-log.txt";
my $log = path('autoinst-log.txt')->slurp;
my $version = -e "$toplevel_dir/.git" ? qr/[a-f0-9]+/ : 'UNKNOWN';
like $log, qr/Current version is $version [interface v[0-9]+]/, 'version read from git';
like $log, qr/\d*: EXIT 0/, 'test executed fine';
like $log, qr/Snapshots are supported/, 'Snapshots are enabled';
like $log, qr/Bareword "FOO" not allowed.*non_strict_module/, 'error about test module violating strictness';
unlike $log, qr/Tests died:/, 'Tests did not fail within modules' or diag "autoinst-log.txt: $log";
unlike $log, qr/script_run: DEPRECATED call of script_run.+die_on_timeout/, 'no deprecation warning for script_run';
like $log, qr/do not wait_still_screen/, 'test type string and do not wait';
like $log, qr/wait_still_screen: detected same image for 0.2 seconds/, 'test type string and wait for .2 seconds';
like $log, qr/wait_still_screen: detected same image for 1 seconds/, 'test type string and wait for 1 seconds';
like $log, qr/wait_still_screen: detected same image for 0\.1 seconds/, 'test type string and wait for .1 seconds';
like $log, qr/.*event.*STOP/, 'Machine properly paused';
like $log, qr/.*event.*RESUME/, 'Machine properly resumed';
like $log, qr/Saving storage devices \(current VM state is running\)/, 'save_storage started';
like $log, qr/Saving storage complete/, 'save_storage done';
like $log, qr/get_test_data returned expected file/, 'get_test_data test';
like $log, qr/save_tmp_file returned expected file/, 'save_tmp_file test';
like $log, qr/serial_marker: console 'sut' Level 3 detected/, 'pretty serial markers reach Level 3';
like $log, qr/wait_serial:.*OA:DONE.*ok/, 'Level 3 marker response seen in serial output';
unlike $log, qr/warn.*qemu-system.*terminating/, 'No warning about expected termination';

my $ignore_results_re = qr/fail/;
for my $result (grep { $_ !~ $ignore_results_re } glob 'testresults/result*.json') {
    my $json = decode_json(path($result)->slurp);
    is $json->{result}, 'ok', "Result in $result is ok";
}

for my $result (glob 'testresults/result*fail*.json') {
    my $json = decode_json(path($result)->slurp);
    is $json->{result}, 'fail', "Result in $result is fail";
}

subtest 'Assert screen failure' => sub {
    my $log = path('autoinst-log.txt')->slurp;
    my $count = () = $log =~ /(?<=no candidate needle with tag\(s\)) '(no_tag, no_tag2|no_tag3)'/g;
    is $count, 2, 'Assert screen failures';
    unlike $log, qr/post_fail_hook failed/, 'post_fail_hook could be invoked';
};

subtest 'Python null backend' => sub {
    local $ENV{OS_AUTOINST_IMPL_AUTOTEST} = 'legacy';
    local $ENV{OS_AUTOINST_IMPL_BACKEND} = 'python';
    local $ENV{OS_AUTOINST_IMPL_COMMANDS} = 'legacy';
    local $ENV{OS_AUTOINST_IMPL_ISOTOVIDEO} = 'legacy';
    my $null_dir = tempdir("$FindBin::Script-null-XXXX", TMPDIR => 1);
    my $null_pool = path($null_dir, 'pool')->make_path;
    my $null_product = path($null_dir, 'product')->make_path;
    my $null_casedir = path($data_dir, 'tests');
    my $null_needles = path($null_casedir, 'needles');
    my $port = 20000 + int rand 20000;
    my $log = qx{cd $toplevel_dir && $^X $toplevel_dir/isotovideo --workdir $null_pool BACKEND=null OS_AUTOINST_IMPL_BACKEND=python CASEDIR=$null_casedir PRODUCTDIR=$null_product NEEDLES_DIR=$null_needles SCHEDULE=tests/softfail_module QEMUPORT=$port --exit-status-from-test-results 2>&1};
    is $? >> 8, 0, 'null backend run exits successfully';
    like $log, qr/Component registry: OS_AUTOINST_IMPL_BACKEND=python/, 'null backend uses the Python implementation';
    like $log, qr/scheduling softfail_module tests\/softfail_module\.pm/, 'softfail module scheduled';
    like $log, qr/Test result \[testresults\/result-softfail_module\.json\] softfail/, 'softfail result recorded';
    like $log, qr/backend shutdown state: 1/, 'null backend reports its shutdown state';
    unlike $log, qr/Tests died:/, 'tests did not die';
    unlike $log, qr/not implemented for class 'NullBackend'/, 'no null backend method raised not implemented';
};

done_testing();
