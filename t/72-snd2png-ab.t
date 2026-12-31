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

sub uses_library ($binary, $library) {
    return $binary && -x $binary && qx{ldd $binary 2>/dev/null} =~ /$library/;
}

my $candidate = path($ENV{OS_AUTOINST_LEGACY_SND2PNG} // 'snd2png/snd2png')->to_abs;
my $legacy = uses_library($candidate, 'libsndfile') ? $candidate : undef;
my @rust_candidates = (
    ($ENV{OS_AUTOINST_RUST_SND2PNG} ? path($ENV{OS_AUTOINST_RUST_SND2PNG}) : ()),
    ($ENV{OS_AUTOINST_BUILD_DIRECTORY} ? path($ENV{OS_AUTOINST_BUILD_DIRECTORY}, 'rust/release/snd2png') : ()),
    ($ENV{CARGO_TARGET_DIR} ? (path($ENV{CARGO_TARGET_DIR}, 'debug/snd2png'), path($ENV{CARGO_TARGET_DIR}, 'release/snd2png')) : ()),
    path('rust/target/debug/snd2png'),
    path('rust/target/release/snd2png'),
    path('snd2png/snd2png'),
);
my ($rust) = grep { -x && !uses_library($_, 'libsndfile') } map { $_->to_abs } @rust_candidates;
BAIL_OUT 'rust snd2png not built, run make' unless $rust;
my $reference = $legacy // path('t/data/059-snd2png/legacy-stand-in')->to_abs;
diag $legacy ? "comparing against the legacy binary $legacy" : 'comparing against the recorded legacy artefact';
my ($rust_latency, $reference_latency) = (0, 0);

my $wav = path('snd2png/aplay-captured.wav');
my ($golden) = path('snd2png/test.png.md5.original')->slurp =~ /^([0-9a-f]+)/;
my $recorded = path('t/data/059-snd2png/legacy.pnm')->to_abs;

sub render ($binary, $output, $artefact) {
    local $ENV{LEGACY_ARTEFACT} = $artefact->to_abs;
    my $start = time;
    my $out = qx{$binary $wav $output 2>&1};
    is $?, 0, "$binary exited successfully" or diag $out;
    return time - $start;
}

sub md5 ($file) {
    my ($sum) = qx{md5sum $file} =~ /^([0-9a-f]+)/;
    return $sum;
}

subtest 'rust spectrogram matches the golden file' => sub {
    my $dir = tempdir(CLEANUP => 1);
    my $out = path($dir, 'rust.pnm');
    $rust_latency = render($rust, $out, $recorded);
    ok -s $out, 'rust snd2png wrote a spectrogram';
    is md5($out), $golden, 'rust output matches the checked-in legacy md5';
    ok $rust_latency < 60, 'rendering stayed below the time limit';

    my $png = path($dir, 'rust.png');
    render($rust, $png, $recorded);
    my $size = qx{ffprobe -v error -show_entries stream=width,height -of csv=p=0 $png};
    is $size, "1024,768\n", 'png output keeps the legacy dimensions';
};

subtest 'recorded legacy spectrogram matches the rust output' => sub {
    my $dir = tempdir(CLEANUP => 1);
    my $rust_out = path($dir, 'rust-reference.pnm');
    my $reference_out = path($dir, 'legacy.pnm');
    $rust_latency = render($rust, $rust_out, $recorded);
    $reference_latency = render($reference, $reference_out, $recorded);
    is -s $reference_out, -s $recorded, 'reference produced the recorded spectrogram size';
    is md5($reference_out), md5($rust_out), 'reference and rust spectrograms are byte identical';
};

diag sprintf 'snd2png latency: rust %.3fs reference %.3fs', $rust_latency, $reference_latency;
done_testing();
