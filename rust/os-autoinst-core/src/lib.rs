// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later
#![allow(clippy::missing_safety_doc)]

//! The tinycv C ABI of the Rust image core.
//!
//! Every symbol is `extern "C"` with `c_*`/pointer arguments only, so the C XS
//! shim and `ctypes` bind it without a C++ wrapper. Output buffers are
//! caller-allocated; `tinycv_free` releases the few heap copies. Byte buffers
//! carry their length so a short Perl scalar cannot over-read the heap.

use libc::{c_char, c_double, c_float, c_int, c_long, c_uchar, c_uint, size_t};

pub mod ast2100;
pub mod codec;
#[cfg(test)]
pub mod corpus;
#[cfg(test)]
pub mod golden;
pub mod image;
pub mod jpeg;
pub mod scale;
pub mod search;
pub mod vnc;

pub use image::{Image, Match, Rect, SearchError};
pub use vnc::VncInfo;

// ---- thread knobs (documented no-ops, the pool dies with OpenCV) -------------

#[export_name = "tinycv_default_thread_count"]
pub extern "C" fn opencv_default_thread_count() -> c_int {
    // OpenCV used to ask its pool; a single-threaded core is the conservative answer.
    1
}

#[export_name = "tinycv_create_threads"]
pub extern "C" fn create_opencv_threads(_thread_count: c_int) {}

// ---- lifecycle --------------------------------------------------------------

#[export_name = "tinycv_image_new"]
pub unsafe extern "C" fn image_new(width: c_long, height: c_long) -> *mut Image {
    Box::into_raw(Box::new(Image::new(
        width.max(0) as usize,
        height.max(0) as usize,
    )))
}

#[export_name = "tinycv_image_destroy"]
pub unsafe extern "C" fn image_destroy(image: *mut Image) {
    if !image.is_null() {
        drop(unsafe { Box::from_raw(image) });
    }
}

#[export_name = "tinycv_image_copy"]
pub unsafe extern "C" fn image_copy(image: *mut Image) -> *mut Image {
    let copy = Image::from_raw((*image).width, (*image).height, (*image).bgr.clone());
    Box::into_raw(Box::new(copy))
}

#[export_name = "tinycv_image_xres"]
pub unsafe extern "C" fn image_xres(image: *mut Image) -> c_long {
    (*image).width as c_long
}

#[export_name = "tinycv_image_yres"]
pub unsafe extern "C" fn image_yres(image: *mut Image) -> c_long {
    (*image).height as c_long
}

// ---- I/O (PNG, PPM and JPEG through the `image` crate) ---------------------

fn copy_to_c(bytes: &[u8]) -> *mut c_uchar {
    let pointer = unsafe { libc::malloc(bytes.len().max(1)) } as *mut c_uchar;
    assert!(!pointer.is_null(), "tinycv allocation failed");
    unsafe { std::ptr::copy_nonoverlapping(bytes.as_ptr(), pointer, bytes.len()) };
    pointer
}

unsafe fn path_from_c(filename: *const c_char) -> &'static std::path::Path {
    use std::os::unix::ffi::OsStrExt;
    std::path::Path::new(std::ffi::OsStr::from_bytes(
        std::ffi::CStr::from_ptr(filename).to_bytes(),
    ))
}

#[export_name = "tinycv_image_read"]
pub unsafe extern "C" fn image_read(filename: *const c_char) -> *mut Image {
    let path = path_from_c(filename);
    match Image::read(path) {
        Some(image) => Box::into_raw(Box::new(image)),
        None => {
            // the C++ implementation logged this, and needle loading relies on it
            eprintln!("Could not open image {}", path.display());
            std::ptr::null_mut()
        }
    }
}

#[export_name = "tinycv_image_write"]
pub unsafe extern "C" fn image_write(image: *const Image, filename: *const c_char) -> c_int {
    match codec::write_status(&*image, path_from_c(filename)) {
        codec::WriteStatus::Written => 1,
        codec::WriteStatus::Failed => 0,
        codec::WriteStatus::Empty => -2,
        codec::WriteStatus::Unsupported => -1,
    }
}

#[export_name = "tinycv_image_ppm"]
pub unsafe extern "C" fn image_ppm(image: *mut Image, out_len: *mut size_t) -> *mut c_uchar {
    let bytes = (*image).to_ppm();
    unsafe { *out_len = bytes.len() };
    copy_to_c(&bytes)
}

#[export_name = "tinycv_image_from_ppm"]
pub unsafe extern "C" fn image_from_ppm(data: *const c_uchar, len: size_t) -> *mut Image {
    let bytes = std::slice::from_raw_parts(data, len);
    // `imdecode` handled every format OpenCV knew, so PPM comes first and the
    // general decoder covers the compressed streams; an undecodable stream still
    // yields an empty image instead of null
    let image = Image::from_ppm(bytes)
        .or_else(|| codec::decode(bytes))
        .unwrap_or_else(|| Image::new(0, 0));
    Box::into_raw(Box::new(image))
}

// ---- search and scaling ----------------------------------------------------

#[export_name = "tinycv_image_search"]
pub unsafe extern "C" fn image_search(
    scene: *mut Image,
    needle: *mut Image,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
    margin: c_long,
    similarity: *mut c_double,
    found: *mut c_int,
    count: *mut size_t,
) {
    match (*scene).search(&mut *needle, Rect::new(x, y, width, height), margin) {
        Ok(found_at) => unsafe {
            *similarity = found_at.similarity;
            *found = found_at.x as c_int;
            *found.add(1) = found_at.y as c_int;
            *count = 2;
        },
        Err(SearchError::OutOfRange) => unsafe {
            *similarity = 0.0;
            *found = 0;
            *found.add(1) = 0;
            *count = 2;
        },
        Err(SearchError::EmptyImages) => unsafe {
            *similarity = 0.0;
            *count = 0;
        },
    }
}

#[export_name = "tinycv_image_scale"]
pub unsafe extern "C" fn image_scale(image: *mut Image, width: c_int, height: c_int) -> *mut Image {
    Box::into_raw(Box::new(
        (*image).scale(width.max(0) as usize, height.max(0) as usize),
    ))
}

