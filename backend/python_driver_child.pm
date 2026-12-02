# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# The two calls that replace the forked child by the Python framework. They are in their own
# file because `exec` discards the child's Devel::Cover data: `tools/invoke-tests` excludes
# this file from the coverage report, and `t/29a-backend-python-driver.t` proves the result
# end to end instead of measuring it.

package backend::python_driver_child;
use Mojo::Base -strict, -signatures;

sub code ($driver) { return sub ($process) { $driver->_exec_python($process) } }

sub exec_python ($code) { exec 'python3', '-c', $code; die "exec python3 failed: $!"; }

1;
