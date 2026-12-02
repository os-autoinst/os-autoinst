#!/usr/bin/perl
# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Pins the value the C XS binding returns for a fixed fixture, so the Perl
# surface cannot drift from the Rust core it loads.

use Test::Most;
use Mojo::Base -signatures;
use FindBin '$Bin';
use lib "$Bin/../external/os-autoinst-common/lib";
use OpenQA::Test::TimeLimit '10';
use Test::Output qw(stderr_like);
use Test::Warnings ':report_warnings';
use File::Temp qw(tempdir);
use File::Path qw(make_path);
use Mojo::File;
use Socket qw(AF_UNIX SOCK_STREAM AF_UNSPEC);

use cv;

cv::init();
require tinycv;

my $data_dir = "$Bin/data";
my $imgsearch_dir = "$Bin/imgsearch";

subtest 'thread knobs' => sub {
    is tinycv::default_thread_count(), 1, 'single-threaded core reported';
    my $error = '';
    eval { tinycv::create_threads(2) } or $error = $@;
    is $error, '', 'thread count accepted as a no-op';
};

subtest 'decode, dimensions and pixels' => sub {
    my $haystack = tinycv::read("$data_dir/other-desktop-dvd-20140904.png");
    isa_ok $haystack, 'tinycv::Image', 'PNG decoded';
    is $haystack->xres, 1024, 'width read through the C ABI';
    is $haystack->yres, 768, 'height read through the C ABI';
    is_deeply [$haystack->get_pixel(14, 44)], [80, 65, 22], 'pixel returns blue, green, red';
    my @average = $haystack->avgcolor;
    cmp_ok abs($average[$_] - (0.846966, 0.887091, 0.881356)[$_]), '<', 1e-5, "average colour channel $_"
      for 0 .. 2;
    stderr_like { is tinycv::read("$data_dir/does-not-exist.png"), undef, 'missing image decodes to undef' }
      qr/Could not open image .*does-not-exist\.png/, 'missing image is logged like the C++ core did';
};

subtest 'image construction and pixel operations' => sub {
    my $image = tinycv::new(4, 3);
    is_deeply [$image->xres, $image->yres], [4, 3], 'new allocates the requested size';
    is_deeply [$image->get_pixel(0, 0)], [0, 0, 0], 'a fresh image is black';
    $image->replacerect(1, 1, 2, 1);
    is_deeply [$image->get_pixel(1, 1)], [0, 255, 0], 'replacerect fills green';
    $image->threshold(10);
    is_deeply [$image->get_pixel(1, 1)], [255, 255, 255], 'threshold brightens the filled rectangle';

    my $copy = $image->copy;
    is $copy->similarity($image), 1_000_000, 'a copy is identical';
    cmp_ok $image->similarity(tinycv::new(4, 3)), '<', 1000, 'a black and a green image differ';

    my $patch = $image->copyrect(1, 1, 2, 1);
    is_deeply [$patch->xres, $patch->yres], [2, 1], 'copyrect extracts the rectangle';
    is $image->copyrect(10, 0, 1, 1), undef, 'copyrect outside the image returns undef';

    my $scaled = $image->scale(2, 1);
    is_deeply [$scaled->xres, $scaled->yres], [2, 1], 'scale returns the requested size';

    my $difference = $image->absdiff(tinycv::new(4, 3));
    is_deeply [$difference->get_pixel(1, 1)], [255, 255, 255], 'absdiff against black is white';
    is_deeply [$image->get_pixel(-1, 0)], [0, 0, 0], 'a pixel left of the image reads as zero instead of aborting';
    is_deeply [$image->get_pixel(99, 99)], [0, 0, 0], 'a pixel outside the image reads as zero';

    my $target = tinycv::new(6, 5);
    $target->blend($image, 0, 0);
    is_deeply [$target->get_pixel(1, 1)], [255, 255, 255], 'blend copies the source pixels';
};

