// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! The differential corpus: every operation runs against the C++ implementation
//! and this one, and images, vectors and scalars are compared byte for byte.

use crate::golden::digest;
use crate::golden::*;
use crate::image::Image;
use crate::vnc::VncInfo;
use libc::{c_double, c_int, c_long, c_uchar, c_uint, size_t};
use std::ffi::CString;
use std::path::Path;

/// One comparison site for scalars, vectors and pixels: any difference names the
/// function and the input class and aborts the run.
pub fn expect_equal<T: PartialEq + std::fmt::Debug>(
    function: &str,
    input: &str,
    legacy: T,
    rust: T,
) {
    if legacy == rust {
        return;
    }
    eprintln!("MISMATCH in {function} on {input}:\n legacy: {legacy:?}\n rust:   {rust:?}");
    panic!("differential mismatch in {function} on {input}");
}

pub unsafe fn rust_image(image: *mut Image) -> (c_long, c_long, String) {
    let image = &*image;
    (
        image.width as c_long,
        image.height as c_long,
        digest(image.width as c_long, image.height as c_long, &image.bgr),
    )
}

pub unsafe fn legacy_image(image: *mut LegacyImage) -> (c_long, c_long, String) {
    unsafe { legacy_raster(image) }
}

pub unsafe fn compare_image(
    function: &str,
    input: &str,
    legacy: *mut LegacyImage,
    rust: *mut Image,
) {
    expect_equal(function, input, legacy_image(legacy), rust_image(rust));
}

/// Repository-relative path, so the corpus also runs from `cargo test`.
fn repo_path(relative: &str) -> String {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .join(relative)
        .to_string_lossy()
        .into_owned()
}

/// Per-process scratch directory for files both implementations must read.
struct ScratchDir {
    path: std::path::PathBuf,
}

impl ScratchDir {
    fn new() -> ScratchDir {
        let path = std::env::temp_dir().join(format!("tinycv-differential-{}", std::process::id()));
        std::fs::create_dir_all(&path).expect("create the corpus scratch directory");
        ScratchDir { path }
    }
}

impl Drop for ScratchDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.path);
    }
}

fn legacy_from_pixels(width: c_long, height: c_long, pixels: &[u8]) -> *mut LegacyImage {
    unsafe {
        let image = legacy_image_new(width, height);
        legacy_image_set_raw(image, pixels.as_ptr(), pixels.len());
        image
    }
}

fn rust_from_pixels(width: c_long, height: c_long, pixels: &[u8]) -> *mut Image {
    Box::into_raw(Box::new(Image::from_raw(
        width as usize,
        height as usize,
        pixels.to_vec(),
    )))
}

fn gradient(width: c_long, height: c_long) -> Vec<u8> {
    (0..(width * height) as usize)
        .flat_map(|i| {
            let x = (i as c_long % width) as u8;
            let y = (i as c_long / width) as u8;
            [x.wrapping_mul(6), y.wrapping_mul(3), x.wrapping_add(y)]
        })
        .collect()
}

fn pair(width: c_long, height: c_long, pixels: &[u8]) -> (*mut LegacyImage, *mut Image) {
    (
        legacy_from_pixels(width, height, pixels),
        rust_from_pixels(width, height, pixels),
    )
}

fn drop_pair(legacy: *mut LegacyImage, rust: *mut Image) {
    unsafe {
        legacy_image_destroy(legacy);
        crate::image_destroy(rust);
    }
}

#[allow(clippy::too_many_arguments)]
fn compare_search(
    legacy_scene: *mut LegacyImage,
    legacy_needle: *mut LegacyImage,
    rust_scene: *mut Image,
    rust_needle: *mut Image,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
    margin: c_long,
    input: &str,
) {
    unsafe {
        let mut legacy_similarity: c_double = 0.0;
        let (mut legacy_x, mut legacy_y, mut legacy_count) = (0 as c_int, 0 as c_int, 0 as size_t);
        legacy_image_search(
            legacy_scene,
            legacy_needle,
            x,
            y,
            width,
            height,
            margin,
            &mut legacy_similarity,
            &mut legacy_x,
            &mut legacy_y,
            &mut legacy_count,
        );
        let mut rust_similarity: c_double = 0.0;
        let mut found = [0 as c_int; 2];
        let mut rust_count: size_t = 0;
        crate::image_search(
            rust_scene,
            rust_needle,
            x,
            y,
            width,
            height,
            margin,
            &mut rust_similarity,
            found.as_mut_ptr(),
            &mut rust_count,
        );
        expect_equal(
            "image_search",
            input,
            (legacy_count, legacy_x, legacy_y, legacy_similarity),
            (rust_count, found[0], found[1], rust_similarity),
        );
    }
}

fn new_pair(width: c_long, height: c_long) -> (*mut LegacyImage, *mut Image) {
    unsafe {
        (
            legacy_image_new(width, height),
            crate::image_new(width, height),
        )
    }
}