#[export_name = "tinycv_image_similarity"]
pub unsafe extern "C" fn image_similarity(a: *mut Image, b: *mut Image) -> c_double {
    (*a).similarity(&*b)
}

// ---- rectangle and pixel operations (ported) -------------------------------

/// Whether the rectangle lies completely inside `image`, with no negative or
/// overflowing size.
fn rectangle_fits(image: &Image, x: c_long, y: c_long, width: c_long, height: c_long) -> bool {
    x.checked_add(width)
        .zip(y.checked_add(height))
        .map(|(right, bottom)| {
            (x >= 0)
                & (y >= 0)
                & (width >= 0)
                & (height >= 0)
                & (right <= image.width as c_long)
                & (bottom <= image.height as c_long)
        })
        .unwrap_or(false)
}

#[export_name = "tinycv_image_replacerect"]
pub unsafe extern "C" fn image_replacerect(
    image: *mut Image,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) -> c_int {
    let target = &mut *image;
    if !rectangle_fits(target, x, y, width, height) {
        eprintln!(
            "ERROR - replacerect: rectangle {x},{y} {width}x{height} is out of range, skipping"
        );
        return -2;
    }
    target.fill_rect(
        x as usize,
        y as usize,
        width as usize,
        height as usize,
        [0, 255, 0],
    );
    0
}

#[export_name = "tinycv_image_copyrect"]
pub unsafe extern "C" fn image_copyrect(
    image: *mut Image,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) -> *mut Image {
    let source = &*image;
    if !rectangle_fits(source, x, y, width, height) {
        return std::ptr::null_mut();
    }
    Box::into_raw(Box::new(source.copy_rect(
        x as usize,
        y as usize,
        width as usize,
        height as usize,
    )))
}

#[export_name = "tinycv_image_threshold"]
pub unsafe extern "C" fn image_threshold(image: *mut Image, level: c_int) {
    (*image).threshold(level);
}

#[export_name = "tinycv_image_get_pixel"]
pub unsafe extern "C" fn image_get_pixel(
    image: *mut Image,
    x: c_long,
    y: c_long,
    b: *mut c_long,
    g: *mut c_long,
    r: *mut c_long,
) {
    let target = &*image;
    let inside = x >= 0 && y >= 0 && x < target.width as c_long && y < target.height as c_long;
    let pixel = if inside {
        target.get(x as usize, y as usize)
    } else {
        [0, 0, 0]
    };
    unsafe {
        *b = c_long::from(pixel[0]);
        *g = c_long::from(pixel[1]);
        *r = c_long::from(pixel[2]);
    }
}

#[export_name = "tinycv_image_avgcolor"]
pub unsafe extern "C" fn image_avgcolor(image: *mut Image, out: *mut c_float) {
    let average = (*image).avg_color();
    unsafe { std::ptr::copy_nonoverlapping(average.as_ptr(), out, 3) };
}

#[export_name = "tinycv_image_differ"]
pub unsafe extern "C" fn image_differ(a: *mut Image, b: *mut Image, maxdiff: c_uchar) -> bool {
    (*a).differs(&*b, maxdiff)
}

#[export_name = "tinycv_image_absdiff"]
pub unsafe extern "C" fn image_absdiff(a: *mut Image, b: *mut Image) -> *mut Image {
    Box::into_raw(Box::new((*a).abs_diff(&*b)))
}

#[export_name = "tinycv_image_blend"]
pub unsafe extern "C" fn image_blend_image(
    a: *mut Image,
    s: *mut Image,
    x: c_long,
    y: c_long,
) -> c_int {
    let target = &mut *a;
    let source = &*s;
    if !rectangle_fits(
        target,
        x,
        y,
        source.width as c_long,
        source.height as c_long,
    ) {
        return -2;
    }
    target.blend(source, x as usize, y as usize);
    0
}

// ---- VNC / IPMI pixel mapping (ported) -------------------------------------

#[export_name = "tinycv_vncinfo_new"]
pub unsafe extern "C" fn image_vncinfo(
    do_endian_conversion: bool,
    true_color: bool,
    bytes_per_pixel: c_uint,
    red_mask: c_uint,
    red_shift: c_uint,
    green_mask: c_uint,
    green_shift: c_uint,
    blue_mask: c_uint,
    blue_shift: c_uint,
) -> *mut VncInfo {
    Box::into_raw(Box::new(VncInfo::new(
        do_endian_conversion,
        true_color,
        bytes_per_pixel,
        red_mask,
        red_shift,
        green_mask,
        green_shift,
        blue_mask,
        blue_shift,
    )))
}

#[export_name = "tinycv_vncinfo_get_color"]
pub unsafe extern "C" fn image_get_vnc_color(
    info: *mut VncInfo,
    index: c_uint,
    b: *mut c_long,
    g: *mut c_long,
    r: *mut c_long,
) {
    let colour = (*info).colour(index);
    unsafe {
        *b = c_long::from(colour[0]);
        *g = c_long::from(colour[1]);
        *r = c_long::from(colour[2]);
    }
}

#[export_name = "tinycv_vncinfo_set_color"]
pub unsafe extern "C" fn image_set_vnc_color(
    info: *mut VncInfo,
    index: c_uint,
    red: c_uint,
    green: c_uint,
    blue: c_uint,
) {
    (*info).set_colour(index, red, green, blue);
}

#[export_name = "tinycv_image_fill_pixel"]
pub unsafe extern "C" fn image_fill_pixel(
    image: *mut Image,
    data: *const c_uchar,
    data_len: size_t,
    info: *mut VncInfo,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) -> c_int {
    let target = &mut *image;
    if info.is_null() {
        return -2;
    }
    if data_len < (*info).bytes_per_pixel() as usize {
        return -1;
    }
    let inside = x
        .checked_add(width)
        .zip(y.checked_add(height))
        .map(|(right, bottom)| {
            (x >= 0)
                & (y >= 0)
                & (width >= 0)
                & (height >= 0)
                & (right <= target.width as c_long)
                & (bottom <= target.height as c_long)
        })
        .unwrap_or(false);
    if !inside {
        return -2;
    }
    let bytes = std::slice::from_raw_parts(data, (*info).bytes_per_pixel() as usize);
    vnc::fill_pixel(
        target,
        bytes,
        &*info,
        x as usize,
        y as usize,
        width as usize,
        height as usize,
    );
    0
}

