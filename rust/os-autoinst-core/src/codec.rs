// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! PNG, PNM and JPEG decoding plus PNG/PPM encoding through the `image` crate.
//!
//! The C++ implementation asked OpenCV's imgcodecs. PNG and PNM are lossless;
//! JPEG goes through `crate::jpeg` (libjpeg-turbo), because `zune-jpeg` rounds
//! differently and the ustreamer/VNC references are libjpeg-turbo pixels.

use crate::image::{Image, CHANNELS};
use image_crate::{DynamicImage, ImageFormat, ImageReader};
use std::path::Path;

fn to_bgr(rgb: &mut [u8]) {
    for pixel in rgb.as_chunks_mut::<CHANNELS>().0 {
        pixel.swap(0, 2);
    }
}

fn to_rgb(image: &Image) -> Vec<u8> {
    let mut rgb = image.bgr.clone();
    to_bgr(&mut rgb);
    rgb
}

/// Decode a file the way `imread(filename, IMREAD_COLOR)` does: three channels,
/// eight bits, alpha discarded.
pub fn read(path: &Path) -> Option<Image> {
    let data = std::fs::read(path).ok()?;
    decode(&data)
}

fn decode_raster(data: &[u8]) -> Option<Image> {
    let reader = ImageReader::new(std::io::Cursor::new(data))
        .with_guessed_format()
        .ok()?;
    let decoded: DynamicImage = reader.decode().ok()?;
    let rgb = decoded.to_rgb8();
    let (width, height) = (rgb.width() as usize, rgb.height() as usize);
    let mut bytes = rgb.into_raw();
    to_bgr(&mut bytes);
    Some(Image::from_raw(width, height, bytes))
}

/// What `write_status` did, so the bindings can keep the old distinction
/// between an unwritable path and a format the core does not encode.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WriteStatus {
    Written,
    Unsupported,
    Empty,
    Failed,
}

/// Decode an in-memory stream the way `imdecode` does, for the formats the
/// migration keeps. JPEG is not bit-identical to libjpeg-turbo; see the S2b
/// plan, which excludes it from byte parity.
pub fn decode(data: &[u8]) -> Option<Image> {
    decode_with(crate::jpeg::library(), data)
}

pub(crate) fn decode_with(library: Option<&crate::jpeg::TurboJpeg>, data: &[u8]) -> Option<Image> {
    if crate::jpeg::is_jpeg(data) {
        if let Some(turbo) = library {
            match turbo.decode(data) {
                Some(image) => return Some(image),
                None => eprintln!("JPEG decode failed: {}", turbo.error()),
            }
        }
    }
    decode_raster(data)
}

/// Encode based on the extension, as `imwrite` does. Only the formats the
/// migration keeps are supported.
pub fn write_status(image: &Image, path: &Path) -> WriteStatus {
    if image.width == 0 || image.height == 0 {
        return WriteStatus::Empty;
    }
    let extension = path
        .extension()
        .and_then(|extension| extension.to_str())
        .map(str::to_ascii_lowercase);
    let written = match extension.as_deref() {
        Some("png") => {
            let rgb = to_rgb(image);
            let buffer =
                image_crate::RgbImage::from_raw(image.width as u32, image.height as u32, rgb)
                    .expect("buffer length matches the image size");
            buffer.save_with_format(path, ImageFormat::Png).is_ok()
        }
        Some("ppm" | "pnm") => std::fs::write(path, image.to_ppm()).is_ok(),
        Some("jpg" | "jpeg") => {
            let rgb = to_rgb(image);
            let buffer =
                image_crate::RgbImage::from_raw(image.width as u32, image.height as u32, rgb)
                    .expect("buffer length matches the image size");
            buffer.save_with_format(path, ImageFormat::Jpeg).is_ok()
        }
        Some("bmp") => {
            let rgb = to_rgb(image);
            let buffer =
                image_crate::RgbImage::from_raw(image.width as u32, image.height as u32, rgb)
                    .expect("buffer length matches the image size");
            buffer.save_with_format(path, ImageFormat::Bmp).is_ok()
        }
        _ => return WriteStatus::Unsupported,
    };
    if written {
        WriteStatus::Written
    } else {
        WriteStatus::Failed
    }
}

/// Encode based on the extension, as `imwrite` does.
pub fn write(image: &Image, path: &Path) -> bool {
    write_status(image, path) == WriteStatus::Written
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn write_rejects_empty_images_and_unknown_extensions() {
        let directory = std::env::temp_dir();
        let empty = Image::new(0, 0);
        assert_eq!(
            write_status(&empty, &directory.join("tinycv-empty.png")),
            WriteStatus::Empty
        );
        assert!(!write(&empty, &directory.join("tinycv-empty.png")));
        let flat = Image::new(1, 0);
        assert_eq!(
            write_status(&flat, &directory.join("tinycv-flat.png")),
            WriteStatus::Empty
        );
        let image = Image::from_raw(1, 1, vec![1, 2, 3]);
        assert_eq!(
            write_status(&image, &directory.join("tinycv-unknown.gif")),
            WriteStatus::Unsupported
        );
        assert!(!write(&image, &directory.join("tinycv-unknown.gif")));
        assert_eq!(
            write_status(&image, &directory.join("missing/tinycv-failed.png")),
            WriteStatus::Failed
        );
        for extension in ["jpg", "jpeg", "bmp"] {
            let path = directory.join(format!("tinycv-write.{extension}"));
            assert_eq!(write_status(&image, &path), WriteStatus::Written);
            assert_eq!(read(&path).expect("written file decodes").width, 1);
            std::fs::remove_file(path).unwrap();
        }
    }

    #[test]
    fn decode_reads_an_in_memory_stream() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../t/data/frame1.ppm");
        let bytes = std::fs::read(path).unwrap();
        let from_stream = decode(&bytes).expect("PPM decodes from memory");
        let from_file =
            read(&std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../t/data/frame1.ppm"));
        assert_eq!(
            from_stream.bgr,
            from_file.expect("PPM decodes from a file").bgr
        );
        assert!(decode(b"not an image").is_none());
    }
}
