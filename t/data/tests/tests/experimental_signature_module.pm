# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

package experimental_signature_module;

use Mojo::Base -strict, -signatures;

sub identity () {
    my $value = shift;
    return $value;
}

1;