subtest 'PPM and file round trips' => sub {
    my $image = tinycv::new(3, 2);
    my $ppm = $image->ppm_data;
    like $ppm, qr/^P6\n3 2\n255\n/, 'ppm_data starts with the binary PPM header';
    is tinycv::from_ppm($ppm)->similarity($image), 1_000_000, 'from_ppm decodes ppm_data again';

    my $jpeg = tinycv::from_ppm(Mojo::File->new("$data_dir/frame1.jpeg")->slurp);
    is_deeply [$jpeg->xres, $jpeg->yres], [1024, 768], 'from_ppm also decodes compressed streams';

    my $directory = tempdir(CLEANUP => 1);
    my $png = "$directory/frame.png";
    ok $image->write($png), 'PNG written';
    is tinycv::read($png)->similarity($image), 1_000_000, 'written PNG decodes back';
    ok $image->write("$directory/frame.ppm"), 'PPM written';
    ok $image->write("$directory/frame.jpg"), 'JPEG written';
    is_deeply [tinycv::read("$directory/frame.jpg")->xres, tinycv::read("$directory/frame.jpg")->yres], [3, 2],
      'written JPEG decodes back to the same size';
    ok $image->write("$directory/frame.bmp"), 'BMP written';
    is_deeply [tinycv::read("$directory/frame.bmp")->xres, tinycv::read("$directory/frame.bmp")->yres], [3, 2],
      'written BMP decodes back to the same size';
    throws_ok { $image->write("$directory/frame.gif") } qr/Could not write image '.*frame\.gif': unsupported file format/,
      'unsupported extension croaks like the C++ exception did';
    throws_ok { tinycv::new(0, 0)->write("$directory/empty.png") } qr/Could not write image '.*empty\.png': empty image/,
      'an empty image croaks like the C++ exception did';

    my $thumbnails = "$directory/thumbs";
    make_path("$thumbnails/.thumbs");
    $image->write_with_thumbnail("$thumbnails/frame.png");
    ok -e "$thumbnails/.thumbs/frame.png", 'write_with_thumbnail writes the scaled copy';
};

subtest 'needle search fixture' => sub {
    my $haystack = tinycv::read("$data_dir/other-desktop-dvd-20140904.png");
    my $needle = tinycv::read("$imgsearch_dir/kde-logo.png");
    my ($similarity, $x, $y) = $haystack->search_needle($needle, 0, 0, 63, 64, 1_000_000);
    is $x, 755, 'match x';
    is $y, 421, 'match y';
    cmp_ok abs($similarity - 0.999548350041771), '<', 1e-12, 'match similarity is the recorded value';

    my ($out_of_range_similarity, $out_of_range_x, $out_of_range_y)
      = $haystack->search_needle($needle, -1, 0, 63, 64, 0);
    is_deeply [$out_of_range_similarity, $out_of_range_x, $out_of_range_y], [0, 0, 0],
      'an out-of-range hint reports zeroes';
};

