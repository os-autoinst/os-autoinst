// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! `image_scale`: OpenCV's `resize(INTER_LINEAR)` for shrinking, a grey fill for
//! growing and a plain copy for unchanged sizes.
//!
//! Shrinking by exactly two in both directions takes OpenCV's `INTER_AREA` fast
//! path because `resize` rewrites `INTER_LINEAR` to `INTER_AREA` there. Every
//! other shrink uses the fixed-point bilinear filter with 11-bit coefficients.

use crate::image::{Image, CHANNELS};

const COEFF_SCALE: f32 = 2048.0;

fn resize_area_2x(image: &Image, width: usize, height: usize) -> Image {
    let mut out = Image::new(width, height);
    for y in 0..height {
        let top = image.row(2 * y);
        let bottom = image.row(2 * y + 1);
        for x in 0..width {
            for channel in 0..CHANNELS {
                let i = 2 * x * CHANNELS + channel;
                let j = i + CHANNELS;
                let sum = u32::from(top[i])
                    + u32::from(top[j])
                    + u32::from(bottom[i])
                    + u32::from(bottom[j]);
                out.row_mut(y)[x * CHANNELS + channel] = ((sum + 2) >> 2) as u8;
            }
        }
    }
    out
}

/// OpenCV's 8-bit fixed-point linear coefficients: coordinate in `f32`, the
/// weight scaled by 2048 and rounded to nearest even. Horizontal coordinates are
/// clamped into the image because the row filter reads one neighbour only at the
/// right edge; vertical coordinates are not, because the caller clips both rows.
fn coefficients(dst_len: usize, src_len: usize, clamp: bool) -> (Vec<i64>, Vec<[i16; 2]>) {
    let scale = src_len as f64 / dst_len as f64;
    let mut offsets = vec![0i64; dst_len];
    let mut alpha = vec![[0i16; 2]; dst_len];
    for (dst, (offset, coeff)) in offsets.iter_mut().zip(alpha.iter_mut()).enumerate() {
        let mut exact = ((dst as f64 + 0.5) * scale - 0.5) as f32;
        let mut source = exact.floor() as i64;
        exact -= source as f32;
        if clamp && source < 0 {
            exact = 0.0;
            source = 0;
        }
        if clamp && source >= src_len as i64 - 1 {
            exact = 0.0;
            source = src_len as i64 - 1;
        }
        *offset = source;
        coeff[0] = ((1.0 - exact) * COEFF_SCALE).round_ties_even() as i16;
        coeff[1] = (exact * COEFF_SCALE).round_ties_even() as i16;
    }
    (offsets, alpha)
}

fn resize_linear(image: &Image, width: usize, height: usize) -> Image {
    let (x_offsets, x_alpha) = coefficients(width, image.width, true);
    let (y_offsets, y_alpha) = coefficients(height, image.height, false);

    let stride = width * CHANNELS;
    let mut horizontal = vec![0i32; stride * image.height];
    for y in 0..image.height {
        let row = image.row(y);
        let line = &mut horizontal[y * stride..(y + 1) * stride];
        for (x, (offset, coeff)) in x_offsets.iter().zip(x_alpha.iter()).enumerate() {
            let start = *offset as usize * CHANNELS;
            for channel in 0..CHANNELS {
                let first = i32::from(row[start + channel]);
                let value = if *offset as usize + 1 >= image.width {
                    first * (COEFF_SCALE as i32)
                } else {
                    first * i32::from(coeff[0])
                        + i32::from(row[start + CHANNELS + channel]) * i32::from(coeff[1])
                };
                line[x * CHANNELS + channel] = value;
            }
        }
    }

    let mut out = Image::new(width, height);
    for y in 0..height {
        let top = y_offsets[y].max(0) as usize;
        let bottom = (y_offsets[y] + 1).clamp(0, image.height as i64 - 1) as usize;
        let (b0, b1) = (i32::from(y_alpha[y][0]), i32::from(y_alpha[y][1]));
        for x in 0..stride {
            let first = horizontal[top * stride + x] >> 4;
            let second = horizontal[bottom * stride + x] >> 4;
            let value = (((b0 * first) >> 16) + ((b1 * second) >> 16) + 2) >> 2;
            out.bgr[y * width * CHANNELS + x] = value.clamp(0, 255) as u8;
        }
    }
    out
}

pub fn scale(image: &Image, width: usize, height: usize) -> Image {
    if width == 0 || height == 0 {
        return Image::new(0, 0);
    }
    if image.height > height || image.width > width {
        if image.width == 2 * width && image.height == 2 * height {
            resize_area_2x(image, width, height)
        } else {
            resize_linear(image, width, height)
        }
    } else if image.height < height || image.width < width {
        let mut out = Image::new(width, height);
        for pixel in out.bgr.as_chunks_mut::<CHANNELS>().0 {
            pixel.fill(120);
        }
        for row in 0..image.height {
            out.row_mut(row)[..image.width * CHANNELS].copy_from_slice(image.row(row));
        }
        out
    } else {
        Image::from_raw(image.width, image.height, image.bgr.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zero_target_size_yields_an_empty_image() {
        let image = Image::new(4, 4);
        for (width, height) in [(0, 4), (4, 0)] {
            let scaled = scale(&image, width, height);
            assert_eq!((scaled.width, scaled.height), (0, 0));
        }
    }
}