fn legacy_vnc(bytes_per_pixel: u32, true_colour: bool, endian: bool) -> *mut LegacyVncInfo {
    let (mask, shift) = match bytes_per_pixel {
        2 => (0xf800, 0x07e0),
        1 => (0x00e0, 0x001c),
        _ => (0xff0000, 0x00ff00),
    };
    let (red_shift, green_shift) = match bytes_per_pixel {
        2 => (11, 5),
        1 => (5, 2),
        _ => (16, 8),
    };
    unsafe {
        legacy_image_vncinfo(
            endian,
            true_colour,
            bytes_per_pixel as c_uint,
            mask,
            red_shift,
            shift,
            green_shift,
            0x0000ff,
            0,
        )
    }
}

fn rust_vnc(bytes_per_pixel: u32, true_colour: bool, endian: bool) -> *mut VncInfo {
    let (mask, shift) = match bytes_per_pixel {
        2 => (0xf800, 0x07e0),
        1 => (0x00e0, 0x001c),
        _ => (0xff0000, 0x00ff00),
    };
    let (red_shift, green_shift) = match bytes_per_pixel {
        2 => (11, 5),
        1 => (5, 2),
        _ => (16, 8),
    };
    unsafe {
        crate::image_vncinfo(
            endian,
            true_colour,
            bytes_per_pixel,
            mask,
            red_shift,
            shift,
            green_shift,
            0x0000ff,
            0,
        )
    }
}

fn vnc_pair(
    bytes_per_pixel: u32,
    true_colour: bool,
    endian: bool,
) -> (*mut LegacyVncInfo, *mut VncInfo) {
    (
        legacy_vnc(bytes_per_pixel, true_colour, endian),
        rust_vnc(bytes_per_pixel, true_colour, endian),
    )
}

fn drop_vnc_pair(legacy: *mut LegacyVncInfo, rust: *mut VncInfo) {
    unsafe {
        legacy_vncinfo_destroy(legacy);
        drop(Box::from_raw(rust));
    }
}

/// The JPEG golden digest is a libjpeg-turbo value; without the library the
/// comparison is skipped with a reason, but the manifest entries are still
/// consumed so the corpus bookkeeping stays exact.
pub fn run_jpeg_case(library_available: bool) -> usize {
    let jpeg_path = CString::new(repo_path("t/data/frame1.jpeg")).unwrap();
    unsafe {
        let golden = legacy_image_read(jpeg_path.as_ptr());
        let rust = crate::image_read(jpeg_path.as_ptr());
        compare_or_skip(
            "image_read",
            "t/data/frame1.jpeg",
            golden,
            rust,
            library_available,
        );
        legacy_image_destroy(golden);
        crate::image_destroy(rust);
    }
    usize::from(library_available)
}

fn compare_or_skip(
    function: &str,
    input: &str,
    golden: *mut LegacyImage,
    rust: *mut Image,
    enabled: bool,
) {
    if enabled {
        unsafe { compare_image(function, input, golden, rust) };
    } else {
        let _ = unsafe { legacy_raster(golden) };
        eprintln!("SKIP {function} {input}: libturbojpeg is not available, the golden digest is a libjpeg-turbo value");
    }
}

