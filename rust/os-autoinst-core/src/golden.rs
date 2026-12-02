// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! The C++ oracle of the S2a/S2b differential corpus, captured once as
//! `tests/golden/manifest.tsv` and replayed here. Every call has one manifest
//! line, so a reordered or edited corpus case fails on the tag instead of
//! comparing against the wrong value.
//!
//! The manifest was recorded while `ppmclibs/tinycv_legacy.cc` still built; the
//! S2d commit deletes that source, so this module is the only place the old
//! behaviour lives. Regenerating it means re-adding the C++ library and turning
//! `golden` back into a recording pass — the corpus itself must not be relaxed.

use libc::{c_char, c_double, c_float, c_int, c_long, c_uchar, c_uint, size_t};
use std::cell::RefCell;

#[repr(C)]
pub struct LegacyImage {
    _unused: [u8; 0],
}

#[repr(C)]
pub struct LegacyVncInfo {
    _unused: [u8; 0],
}

thread_local! {
    static MANIFEST: RefCell<Option<Manifest>> = const { RefCell::new(None) };
    static RASTER: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
}

struct Manifest {
    lines: Vec<Vec<String>>,
    cursor: usize,
}

fn manifest_path() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/manifest.tsv")
}

fn parse() -> Manifest {
    parse_at(&manifest_path())
}

fn parse_at(path: &std::path::Path) -> Manifest {
    let text = std::fs::read_to_string(path)
        .unwrap_or_else(|error| panic!("read the golden corpus {}: {error}", path.display()));
    let lines = text
        .lines()
        .map(|line| line.split('\t').map(str::to_string).collect::<Vec<_>>())
        .collect();
    Manifest { lines, cursor: 0 }
}

fn take(tag: &str) -> Vec<String> {
    MANIFEST.with(|slot| {
        if slot.borrow().is_none() {
            *slot.borrow_mut() = Some(parse());
        }
        let mut slot = slot.borrow_mut();
        let manifest = slot.as_mut().expect("golden manifest loaded");
        let index = manifest.cursor;
        let line = manifest
            .lines
            .get(index)
            .unwrap_or_else(|| panic!("golden manifest ends at {tag}, entry {index} is missing"));
        assert_eq!(
            line[0], tag,
            "golden manifest entry {index} is {}, the corpus asked for {tag}",
            line[0]
        );
        manifest.cursor += 1;
        line[1..].to_vec()
    })
}

/// Fails when the corpus stops calling an oracle entry, so a shrinking corpus
/// cannot silently leave checks behind.
pub fn verify_consumed() {
    MANIFEST.with(|slot| {
        if slot.borrow().is_none() {
            *slot.borrow_mut() = Some(parse());
        }
        let mut slot = slot.borrow_mut();
        let manifest = slot.as_mut().expect("golden manifest loaded");
        assert_eq!(
            manifest.cursor,
            manifest.lines.len(),
            "the golden manifest has {} unused entries",
            manifest.lines.len() - manifest.cursor
        );
    });
}

#[cfg(test)]
pub fn install(lines: Vec<Vec<String>>) {
    MANIFEST.with(|slot| *slot.borrow_mut() = Some(Manifest { lines, cursor: 0 }));
}

#[cfg(test)]
pub fn manifest_lines() -> Vec<Vec<String>> {
    parse().lines
}

fn number<T: std::str::FromStr>(tokens: &[String], index: usize) -> T
where
    T::Err: std::fmt::Debug,
{
    tokens[index].parse().expect("a golden manifest number")
}

fn boolean(tokens: &[String], index: usize) -> bool {
    match tokens[index].as_str() {
        "true" => true,
        "false" => false,
        other => panic!("golden manifest boolean: {other}"),
    }
}

fn handle<T>() -> *mut T {
    Box::into_raw(Box::new(0u8)) as *mut T
}

pub fn digest(width: c_long, height: c_long, bytes: &[u8]) -> String {
    format!("{width}x{height}:{}:{}", bytes.len(), hex(&sha256(bytes)))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(text: &str) -> Vec<u8> {
    text.as_bytes()
        .as_chunks::<2>()
        .0
        .iter()
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).expect("hex"), 16).expect("hex"))
        .collect()
}