#[export_name = "tinycv_image_map_raw_data"]
pub unsafe extern "C" fn image_map_raw_data(
    image: *mut Image,
    data: *const c_uchar,
    data_len: size_t,
    x: c_uint,
    y: c_uint,
    width: c_uint,
    height: c_uint,
    info: *mut VncInfo,
) -> c_int {
    if info.is_null() {
        return -2;
    }
    let needed = (width as usize)
        .checked_mul(height as usize)
        .and_then(|pixels| pixels.checked_mul((*info).bytes_per_pixel() as usize));
    let Some(needed) = needed else {
        return -1;
    };
    let Some(right) = x.checked_add(width) else {
        return -2;
    };
    let Some(bottom) = y.checked_add(height) else {
        return -2;
    };
    let target = &mut *image;
    if right as usize > target.width || bottom as usize > target.height {
        return -2;
    }
    if data_len < needed {
        return -1;
    }
    let bytes = std::slice::from_raw_parts(data, needed);
    vnc::map_raw_data(
        &mut *image,
        bytes,
        x as usize,
        y as usize,
        width as usize,
        height as usize,
        &*info,
    );
    0
}

#[export_name = "tinycv_image_map_raw_data_rgb555"]
pub unsafe extern "C" fn image_map_raw_data_rgb555(
    image: *mut Image,
    data: *const c_uchar,
    data_len: size_t,
) -> c_int {
    let target = &mut *image;
    let needed = target.pixels() * 2;
    if data_len < needed {
        return -1;
    }
    let bytes = std::slice::from_raw_parts(data, needed);
    vnc::map_raw_data_rgb555(target, bytes);
    0
}

#[export_name = "tinycv_image_map_raw_data_uyvy"]
pub unsafe extern "C" fn image_map_raw_data_uyvy(
    image: *mut Image,
    data: *const c_uchar,
    data_len: size_t,
) -> c_int {
    let target = &mut *image;
    let needed = target.pixels() * 2;
    if data_len < needed {
        return -1;
    }
    let bytes = std::slice::from_raw_parts(data, needed);
    vnc::map_raw_data_uyvy(target, bytes);
    0
}

#[export_name = "tinycv_image_map_raw_data_zrle"]
pub unsafe extern "C" fn image_map_raw_data_zrle(
    image: *mut Image,
    x: c_long,
    y: c_long,
    w: c_long,
    h: c_long,
    info: *mut VncInfo,
    data: *mut c_uchar,
    len: size_t,
) -> c_long {
    if info.is_null() {
        return -2;
    }
    let bytes = std::slice::from_raw_parts(data, len);
    let target = &mut *image;
    let decoded = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        vnc::map_raw_data_zrle(target, x, y, w, h, &*info, bytes)
    }));
    match decoded {
        Ok(Ok(used)) => used,
        Ok(Err(vnc::ZrleError::Geometry)) => -2,
        Ok(Err(vnc::ZrleError::Truncated)) | Err(_) => -3,
    }
}

#[export_name = "tinycv_image_map_raw_data_ast2100"]
pub unsafe extern "C" fn image_map_raw_data_ast2100(
    image: *mut Image,
    data: *const c_uchar,
    len: size_t,
) {
    let bytes = std::slice::from_raw_parts(data, len);
    ast2100::decode(&mut *image, bytes);
}

// ---- memory -----------------------------------------------------------------

#[export_name = "tinycv_vncinfo_destroy"]
pub unsafe extern "C" fn vncinfo_destroy(info: *mut VncInfo) {
    if !info.is_null() {
        drop(unsafe { Box::from_raw(info) });
    }
}

/// Releases a buffer `image_ppm` or a caller-filled search result returned.
#[export_name = "tinycv_free"]
pub unsafe extern "C" fn free_buffer(pointer: *mut std::os::raw::c_void) {
    unsafe { libc::free(pointer) };
}

// ---- descriptor passing (ported from the XS helpers) ------------------------

/// Sends `len` bytes with a control section carrying `fd` (SCM_RIGHTS). Perl
/// buffering is not involved, so the caller writes to the socket with `syswrite`.
#[export_name = "tinycv_send_with_fd"]
pub unsafe extern "C" fn send_with_fd(
    socket: c_int,
    buf: *const c_char,
    len: size_t,
    fd: c_int,
) -> c_int {
    let mut iov = libc::iovec {
        iov_base: buf as *mut std::os::raw::c_void,
        iov_len: len,
    };
    let space = unsafe { libc::CMSG_SPACE(std::mem::size_of::<c_int>() as u32) } as usize;
    let mut control = vec![0u8; space];
    let mut message: libc::msghdr = unsafe { std::mem::zeroed() };
    message.msg_iov = &mut iov;
    message.msg_iovlen = 1;
    message.msg_control = control.as_mut_ptr() as *mut std::os::raw::c_void;
    message.msg_controllen = control.len();
    let header = unsafe { libc::CMSG_FIRSTHDR(&message) };
    unsafe {
        (*header).cmsg_level = libc::SOL_SOCKET;
        (*header).cmsg_type = libc::SCM_RIGHTS;
        (*header).cmsg_len = libc::CMSG_LEN(std::mem::size_of::<c_int>() as u32) as usize;
        std::ptr::copy_nonoverlapping(
            &fd as *const c_int as *const u8,
            libc::CMSG_DATA(header),
            std::mem::size_of::<c_int>(),
        );
        libc::sendmsg(socket, &message, 0) as c_int
    }
}

