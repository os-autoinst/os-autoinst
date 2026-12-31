#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include "EXTERN.h"
#include "perl.h"
#include "XSUB.h"
#include "tinycv_c.h"

#include <string.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/time.h>

typedef Image *tinycv__Image;
typedef VNCInfo *tinycv__VNCInfo;
typedef PerlIO *InOutStream;
typedef int SysRet;

MODULE = tinycv     PACKAGE = tinycv

PROTOTYPES: ENABLE

SysRet
send_with_fd(InOutStream sk, char *buf, int fd)
CODE:
    RETVAL = tinycv_send_with_fd(PerlIO_fileno(sk), buf, strlen(buf), fd);
OUTPUT:
    RETVAL

SysRet
set_socket_timeout(int sockfd, time_t seconds)
CODE:
    RETVAL = tinycv_set_socket_timeout(sockfd, (long)seconds);
OUTPUT:
    RETVAL

int
default_thread_count()
CODE:
    RETVAL = tinycv_default_thread_count();
OUTPUT:
    RETVAL

void
create_threads(int thread_count = -1)
CODE:
    tinycv_create_threads(thread_count);

tinycv::Image
new(long width, long height)
  CODE:
    RETVAL = tinycv_image_new(width, height);

  OUTPUT:
    RETVAL

tinycv::Image
read(const char *file)
  CODE:
    RETVAL = tinycv_image_read(file);

  OUTPUT:
    RETVAL

tinycv::Image
from_ppm(SV *data)
  CODE:
    STRLEN len;
    unsigned char *buf = (unsigned char *)SvPVbyte(data, len);
    RETVAL = tinycv_image_from_ppm(buf, len);

  OUTPUT:
    RETVAL

tinycv::VNCInfo
new_vncinfo(bool do_endian_conversion, bool true_color, unsigned int bytes_per_pixel, unsigned int red_mask, unsigned int red_shift, unsigned int green_mask, unsigned int green_shift, unsigned int blue_mask, unsigned int blue_shift)
   CODE:
     RETVAL = tinycv_vncinfo_new(do_endian_conversion,
				true_color,
				bytes_per_pixel,
				red_mask, red_shift,
				green_mask, green_shift,
				blue_mask, blue_shift);

   OUTPUT:
     RETVAL

void
get_colour(tinycv::VNCInfo info, unsigned int index)
  PPCODE:
    long blue = 0, green = 0, red = 0;
    tinycv_vncinfo_get_color(info, index, &blue, &green, &red);
    EXTEND(SP, 3);
    PUSHs(sv_2mortal(newSViv(blue)));
    PUSHs(sv_2mortal(newSViv(green)));
    PUSHs(sv_2mortal(newSViv(red)));

void
set_colour(tinycv::VNCInfo info, unsigned int index, unsigned int red, unsigned int green, unsigned int blue)
   CODE:
     tinycv_vncinfo_set_color(info, index, red, green, blue);

MODULE = tinycv     PACKAGE = tinycv::Image  PREFIX = Image

int
write(tinycv::Image self, const char *file)
  CODE:
    RETVAL = tinycv_image_write(self, file);
    if (RETVAL == -1)
        croak("Could not write image '%s': unsupported file format", file);
    if (RETVAL == -2)
        croak("Could not write image '%s': empty image", file);

  OUTPUT:
    RETVAL

SV *
ppm_data(tinycv::Image self)
  CODE:
    size_t length = 0;
    unsigned char *buf = tinycv_image_ppm(self, &length);
    RETVAL = newSVpvn((const char *)buf, length);
    tinycv_free(buf);

  OUTPUT:
    RETVAL

tinycv::Image
copy(tinycv::Image self)
  CODE:
    RETVAL = tinycv_image_copy(self);

  OUTPUT:
    RETVAL

long
xres(tinycv::Image self)
  CODE:
    RETVAL = tinycv_image_xres(self);

  OUTPUT:
    RETVAL

long
yres(tinycv::Image self)
  CODE:
    RETVAL = tinycv_image_yres(self);

  OUTPUT:
    RETVAL

void
replacerect(tinycv::Image self, long x, long y, long width, long height)
  CODE:
    /* The needle exclude-area path can carry a rect outside the screenshot;
       the core logs it and skips, so the search is not ended. */
    tinycv_image_replacerect(self, x, y, width, height);

tinycv::Image
copyrect(tinycv::Image self, long x, long y, long width, long height)
  CODE:
    RETVAL = tinycv_image_copyrect(self, x, y, width, height);

  OUTPUT:
    RETVAL

void
map_raw_data(tinycv::Image self, SV *data, unsigned int x, unsigned int y, unsigned int w, unsigned int h, tinycv::VNCInfo info)
  CODE:
    STRLEN len;
    unsigned char *buf = (unsigned char *)SvPVbyte(data, len);
    int status = tinycv_image_map_raw_data(self, buf, len, x, y, w, h, info);
    if (status == -1)
        croak("map_raw_data: data is shorter than %ux%u pixels", w, h);
    if (status < 0)
        croak("map_raw_data: rectangle %u,%u %ux%u is outside the image", x, y, w, h);

