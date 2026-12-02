#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Test::Warnings ':report_warnings';
use Mojo::Base -signatures;
use Mojo::File qw(path tempdir);
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '60';
use Time::HiRes qw(time);

chdir "$Bin/..";

my $width = 64;
my $height = 48;
my $frames = 30;
my $frame_size = $width * $height;

sub uses_library ($binary, $library) {
    return $binary && -x $binary && qx{ldd $binary 2>/dev/null} =~ /$library/;
}

my $candidate = path($ENV{OS_AUTOINST_LEGACY_VIDEOENCODER} // 'videoencoder')->to_abs;
my $legacy = uses_library($candidate, 'libtheora') ? $candidate : undef;
my @rust_candidates = (
    ($ENV{OS_AUTOINST_RUST_VIDEOENCODER} ? path($ENV{OS_AUTOINST_RUST_VIDEOENCODER}) : ()),
    ($ENV{OS_AUTOINST_BUILD_DIRECTORY} ? path($ENV{OS_AUTOINST_BUILD_DIRECTORY}, 'rust/release/videoencoder') : ()),
    ($ENV{CARGO_TARGET_DIR}
        ? (path($ENV{CARGO_TARGET_DIR}, 'debug/videoencoder'), path($ENV{CARGO_TARGET_DIR}, 'release/videoencoder'))
        : ()),
    path('rust/target/debug/videoencoder'),
    path('rust/target/release/videoencoder'),
    path('videoencoder'),
);
my ($rust) = grep { -x && !uses_library($_, 'libtheora') } map { $_->to_abs } @rust_candidates;
BAIL_OUT 'rust videoencoder not built, run make' unless $rust;
my $reference = $legacy // path('t/data/059-videoencoder/legacy-stand-in')->to_abs;
diag $legacy ? "comparing against the legacy binary $legacy" : 'comparing against the recorded legacy artefact';
my ($rust_latency, $reference_latency) = (0, 0);

sub ppm ($index) {
    my $body = '';
    for my $pixel (0 .. $width * $height - 1) {
        my ($x, $y) = ($pixel % $width, int($pixel / $width));
        $body .= pack 'C3', ($x * 4 + $index * 3) % 256, ($y * 5 + $index * 7) % 256, ($x + $y + $index * 11) % 256;
    }
    return "P6\n$width $height\n255\n" . $body;
}

sub sequence ($dir, $name, $held) {
    my @order = $held ? (map { $_ < 10 ? $_ : 9 } 0 .. $frames - 1) : 0 .. $frames - 1;
    my $data = join '', map { my $frame = ppm($_); sprintf("E %d\n", length $frame) . $frame } @order;
    my $file = path($dir, "$name.stdin");
    $file->spew($data . "Q\n");
    return $file->to_abs;
}

sub encode ($binary, $input, $output, $artefact) {
    local $ENV{LEGACY_ARTEFACT} = $artefact->to_abs;
    my $start = time;
    my $log = qx{$binary -x $width -y $height $output < $input 2>&1};
    BAIL_OUT "$binary failed: $log" if $?;
    return time - $start;
}

sub duration ($file) {
    my $out = qx{ffprobe -v error -select_streams v:0 -show_entries format=duration -of default=nokey=1:noprint_wrappers=1 $file};
    return $out + 0;
}

sub gray_pixels ($file) {
    my $pid = open my $ffmpeg, '-|', 'ffmpeg', '-v', 'error', '-i', $file, '-f', 'rawvideo', '-pix_fmt', 'gray', '-' or BAIL_OUT "cannot decode $file";
    binmode $ffmpeg;
    local $/;
    my $raw = <$ffmpeg>;
    close $ffmpeg or BAIL_OUT "ffmpeg failed on $file";
    return $raw // '';
}

sub mean_abs_diff ($left, $right) {
    my $count = length $left < length $right ? length $left : length $right;
    return 0 unless $count;
    my @left = unpack 'C*', substr $left, 0, $count;
    my @right = unpack 'C*', substr $right, 0, $count;
    my $sum = 0;
    $sum += abs $left[$_] - $right[$_] for 0 .. $#left;
    return $sum / $count;
}

sub compare_with_recorded_video ($name, $held) {
    my $dir = tempdir(CLEANUP => 1);
    my $input = sequence($dir, $name, $held);
    my $golden = path("t/data/059-videoencoder/legacy-$name.ogv")->to_abs;
    my $rust_out = path($dir, 'rust.ogv');
    $rust_latency = encode($rust, $input, $rust_out, $golden);
    ok -s $rust_out, "rust binary produced the $name video";

    my $reference_out = path($dir, 'reference.ogv');
    $reference_latency = encode($reference, $input, $reference_out, $golden);
    ok -s $reference_out, "reference encoder produced the $name video";

    my $rust_pixels = gray_pixels($rust_out);
    my $reference_pixels = gray_pixels($reference_out);
    is duration($rust_out), duration($golden), "rust $name video lasts as long as the recorded legacy video";
    is duration($reference_out), duration($rust_out), "reference and rust $name videos agree on duration";
    my $decoded = length $rust_pixels;
    is $decoded / $frame_size, 31, "rust $name video encodes all 30 input frames plus the repeated tail";
    my $diff = mean_abs_diff($rust_pixels, $reference_pixels);
    ok $diff < 8, "rust and reference $name pictures stay within 8 grey levels (mean absolute difference $diff)";
}

subtest 'changing frames match the recorded legacy video' => sub {
    compare_with_recorded_video('changing', 0);
};

subtest 'repeated frames match the recorded legacy video' => sub {
    compare_with_recorded_video('held', 1);
};

diag sprintf 'videoencoder latency: rust %.3fs reference %.3fs', $rust_latency, $reference_latency;
done_testing();
