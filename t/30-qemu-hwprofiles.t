#!/usr/bin/perl ## no critic (Modules::ProhibitExcessMainComplexity)

use Test::Most;
use Mojo::Base -signatures;

use Test::Warnings qw(:all :report_warnings);
use Test::MockModule;
use Test::MockObject;
use Mojo::File qw(tempdir path);
use Mojo::Util qw(scope_guard);

use FindBin qw($Bin $Script);
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '5';

use backend::qemu;

sub backend () {
    my $backend = backend::qemu->new();
    ($backend->{"select_$_"} = Test::MockObject->new)->set_true('add') for qw(read write);
    return $backend;
}

my $dir = tempdir("/tmp/$FindBin::Script-XXXX");
chdir $dir;
my $cleanup = scope_guard sub { chdir $Bin; undef $dir };

my $proc_mock = Test::MockModule->new('OpenQA::Qemu::Proc');
$proc_mock->redefine(exec_qemu => undef);
$proc_mock->redefine(connect_qmp => undef);
$proc_mock->redefine(init_blockdev_images => undef);

my $jsonrpc = Test::MockModule->new('myjsonrpc');
$jsonrpc->redefine(read_json => undef);

my $backend_mock = Test::MockModule->new('backend::qemu', no_auto => 1);
$backend_mock->redefine(handle_qmp_command => undef);
$backend_mock->redefine(determine_qemu_version => sub ($self, @) { $self->{qemu_version} = '9.0' });

my $distri = Test::MockModule->new('distribution');
$distri->redefine(add_console => Test::MockObject->new->set_true('backend'));
$backend_mock->mock(select_console => undef);
$testapi::distri = distribution->new;

my $mock_bmwqemu = Test::MockModule->new('bmwqemu');
$mock_bmwqemu->noop('log_call', 'fctwarn', 'diag', 'save_vars');

sub start_qemu_recording (%vars) {
    my $backend = backend();
    my @params;
    $proc_mock->redefine(static_param => sub ($self, @args) { push @params, \@args });
    %bmwqemu::vars = %vars;
    $backend->start_qemu();
    return ($backend, \@params);
}

subtest 'default hardware profile' => sub {
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, CASEDIR => $dir);

    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'serial' && defined $_->[1] && $_->[1] eq 'chardev:serial0' } @$params), 'default profile applied (serial)';
    ok $backend->_profile_has('serial'), 'profile has serial capability';
    ok !$backend->_profile_has('virtio-serial'), 'default profile does not claim to provide the virtio-serial bus';
};

subtest 'virtio consoles without a virtio-serial bus capability' => sub {
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, VIRTIO_CONSOLE => 1, CASEDIR => $dir);

    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'virtio-serial' } @$params), 'backend adds the bus virtconsole devices attach to';
};

subtest 'virt-manager-defaults profile' => sub {
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, QEMU_HWPROFILE => 'virt-manager-defaults', CASEDIR => $dir);

    ok grep({ ref $_ eq 'ARRAY' && $_->[1] && $_->[1] =~ /pcie-root-port/ } @$params), 'virt-manager-defaults applied (pcie-root-port)';
    ok $backend->_profile_has('graphics'), 'profile has graphics capability';
    ok $backend->_profile_has('virtio-serial'), 'profile provides the virtio-serial bus itself';

    ok !grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'VGA,edid=on,xres=1024,yres=768' } @$params), 'standard graphics backend skipped';

    my @machines = grep { ref $_ eq 'ARRAY' && $_->[0] eq 'machine' } @$params;
    is $machines[0]->[1], 'q35', 'profile ships the PCIe machine its root ports attach to';
    my $multifunction_port = grep { ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'pcie-root-port,id=root_port1,bus=pcie.0,chassis=1,slot=1,addr=0x1,multifunction=on' } @$params;
    ok $multifunction_port, 'first root port is multifunction so its second function can be populated';
    my $tablet = grep { ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'usb-tablet,bus=usb.0' } @$params;
    ok $tablet, 'profile carries the pointing device its usb capability suppresses';
};

subtest 'custom profile from file' => sub {
    my $profile_path = "$dir/custom_profile.txt";
    path($profile_path)->spew("-machine q35\n-device my-custom-device\n-name \x{263A}\n# comment\n", 'UTF-8');
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, QEMU_HWPROFILE => $profile_path, CASEDIR => $dir);

    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'machine' && $_->[1] eq 'q35' } @$params), 'custom machine from file';
    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'my-custom-device' } @$params), 'custom device from file';
    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'name' && $_->[1] eq "\x{263A}" } @$params), 'custom non-ASCII name from file';
    ok !$backend->_profile_has('serial'), 'custom profile has no serial capability';
};

subtest 'custom profile as bare filename relative to CASEDIR' => sub {
    path("$dir/myprofile.args")->spew("-device my-relative-device\n");
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, QEMU_HWPROFILE => 'myprofile.args', CASEDIR => $dir);

    ok grep({ ref $_ eq 'ARRAY' && $_->[0] eq 'device' && $_->[1] eq 'my-relative-device' } @$params), 'profile file without path separator or .txt suffix is read as file';
};

subtest 'profile without an entry for the requested architecture' => sub {
    my $backend = backend();
    %bmwqemu::vars = (ARCH => 'aarch64', VNC => 1, QEMU_HWPROFILE => 'virt-manager-defaults', CASEDIR => $dir);

    throws_ok { $backend->start_qemu() } qr/QEMU hardware profile 'virt-manager-defaults' not found for architecture 'aarch64'/, 'dies instead of applying nothing while claiming the profile capabilities';
};

subtest 'conditional variation (override)' => sub {
    my ($backend, $params) = start_qemu_recording(ARCH => 'x86_64', VNC => 1, QEMU_HWPROFILE => 'virt-manager-defaults', QEMUMACHINE => 'pc-q35-4.2', CASEDIR => $dir);

    my @machines = grep { ref $_ eq 'ARRAY' && $_->[0] eq 'machine' } @$params;
    is $machines[-1]->[1], 'pc-q35-4.2', 'QEMUMACHINE override works (last one wins)';
};

subtest 'invalid hardware profile' => sub {
    my $backend = backend();
    %bmwqemu::vars = (ARCH => 'x86_64', VNC => 1, QEMU_HWPROFILE => 'non-existent', CASEDIR => $dir);
    throws_ok { $backend->start_qemu() } qr/QEMU hardware profile 'non-existent' not found for architecture 'x86_64'/, 'dies on invalid hardware profile';
};

done_testing();