void
map_raw_data_rgb555(tinycv::Image self, SV *data)
  CODE:
    STRLEN len;
    unsigned char *buf = (unsigned char *)SvPVbyte(data, len);
    if (tinycv_image_map_raw_data_rgb555(self, buf, len) < 0)
        croak("map_raw_data_rgb555: data is shorter than the image");

void
map_raw_data_ast2100(tinycv::Image self, unsigned char *data, size_t len)
  CODE:
    tinycv_image_map_raw_data_ast2100(self, data, len);

long
map_raw_data_zrle(tinycv::Image self, long x, long y, long w, long h, tinycv::VNCInfo info, unsigned char *data, size_t len)
  CODE:
    RETVAL = tinycv_image_map_raw_data_zrle(self, x, y, w, h, info, data, len);
    if (RETVAL == -2)
        croak("map_raw_data_zrle: rectangle %ld,%ld %ldx%ld is outside the framebuffer", x, y, w, h);
    if (RETVAL < 0)
        croak("map_raw_data_zrle: truncated ZRLE stream");

  OUTPUT:
    RETVAL

void
fill_pixel(tinycv::Image self, SV *data, tinycv::VNCInfo info, long x, long y, long w, long h)
  CODE:
    STRLEN len;
    unsigned char *buf = (unsigned char *)SvPVbyte(data, len);
    int status = tinycv_image_fill_pixel(self, buf, len, info, x, y, w, h);
    if (status == -1)
        croak("fill_pixel: data is shorter than one pixel");
    if (status < 0)
        croak("fill_pixel: rectangle %ld,%ld %ldx%ld is outside the image", x, y, w, h);

void
map_raw_data_uyvy(tinycv::Image self, SV *data)
  CODE:
    STRLEN len;
    unsigned char *buf = (unsigned char *)SvPVbyte(data, len);
    if (tinycv_image_map_raw_data_uyvy(self, buf, len) < 0)
        croak("map_raw_data_uyvy: data is shorter than the image");

void
blend(tinycv::Image self, tinycv::Image source, long x, long y)
  CODE:
    if (tinycv_image_blend(self, source, x, y) < 0)
        croak("blend: source at %ld,%ld does not fit the image", x, y);

void
threshold(tinycv::Image self, int level)
  CODE:
    tinycv_image_threshold(self, level);

void
get_pixel(tinycv::Image self, long x, long y)
  PPCODE:
    long blue = 0, green = 0, red = 0;
    tinycv_image_get_pixel(self, x, y, &blue, &green, &red);
    EXTEND(SP, 3);
    PUSHs(sv_2mortal(newSViv(blue)));
    PUSHs(sv_2mortal(newSViv(green)));
    PUSHs(sv_2mortal(newSViv(red)));

void
avgcolor(tinycv::Image self)
  PPCODE:
    float colour[3] = {0, 0, 0};
    tinycv_image_avgcolor(self, colour);
    EXTEND(SP, 3);
    PUSHs(sv_2mortal(newSVnv(colour[0])));
    PUSHs(sv_2mortal(newSVnv(colour[1])));
    PUSHs(sv_2mortal(newSVnv(colour[2])));

void
search_needle(tinycv::Image self, tinycv::Image needle, long x, long y, long width, long height, long margin)
  PPCODE:
    double similarity = 0;
    int found[2] = {0, 0};
    size_t count = 0;
    tinycv_image_search(self, needle, x, y, width, height, margin, &similarity, found, &count);
    EXTEND(SP, (SSize_t)(count + 1));
    PUSHs(sv_2mortal(newSVnv(similarity)));
    for (size_t index = 0; index < count; ++index)
        PUSHs(sv_2mortal(newSViv(found[index])));

tinycv::Image
scale(tinycv::Image self, long width, long height)
  CODE:
    RETVAL = tinycv_image_scale(self, width, height);

  OUTPUT:
    RETVAL

double
similarity(tinycv::Image self, tinycv::Image other)
  CODE:
    RETVAL = tinycv_image_similarity(self, other);

  OUTPUT:
    RETVAL

tinycv::Image
absdiff(tinycv::Image self, tinycv::Image other)
  CODE:
    RETVAL = tinycv_image_absdiff(self, other);

  OUTPUT:
    RETVAL

void
DESTROY(tinycv::Image self)
  CODE:
    tinycv_image_destroy(self);

MODULE = tinycv     PACKAGE = tinycv::VNCInfo  PREFIX = VncInfo

void
DESTROY(tinycv::VNCInfo self)
  CODE:
    tinycv_vncinfo_destroy(self);