pub fn run_differential_corpus() {
    println!("Running tinycv differential corpus...");
    let mut checks = 0;

    // ---- thread knobs -------------------------------------------------------
    checks += 1;
    unsafe {
        expect_equal(
            "opencv_default_thread_count",
            "default",
            legacy_opencv_default_thread_count() >= 1,
            crate::opencv_default_thread_count() >= 1,
        );
        let mut sigset = std::mem::MaybeUninit::<libc::sigset_t>::uninit();
        libc::sigemptyset(sigset.as_mut_ptr());
        libc::sigaddset(sigset.as_mut_ptr(), libc::SIGCHLD);
        libc::sigaddset(sigset.as_mut_ptr(), libc::SIGTERM);
        libc::pthread_sigmask(libc::SIG_BLOCK, sigset.as_ptr(), std::ptr::null_mut());
        legacy_create_opencv_threads(2);
        crate::create_opencv_threads(2);
    }

    // ---- image_new and image_copy -----------------------------------------
    for (width, height) in [(1, 1), (1, 10), (17, 1), (37, 41), (1024, 768)] {
        let input = format!("{width}x{height}");
        checks += 1;
        let (legacy, rust) = new_pair(width, height);
        unsafe {
            compare_image("image_new", &input, legacy, rust);
            let (legacy_copy, rust_copy) = (legacy_image_copy(legacy), crate::image_copy(rust));
            compare_image("image_copy", &input, legacy_copy, rust_copy);
            legacy_image_destroy(legacy_copy);
            crate::image_destroy(rust_copy);
        }
        drop_pair(legacy, rust);
    }

    // ---- rectangle operations ---------------------------------------------
    for (width, height) in [(50, 50), (100, 100)] {
        let input = format!("{width}x{height}");
        checks += 1;
        let (legacy, rust) = new_pair(width, height);
        unsafe {
            for (x, y, w, h) in [(5, 5, 20, 20), (0, 0, 1, 1), (width - 1, height - 1, 1, 1)] {
                legacy_image_replacerect(legacy, x, y, w, h);
                crate::image_replacerect(rust, x, y, w, h);
            }
            compare_image("image_replacerect", &input, legacy, rust);

            let (legacy_copy, rust_copy) = (
                legacy_image_copyrect(legacy, 5, 5, 20, 20),
                crate::image_copyrect(rust, 5, 5, 20, 20),
            );
            compare_image("image_copyrect", &input, legacy_copy, rust_copy);
            legacy_image_destroy(legacy_copy);
            crate::image_destroy(rust_copy);

            legacy_image_replacerect(legacy, width, 0, 1, 1);
            crate::image_replacerect(rust, width, 0, 1, 1);
            legacy_image_replacerect(legacy, 0, -1, 1, 1);
            crate::image_replacerect(rust, 0, -1, 1, 1);
            compare_image(
                "image_replacerect",
                &format!("{input}_out_of_range"),
                legacy,
                rust,
            );
            expect_equal(
                "image_copyrect",
                &format!("{input}_out_of_range"),
                legacy_image_copyrect(legacy, width, 0, 1, 1).is_null(),
                crate::image_copyrect(rust, width, 0, 1, 1).is_null(),
            );
        }
        drop_pair(legacy, rust);
    }

    // ---- threshold, get_pixel, avgcolor, differ, absdiff ------------------
    let pixels = gradient(40, 40);
    let (legacy, rust) = pair(40, 40, &pixels);
    checks += 1;
    unsafe {
        for level in [-1, 0, 50, 128, 200, 255, 256] {
            let input = format!("level_{level}");
            legacy_image_threshold(legacy, level as c_int);
            crate::image_threshold(rust, level as c_int);
            compare_image("image_threshold", &input, legacy, rust);
        }
        for (x, y) in [(0, 0), (5, 5), (39, 39)] {
            let (mut b, mut g, mut r) = (0, 0, 0);
            legacy_image_get_pixel(legacy, x, y, &mut b, &mut g, &mut r);
            let (mut rust_b, mut rust_g, mut rust_r) = (0, 0, 0);
            crate::image_get_pixel(rust, x, y, &mut rust_b, &mut rust_g, &mut rust_r);
            expect_equal(
                "image_get_pixel",
                &format!("{x},{y}"),
                (b, g, r),
                (rust_b, rust_g, rust_r),
            );
        }
        let (mut r, mut g, mut b) = (0.0f32, 0.0f32, 0.0f32);
        legacy_image_avgcolor(legacy, &mut r, &mut g, &mut b);
        let mut avg = [0.0f32; 3];
        crate::image_avgcolor(rust, avg.as_mut_ptr());
        expect_equal(
            "image_avgcolor",
            "thresholded",
            (r, g, b),
            (avg[0], avg[1], avg[2]),
        );
    }

    let other_pixels = gradient(40, 40)
        .iter()
        .map(|byte| byte.wrapping_add(3))
        .collect::<Vec<u8>>();
    let (legacy_other, rust_other) = pair(40, 40, &other_pixels);
    checks += 1;
    unsafe {
        for maxdiff in [0u8, 1, 10, 255] {
            let input = format!("maxdiff_{maxdiff}");
            expect_equal(
                "image_differ",
                &input,
                legacy_image_differ(legacy, legacy, maxdiff as c_uchar),
                crate::image_differ(rust, rust, maxdiff as c_uchar),
            );
            expect_equal(
                "image_differ",
                &format!("{input}_different"),
                legacy_image_differ(legacy, legacy_other, maxdiff as c_uchar),
                crate::image_differ(rust, rust_other, maxdiff as c_uchar),
            );
        }
        let legacy_diff = legacy_image_absdiff(legacy, legacy_other);
        let rust_diff = crate::image_absdiff(rust, rust_other);
        compare_image("image_absdiff", "gradient", legacy_diff, rust_diff);
        legacy_image_destroy(legacy_diff);
        crate::image_destroy(rust_diff);

        let (legacy_tiny, rust_tiny) = new_pair(1, 1);
        expect_equal(
            "image_differ",
            "unequal_sizes",
            legacy_image_differ(legacy, legacy_tiny, 0),
            crate::image_differ(rust, rust_tiny, 0),
        );
        expect_equal(
            "image_similarity",
            "unequal_sizes",
            legacy_image_similarity(legacy, legacy_tiny),
            crate::image_similarity(rust, rust_tiny),
        );
        expect_equal(
            "image_similarity",
            "identical",
            legacy_image_similarity(legacy, legacy),
            crate::image_similarity(rust, rust),
        );
        expect_equal(
            "image_similarity",
            "different_content",
            legacy_image_similarity(legacy, legacy_other),
            crate::image_similarity(rust, rust_other),
        );
        // equal width, different height: the second size check decides
        let (legacy_short, rust_short) = pair(40, 20, &gradient(40, 20));
        expect_equal(
            "image_similarity",
            "different_height",
            legacy_image_similarity(legacy, legacy_short),
            crate::image_similarity(rust, rust_short),
        );
        drop_pair(legacy_short, rust_short);
        drop_pair(legacy_tiny, rust_tiny);
    }

    // ---- blend ------------------------------------------------------------
    checks += 1;
    {
        let source_pixels = gradient(20, 20);
        let (legacy_source, rust_source) = pair(20, 20, &source_pixels);
        unsafe {
            legacy_image_blend_image(legacy, legacy_source, 10, 10);
            crate::image_blend_image(rust, rust_source, 10, 10);
            compare_image("image_blend_image", "offset_10_10", legacy, rust);
        }
        drop_pair(legacy_source, rust_source);
    }
    drop_pair(legacy_other, rust_other);
    drop_pair(legacy, rust);

    // ---- scale ------------------------------------------------------------
    for (width, height, target_width, target_height) in [
        (60, 60, 30, 30),
        (64, 64, 16, 16),
        (60, 60, 37, 29),
        (100, 80, 33, 21),
        (37, 29, 18, 14),
        (3, 5, 2, 2),
        (30, 30, 60, 60),
        (60, 30, 30, 60),
        (30, 60, 45, 30),
        (5, 5, 10, 5),
        (40, 40, 40, 40),
        (1, 1, 1, 1),
        (1, 1, 2, 2),
    ] {
        let input = format!("{width}x{height}->{target_width}x{target_height}");
        checks += 1;
        let (legacy_scene, rust_scene) = pair(width, height, &gradient(width, height));
        unsafe {
            let legacy_scaled =
                legacy_image_scale(legacy_scene, target_width as c_int, target_height as c_int);
            let rust_scaled =
                crate::image_scale(rust_scene, target_width as c_int, target_height as c_int);
            compare_image("image_scale", &input, legacy_scaled, rust_scaled);
            legacy_image_destroy(legacy_scaled);
            crate::image_destroy(rust_scaled);
        }
        drop_pair(legacy_scene, rust_scene);
    }

    // ---- PPM round trip ---------------------------------------------------
    checks += 1;
    let ppm_pixels = gradient(24, 24);
    let (legacy_ppm_source, rust_ppm_source) = pair(24, 24, &ppm_pixels);
    {
        let rust_ppm = unsafe { (*rust_ppm_source).to_ppm() };
        let legacy_ppm = unsafe {
            let mut len: size_t = 0;
            let bytes = legacy_image_ppm_bytes(legacy_ppm_source, &mut len);
            std::slice::from_raw_parts(bytes, len).to_vec()
        };
        expect_equal("image_ppm", "bytes", legacy_ppm.clone(), rust_ppm.clone());
        expect_equal(
            "image_ppm",
            "rust_header",
            String::from_utf8_lossy(&rust_ppm[..rust_ppm.len() - ppm_pixels.len()]).to_string(),
            "P6\n24 24\n255\n".to_string(),
        );
        unsafe {
            let legacy_decoded = legacy_image_from_ppm(legacy_ppm.as_ptr(), legacy_ppm.len());
            let rust_decoded = crate::image_from_ppm(rust_ppm.as_ptr(), rust_ppm.len());
            compare_image(
                "image_from_ppm",
                "ppm_roundtrip",
                legacy_decoded,
                rust_decoded,
            );
            legacy_image_destroy(legacy_decoded);
            crate::image_destroy(rust_decoded);
            let truncated = rust_ppm[..3].to_vec();
            let legacy_truncated = legacy_image_from_ppm(truncated.as_ptr(), truncated.len());
            let rust_truncated = crate::image_from_ppm(truncated.as_ptr(), truncated.len());
            compare_image(
                "image_from_ppm",
                "truncated",
                legacy_truncated,
                rust_truncated,
            );
            legacy_image_destroy(legacy_truncated);
            crate::image_destroy(rust_truncated);
            let garbage = b"not a ppm at all";
            let legacy_garbage = legacy_image_from_ppm(garbage.as_ptr(), garbage.len());
            let rust_garbage = crate::image_from_ppm(garbage.as_ptr(), garbage.len());
            compare_image("image_from_ppm", "garbage", legacy_garbage, rust_garbage);
            legacy_image_destroy(legacy_garbage);
            crate::image_destroy(rust_garbage);
        }
    }
    drop_pair(legacy_ppm_source, rust_ppm_source);

    // ---- image_read on real screenshots, needles and a JPEG ---------------
    for path in [
        "t/data/bootmenu.test.png",
        "t/data/xterm-started-20141204.png",
        "t/imgsearch/kde-logo.png",
        "t/data/login_sddm.ref.perfect.png",
        "t/data/console.test.png",
        "t/data/frame1.png",
        "t/data/frame1.ppm",
        "t/imgsearch/gnome-logo-distorted.png",
    ] {
        checks += 1;
        Path::new(&repo_path(path)).metadata().unwrap();
        let c_path = CString::new(repo_path(path)).unwrap();
        unsafe {
            let legacy_file = legacy_image_read(c_path.as_ptr());
            let rust_file = crate::image_read(c_path.as_ptr());
            compare_image("image_read", path, legacy_file, rust_file);
            legacy_image_destroy(legacy_file);
            crate::image_destroy(rust_file);
        }
    }
    checks += 1;
    let missing = CString::new("/nonexistent/missing.png").unwrap();
    expect_equal(
        "image_read",
        "missing_file",
        unsafe { legacy_image_read(missing.as_ptr()) }.is_null(),
        unsafe { crate::image_read(missing.as_ptr()) }.is_null(),
    );

    // ---- image_write round trip -------------------------------------------
    let scratch = ScratchDir::new();
    for (path, extension) in [
        ("t/data/bootmenu.test.png", "png"),
        ("t/imgsearch/kde-logo.png", "png"),
        ("t/data/frame1.ppm", "ppm"),
    ] {
        checks += 1;
        let c_path = CString::new(repo_path(path)).unwrap();
        let output = scratch
            .path
            .join(format!("tinycv-differential-write.{extension}"));
        let c_out = CString::new(output.to_string_lossy().into_owned()).unwrap();
        unsafe {
            let legacy_file = legacy_image_read(c_path.as_ptr());
            let rust_file = crate::image_read(c_path.as_ptr());
            expect_equal(
                "image_write",
                path,
                legacy_image_write(legacy_file, c_out.as_ptr()),
                crate::image_write(rust_file, c_out.as_ptr()) == 1,
            );
            let legacy_written = legacy_image_read(c_out.as_ptr());
            let rust_written = crate::image_read(c_out.as_ptr());
            expect_equal(
                "image_write",
                &format!("{path}_legacy_roundtrip"),
                legacy_image(legacy_file),
                legacy_image(legacy_written),
            );
            compare_image(
                "image_write",
                &format!("{path}_rust_roundtrip"),
                legacy_written,
                rust_written,
            );
            crate::image_destroy(rust_written);
            legacy_image_destroy(legacy_written);
            legacy_image_destroy(legacy_file);
            crate::image_destroy(rust_file);
            libc::unlink(c_out.as_ptr());
        }
    }

    // ---- image_search over a real needle ----------------------------------
    checks += 1;
    let scene_path = CString::new(repo_path("t/data/bootmenu.test.png")).unwrap();
    let needle_path = CString::new(repo_path("t/imgsearch/kde-logo.png")).unwrap();
    unsafe {
        for (x, y, width, height, margin) in [
            (0, 0, 50, 50, 10),
            (10, 10, 20, 20, 0),
            (0, 0, 63, 64, 40),
            (5, 7, 10, 12, 20),
        ] {
            let input = format!("{x},{y},{width},{height} margin {margin}");
            let legacy_scene = legacy_image_read(scene_path.as_ptr());
            let legacy_needle = legacy_image_read(needle_path.as_ptr());
            let rust_scene = crate::image_read(scene_path.as_ptr());
            let rust_needle = crate::image_read(needle_path.as_ptr());
            compare_search(
                legacy_scene,
                legacy_needle,
                rust_scene,
                rust_needle,
                x,
                y,
                width,
                height,
                margin,
                &input,
            );
            legacy_image_destroy(legacy_scene);
            legacy_image_destroy(legacy_needle);
            crate::image_destroy(rust_scene);
            crate::image_destroy(rust_needle);
        }
    }

    // ---- image_search on synthetic scenes ---------------------------------
    let (scene_width, scene_height) = (96, 72);
    let (patch_x, patch_y, patch_width, patch_height) = (20, 15, 16, 12);
    let scene_pixels = gradient(scene_width, scene_height);

    checks += 1;
    {
        let (legacy_scene, rust_scene) = pair(scene_width, scene_height, &scene_pixels);
        let (legacy_needle, rust_needle) = pair(scene_width, scene_height, &scene_pixels);
        for margin in [0, 10, 60] {
            compare_search(
                legacy_scene,
                legacy_needle,
                rust_scene,
                rust_needle,
                patch_x,
                patch_y,
                patch_width,
                patch_height,
                margin,
                &format!("full_scene_needle_margin_{margin}"),
            );
        }
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    let mut patch_pixels = Vec::with_capacity((patch_width * patch_height * 3) as usize);
    for row in 0..patch_height {
        let start = ((patch_y + row) * scene_width + patch_x) * 3;
        patch_pixels
            .extend_from_slice(&scene_pixels[start as usize..(start + patch_width * 3) as usize]);
    }

    checks += 1;
    {
        let (legacy_scene, rust_scene) = pair(scene_width, scene_height, &scene_pixels);
        let (legacy_needle, rust_needle) = pair(patch_width, patch_height, &patch_pixels);
        for margin in [0, 30, 60, -5] {
            compare_search(
                legacy_scene,
                legacy_needle,
                rust_scene,
                rust_needle,
                0,
                0,
                patch_width,
                patch_height,
                margin,
                &format!("cropped_needle_margin_{margin}"),
            );
        }
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    checks += 1;
    {
        let mut near_pixels = patch_pixels.clone();
        near_pixels[0] = near_pixels[0].wrapping_add(1);
        let (legacy_scene, rust_scene) = pair(scene_width, scene_height, &scene_pixels);
        let (legacy_needle, rust_needle) = pair(patch_width, patch_height, &near_pixels);
        compare_search(
            legacy_scene,
            legacy_needle,
            rust_scene,
            rust_needle,
            0,
            0,
            patch_width,
            patch_height,
            60,
            "near_patch",
        );
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    checks += 1;
    {
        let mut flat_scene = vec![80u8; (scene_width * scene_height * 3) as usize];
        for row in 20..28 {
            for col in 30..38 {
                let start = ((row * scene_width + col) * 3) as usize;
                flat_scene[start..start + 3].fill(77);
            }
        }
        let flat_needle = vec![77u8; 8 * 8 * 3];
        let (legacy_scene, rust_scene) = pair(scene_width, scene_height, &flat_scene);
        let (legacy_needle, rust_needle) = pair(8, 8, &flat_needle);
        compare_search(
            legacy_scene,
            legacy_needle,
            rust_scene,
            rust_needle,
            0,
            0,
            8,
            8,
            60,
            "flat_patch",
        );
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    checks += 1;
    {
        let (legacy_scene, rust_scene) = pair(1, 1, &[1, 2, 3]);
        let (legacy_needle, rust_needle) = pair(1, 1, &[1, 2, 3]);
        compare_search(
            legacy_scene,
            legacy_needle,
            rust_scene,
            rust_needle,
            0,
            0,
            1,
            1,
            0,
            "single_pixel",
        );
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    checks += 1;
    {
        let (legacy_scene, rust_scene) = pair(scene_width, scene_height, &scene_pixels);
        let (legacy_needle, rust_needle) = pair(patch_width, patch_height, &patch_pixels);
        for (x, y, width, height) in [
            (-1, 0, patch_width, patch_height),
            (0, -1, patch_width, patch_height),
            (0, 0, scene_width + 1, patch_height),
            (0, scene_height, patch_width, patch_height),
        ] {
            compare_search(
                legacy_scene,
                legacy_needle,
                rust_scene,
                rust_needle,
                x,
                y,
                width,
                height,
                10,
                &format!("out_of_range_{x}_{y}_{width}_{height}"),
            );
        }
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    checks += 1;
    for (scene_width, scene_height, needle_width, needle_height) in [
        (0, 0, 4, 4),
        (0, 4, 4, 4),
        (4, 0, 4, 4),
        (4, 4, 0, 4),
        (4, 4, 4, 0),
    ] {
        let (legacy_scene, rust_scene) = new_pair(scene_width, scene_height);
        let (legacy_needle, rust_needle) = pair(
            needle_width,
            needle_height,
            &gradient(needle_width, needle_height),
        );
        compare_search(
            legacy_scene,
            legacy_needle,
            rust_scene,
            rust_needle,
            0,
            0,
            1,
            1,
            0,
            &format!("empty_{scene_width}x{scene_height}_{needle_width}x{needle_height}"),
        );
        drop_pair(legacy_scene, rust_scene);
        drop_pair(legacy_needle, rust_needle);
    }

    // ---- VNC colour map ---------------------------------------------------
    for (bytes_per_pixel, true_colour, endian) in [
        (1, true, false),
        (1, false, false),
        (2, true, false),
        (2, true, true),
        (3, true, false),
        (3, true, true),
        (4, true, false),
        (4, true, true),
    ] {
        checks += 1;
        let input = format!("bpp{bytes_per_pixel}_true{true_colour}_endian{endian}");
        let (legacy_info, rust_info) = vnc_pair(bytes_per_pixel, true_colour, endian);
        unsafe {
            for index in [0u32, 1, 127, 255] {
                legacy_image_set_vnc_color(legacy_info, index, 10 + index, 20 + index, 30 + index);
                crate::image_set_vnc_color(rust_info, index, 10 + index, 20 + index, 30 + index);
                let (mut b, mut g, mut r) = (0, 0, 0);
                legacy_image_get_vnc_color(legacy_info, index, &mut b, &mut g, &mut r);
                let (mut rust_b, mut rust_g, mut rust_r) = (0, 0, 0);
                crate::image_get_vnc_color(rust_info, index, &mut rust_b, &mut rust_g, &mut rust_r);
                expect_equal(
                    "image_get_vnc_color",
                    &input,
                    (b, g, r),
                    (rust_b, rust_g, rust_r),
                );
            }
        }
        drop_vnc_pair(legacy_info, rust_info);
    }

    // ---- fill_pixel and RAW mapping ---------------------------------------
    for (bytes_per_pixel, true_colour, endian) in [
        (1, true, false),
        (1, false, false),
        (2, true, false),
        (2, true, true),
        (3, true, false),
        (3, true, true),
        (4, true, false),
        (4, true, true),
    ] {
        let input = format!("bpp{bytes_per_pixel}_true{true_colour}_endian{endian}");
        checks += 1;
        let (legacy_info, rust_info) = vnc_pair(bytes_per_pixel, true_colour, endian);
        let (legacy_target, rust_target) = new_pair(30, 30);
        unsafe {
            for index in [3u32, 7, 42] {
                legacy_image_set_vnc_color(legacy_info, index, 200, 100, 50);
                crate::image_set_vnc_color(rust_info, index, 200, 100, 50);
            }
            let pixel = [0x12u8, 0x34, 0x56, 0x78];
            legacy_image_fill_pixel(legacy_target, pixel.as_ptr(), legacy_info, 5, 5, 15, 15);
            crate::image_fill_pixel(
                rust_target,
                pixel.as_ptr(),
                pixel.len(),
                rust_info,
                5,
                5,
                15,
                15,
            );
            compare_image("image_fill_pixel", &input, legacy_target, rust_target);
            legacy_image_fill_pixel(legacy_target, pixel.as_ptr(), legacy_info, 30, 0, 1, 1);
            crate::image_fill_pixel(
                rust_target,
                pixel.as_ptr(),
                pixel.len(),
                rust_info,
                30,
                0,
                1,
                1,
            );
            compare_image(
                "image_fill_pixel",
                &format!("{input}_out_of_range"),
                legacy_target,
                rust_target,
            );

            let raw: Vec<u8> = (0..(30 * 30 * bytes_per_pixel as usize))
                .map(|i| (i * 37 % 251) as u8)
                .collect();
            legacy_image_map_raw_data(legacy_target, raw.as_ptr(), 3, 4, 20, 20, legacy_info);
            crate::image_map_raw_data(
                rust_target,
                raw.as_ptr(),
                raw.len(),
                3,
                4,
                20,
                20,
                rust_info,
            );
            compare_image("image_map_raw_data", &input, legacy_target, rust_target);
        }
        drop_pair(legacy_target, rust_target);
        drop_vnc_pair(legacy_info, rust_info);
    }

    // ---- RGB555 and UYVY --------------------------------------------------
    for (width, height) in [(20, 20), (1, 1), (33, 7)] {
        checks += 1;
        let (legacy_target, rust_target) = new_pair(width, height);
        let rgb555: Vec<u8> = (0..(width * height * 2) as usize)
            .map(|i| (i * 7 % 256) as u8)
            .collect();
        unsafe {
            legacy_image_map_raw_data_rgb555(legacy_target, rgb555.as_ptr());
            crate::image_map_raw_data_rgb555(rust_target, rgb555.as_ptr(), rgb555.len());
            compare_image(
                "image_map_raw_data_rgb555",
                &format!("{width}x{height}"),
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);

        let even = width + width % 2;
        let (legacy_target, rust_target) = new_pair(even, height);
        let uyvy: Vec<u8> = (0..(even * height * 2) as usize)
            .map(|i| (i * 11 % 256) as u8)
            .collect();
        unsafe {
            legacy_image_map_raw_data_uyvy(legacy_target, uyvy.as_ptr());
            crate::image_map_raw_data_uyvy(rust_target, uyvy.as_ptr(), uyvy.len());
            compare_image(
                "image_map_raw_data_uyvy",
                &format!("{even}x{height}"),
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);
    }

    // ---- ZRLE sub-encodings ----------------------------------------------
    let (legacy_info, rust_info) = vnc_pair(4, true, false);
    // 4 bpp ZRLE colour reads three bytes: read_cpixel has no 4-byte branch
    let colour = [0x11u8, 0x22, 0x33];
    let streams: [(&str, Vec<u8>, c_long, c_long); 9] = [
        ("solid", [vec![1], colour.to_vec()].concat(), 2, 2),
        ("raw", [vec![0], colour.repeat(4)].concat(), 2, 2),
        ("rle", [vec![128], colour.to_vec(), vec![3]].concat(), 2, 2),
        (
            "palette8",
            [
                vec![130],
                colour.to_vec(),
                colour.to_vec(),
                vec![0x00, 0x01, 0x81, 0x01],
            ]
            .concat(),
            2,
            2,
        ),
        (
            "palette4",
            [vec![4], colour.repeat(4), vec![0x10, 0x01]].concat(),
            2,
            2,
        ),
        (
            "palette2",
            [vec![3], colour.repeat(3), vec![0x1b, 0x1b]].concat(),
            2,
            2,
        ),
        (
            "palette1",
            [vec![2], colour.repeat(2), vec![0xa5, 0x5a]].concat(),
            2,
            2,
        ),
        (
            "two_tiles",
            [vec![1], colour.to_vec(), vec![1], colour.to_vec()].concat(),
            70,
            2,
        ),
        ("grow", [vec![1], colour.to_vec()].concat(), 8, 8),
    ];
    for (name, stream, width, height) in streams {
        checks += 1;
        let (legacy_target, rust_target) = new_pair(2, 2);
        unsafe {
            let mut legacy_data = stream.clone();
            let mut rust_data = stream;
            let legacy_used = legacy_image_map_raw_data_zrle(
                legacy_target,
                0,
                0,
                width,
                height,
                legacy_info,
                legacy_data.as_mut_ptr(),
                legacy_data.len(),
            );
            let rust_used = crate::image_map_raw_data_zrle(
                rust_target,
                0,
                0,
                width,
                height,
                rust_info,
                rust_data.as_mut_ptr(),
                rust_data.len(),
            );
            let input = format!("{name}_{width}x{height}");
            expect_equal("image_map_raw_data_zrle", &input, legacy_used, rust_used);
            compare_image(
                "image_map_raw_data_zrle",
                &input,
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);
    }
    drop_vnc_pair(legacy_info, rust_info);

    // a palette stream on a 1 bpp colour-mapped VNC info exercises read_cpixel
    let (legacy_info, rust_info) = vnc_pair(1, false, false);
    {
        checks += 1;
        let mut stream = vec![130u8, 0x01, 0x02];
        stream.extend_from_slice(&[0x00, 0x01, 0x01, 0x00]);
        let (legacy_target, rust_target) = new_pair(2, 2);
        unsafe {
            legacy_image_set_vnc_color(legacy_info, 1, 200, 100, 50);
            crate::image_set_vnc_color(rust_info, 1, 200, 100, 50);
            legacy_image_set_vnc_color(legacy_info, 2, 10, 20, 30);
            crate::image_set_vnc_color(rust_info, 2, 10, 20, 30);
            let mut legacy_data = stream.clone();
            let mut rust_data = stream;
            let legacy_used = legacy_image_map_raw_data_zrle(
                legacy_target,
                0,
                0,
                2,
                2,
                legacy_info,
                legacy_data.as_mut_ptr(),
                legacy_data.len(),
            );
            let rust_used = crate::image_map_raw_data_zrle(
                rust_target,
                0,
                0,
                2,
                2,
                rust_info,
                rust_data.as_mut_ptr(),
                rust_data.len(),
            );
            expect_equal(
                "image_map_raw_data_zrle",
                "palette_1bpp",
                legacy_used,
                rust_used,
            );
            compare_image(
                "image_map_raw_data_zrle",
                "palette_1bpp",
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);
    }
    drop_vnc_pair(legacy_info, rust_info);

    // ---- ast2100 frames ---------------------------------------------------
    let frames = [
        ("dc_only", crate::ast2100::synthesise::dc_only()),
        (
            "dc_with_positive_ac",
            crate::ast2100::synthesise::dc_with_ac(4, 15),
        ),
        (
            "dc_with_negative_ac",
            crate::ast2100::synthesise::dc_with_ac(4, 0),
        ),
        (
            "positioned_block",
            crate::ast2100::synthesise::positioned_block(1, 0),
        ),
        ("palette_solid", crate::ast2100::synthesise::palette_solid()),
        (
            "palette_indices",
            crate::ast2100::synthesise::palette_indices(),
        ),
    ];
    for (name, stream) in frames {
        checks += 1;
        let (legacy_target, rust_target) = new_pair(32, 16);
        unsafe {
            legacy_image_map_raw_data_ast2100(legacy_target, stream.as_ptr(), stream.len());
            crate::image_map_raw_data_ast2100(rust_target, stream.as_ptr(), stream.len());
            compare_image(
                "image_map_raw_data_ast2100",
                name,
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);
    }

    // ---- ast2100 header handling -----------------------------------------
    // the trailing 0x90 is the ctrl 9 end marker; lengths must stay divisible by 4
    for (name, stream) in [
        ("bad_header", vec![0u8, 0, 0, 0]),
        (
            "good_header_no_data",
            vec![11u8, 11, 0x01, 0xbc, 0, 0, 0, 0x90],
        ),
    ] {
        checks += 1;
        let (legacy_target, rust_target) = new_pair(16, 16);
        unsafe {
            legacy_image_map_raw_data_ast2100(legacy_target, stream.as_ptr(), stream.len());
            crate::image_map_raw_data_ast2100(rust_target, stream.as_ptr(), stream.len());
            compare_image(
                "image_map_raw_data_ast2100",
                name,
                legacy_target,
                rust_target,
            );
        }
        drop_pair(legacy_target, rust_target);
    }

    checks += run_jpeg_case(crate::jpeg::library().is_some());

    crate::golden::verify_consumed();
    println!("ALL {checks} DIFFERENTIAL CHECKS PASSED!");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_missing_library_skips_and_consumes_the_real_jpeg_entries() {
        let lines = crate::golden::manifest_lines();
        crate::golden::install(lines[lines.len() - 3..].to_vec());
        assert_eq!(run_jpeg_case(false), 0);
        crate::golden::verify_consumed();
    }
}