#[export_name = "tinycv_set_socket_timeout"]
pub unsafe extern "C" fn set_socket_timeout(socket: c_int, seconds: c_long) -> c_int {
    let timeval = libc::timeval {
        tv_sec: seconds as libc::time_t,
        tv_usec: 0,
    };
    unsafe {
        let receive = libc::setsockopt(
            socket,
            libc::SOL_SOCKET,
            libc::SO_RCVTIMEO,
            &timeval as *const libc::timeval as *const std::os::raw::c_void,
            std::mem::size_of::<libc::timeval>() as libc::socklen_t,
        );
        let send = libc::setsockopt(
            socket,
            libc::SOL_SOCKET,
            libc::SO_SNDTIMEO,
            &timeval as *const libc::timeval as *const std::os::raw::c_void,
            std::mem::size_of::<libc::timeval>() as libc::socklen_t,
        );
        if receive != 0 {
            receive
        } else {
            send
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn solid(width: usize, height: usize, pixel: [u8; 3]) -> Image {
        let mut image = Image::new(width, height);
        image.fill_rect(0, 0, width, height, pixel);
        image
    }

    #[test]
    fn image_dimensions_and_pixels() {
        let mut image = Image::new(3, 2);
        assert_eq!(image.pixels(), 6);
        assert_eq!(image.bgr.len(), 18);
        image.set(1, 1, [7, 8, 9]);
        assert_eq!(image.get(1, 1), [7, 8, 9]);
        assert_eq!(image.row(0).len(), 9);
        assert_eq!(image.row_mut(1)[3..6], [7, 8, 9]);
    }

    #[test]
    fn image_copy_rect_and_blend() {
        let mut image = solid(4, 4, [1, 2, 3]);
        let copy = image.copy_rect(1, 1, 2, 2);
        assert_eq!((copy.width, copy.height), (2, 2));
        assert_eq!(copy.get(0, 0), [1, 2, 3]);

        let source = solid(2, 2, [9, 8, 7]);
        image.blend(&source, 2, 2);
        assert_eq!(image.get(2, 2), [9, 8, 7]);
        assert_eq!(image.get(3, 3), [9, 8, 7]);
        assert_eq!(image.get(0, 0), [1, 2, 3]);
    }

    #[test]
    fn image_threshold_splits_on_the_integer_mean() {
        let image = solid(2, 1, [0, 0, 0]);
        let mut bright = solid(2, 1, [10, 20, 30]);
        bright.threshold(19);
        assert_eq!(bright.get(0, 0), [255, 255, 255]);
        let mut dark = solid(2, 1, [10, 20, 30]);
        dark.threshold(20);
        assert_eq!(dark.get(0, 0), [0, 0, 0]);
        let mut untouched = image;
        untouched.threshold(0);
        assert_eq!(untouched.get(0, 0), [0, 0, 0]);
    }

    #[test]
    fn image_avg_color_is_red_green_blue() {
        let image = solid(2, 2, [0, 255, 0]);
        assert_eq!(image.avg_color(), [0.0, 1.0, 0.0]);
    }

    #[test]
    fn differs_compares_size_before_pixels() {
        let tall = solid(2, 2, [0, 0, 0]);
        let short = solid(2, 1, [0, 0, 0]);
        let wide = solid(1, 2, [0, 0, 0]);
        assert!(tall.differs(&short, 255));
        assert!(tall.differs(&wide, 255));
        assert!(!tall.differs(&solid(2, 2, [0, 0, 0]), 0));
    }

    #[test]
    fn zrle_grows_one_dimension() {
        let info = VncInfo::new(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
        let stream = [1u8, 1, 2, 3];
        let mut wider = Image::new(2, 1);
        assert!(vnc::map_raw_data_zrle(&mut wider, 0, 0, 4, 1, &info, &stream).is_ok());
        assert_eq!((wider.width, wider.height), (4, 1));
        let mut taller = Image::new(4, 1);
        assert!(vnc::map_raw_data_zrle(&mut taller, 0, 0, 4, 2, &info, &stream).is_ok());
        assert_eq!((taller.width, taller.height), (4, 2));
    }

    #[test]
    fn zrle_palette_run_stops_short() {
        let info = VncInfo::new(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
        let stream = [130u8, 1, 2, 3, 4, 5, 6, 0x80, 0x00, 0x01, 0x01, 0x00];
        let mut image = Image::new(2, 2);
        assert!(vnc::map_raw_data_zrle(&mut image, 0, 0, 2, 2, &info, &stream).is_ok());
        assert_eq!(image.get(0, 0), [1, 2, 3]);
        assert_eq!(image.get(0, 1), [4, 5, 6]);
    }

    #[test]
    fn image_abs_diff_and_differs() {
        let a = solid(1, 1, [10, 20, 30]);
        let b = solid(1, 1, [11, 25, 30]);
        assert_eq!(a.abs_diff(&b).get(0, 0), [1, 5, 0]);
        assert!(a.differs(&b, 4));
        assert!(!a.differs(&b, 5));
        assert!(!a.differs(&a, 0));
        assert!(a.differs(&solid(2, 1, [10, 20, 30]), 0));
    }

    #[test]
    fn ppm_round_trip_swaps_to_rgb() {
        let image = solid(2, 1, [1, 2, 3]);
        let encoded = image.to_ppm();
        assert!(encoded.starts_with(b"P6\n2 1\n255\n"));
        assert_eq!(&encoded[encoded.len() - 6..], &[3, 2, 1, 3, 2, 1]);
        let decoded = Image::from_ppm(&encoded).unwrap();
        assert_eq!(decoded.bgr, image.bgr);
    }

    #[test]
    fn ppm_ascii_and_comments() {
        let decoded = Image::from_ppm(b"P3\n# a comment\n1 1\n255\n10 20 30\n").unwrap();
        assert_eq!(decoded.get(0, 0), [30, 20, 10]);
    }

    #[test]
    fn ppm_reports_every_malformed_header() {
        assert!(Image::from_ppm(b"").is_none());
        assert!(Image::from_ppm(b"P6\nwide 1\n255\n").is_none());
        assert!(Image::from_ppm(b"P6\n1 high\n255\n").is_none());
        assert!(Image::from_ppm(b"P6\n1 1\ndeep\n").is_none());
        assert!(Image::from_ppm(b"P6\n\xff 1\n255\nabc").is_none());
        assert!(Image::from_ppm(b"P6 1 1 255").is_none());
        assert!(Image::from_ppm(b"P6 4294967296 4294967296 255\n").is_none());
        assert!(Image::from_ppm(b"P3 1 1 255\n").is_none());
        assert!(Image::from_ppm(b"P3 2 1 255\n1 2 3\n").is_none());
        assert!(Image::from_ppm(b"P6 4611686018427387904 2 255\n").is_none());
        assert!(Image::from_ppm(b"P6 6148914691236517205 1 255\n").is_none());
        assert!(Image::from_ppm(b"P3 4294967296 4294967296 255\n").is_none());
    }

    #[test]
    fn ppm_ascii_decodes_several_pixels() {
        let decoded = Image::from_ppm(b"P3 2 1 255\n10 20 30 40 50 60\n").unwrap();
        assert_eq!(decoded.get(0, 0), [30, 20, 10]);
        assert_eq!(decoded.get(1, 0), [60, 50, 40]);
    }

    #[test]
    fn ppm_rejects_unsupported_streams() {
        assert!(Image::from_ppm(b"P4\n1 1\n255\n").is_none());
        assert!(Image::from_ppm(b"P6\n1 1\n15\n").is_none());
        assert!(Image::from_ppm(b"P6\n1 1\n255\n").is_none());
        assert!(Image::from_ppm(b"P6\n999999999999 999999999999\n255\n").is_none());
    }

    #[test]
    #[should_panic(expected = "raw buffer does not match the image size")]
    fn from_raw_rejects_a_short_buffer() {
        Image::from_raw(2, 2, vec![0; 3]);
    }

    #[test]
    fn copy_to_c_yields_a_readable_heap_block() {
        let empty = copy_to_c(&[]);
        assert!(!empty.is_null());
        unsafe { libc::free(empty as *mut std::os::raw::c_void) };
        let filled = copy_to_c(&[1u8, 2, 3]);
        assert_eq!(unsafe { std::slice::from_raw_parts(filled, 3) }, [1, 2, 3]);
        unsafe { libc::free(filled as *mut std::os::raw::c_void) };
    }

    #[test]
    fn vnc_info_colour_map_and_pixel_widths() {
        let mut info = VncInfo::new(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
        assert_eq!(info.bytes_per_pixel(), 4);
        info.set_colour(3, 10, 20, 30);
        assert_eq!(info.colour(3), [30, 20, 10]);
        let mut offset = 0;
        assert_eq!(
            info.read_pixel(&[0x10, 0x20, 0x30, 0x00], &mut offset),
            [0x10, 0x20, 0x30]
        );
        assert_eq!(offset, 4);

        let palette = VncInfo::new(false, false, 1, 0xff, 16, 0xff, 8, 0xff, 0);
        let mut offset = 0;
        assert_eq!(palette.read_pixel(&[0, 1], &mut offset), [0, 0, 0]);
        assert_eq!(offset, 1);
        assert_eq!(palette.read_cpixel(&[0, 1], &mut offset), [0, 0, 0]);
        assert_eq!(offset, 2);

        let little_endian = VncInfo::new(false, true, 2, 0xf800, 11, 0x07e0, 5, 0x001f, 0);
        let big_endian = VncInfo::new(true, true, 2, 0xf800, 11, 0x07e0, 5, 0x001f, 0);
        let mut offset = 0;
        let plain = little_endian.read_pixel(&[0x1f, 0x00], &mut offset);
        let mut offset = 0;
        let swapped = big_endian.read_pixel(&[0x00, 0x1f], &mut offset);
        assert_eq!(plain, swapped);
        let mut offset = 0;
        let plain = little_endian.read_cpixel(&[0x1f, 0x00], &mut offset);
        let mut offset = 0;
        let swapped = big_endian.read_cpixel(&[0x00, 0x1f], &mut offset);
        assert_eq!(plain, swapped);
        assert_eq!(offset, 2);

        let three = VncInfo::new(false, true, 3, 0xff, 16, 0xff, 8, 0xff, 0);
        let mut offset = 0;
        assert_eq!(three.read_pixel(&[1, 2, 3], &mut offset), [1, 2, 3]);
        let mut offset = 0;
        assert_eq!(three.read_cpixel(&[1, 2, 3], &mut offset), [1, 2, 3]);
    }

    #[test]
    fn zrle_rejects_negative_geometry_and_reads_two_byte_pixels() {
        let info = VncInfo::new(false, true, 2, 0xf800, 11, 0x07e0, 5, 0x001f, 0);
        let mut image = Image::new(2, 2);
        let stream = [1u8, 0x1f, 0x00];
        assert_eq!(
            vnc::map_raw_data_zrle(&mut image, 0, 0, 1, 1, &info, &stream),
            Ok(3)
        );
        for (x, y, w, h) in [(-1, 0, 1, 1), (0, -1, 1, 1), (0, 0, -1, 1), (0, 0, 1, -1)] {
            assert_eq!(
                vnc::map_raw_data_zrle(&mut image, x, y, w, h, &info, &stream),
                Err(vnc::ZrleError::Geometry)
            );
        }
        for (w, h) in [
            (i64::MAX, 1),
            (65_535, 65_535),
            (1 << 40, 1 << 40),
            (1, 65_535),
            (4_098, 4_098),
        ] {
            assert_eq!(
                vnc::map_raw_data_zrle(&mut image, 0, 0, w, h, &info, &stream),
                Err(vnc::ZrleError::Geometry)
            );
        }
    }

    #[test]
    fn failed_zrle_restores_the_updated_rectangle() {
        let info = VncInfo::new(false, true, 2, 0xf800, 11, 0x07e0, 5, 0x001f, 0);
        let mut image = solid(65, 1, [7, 7, 7]);
        let before = image.bgr.clone();
        let stream = [1u8, 0x1f, 0x00];
        assert_eq!(
            vnc::map_raw_data_zrle(&mut image, 0, 0, 65, 1, &info, &stream),
            Err(vnc::ZrleError::Truncated)
        );
        assert_eq!(image.bgr, before);
    }

    #[test]
    fn zrle_grows_a_small_image() {
        let info = VncInfo::new(false, true, 4, 0xff0000, 16, 0x00ff00, 8, 0x0000ff, 0);
        let mut image = Image::new(1, 1);
        let stream = vec![1u8, 1, 2, 3];
        let used = vnc::map_raw_data_zrle(&mut image, 0, 0, 4, 4, &info, &stream);
        assert_eq!(used, Ok(4));
        assert_eq!((image.width, image.height), (4, 4));
        assert_eq!(image.get(3, 3), [1, 2, 3]);
    }

    #[test]
    fn raw_mappers_cover_their_pixel_formats() {
        let info = VncInfo::new(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
        let mut image = Image::new(2, 2);
        vnc::fill_pixel(&mut image, &[0, 0xff, 0, 0], &info, 0, 0, 2, 2);
        assert_eq!(image.get(1, 1), [0, 0xff, 0]);

        let raw: Vec<u8> = (0..4u8)
            .flat_map(|index| [index, index, index, 0])
            .collect();
        vnc::map_raw_data(&mut image, &raw, 0, 0, 2, 2, &info);
        assert_eq!(image.get(0, 0), [0, 0, 0]);
        assert_eq!(image.get(1, 1), [3, 3, 3]);

        vnc::map_raw_data_rgb555(
            &mut image,
            &[0x1f, 0x00, 0xe0, 0x03, 0x00, 0x7c, 0xff, 0x7f],
        );
        assert_eq!(image.get(0, 0), [0xf8, 0, 0]);
        assert_eq!(image.get(1, 0), [0, 0xf8, 0]);
        assert_eq!(image.get(0, 1), [0, 0, 0xf8]);
        assert_eq!(image.get(1, 1), [0xf8, 0xf8, 0xf8]);

        vnc::map_raw_data_uyvy(&mut image, &[128, 100, 128, 200, 128, 50, 128, 250]);
        assert_ne!(image.get(0, 0), image.get(1, 0));
    }

    #[test]
    fn accessors_and_ppm_export() {
        unsafe {
            let image = image_new(4, 3);
            assert_eq!(image_xres(image), 4);
            assert_eq!(image_yres(image), 3);
            let mut length: size_t = 0;
            let ppm = image_ppm(image, &mut length);
            assert!(length > 11);
            free_buffer(ppm as *mut std::os::raw::c_void);
            image_destroy(image);
        }
    }

    #[test]
    fn zrle_runs_and_palette_widths() {
        let info = VncInfo::new(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
        let mut image = Image::new(2, 2);
        let rle = [128u8, 1, 2, 3, 0xff, 1];
        assert!(vnc::map_raw_data_zrle(&mut image, 0, 0, 2, 2, &info, &rle).is_ok());
        assert_eq!(image.get(1, 1), [1, 2, 3]);

        let short_runs = [128u8, 1, 2, 3, 1, 4, 5, 6, 1];
        assert!(vnc::map_raw_data_zrle(&mut image, 0, 0, 2, 2, &info, &short_runs).is_ok());
        assert_eq!(image.get(0, 0), [1, 2, 3]);
        assert_eq!(image.get(1, 1), [4, 5, 6]);

        let packed_palette = [130u8, 1, 2, 3, 4, 5, 6, 0x80, 0xff, 1];
        assert!(vnc::map_raw_data_zrle(&mut image, 0, 0, 2, 2, &info, &packed_palette).is_ok());
        assert_eq!(image.get(1, 1), [1, 2, 3]);

        let four_bit_palette = [
            5u8, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 0x10, 0x01,
        ];
        let mut wide = Image::new(2, 2);
        assert!(vnc::map_raw_data_zrle(&mut wide, 0, 0, 2, 2, &info, &four_bit_palette).is_ok());
        assert_eq!(wide.get(0, 0), [4, 5, 6]);
        assert_eq!(wide.get(1, 0), [1, 2, 3]);

        let two_bit_palette = [3u8, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0x1a, 0x00];
        let mut five = Image::new(5, 1);
        assert!(vnc::map_raw_data_zrle(&mut five, 0, 0, 5, 1, &info, &two_bit_palette).is_ok());
        assert_eq!(five.get(0, 0), [1, 2, 3]);
        assert_eq!(five.get(4, 0), [1, 2, 3]);
    }

    #[test]
    fn read_cpixel_of_three_byte_pixels_converts_endianness() {
        let info = VncInfo::new(true, true, 3, 0xff, 16, 0xff, 8, 0xff, 0);
        let mut offset = 0;
        assert_eq!(info.read_cpixel(&[1, 2, 3], &mut offset), [3, 2, 1]);
    }

    #[test]
    fn expect_equal_passes_on_equal_values() {
        corpus::expect_equal("function", "input", 1, 1);
    }

    #[test]
    #[should_panic(expected = "differential mismatch in function on input")]
    fn expect_equal_panics_on_a_difference() {
        corpus::expect_equal("function", "input", 1, 2);
    }

    #[test]
    #[should_panic(expected = "differential mismatch in image_write on mismatch")]
    fn compare_image_panics_on_different_pixels() {
        unsafe {
            let left = image_new(1, 1);
            let right = image_new(1, 1);
            (*right).set(0, 0, [1, 2, 3]);
            corpus::expect_equal(
                "image_write",
                "mismatch",
                corpus::rust_image(left),
                corpus::rust_image(right),
            );
            image_destroy(left);
            image_destroy(right);
        }
    }

    #[test]
    fn corpus_runs() {
        corpus::run_differential_corpus();
    }
}

#[cfg(test)]
mod abi_tests {
    //! The plain C ABI the Perl and Python bindings load: every exported symbol
    //! answers with `c_*` and pointer arguments only.
    use super::*;
    use std::ffi::CString;

    #[test]
    fn thread_knobs_answer() {
        assert_eq!(opencv_default_thread_count(), 1);
        create_opencv_threads(2);
    }

    #[test]
    fn lifecycle_pixels_and_statistics() {
        unsafe {
            let image = image_new(8, 8);
            assert_eq!(image_xres(image), 8);
            assert_eq!(image_yres(image), 8);
            let copy = image_copy(image);
            assert_eq!(image_similarity(copy, image), 1000000.0);
            image_destroy(copy);

            image_replacerect(image, -1, 1, 4, 4);
            image_replacerect(image, 0, 8, 4, 4);
            image_replacerect(image, 1, 1, 4, 4);
            assert!(image_copyrect(image, -1, 1, 4, 4).is_null());
            assert!(image_copyrect(image, 0, -1, 4, 4).is_null());
            assert!(image_copyrect(image, 0, 8, 4, 4).is_null());
            let rect = image_copyrect(image, 1, 1, 4, 4);
            assert!(!rect.is_null());
            image_destroy(rect);

            image_threshold(image, 10);
            let (mut b, mut g, mut r) = (0, 0, 0);
            image_get_pixel(image, 2, 2, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (255, 255, 255));

            let mut average = [0.0f32; 3];
            image_avgcolor(image, average.as_mut_ptr());
            assert_eq!(average, [0.25, 0.25, 0.25]);

            let other = image_new(8, 8);
            image_blend_image(other, image, 0, 0);
            assert!(!image_differ(other, image, 0));
            let diff = image_absdiff(other, image);
            image_destroy(diff);
            image_destroy(other);

            let scaled = image_scale(image, 4, 4);
            assert_eq!(image_xres(scaled), 4);
            image_destroy(scaled);
            image_destroy(image);
        }
    }

    #[test]
    fn ppm_buffer_round_trips_through_the_caller() {
        unsafe {
            let image = image_new(3, 2);
            let mut length: size_t = 0;
            let ppm = image_ppm(image, &mut length);
            let bytes = std::slice::from_raw_parts(ppm, length).to_vec();
            assert!(bytes.starts_with(b"P6\n3 2\n255\n"));
            let decoded = image_from_ppm(bytes.as_ptr(), length);
            assert_eq!(image_xres(decoded), 3);
            image_destroy(decoded);
            free_buffer(ppm as *mut std::os::raw::c_void);
            image_destroy(image);
        }
    }

    #[test]
    fn file_io_reports_missing_inputs() {
        unsafe {
            let image = image_new(2, 2);
            let path = CString::new("/tmp/os-autoinst-core-abi-test.png").unwrap();
            assert_eq!(image_write(image, path.as_ptr()), 1);
            let read_back = image_read(path.as_ptr());
            assert!(!read_back.is_null());
            image_destroy(read_back);
            libc::unlink(path.as_ptr());

            let unsupported = CString::new("/tmp/os-autoinst-core-abi-test.gif").unwrap();
            assert_eq!(image_write(image, unsupported.as_ptr()), -1);
            let empty = image_new(0, 0);
            assert_eq!(image_write(empty, unsupported.as_ptr()), -2);
            image_destroy(empty);
            let unwritable = CString::new("/nonexistent/os-autoinst-core.png").unwrap();
            assert_eq!(image_write(image, unwritable.as_ptr()), 0);
            image_destroy(image);

            let missing = CString::new("/nonexistent/os-autoinst-core.png").unwrap();
            assert!(image_read(missing.as_ptr()).is_null());
        }
    }

    #[test]
    fn search_reports_matches_and_rejections() {
        unsafe {
            let scene = image_new(8, 8);
            let needle = image_copy(scene);
            let mut similarity: c_double = 0.0;
            let mut found = [0 as c_int; 2];
            let mut count: size_t = 0;
            image_search(
                scene,
                needle,
                0,
                0,
                4,
                4,
                1,
                &mut similarity,
                found.as_mut_ptr(),
                &mut count,
            );
            assert_eq!(count, 2);
            assert_eq!(found, [0, 0]);
            assert_eq!(similarity, 1.0);

            image_search(
                scene,
                needle,
                0,
                0,
                9,
                9,
                1,
                &mut similarity,
                found.as_mut_ptr(),
                &mut count,
            );
            assert_eq!(count, 2);
            assert_eq!(similarity, 0.0);

            let empty = image_new(0, 0);
            image_search(
                empty,
                needle,
                0,
                0,
                1,
                1,
                0,
                &mut similarity,
                found.as_mut_ptr(),
                &mut count,
            );
            assert_eq!(count, 0);
            image_destroy(empty);
            image_destroy(needle);
            image_destroy(scene);
        }
    }

    #[test]
    fn vnc_colour_maps_and_raw_data() {
        unsafe {
            let info = image_vncinfo(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
            image_set_vnc_color(info, 1, 10, 20, 30);
            let (mut b, mut g, mut r) = (0, 0, 0);
            image_get_vnc_color(info, 1, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (30, 20, 10));

            let target = image_new(8, 8);
            image_fill_pixel(target, [0u8, 0, 0, 0].as_ptr(), 4, info, 0, 0, 2, 2);
            image_fill_pixel(target, [0u8, 0, 0, 0].as_ptr(), 4, info, -1, 0, 2, 2);
            image_fill_pixel(target, [0u8, 0, 0, 0].as_ptr(), 4, info, 0, -1, 2, 2);
            image_fill_pixel(target, [0u8, 0, 0, 0].as_ptr(), 4, info, 0, 8, 2, 2);
            let raw = vec![0u8; 8 * 8 * 4];
            image_map_raw_data(target, raw.as_ptr(), raw.len(), 0, 0, 8, 8, info);
            let rgb555 = [0u8; 8 * 8 * 2];
            image_map_raw_data_rgb555(target, rgb555.as_ptr(), rgb555.len());
            image_map_raw_data_uyvy(target, rgb555.as_ptr(), rgb555.len());
            let mut zrle = vec![1u8, 0, 0, 0, 0];
            let used =
                image_map_raw_data_zrle(target, 0, 0, 2, 2, info, zrle.as_mut_ptr(), zrle.len());
            assert_eq!(used, 4);
            let ast = [0u8, 0, 0, 0];
            image_map_raw_data_ast2100(target, ast.as_ptr(), ast.len());
            image_destroy(target);
            vncinfo_destroy(info);
        }
    }

    #[test]
    fn null_pixel_format_is_rejected() {
        unsafe {
            let image = image_new(4, 4);
            let pixel = [0u8; 4];
            let raw = [0u8; 64];
            let mut zrle = vec![1u8, 0, 0, 0, 0];
            let info = std::ptr::null_mut();
            assert_eq!(
                image_fill_pixel(image, pixel.as_ptr(), pixel.len(), info, 0, 0, 1, 1),
                -2
            );
            assert_eq!(
                image_map_raw_data(image, raw.as_ptr(), raw.len(), 0, 0, 1, 1, info),
                -2
            );
            assert_eq!(
                image_map_raw_data_zrle(image, 0, 0, 1, 1, info, zrle.as_mut_ptr(), zrle.len()),
                -2
            );
            image_destroy(image);
        }
    }

    #[test]
    fn short_buffers_and_out_of_range_pixels_are_rejected_without_reading() {
        unsafe {
            let image = image_new(4, 4);
            let info = image_vncinfo(false, true, 4, 0xff, 16, 0xff, 8, 0xff, 0);
            let short = [0u8; 4];
            assert_eq!(
                image_map_raw_data(image, short.as_ptr(), short.len(), 0, 0, 4, 4, info),
                -1
            );
            assert_eq!(
                image_map_raw_data(
                    image,
                    short.as_ptr(),
                    short.len(),
                    0,
                    0,
                    65_536,
                    65_536,
                    info
                ),
                -2
            );
            assert_eq!(
                image_map_raw_data(
                    image,
                    short.as_ptr(),
                    short.len(),
                    0,
                    0,
                    c_uint::MAX,
                    c_uint::MAX,
                    info
                ),
                -1
            );
            let full = [0u8; 64];
            assert_eq!(
                image_map_raw_data(image, full.as_ptr(), full.len(), 3, 3, 4, 4, info),
                -2
            );
            assert_eq!(
                image_map_raw_data(image, full.as_ptr(), full.len(), c_uint::MAX, 0, 1, 1, info),
                -2
            );
            assert_eq!(
                image_map_raw_data(image, full.as_ptr(), full.len(), 0, c_uint::MAX, 1, 1, info),
                -2
            );
            assert_eq!(
                image_map_raw_data(image, full.as_ptr(), full.len(), 0, 3, 1, 4, info),
                -2
            );
            assert_eq!(
                image_fill_pixel(image, short.as_ptr(), 0, info, 0, 0, 1, 1),
                -1
            );
            let pixel = [0u8; 4];
            assert_eq!(
                image_fill_pixel(image, pixel.as_ptr(), 4, info, 0, 0, -5, 1),
                -2
            );
            assert_eq!(
                image_fill_pixel(image, pixel.as_ptr(), 4, info, 4, 0, 1, 1),
                -2
            );
            assert_eq!(
                image_fill_pixel(image, pixel.as_ptr(), 4, info, 0, 3, 1, 4),
                -2
            );
            assert_eq!(
                image_fill_pixel(image, pixel.as_ptr(), 4, info, 0, 0, 2, 2),
                0
            );
            assert_eq!(image_replacerect(image, 0, 0, -1, 1), -2);
            assert_eq!(image_replacerect(image, 0, 0, 1, -1), -2);
            assert_eq!(image_replacerect(image, 0, 0, c_long::MAX, 1), -2);
            assert_eq!(image_replacerect(image, 0, 0, 1, 1), 0);
            assert!(image_copyrect(image, 0, 0, -1, 1).is_null());
            assert!(image_copyrect(image, 0, 0, 4, -1).is_null());
            assert!(image_copyrect(image, 0, 0, c_long::MAX, 1).is_null());
            let source = image_new(2, 2);
            assert_eq!(image_blend_image(image, source, 9, 9), -2);
            assert_eq!(image_blend_image(image, source, -1, 0), -2);
            assert_eq!(image_blend_image(image, source, 0, -1), -2);
            assert_eq!(image_blend_image(image, source, -5, -5), -2);
            assert_eq!(image_blend_image(image, source, 0, 0), 0);
            image_destroy(source);
            let mut truncated = vec![1u8];
            assert_eq!(
                image_map_raw_data_zrle(image, 0, 0, 2, 2, info, truncated.as_mut_ptr(), 1),
                -3
            );
            let mut big = vec![0u8; 8];
            assert_eq!(
                image_map_raw_data_zrle(
                    image,
                    0,
                    0,
                    65_535,
                    65_535,
                    info,
                    big.as_mut_ptr(),
                    big.len()
                ),
                -2
            );
            assert_eq!(image_map_raw_data_rgb555(image, short.as_ptr(), 0), -1);
            assert_eq!(image_map_raw_data_uyvy(image, short.as_ptr(), 0), -1);
            let (mut b, mut g, mut r) = (1, 1, 1);
            image_get_pixel(image, -1, 0, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (0, 0, 0));
            image_get_pixel(image, 4, 0, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (0, 0, 0));
            image_get_pixel(image, 0, 4, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (0, 0, 0));
            image_get_pixel(image, 0, -1, &mut b, &mut g, &mut r);
            assert_eq!((b, g, r), (0, 0, 0));
            image_destroy(std::ptr::null_mut());
            vncinfo_destroy(std::ptr::null_mut());
            vncinfo_destroy(info);
            image_destroy(image);
        }
    }

    #[test]
    fn send_with_fd_passes_the_descriptor() {
        unsafe {
            let mut pair = [0 as c_int; 2];
            let ok = libc::socketpair(libc::AF_UNIX, libc::SOCK_STREAM, 0, pair.as_mut_ptr());
            assert_eq!(ok, 0);
            let message = CString::new("echo").unwrap();
            let sent = send_with_fd(pair[0], message.as_ptr(), 4, pair[1]);
            assert_eq!(sent, 4);
            let mut buffer = [0u8; 16];
            let mut control = [0u8; 64];
            let mut iov = libc::iovec {
                iov_base: buffer.as_mut_ptr() as *mut std::os::raw::c_void,
                iov_len: buffer.len(),
            };
            let mut received: libc::msghdr = std::mem::zeroed();
            received.msg_iov = &mut iov;
            received.msg_iovlen = 1;
            received.msg_control = control.as_mut_ptr() as *mut std::os::raw::c_void;
            received.msg_controllen = control.len();
            let count = libc::recvmsg(pair[1], &mut received, 0);
            assert_eq!(&buffer[..count as usize], b"echo");
            let header = libc::CMSG_FIRSTHDR(&received);
            assert!(!header.is_null());
            assert_eq!((*header).cmsg_type, libc::SCM_RIGHTS);
            libc::close(pair[0]);
            libc::close(pair[1]);
        }
    }

    #[test]
    fn set_socket_timeout_applies_and_reports_errors() {
        unsafe {
            let mut pair = [0 as c_int; 2];
            let ok = libc::socketpair(libc::AF_UNIX, libc::SOCK_STREAM, 0, pair.as_mut_ptr());
            assert_eq!(ok, 0);
            assert_eq!(set_socket_timeout(pair[0], 5), 0);
            assert_ne!(set_socket_timeout(-1, 5), 0);
            libc::close(pair[0]);
            libc::close(pair[1]);
        }
    }
}
