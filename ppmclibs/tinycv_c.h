/*
 * Copyright SUSE LLC
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * The plain C ABI of the Rust tinycv image core, for the XS shim.
 *
 * The pointer types are opaque: the core owns the layout, Perl only ever holds
 * the pointer. There are no C++ types here on purpose; the XS file compiles as
 * C and libtinycv has no C++ dependency.
 */

#ifndef TINYCV_C_H
#define TINYCV_C_H

#include <stdbool.h>
#include <stddef.h>

typedef struct Image Image;
typedef struct VNCInfo VNCInfo;

int tinycv_default_thread_count(void);
void tinycv_create_threads(int thread_count);
int tinycv_send_with_fd(int socket, const char* buffer, size_t length, int fd);
int tinycv_set_socket_timeout(int socket, long seconds);
void tinycv_free(void* pointer);

Image* tinycv_image_new(long width, long height);
Image* tinycv_image_read(const char* filename);
Image* tinycv_image_from_ppm(const unsigned char* data, size_t length);
unsigned char* tinycv_image_ppm(Image* image, size_t* length);
int tinycv_image_write(const Image* image, const char* filename);
Image* tinycv_image_copy(Image* image);
void tinycv_image_destroy(Image* image);
long tinycv_image_xres(Image* image);
long tinycv_image_yres(Image* image);
int tinycv_image_replacerect(Image* image, long x, long y, long width,
    long height);
Image* tinycv_image_copyrect(Image* image, long x, long y, long width,
    long height);
void tinycv_image_threshold(Image* image, int level);
void tinycv_image_get_pixel(Image* image, long x, long y, long* blue,
    long* green, long* red);
void tinycv_image_avgcolor(Image* image, float* colour);
bool tinycv_image_differ(Image* a, Image* b, unsigned char maxdiff);
Image* tinycv_image_absdiff(Image* a, Image* b);
Image* tinycv_image_scale(Image* image, int width, int height);
double tinycv_image_similarity(Image* a, Image* b);
void tinycv_image_search(Image* scene, Image* needle, long x, long y,
    long width, long height, long margin,
    double* similarity, int* found, size_t* count);
int tinycv_image_blend(Image* image, Image* source, long x, long y);

VNCInfo* tinycv_vncinfo_new(bool do_endian_conversion, bool true_color,
    unsigned bytes_per_pixel, unsigned red_mask,
    unsigned red_shift, unsigned green_mask,
    unsigned green_shift, unsigned blue_mask,
    unsigned blue_shift);
void tinycv_vncinfo_destroy(VNCInfo* info);
void tinycv_vncinfo_get_color(VNCInfo* info, unsigned index, long* blue,
    long* green, long* red);
void tinycv_vncinfo_set_color(VNCInfo* info, unsigned index, unsigned red,
    unsigned green, unsigned blue);

int tinycv_image_fill_pixel(Image* image, const unsigned char* data,
    size_t data_length, VNCInfo* info, long x, long y,
    long width, long height);
int tinycv_image_map_raw_data(Image* image, const unsigned char* data,
    size_t data_length, unsigned x, unsigned y,
    unsigned width, unsigned height, VNCInfo* info);
int tinycv_image_map_raw_data_rgb555(Image* image, const unsigned char* data,
    size_t data_length);
int tinycv_image_map_raw_data_uyvy(Image* image, const unsigned char* data,
    size_t data_length);
long tinycv_image_map_raw_data_zrle(Image* image, long x, long y, long width,
    long height, VNCInfo* info,
    unsigned char* data, size_t length);
void tinycv_image_map_raw_data_ast2100(Image* image, const unsigned char* data,
    size_t length);

#endif
