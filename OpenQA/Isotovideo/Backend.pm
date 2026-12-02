# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

package OpenQA::Isotovideo::Backend;
use Mojo::Base -base, -signatures;

use Mojo::File qw(path);
use backend::driver;
use bmwqemu;
use log qw(diag);

# The registry resolves OS_AUTOINST_IMPL_BACKEND in isotovideo and writes it to vars.json, so
# this process sees it in the variables; the environment wins for a manual override.
sub backend_implementation ($env = \%ENV, $vars = \%bmwqemu::vars) {
    my $implementation = $env->{OS_AUTOINST_IMPL_BACKEND} // $vars->{OS_AUTOINST_IMPL_BACKEND} // 'python';
    if ($env->{OS_AUTOINST_PYTHON_BACKEND}) {
        diag('OS_AUTOINST_PYTHON_BACKEND is deprecated, use OS_AUTOINST_IMPL_BACKEND=python');
        $implementation = 'python';
    }
    return $implementation;
}

sub new ($class, @args) {
    $bmwqemu::vars{BACKEND} ||= 'qemu';
    if (backend_implementation() eq 'python') {
        require backend::python_driver;
        $bmwqemu::backend = backend::python_driver->new($bmwqemu::vars{BACKEND});
    }
    else {
        $bmwqemu::backend = backend::driver->new($bmwqemu::vars{BACKEND});
    }

    path('os-autoinst.pid')->spew("$$");
    # might throw an exception
    $bmwqemu::backend->start_vm;
    $class->SUPER::new(@args);
}

sub process ($self) {
    $bmwqemu::backend->{backend_process};
}

sub stop ($self) {
    return undef unless my $process = $self->process;
    diag('stopping backend process ' . $process->pid);
    $process->stop if $process->is_running;
    diag('done with backend process');
}

1;
