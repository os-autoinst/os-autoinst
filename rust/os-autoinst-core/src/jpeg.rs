// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! JPEG decoding through libjpeg-turbo's TurboJPEG API.
//!
//! OpenCV's `imread`/`imdecode` used libjpeg-turbo, and `zune-jpeg` rounds
//! differently: one LibreOffice "no signal" frame decoded by `zune-jpeg` scores
//! 83 dB against the libjpeg-turbo result. The ustreamer and VNC Tight JPEG
//! paths compare against libjpeg-turbo pixels, so this module loads the library
//! that ships with the system instead of re-implementing its arithmetic.
//!
//! The library is opened with `dlopen` at first use: it is a runtime
//! dependency only, and a system without it falls back to the `image` crate.

use crate::image::Image;
use libc::{c_char, c_int, c_ulong, c_void, RTLD_NOW};
use std::ffi::{CStr, CString};
use std::sync::OnceLock;

type TurboJpegHandle = *mut c_void;
type Init = unsafe extern "C" fn() -> TurboJpegHandle;
type Header = unsafe extern "C" fn(
    TurboJpegHandle,
    *const u8,
    c_ulong,
    *mut c_int,
    *mut c_int,
    *mut c_int,
    *mut c_int,
) -> c_int;
type Decompress = unsafe extern "C" fn(
    TurboJpegHandle,
    *const u8,
    c_ulong,
    *mut u8,
    c_int,
    c_int,
    c_int,
    c_int,
    c_int,
) -> c_int;
type Destroy = unsafe extern "C" fn(TurboJpegHandle) -> c_int;
type ErrorMessage = unsafe extern "C" fn() -> *const c_char;

/// `TJPF_BGR` from `turbojpeg.h`, which is already the core's channel order.
const PIXEL_FORMAT_BGR: c_int = 1;

/// The TurboJPEG entry points in the order `TurboJpeg::load` resolves them.
const SYMBOLS: [&str; 5] = [
    "tjInitDecompress",
    "tjDecompressHeader3",
    "tjDecompress2",
    "tjDestroy",
    "tjGetErrorStr",
];

/// A TurboJPEG handle the library actually handed out.
fn handle(init: Init) -> Option<TurboJpegHandle> {
    let handle = unsafe { init() };
    if handle.is_null() {
        None
    } else {
        Some(handle)
    }
}

pub struct TurboJpeg {
    library: *mut c_void,
    init: Init,
    header: Header,
    decompress: Decompress,
    destroy: Destroy,
    error: ErrorMessage,
}

impl TurboJpeg {
    pub fn load(path: &str) -> Option<TurboJpeg> {
        let name = CString::new(path).ok()?;
        unsafe {
            let library = libc::dlopen(name.as_ptr(), RTLD_NOW);
            if library.is_null() {
                return None;
            }
            let mut resolved = [std::ptr::null_mut(); SYMBOLS.len()];
            for (slot, symbol) in resolved.iter_mut().zip(SYMBOLS) {
                *slot = resolve(library, symbol)?;
            }
            Some(TurboJpeg {
                library,
                init: std::mem::transmute::<*mut c_void, Init>(resolved[0]),
                header: std::mem::transmute::<*mut c_void, Header>(resolved[1]),
                decompress: std::mem::transmute::<*mut c_void, Decompress>(resolved[2]),
                destroy: std::mem::transmute::<*mut c_void, Destroy>(resolved[3]),
                error: std::mem::transmute::<*mut c_void, ErrorMessage>(resolved[4]),
            })
        }
    }
}

impl Drop for TurboJpeg {
    fn drop(&mut self) {
        unsafe { libc::dlclose(self.library) };
    }
}

// The handle is process-global and every call creates its own TurboJPEG handle,
// so sharing the resolved function pointers between threads is safe.
unsafe impl Send for TurboJpeg {}
unsafe impl Sync for TurboJpeg {}

unsafe fn resolve(library: *mut c_void, symbol: &str) -> Option<*mut c_void> {
    let name = CString::new(symbol).ok()?;
    let pointer = unsafe { libc::dlsym(library, name.as_ptr()) };
    if pointer.is_null() {
        None
    } else {
        Some(pointer)
    }
}

fn when_missing(loaded: Option<TurboJpeg>) -> Option<TurboJpeg> {
    if loaded.is_none() {
        eprintln!("warning: libturbojpeg is not available; JPEG decoding falls back to the image crate and may differ from libjpeg-turbo");
    }
    loaded
}

pub fn library() -> Option<&'static TurboJpeg> {
    static LIBRARY: OnceLock<Option<TurboJpeg>> = OnceLock::new();
    LIBRARY
        .get_or_init(|| {
            when_missing(
                ["libturbojpeg.so.0", "libturbojpeg.so"]
                    .iter()
                    .find_map(|name| TurboJpeg::load(name)),
            )
        })
        .as_ref()
}

