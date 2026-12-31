#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later

use Test::Most;
use Mojo::Base -signatures;
use Test::Output qw(stderr_like);
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '30';
use OpenQA::Benchmark::Stopwatch;
use Test::Warnings ':report_warnings';

use cv;
use ocr;

cv::init();
require tinycv;

package search_needle;
sub new ($class, %args) { bless {%args, name => 'test-needle'}, $class }
sub get_image ($self, $area = undef) { $self->{img} }
sub has_property ($self, $property) { 0 }

package main;

my $haystack = tinycv::read("$Bin/data/bootmenu.test.png");
my $match_image = $haystack->copyrect(0, 0, 190, 90);
my $other_image = tinycv::read("$Bin/data/user_settings-1.png");

sub needle_with (@areas) {
    return search_needle->new(img => $match_image, area => [@areas]);
}

subtest 'scalar search returns the matching needle' => sub {
    my $needle = needle_with({type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 90, margin => 1_000_000});
    my $result = $haystack->search($needle);

    ok $result, 'match returned';
    ok $result->{ok}, 'match is ok';
    is $result->{needle}{name}, 'test-needle', 'needle returned';
    ok !$needle->has_property('workaround'), 'needle reports no workaround property';
};

subtest 'missing needle image is skipped with a warning' => sub {
    my $needle = search_needle->new(img => undef, area => [{type => 'match', xpos => 0, ypos => 0, width => 10, height => 10}]);
    my $result;
    stderr_like { $result = $haystack->search($needle) } qr/skipping test-needle: missing PNG/, 'missing image warned';

    ok !defined $result, 'no result without an image';
};

subtest 'array search picks the best and reports candidates' => sub {
    my $good = needle_with({type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 90, margin => 1_000_000});
    my $bad = search_needle->new(
        img => $other_image,
        area => [{type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 100, margin => 1_000_000, img => $other_image}],
    );
    my ($best, $candidates) = $haystack->search([$good, $bad]);

    is $best->{needle}{name}, 'test-needle', 'best match returned';
    is scalar @$candidates, 1, 'non-matching needle is a candidate';
    ok !$candidates->[0]{ok}, 'candidate did not match';
};

subtest 'array needle in scalar context returns the best match' => sub {
    my $good = needle_with({type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 90, margin => 1_000_000});
    my $best = $haystack->search([$good]);

    is $best->{needle}{name}, 'test-needle', 'scalar array search returns the best match';
};

subtest 'mismatch in array context returns no best match' => sub {
    my $bad = search_needle->new(
        img => $other_image,
        area => [{type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 100, margin => 1_000_000, img => $other_image}],
    );
    my ($best, $candidates) = $haystack->search([$bad]);

    ok !defined $best, 'no best match';
    ok !$candidates->[0]{ok}, 'candidate recorded';
};

subtest 'exclude areas, click points, OCR and the stopwatch' => sub {
    my $needle = needle_with(
        {type => 'exclude', xpos => 500, ypos => 500, width => 10, height => 10},
        {type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 90, margin => 1_000_000, click_point => 'center'},
        {type => 'ocr', xpos => 255, ypos => 305, width => 110, height => 30},
    );
    my $stopwatch = OpenQA::Benchmark::Stopwatch->new;
    my $result = $haystack->search($needle, 0, 0, $stopwatch);

    ok $result->{ok}, 'match with exclude area is ok';
    is $result->{area}[0]{click_point}, 'center', 'click point copied';
    ok $result->{ocr}, 'OCR area evaluated';
    like $result->{ocr}[0], qr/Memory Test/s, 'OCR found the expected text';
};

subtest 'undef needle and non-matching single needle return nothing' => sub {
    ok !defined $haystack->search(undef), 'undef needle returns nothing';
    my $bad = search_needle->new(
        img => $other_image,
        area => [{type => 'match', xpos => 0, ypos => 0, width => 190, height => 90, match => 100, margin => 1_000_000, img => $other_image}],
    );
    ok !defined $haystack->search($bad), 'non-matching single needle returns nothing';
    my ($best) = $haystack->search($bad);
    ok !defined $best, 'non-matching single needle in array context returns nothing';
};

done_testing();
