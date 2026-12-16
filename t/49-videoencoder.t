#!/usr/bin/perl
#
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Test::Warnings ':report_warnings';
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '10';
use Mojo::Base -signatures;
use Mojo::File qw(path tempdir);

# ensure a consistent base for relative paths
chdir "$Bin/..";

my $videoencoder = path('videoencoder')->to_abs;
ok -x $videoencoder, 'videoencoder exists and is executable' or BAIL_OUT 'videoencoder not found, call "make"';

my $dir = tempdir("$FindBin::Script-XXXX", TMPDIR => 1);
my $output = path($dir, 'video.ogv');
my $input = path($dir, 'frames');
my ($width, $height) = (100, 100);
my $frame = "P6\n$width $height\n255\n" . "\x80" x ($width * $height * 3);
my $length = length $frame;
my $commands = "E $length\n$frame";
# the encoder only writes a frame once the next command arrives
$input->spew($commands . $commands);

my $output_text = qx{"$videoencoder" -x $width -y $height "$output" < "$input" 2>&1};
is $?, 0, 'video encoder succeeded for resolution not being a multiple of 16' or diag $output_text;
ok -s $output, 'video was created';

done_testing();
