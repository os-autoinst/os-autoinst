# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# Companion to backend::driver that runs the Python backend framework in the
# child process while keeping the same pipes, pid files and backend.run
# contract. Only used when OS_AUTOINST_IMPL_BACKEND=python.

package backend::python_driver;
use Mojo::Base -base, -signatures;

use autodie ':all';

use Carp 'croak';
use Feature::Compat::Try;
use Fcntl qw(F_GETFD F_SETFD FD_CLOEXEC);
use Cwd qw(abs_path);
use Mojo::JSON 'to_json';
use File::Path 'remove_tree';
use File::Basename qw(dirname);
use Mojo::IOLoop::ReadWriteProcess ();
use Mojo::IOLoop::ReadWriteProcess::Session 'session';
use myjsonrpc;
use log qw(diag fctinfo);
use backend::python_driver_child;

sub _collect_orphan ($session, $p, @) {
    fctinfo 'Driver backend collected unknown process with pid ' . $p->pid . ' and exit status: ' . $p->exit_status;
}

sub new ($class, $name) {
    my $self = $class->SUPER::new({class => $class});
    $self->{backend_name} = $name;
    $self->{backend} = $self;
    session->on(collected_orphan => \&_collect_orphan);
    $self->start();
    return $self;
}

sub _python_code () {
    return 'import os; from os_autoinst import vars; '
      . 'vars.load_vars("vars.json"); '
      . 'from os_autoinst.backend.base import Backend; '
      . 'Backend(vars.to_dict()).run(int(os.environ["OS_AUTOINST_BACKEND_CMDPIPE"]), '
      . 'int(os.environ["OS_AUTOINST_BACKEND_RSPPIPE"]))';
}

sub _python_extract_code () {
    return 'import json, os; from os_autoinst import vars; '
      . 'vars.load_vars("vars.json"); '
      . 'from os_autoinst.backend.base import Backend; '
      . 'Backend(vars.to_dict()).do_extract_assets(json.loads(os.environ["OS_AUTOINST_ASSET_ARGS"]))';
}

sub _python_path () { return dirname(dirname(abs_path(__FILE__))) . '/python' }

sub _clear_cloexec ($fh) {
    my $flags = fcntl $fh, F_GETFD, 0;
    fcntl $fh, F_SETFD, $flags & ~FD_CLOEXEC;
}

# The child process is a fork the framework replaces by exec, so a test calls this body
# directly with the exec mocked to keep it measurable.
sub _exec_python ($self, $process) {
    $0 = "$0: backend";
    open STDOUT, '>&', $self->{stdout_parent};
    open STDERR, '>&', $self->{stderr_parent};
    # Duplicate without close-on-exec so the Python replacement keeps the pipes.
    open my $cmd_in, '<&=', fileno $process->channel_in or die "dup command pipe: $!";
    open my $rsp_out, '>&=', fileno $process->channel_out or die "dup response pipe: $!";
    _clear_cloexec($cmd_in);
    _clear_cloexec($rsp_out);
    $ENV{OS_AUTOINST_BACKEND_CMDPIPE} = fileno $cmd_in;
    $ENV{OS_AUTOINST_BACKEND_RSPPIPE} = fileno $rsp_out;
    $ENV{OS_AUTOINST_IMPL_CONSOLE_SUT} //= 'python' if $self->{backend_name} eq 'qemu';
    $ENV{PYTHONPATH} = join ':', grep { defined && length } _python_path(), $ENV{PYTHONPATH};
    backend::python_driver_child::exec_python(_python_code());
}

sub start ($self) {
    open my $STDOUTPARENT, '>&', *STDOUT;
    open my $STDERRPARENT, '>&', *STDERR;
    $self->{stdout_parent} = $STDOUTPARENT;
    $self->{stderr_parent} = $STDERRPARENT;

    my $backend_process = Mojo::IOLoop::ReadWriteProcess::process(
        sleeptime_during_kill => .1,
        total_sleeptime_during_kill => 30,
        max_kill_attempts => 1,
        kill_sleeptime => 0,
        blocking_stop => 1,
        separate_err => 0,
        subreaper => 0,    # the child is a direct child; the session auto-stop can hit a reused pid
        code => backend::python_driver_child::code($self));

    $backend_process->on(collected => sub { diag('backend process exited: ' . shift->exit_status) });
    $backend_process->start;

    diag("$$: channel_out " . fileno($backend_process->channel_out) . ', channel_in ' . fileno $backend_process->channel_in);
    $self->{backend_pid} = $backend_process->pid;
    $self->{backend_process} = $backend_process;
}

sub extract_assets ($self, @args) { $self->{backend}->do_extract_assets(@args) }

# The framework child exits on stop_vm, before the generated assets are uploaded, so the
# saved qemu state is the contract like the in-process backend object of the Perl driver.
sub do_extract_assets ($self, $args) {
    local $ENV{PYTHONPATH} = join ':', grep { defined && length } _python_path(), $ENV{PYTHONPATH};
    local $ENV{OS_AUTOINST_ASSET_ARGS} = to_json($args);
    no autodie 'system';
    my $status = system 'python3', '-c', _python_extract_code();
    die 'asset extraction failed with exit status ' . ($status >> 8) . "\n" if $status;
    return;
}

sub read_serial ($self, $position) {
    my $rsp = $self->_send_json({cmd => 'read_serial', arguments => $position});
    return @$rsp if ref $rsp eq 'ARRAY';
    return ('', $position // 0);
}

sub process ($self) { $self->{backend_process} }

sub stop ($self) {
    my $process = $self->{backend_process};
    return unless $process->is_running;

    if ($process->channel_out) {
        try { $self->stop_backend() }
        catch ($e) { diag "python backend stopped without answering: $e" }
    }
    unlink 'backend.run' if -e 'backend.run';
    close $process->channel_out if $process->channel_out;
    close $self->{backend_process}->channel_in if $self->{backend_process}->channel_in;
    $self->{backend_process}->channel_in(undef);
    $self->{backend_process}->channel_out(undef);
    $self->{backend_process}->stop;
}

sub start_vm ($self) {
    my $json = to_json({backend => $self->{backend_name}});
    open my $runf, '>', 'backend.run';
    print $runf "$json\n";
    close $runf;

    remove_tree($bmwqemu::screenshotpath);
    mkdir $bmwqemu::screenshotpath;

    $self->_send_json({cmd => 'start_vm'}) || die 'failed to start VM';
    return 1;
}

sub stop_backend ($self) {
    $self->_send_json({cmd => 'stop_vm'});
    unlink 'backend.run' if -e 'backend.run';
    return;
}

sub mouse_hide ($self, $border_offset = 0) { $self->_send_json({cmd => 'mouse_hide', arguments => {border_offset => $border_offset}}) }

sub _send_json ($self, $cmd) {
    croak 'no backend running' unless $self->{backend_process}->channel_in;
    my $token = myjsonrpc::send_json($self->{backend_process}->channel_in, $cmd);
    my $rsp = myjsonrpc::read_json($self->{backend_process}->channel_out, $token);

    return $rsp->{rsp} if defined $rsp;
    no autodie 'close';
    close $self->{backend_process}->channel_out;
    $self->{backend_process}->channel_out(undef);
    $self->{backend_process}->stop;
    return undef;
}

1;
