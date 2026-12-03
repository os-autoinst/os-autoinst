#!/usr/bin/perl

use Test::Most;
use Mojo::Base -signatures;

use Test::Output;
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '5';
use Test::Warnings ':report_warnings';
use File::Which 'which';
use File::Basename;

BEGIN {
    $bmwqemu::vars{DISTRI} = 'unicorn';
    $bmwqemu::vars{CASEDIR} = '/var/lib/empty';
    $bmwqemu::vars{NEEDLES_DIR} = dirname(__FILE__) . '/data';
}

use cv;
use ocr;
use Mojo::File qw(path);
use Mojo::JSON qw(decode_json);

cv::init();
require tinycv;

unless (which('tesseract')) {
    plan skip_all => 'No tesseract installed';    # uncoverable statement
    exit 0;    # uncoverable statement
}

my $img1 = tinycv::read(dirname(__FILE__) . '/data/bootmenu.test.png');
my $ref = decode_json(path(dirname(__FILE__) . '/data/bootmenu-ocr.ref.json')->slurp);

my $ocr = '';
for my $area (grep { $_->{type} eq 'ocr' } @{$ref->{area}}) {
    $ocr .= ocr::tesseract($img1, $area);
}

ok length $ocr, 'OCR areas read';
ok $ocr =~ /Memory Test.*Video Mode/s, 'multiple OCR regions';

done_testing;

END {
    unlink 'ocr.png';
    unlink 'tesseract_opencl_profile_devices.dat';
}