subtest 'VNC colour map and raw data mappers' => sub {
    my $info = tinycv::new_vncinfo(0, 1, 4, 0xff, 16, 0xff, 8, 0xff, 0);
    isa_ok $info, 'tinycv::VNCInfo', 'colour map created';
    tinycv::set_colour($info, 1, 10, 20, 30);
    is_deeply [tinycv::get_colour($info, 1)], [30, 20, 10], 'colour stored as blue, green, red';

    my $image = tinycv::new(4, 4);
    $image->fill_pixel((pack 'C4', 0, 0, 255, 0), $info, 0, 0, 2, 2);
    is_deeply [$image->get_pixel(1, 1)], [0, 0, 255], 'fill_pixel maps the raw pixel';

    my $raw = pack 'C*', map { ($_ * 13) % 256 } 0 .. 4 * 4 * 4 - 1;
    $image->map_raw_data($raw, 0, 0, 4, 4, $info);
    is_deeply [$image->get_pixel(0, 0)], [0, 13, 26], 'map_raw_data writes the first pixel';

    $image->map_raw_data_rgb555(pack 'C*', 0x1f, 0x00, 0xe0, 0x03, (0) x 28);
    is_deeply [$image->get_pixel(0, 0)], [248, 0, 0], 'RGB555 maps its highest value to blue';
    $image->map_raw_data_uyvy(pack 'C*', 128, 100, 128, 200, (0) x 28);
    isnt "@{[$image->get_pixel(0, 0)]}", "@{[$image->get_pixel(1, 0)]}", 'UYVY maps neighbouring pixels differently';

    throws_ok { $image->map_raw_data_zrle(0, 0, 2, 2, $info, (pack 'C', 1), 1) }
    qr/map_raw_data_zrle: truncated ZRLE stream/, 'a truncated ZRLE stream is rejected instead of aborting';
    throws_ok { $image->map_raw_data_zrle(0, 0, 65_535, 65_535, $info, ("\0" x 8), 8) }
    qr/map_raw_data_zrle: rectangle 0,0 65535x65535 is outside the framebuffer/,
      'a rectangle above the framebuffer cap is rejected before allocating';
    my $zrle = pack 'C*', 1, 1, 2, 3;
    is $image->map_raw_data_zrle(0, 0, 2, 2, $info, $zrle, length $zrle), 4, 'ZRLE reports the bytes it used';
    is_deeply [$image->get_pixel(1, 1)], [1, 2, 3], 'ZRLE solid tile written';

    throws_ok { $image->map_raw_data((pack 'C4', 0, 0, 0, 0), 0, 0, 4, 4, $info) }
    qr/map_raw_data: data is shorter than 4x4 pixels/, 'a short raw buffer is rejected instead of over-read';
    throws_ok { $image->fill_pixel('', $info, 0, 0, 1, 1) } qr/fill_pixel: data is shorter than one pixel/,
      'a short pixel buffer is rejected';
    throws_ok { $image->fill_pixel((pack 'C4', 0, 0, 0, 0), $info, 0, 0, -5, 1) }
    qr/fill_pixel: rectangle 0,0 -5x1 is outside the image/,
      'a negative rectangle is rejected instead of aborting';
    stderr_like { $image->replacerect(0, 0, -1, 1) } qr/ERROR - replacerect: rectangle 0,0 -1x1 is out of range, skipping/,
      'a negative replacerect size is skipped with a log line instead of aborting';
    is $image->copyrect(0, 0, -1, 1), undef, 'a negative copyrect size returns undef';
    is $image->copyrect(0, 0, 4, -1), undef, 'a negative copyrect height returns undef';
    throws_ok { $image->blend($image, 9, 9) } qr/blend: source at 9,9 does not fit the image/,
      'a blend offset outside the image is rejected instead of aborting';
    throws_ok { $image->blend($image, -1, 0) } qr/blend: source at -1,0 does not fit the image/,
      'a negative blend offset is rejected instead of aborting';
    throws_ok { $image->blend($image, 0, -1) } qr/blend: source at 0,-1 does not fit the image/,
      'a negative blend y offset is rejected instead of aborting';
    throws_ok { $image->map_raw_data_rgb555('xx') } qr/map_raw_data_rgb555: data is shorter/,
      'a short RGB555 buffer is rejected';
    throws_ok { $image->map_raw_data_uyvy('xx') } qr/map_raw_data_uyvy: data is shorter/,
      'a short UYVY buffer is rejected';
    throws_ok { $image->map_raw_data((pack 'C4', 0, 0, 0, 0), 0, 0, 65_536, 65_536, $info) }
    qr/map_raw_data: rectangle 0,0 65536x65536 is outside the image/,
      'a geometry whose byte count would overflow is rejected instead of crashing';
    throws_ok { $image->map_raw_data(("\0" x 64), 3, 3, 4, 4, $info) }
    qr/map_raw_data: rectangle 3,3 4x4 is outside the image/,
      'a rectangle outside the image is rejected instead of aborting';

    my $ast2100 = pack 'C*', 0, 0, 0, 0;
    stderr_like {
        lives_ok { $image->map_raw_data_ast2100($ast2100, length $ast2100) } 'ast2100 header rejected without dying';
    }
    qr/unsupported quality settings: subsamp 0/, 'ast2100 header rejected with the decoder diagnostic';
};

subtest 'socket helpers' => sub {
    my ($left, $right);
    socketpair $left, $right, AF_UNIX, SOCK_STREAM, AF_UNSPEC or die "socketpair: $!";
    ok tinycv::set_socket_timeout(fileno $left, 5), 'socket timeout applied';
    ok 0 < tinycv::send_with_fd($left, 'ping', fileno $right), 'descriptor passed with the message';
    close $_ for $left, $right;
};

done_testing();
