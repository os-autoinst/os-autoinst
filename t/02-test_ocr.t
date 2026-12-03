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
my $needle_path = dirname(__FILE__) . '/data/bootmenu-ocr.ref.json';
my $ref = decode_json(path($needle_path)->slurp);
my $ref_image = tinycv::read($needle_path =~ s/\.json$/.png/r);
my $needle = bless {
    name => 'bootmenu-ocr',
    png => $needle_path,
    area => [map { {%$_, img => $ref_image} } grep { $_->{type} eq 'match' } @{$ref->{area}}]
}, 'basic_needle';
my $res;
$res = $img1->search($needle);
ok defined $res, 'ocr match 1';

my $ocr;
for my $area (@{$res->{needle}->{area}}) {
    next unless $area->{type} eq 'ocr';
    $ocr .= ocr::tesseract($img1, $area);
}

ok defined $ocr, 'OCR area found' and
  ok $ocr =~ /Memory Test.*Video Mode/s, 'multiple OCR regions';

done_testing;

package basic_needle {
    sub get_image ($self, $area = undef) { ($area // $self->{area}->[0])->{img} }
}

END {
    unlink 'ocr.png';
    unlink 'tesseract_opencl_profile_devices.dat';
}