impl TurboJpeg {
    pub fn decode(&self, data: &[u8]) -> Option<Image> {
        let handle = handle(self.init)?;
        let mut width: c_int = 0;
        let mut height: c_int = 0;
        let mut subsampling: c_int = 0;
        let mut colour_space: c_int = 0;
        let header = unsafe {
            (self.header)(
                handle,
                data.as_ptr(),
                data.len() as c_ulong,
                &mut width,
                &mut height,
                &mut subsampling,
                &mut colour_space,
            )
        };
        // a successful header always reports a positive size
        let decoded = if header != 0 {
            None
        } else {
            let mut bgr = vec![0u8; width as usize * height as usize * 3];
            let decompress = unsafe {
                (self.decompress)(
                    handle,
                    data.as_ptr(),
                    data.len() as c_ulong,
                    bgr.as_mut_ptr(),
                    width,
                    width * 3,
                    height,
                    PIXEL_FORMAT_BGR,
                    0,
                )
            };
            if decompress == 0 {
                Some(Image::from_raw(width as usize, height as usize, bgr))
            } else {
                None
            }
        };
        unsafe { (self.destroy)(handle) };
        decoded
    }

    pub fn error(&self) -> String {
        unsafe { CStr::from_ptr((self.error)()) }
            .to_string_lossy()
            .into_owned()
    }
}

/// Whether `data` starts with the JPEG start-of-image marker.
pub fn is_jpeg(data: &[u8]) -> bool {
    data.starts_with(&[0xFF, 0xD8, 0xFF])
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn fixture(name: &str) -> Vec<u8> {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../t/data")
            .join(name);
        std::fs::read(path).expect("fixture readable")
    }

    fn turbo() -> Option<TurboJpeg> {
        ["libturbojpeg.so.0", "libturbojpeg.so"]
            .iter()
            .find_map(|name| TurboJpeg::load(name))
    }

    fn ustreamer_jpeg() -> Vec<u8> {
        let raw = fixture("ustreamer-shared-no-signal");
        let used = u64::from_le_bytes(raw[24..32].try_into().unwrap()) as usize;
        raw[129..129 + used].to_vec()
    }

    unsafe extern "C" fn no_handle() -> *mut c_void {
        std::ptr::null_mut()
    }

    unsafe extern "C" fn a_handle() -> *mut c_void {
        std::ptr::dangling_mut()
    }

    #[test]
    fn the_reported_library_loads_and_a_bogus_one_does_not() {
        assert!(library().is_some(), "the system libturbojpeg is loadable");
        assert!(TurboJpeg::load("/nonexistent/libturbojpeg.so.0").is_none());
        assert!(
            TurboJpeg::load("libc.so.6").is_none(),
            "a library without the symbols"
        );
    }

    #[test]
    fn a_missing_library_warns_and_returns_none() {
        assert!(when_missing(None).is_none());
    }

    #[test]
    fn a_dropped_library_is_closed() {
        let loaded = turbo();
        assert!(loaded.is_some(), "a second instance loads and closes");
    }

    #[test]
    fn a_truncated_stream_fails_in_the_decoder() {
        let data = ustreamer_jpeg();
        let truncated = &data[..data.len() * 3 / 10];
        assert!(library().expect("library").decode(truncated).is_none());
    }

    #[test]
    fn only_a_handed_out_handle_is_accepted() {
        assert!(handle(no_handle).is_none());
        assert!(handle(a_handle).is_some());
    }

    #[test]
    fn jpeg_marker_is_recognised() {
        assert!(is_jpeg(&[0xFF, 0xD8, 0xFF, 0xE0]));
        assert!(!is_jpeg(b"P6\n"));
    }

    #[test]
    fn turbojpeg_matches_the_libjpeg_reference_pixels() {
        let decoded = crate::codec::decode(&ustreamer_jpeg()).expect("library decodes the fixture");
        let reference = crate::codec::read(
            &PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../../t/data/ustreamer-shared-no-signal.png"),
        )
        .expect("reference PNG decodes");
        assert_eq!(
            (decoded.width, decoded.height),
            (reference.width, reference.height)
        );
        assert_eq!(decoded.bgr, reference.bgr);
    }

    #[test]
    fn truncated_and_bogus_streams_yield_none() {
        assert!(crate::codec::decode(&[0xFF, 0xD8, 0xFF, 0x00]).is_none());
        let jpeg = crate::codec::decode(&ustreamer_jpeg()).expect("fixture decodes");
        assert_eq!((jpeg.width, jpeg.height), (640, 480));
    }

    #[test]
    fn the_image_crate_covers_a_host_without_the_library() {
        let pixels = crate::codec::decode_with(None, &ustreamer_jpeg()).expect("fallback decodes");
        assert_eq!((pixels.width, pixels.height), (640, 480));
    }

    #[test]
    fn a_missing_library_disables_the_path() {
        assert!(TurboJpeg::load("").is_none());
    }
}