/// SHA-256 of the raster: the manifest stays small while any pixel change still
/// fails the comparison.
fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut state: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let mut message = data.to_vec();
    let bit_len = (data.len() as u64) * 8;
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in message.as_chunks::<64>().0 {
        let mut w = [0u32; 64];
        for (index, word) in chunk.as_chunks::<4>().0.iter().enumerate() {
            w[index] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for index in 16..64 {
            let s0 = w[index - 15].rotate_right(7)
                ^ w[index - 15].rotate_right(18)
                ^ (w[index - 15] >> 3);
            let s1 = w[index - 2].rotate_right(17)
                ^ w[index - 2].rotate_right(19)
                ^ (w[index - 2] >> 10);
            w[index] = w[index - 16]
                .wrapping_add(s0)
                .wrapping_add(w[index - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = state;
        for index in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = h
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[index])
                .wrapping_add(w[index]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            h = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, value) in state.iter_mut().zip([a, b, c, d, e, f, g, h]) {
            *slot = slot.wrapping_add(value);
        }
    }
    let mut out = [0u8; 32];
    for (index, word) in state.iter().enumerate() {
        out[index * 4..index * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

pub unsafe fn legacy_raster(image: *mut LegacyImage) -> (c_long, c_long, String) {
    let _ = image;
    let tokens = take("image_raw_pixels");
    let width: c_long = number(&tokens, 0);
    let height: c_long = number(&tokens, 1);
    (width, height, tokens[2].clone())
}

// ---- thread knobs ----------------------------------------------------------

pub unsafe fn legacy_opencv_default_thread_count() -> c_int {
    number(&take("opencv_default_thread_count"), 0)
}

pub unsafe fn legacy_create_opencv_threads(thread_count: c_int) {
    let _ = thread_count;
    take("create_opencv_threads");
}

// ---- lifecycle -------------------------------------------------------------

pub unsafe fn legacy_image_new(width: c_long, height: c_long) -> *mut LegacyImage {
    let _ = (width, height);
    take("image_new");
    handle()
}

pub unsafe fn legacy_image_destroy(image: *mut LegacyImage) {
    let _ = image;
    take("image_destroy");
}

pub unsafe fn legacy_image_read(filename: *const c_char) -> *mut LegacyImage {
    let _ = filename;
    if boolean(&take("image_read"), 0) {
        handle()
    } else {
        std::ptr::null_mut()
    }
}

pub unsafe fn legacy_image_write(image: *const LegacyImage, filename: *const c_char) -> bool {
    let _ = (image, filename);
    boolean(&take("image_write"), 0)
}

pub unsafe fn legacy_image_from_ppm(data: *const c_uchar, len: size_t) -> *mut LegacyImage {
    let _ = (data, len);
    take("image_from_ppm");
    handle()
}

pub unsafe fn legacy_image_ppm_bytes(
    image: *mut LegacyImage,
    out_len: *mut size_t,
) -> *const c_uchar {
    let _ = image;
    let tokens = take("image_ppm_bytes");
    unsafe { *out_len = number(&tokens, 0) };
    let bytes = unhex(&tokens[1]);
    RASTER.with(|slot| {
        *slot.borrow_mut() = bytes;
        slot.borrow().as_ptr()
    })
}

pub unsafe fn legacy_image_set_raw(image: *mut LegacyImage, data: *const c_uchar, len: size_t) {
    let _ = (image, data, len);
    take("image_set_raw");
}

#[allow(clippy::too_many_arguments)]
pub unsafe fn legacy_image_search(
    scene: *mut LegacyImage,
    needle: *mut LegacyImage,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
    margin: c_long,
    similarity: *mut c_double,
    out_x: *mut c_int,
    out_y: *mut c_int,
    out_count: *mut size_t,
) {
    let _ = (scene, needle, x, y, width, height, margin);
    let tokens = take("image_search");
    unsafe {
        *out_x = number(&tokens, 0);
        *out_y = number(&tokens, 1);
        *out_count = number(&tokens, 2);
        *similarity = f64::from_bits(number(&tokens, 3));
    }
}

pub unsafe fn legacy_image_copy(image: *mut LegacyImage) -> *mut LegacyImage {
    let _ = image;
    take("image_copy");
    handle()
}

pub unsafe fn legacy_image_replacerect(
    image: *mut LegacyImage,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) {
    let _ = (image, x, y, width, height);
    take("image_replacerect");
}

pub unsafe fn legacy_image_copyrect(
    image: *mut LegacyImage,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) -> *mut LegacyImage {
    let _ = (image, x, y, width, height);
    if boolean(&take("image_copyrect"), 0) {
        handle()
    } else {
        std::ptr::null_mut()
    }
}

pub unsafe fn legacy_image_threshold(image: *mut LegacyImage, level: c_int) {
    let _ = (image, level);
    take("image_threshold");
}

pub unsafe fn legacy_image_get_pixel(
    image: *mut LegacyImage,
    x: c_long,
    y: c_long,
    b: *mut c_long,
    g: *mut c_long,
    r: *mut c_long,
) {
    let _ = (image, x, y);
    let tokens = take("image_get_pixel");
    unsafe {
        *b = number(&tokens, 0);
        *g = number(&tokens, 1);
        *r = number(&tokens, 2);
    }
}

pub unsafe fn legacy_image_avgcolor(
    image: *mut LegacyImage,
    r: *mut c_float,
    g: *mut c_float,
    b: *mut c_float,
) {
    let _ = image;
    let tokens = take("image_avgcolor");
    unsafe {
        *r = f32::from_bits(number(&tokens, 0));
        *g = f32::from_bits(number(&tokens, 1));
        *b = f32::from_bits(number(&tokens, 2));
    }
}

pub unsafe fn legacy_image_differ(
    a: *mut LegacyImage,
    b: *mut LegacyImage,
    maxdiff: c_uchar,
) -> bool {
    let _ = (a, b, maxdiff);
    boolean(&take("image_differ"), 0)
}

pub unsafe fn legacy_image_scale(
    image: *mut LegacyImage,
    width: c_int,
    height: c_int,
) -> *mut LegacyImage {
    let _ = (image, width, height);
    take("image_scale");
    handle()
}

pub unsafe fn legacy_image_similarity(a: *mut LegacyImage, b: *mut LegacyImage) -> c_double {
    let _ = (a, b);
    f64::from_bits(number(&take("image_similarity"), 0))
}

pub unsafe fn legacy_image_absdiff(a: *mut LegacyImage, b: *mut LegacyImage) -> *mut LegacyImage {
    let _ = (a, b);
    take("image_absdiff");
    handle()
}

pub unsafe fn legacy_image_blend_image(
    a: *mut LegacyImage,
    s: *mut LegacyImage,
    x: c_long,
    y: c_long,
) {
    let _ = (a, s, x, y);
    take("image_blend_image");
}

// ---- VNC -------------------------------------------------------------------

#[allow(clippy::too_many_arguments)]
pub unsafe fn legacy_image_vncinfo(
    do_endian_conversion: bool,
    true_color: bool,
    bytes_per_pixel: c_uint,
    red_mask: c_uint,
    red_shift: c_uint,
    green_mask: c_uint,
    green_shift: c_uint,
    blue_mask: c_uint,
    blue_shift: c_uint,
) -> *mut LegacyVncInfo {
    let _ = (
        do_endian_conversion,
        true_color,
        bytes_per_pixel,
        red_mask,
        red_shift,
        green_mask,
        green_shift,
        blue_mask,
        blue_shift,
    );
    take("image_vncinfo");
    handle()
}

pub unsafe fn legacy_vncinfo_destroy(info: *mut LegacyVncInfo) {
    let _ = info;
    take("vncinfo_destroy");
}

pub unsafe fn legacy_image_get_vnc_color(
    info: *mut LegacyVncInfo,
    index: c_uint,
    b: *mut c_long,
    g: *mut c_long,
    r: *mut c_long,
) {
    let _ = (info, index);
    let tokens = take("image_get_vnc_color");
    unsafe {
        *b = number(&tokens, 0);
        *g = number(&tokens, 1);
        *r = number(&tokens, 2);
    }
}

pub unsafe fn legacy_image_set_vnc_color(
    info: *mut LegacyVncInfo,
    index: c_uint,
    red: c_uint,
    green: c_uint,
    blue: c_uint,
) {
    let _ = (info, index, red, green, blue);
    take("image_set_vnc_color");
}

#[allow(clippy::too_many_arguments)]
pub unsafe fn legacy_image_fill_pixel(
    image: *mut LegacyImage,
    data: *const c_uchar,
    info: *mut LegacyVncInfo,
    x: c_long,
    y: c_long,
    width: c_long,
    height: c_long,
) {
    let _ = (image, data, info, x, y, width, height);
    take("image_fill_pixel");
}

#[allow(clippy::too_many_arguments)]
pub unsafe fn legacy_image_map_raw_data(
    image: *mut LegacyImage,
    data: *const c_uchar,
    x: c_uint,
    y: c_uint,
    width: c_uint,
    height: c_uint,
    info: *mut LegacyVncInfo,
) {
    let _ = (image, data, x, y, width, height, info);
    take("image_map_raw_data");
}

pub unsafe fn legacy_image_map_raw_data_rgb555(image: *mut LegacyImage, data: *const c_uchar) {
    let _ = (image, data);
    take("image_map_raw_data_rgb555");
}

pub unsafe fn legacy_image_map_raw_data_ast2100(
    image: *mut LegacyImage,
    data: *const c_uchar,
    len: size_t,
) {
    let _ = (image, data, len);
    take("image_map_raw_data_ast2100");
}

#[allow(clippy::too_many_arguments)]
pub unsafe fn legacy_image_map_raw_data_zrle(
    image: *mut LegacyImage,
    x: c_long,
    y: c_long,
    w: c_long,
    h: c_long,
    info: *mut LegacyVncInfo,
    data: *mut c_uchar,
    len: size_t,
) -> c_long {
    let _ = (image, x, y, w, h, info, data, len);
    number(&take("image_map_raw_data_zrle"), 0)
}

pub unsafe fn legacy_image_map_raw_data_uyvy(image: *mut LegacyImage, data: *const c_uchar) {
    let _ = (image, data);
    take("image_map_raw_data_uyvy");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex_digest(data: &[u8]) -> String {
        hex(&sha256(data))
    }

    #[test]
    fn sha256_matches_the_published_vectors() {
        assert_eq!(
            hex_digest(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex_digest(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            hex_digest(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
        assert_eq!(
            hex_digest(&[b'a'; 1_000]),
            "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3"
        );
    }

    #[test]
    fn digest_names_dimensions_and_length() {
        assert_eq!(
            digest(1, 1, &[0, 0, 0]),
            format!("1x1:3:{}", hex_digest(&[0, 0, 0]))
        );
    }

    #[test]
    #[should_panic(expected = "read the golden corpus")]
    fn a_missing_manifest_panics() {
        parse_at(std::path::Path::new("/nonexistent/tinycv-golden.tsv"));
    }

    #[test]
    #[should_panic(
        expected = "golden manifest entry 0 is opencv_default_thread_count, the corpus asked for image_new"
    )]
    fn a_reordered_call_names_the_expected_tag() {
        MANIFEST.with(|slot| *slot.borrow_mut() = None);
        take("image_new");
    }

    #[test]
    #[should_panic(expected = "golden manifest ends at image_raw_pixels")]
    fn a_short_manifest_reports_the_missing_entry() {
        MANIFEST.with(|slot| {
            *slot.borrow_mut() = Some(Manifest {
                lines: vec![vec!["image_new".to_string()]],
                cursor: 0,
            })
        });
        take("image_new");
        take("image_raw_pixels");
    }

    #[test]
    #[should_panic(expected = "unused entries")]
    fn verify_consumed_loads_the_manifest_on_first_use() {
        MANIFEST.with(|slot| *slot.borrow_mut() = None);
        verify_consumed();
    }

    #[test]
    #[should_panic(expected = "the golden manifest has 1 unused entries")]
    fn unused_manifest_entries_fail_the_run() {
        MANIFEST.with(|slot| {
            *slot.borrow_mut() = Some(Manifest {
                lines: vec![vec!["image_new".to_string()]],
                cursor: 0,
            })
        });
        verify_consumed();
    }

    #[test]
    #[should_panic(expected = "golden manifest boolean: yes")]
    fn an_unknown_boolean_token_panics() {
        boolean(&["yes".to_string()], 0);
    }

    #[test]
    fn unhex_round_trips() {
        assert_eq!(unhex(&hex(&[0x00, 0x12, 0xff])), vec![0x00, 0x12, 0xff]);
    }
}
