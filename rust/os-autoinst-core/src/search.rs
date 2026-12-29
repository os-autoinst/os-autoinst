// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! `image_search`: greyscale preparation, the binomial blur, squared-difference
//! template matching and the C++ similarity mapping.
//!
//! `matchTemplate(TM_SQDIFF)` in the legacy implementation is a cross-correlation
//! through a DFT plus a windowed sum of squared intensities, so the result matrix is
//! `sum(I^2) + sum(T^2) - 2 * sum(I * T)`. This module forms the same matrix from the
//! same decomposition, with the cross-correlation computed by `rustfft` instead of by
//! squaring every template position. All three terms are integers far below `2^53`, so
//! the transform is rounded back to `u64` and the matrix is byte-identical to an exact
//! squared difference; only the arithmetic path changes, not the numbers.

use std::sync::{Mutex, OnceLock};

use rustfft::num_complex::Complex;
use rustfft::{Fft, FftPlanner};

use crate::image::{Image, Match, Rect, SearchError, CHANNELS};

const BY: u32 = 3735;
const GY: u32 = 19235;
const RY: u32 = 9798;
const GRAY_SHIFT: u32 = 15;
const MIN_WINDOW: f32 = 10.0;
const VERY_GOOD: f64 = 0.9;

/// Below this many template-pixel products the direct loop beats a transform, whose
/// plan setup alone costs more than a few thousand multiply-adds.
const DIRECT_LIMIT: u64 = 1 << 16;

static PLANNER: OnceLock<Mutex<FftPlanner<f64>>> = OnceLock::new();

/// OpenCV's BGR to grey for 8-bit images: 15-bit coefficients and one rounding.
pub fn grayscale(image: &Image) -> Vec<u8> {
    image
        .bgr
        .as_chunks::<CHANNELS>()
        .0
        .iter()
        .map(|pixel| {
            let sum =
                u32::from(pixel[0]) * BY + u32::from(pixel[1]) * GY + u32::from(pixel[2]) * RY;
            ((sum + (1 << (GRAY_SHIFT - 1))) >> GRAY_SHIFT) as u8
        })
        .collect()
}

fn reflect101(index: i64, length: i64) -> i64 {
    if length == 1 {
        return 0;
    }
    if index < 0 {
        -index
    } else if index >= length {
        2 * (length - 1) - index
    } else {
        index
    }
}

/// GaussianBlur(3x3, sigma 0) with BORDER_REFLECT_101 over the full parent image;
/// inside `rect` only, as the C++ code blurs a submatrix in place.
fn blur(gray: &mut [u8], width: usize, height: usize, rect: Rect) {
    let source = gray.to_vec();
    let (long_width, long_height) = (width as i64, height as i64);
    for y in rect.y..rect.y + rect.height {
        for x in rect.x..rect.x + rect.width {
            let mut sum = 0u32;
            for dy in -1..=1 {
                let row = reflect101(y + dy, long_height) as usize;
                let row_weight = if dy == 0 { 2 } else { 1 };
                for dx in -1..=1 {
                    let col = reflect101(x + dx, long_width) as usize;
                    let weight = if dx == 0 { 2 } else { 1 };
                    sum += u32::from(source[row * width + col]) * weight * row_weight;
                }
            }
            gray[(y * long_width + x) as usize] = ((sum + 8) >> 4) as u8;
        }
    }
}

/// Refresh the greyscale cache and blur the union of every ROI asked for so far.
pub fn prep(image: &mut Image, roi: Rect) {
    if let (Some(_), Some(prepared)) = (&image.preped, image.prep_roi) {
        if prepared.contains(roi) {
            return;
        }
    }
    let mut prepared = match image.prep_roi {
        Some(previous) => previous.union(roi),
        None => Rect::new(0, 0, 0, 0).union(roi),
    };
    let mut gray = grayscale(image);
    if (image.width * image.height) as f64 * 0.5 <= prepared.area() as f64 {
        prepared = Rect::full(image.width, image.height);
    }
    blur(&mut gray, image.width, image.height, prepared);
    image.preped = Some(gray);
    image.prep_roi = Some(prepared);
}

/// Exact squared difference for every template position inside the scene area.
///
/// Regions small enough that the direct loop wins keep it; everything else goes
/// through the correlation, which turns `O(positions * template)` into
/// `O(area log area)`.
#[allow(clippy::too_many_arguments)]
fn ssd_matrix(
    scene: &[u8],
    scene_width: usize,
    scene_x: usize,
    scene_y: usize,
    needle: &[u8],
    needle_width: usize,
    needle_x: usize,
    needle_y: usize,
    width: usize,
    height: usize,
    result_width: usize,
    result_height: usize,
) -> Vec<u64> {
    let positions = result_width as u64 * result_height as u64;
    if positions * (width as u64 * height as u64) <= DIRECT_LIMIT {
        return ssd_matrix_direct(
            scene,
            scene_width,
            scene_x,
            scene_y,
            needle,
            needle_width,
            needle_x,
            needle_y,
            width,
            height,
            result_width,
            result_height,
        );
    }
    ssd_matrix_transform(
        scene,
        scene_width,
        scene_x,
        scene_y,
        needle,
        needle_width,
        needle_x,
        needle_y,
        width,
        height,
        result_width,
        result_height,
    )
}

#[allow(clippy::too_many_arguments)]
fn ssd_matrix_direct(
    scene: &[u8],
    scene_width: usize,
    scene_x: usize,
    scene_y: usize,
    needle: &[u8],
    needle_width: usize,
    needle_x: usize,
    needle_y: usize,
    width: usize,
    height: usize,
    result_width: usize,
    result_height: usize,
) -> Vec<u64> {
    let mut matrix = Vec::with_capacity(result_width * result_height);
    for row in 0..result_height {
        for col in 0..result_width {
            matrix.push(squared_difference(
                scene,
                scene_width,
                (scene_x + col) as i64,
                (scene_y + row) as i64,
                needle,
                needle_width,
                needle_x as i64,
                needle_y as i64,
                width as i64,
                height as i64,
            ));
        }
    }
    matrix
}

/// Zero-padded circular cross-correlation, `sum(I^2)` from a sliding column sum and the
/// constant `sum(T^2)` added back: the `TM_SQDIFF` matrix without the per-position loop.
#[allow(clippy::too_many_arguments)]
fn ssd_matrix_transform(
    scene: &[u8],
    scene_width: usize,
    scene_x: usize,
    scene_y: usize,
    needle: &[u8],
    needle_width: usize,
    needle_x: usize,
    needle_y: usize,
    width: usize,
    height: usize,
    result_width: usize,
    result_height: usize,
) -> Vec<u64> {
    let area_width = result_width + width - 1;
    let area_height = result_height + height - 1;
    // Rounding the transform length up to an even number keeps the top-level length out of
    // `rustfft`'s prime-size path without padding to the next power of two, which would
    // quadruple the buffer on a 1050 pixel search area.
    let columns = area_width.next_multiple_of(2);
    let rows = area_height.next_multiple_of(2);

    // `FftPlanner` caches its twiddle tables per length but allocates them on first use,
    // and a search area repeats its length across every needle of a job, so the planner is
    // shared instead of rebuilt per call.
    let (forward_columns, forward_rows, inverse_columns, inverse_rows) = {
        let mut planner = PLANNER
            .get_or_init(|| Mutex::new(FftPlanner::<f64>::new()))
            .lock()
            // a poisoned plan cache holds no invariant that a panic could have broken
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        (
            planner.plan_fft_forward(columns),
            planner.plan_fft_forward(rows),
            planner.plan_fft_inverse(columns),
            planner.plan_fft_inverse(rows),
        )
    };

    let mut scene_freq = vec![Complex::new(0.0, 0.0); rows * columns];
    for y in 0..area_height {
        let source = (scene_y + y) * scene_width + scene_x;
        for x in 0..area_width {
            scene_freq[y * columns + x] = Complex::new(f64::from(scene[source + x]), 0.0);
        }
    }
    let mut needle_freq = vec![Complex::new(0.0, 0.0); rows * columns];
    let mut needle_energy = 0u64;
    for y in 0..height {
        let source = (needle_y + y) * needle_width + needle_x;
        for x in 0..width {
            let value = u64::from(needle[source + x]);
            needle_energy += value * value;
            needle_freq[y * columns + x] = Complex::new(value as f64, 0.0);
        }
    }

    transform_2d(
        &mut scene_freq,
        rows,
        columns,
        &*forward_columns,
        &*forward_rows,
    );
    transform_2d(
        &mut needle_freq,
        rows,
        columns,
        &*forward_columns,
        &*forward_rows,
    );
    for (scene, needle) in scene_freq.iter_mut().zip(needle_freq.iter()) {
        *scene *= needle.conj();
    }
    transform_2d(
        &mut scene_freq,
        rows,
        columns,
        &*inverse_columns,
        &*inverse_rows,
    );

    let scale = 1.0 / (rows * columns) as f64;
    let mut column_sums = vec![0u64; area_width];
    for y in 0..height {
        let source = (scene_y + y) * scene_width + scene_x;
        for x in 0..area_width {
            let value = u64::from(scene[source + x]);
            column_sums[x] += value * value;
        }
    }

    let mut matrix = Vec::with_capacity(result_width * result_height);
    for row in 0..result_height {
        let mut window = 0u64;
        for sum in &column_sums[..width - 1] {
            window += sum;
        }
        for col in 0..result_width {
            window += column_sums[col + width - 1];
            let correlation = scene_freq[row * columns + col].re * scale;
            let difference = window as f64 + needle_energy as f64 - 2.0 * correlation;
            matrix.push(difference.round().max(0.0) as u64);
            window -= column_sums[col];
        }
        if row + 1 < result_height {
            let leaving = (scene_y + row) * scene_width + scene_x;
            let entering = (scene_y + row + height) * scene_width + scene_x;
            for x in 0..area_width {
                let out = u64::from(scene[leaving + x]);
                let new = u64::from(scene[entering + x]);
                column_sums[x] = column_sums[x] - out * out + new * new;
            }
        }
    }
    matrix
}

/// In-place two-dimensional transform: every row, then every column.
fn transform_2d(
    buffer: &mut [Complex<f64>],
    rows: usize,
    columns: usize,
    row_plan: &dyn Fft<f64>,
    column_plan: &dyn Fft<f64>,
) {
    for y in 0..rows {
        row_plan.process(&mut buffer[y * columns..(y + 1) * columns]);
    }
    let mut column = vec![Complex::new(0.0, 0.0); rows];
    for x in 0..columns {
        for (y, value) in column.iter_mut().enumerate() {
            *value = buffer[y * columns + x];
        }
        column_plan.process(&mut column);
        for y in 0..rows {
            buffer[y * columns + x] = column[y];
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn squared_difference(
    scene: &[u8],
    scene_width: usize,
    scene_x: i64,
    scene_y: i64,
    needle: &[u8],
    needle_width: usize,
    needle_x: i64,
    needle_y: i64,
    width: i64,
    height: i64,
) -> u64 {
    let mut total = 0u64;
    for row in 0..height as usize {
        let scene_row = (scene_y as usize + row) * scene_width + scene_x as usize;
        let needle_row = (needle_y as usize + row) * needle_width + needle_x as usize;
        for col in 0..width as usize {
            let difference =
                i64::from(scene[scene_row + col]) - i64::from(needle[needle_row + col]);
            total += (difference * difference) as u64;
        }
    }
    total
}

#[allow(clippy::too_many_arguments)]
fn mean_squared_error(
    scene: &[u8],
    scene_width: usize,
    needle: &[u8],
    needle_width: usize,
    scene_x: i64,
    scene_y: i64,
    needle_x: i64,
    needle_y: i64,
    width: i64,
    height: i64,
) -> f64 {
    let total = squared_difference(
        scene,
        scene_width,
        scene_x,
        scene_y,
        needle,
        needle_width,
        needle_x,
        needle_y,
        width,
        height,
    );
    total as f64 / (width * height) as f64
}

/// Match the needle ROI in the scene, exactly like `search_TEMPLATE`.
pub fn search(
    scene: &mut Image,
    needle: &mut Image,
    roi: Rect,
    margin: i64,
) -> Result<Match, SearchError> {
    if scene.width == 0 || scene.height == 0 || needle.width == 0 || needle.height == 0 {
        return Err(SearchError::EmptyImages);
    }
    let scene_width = scene.width as i64;
    let scene_height = scene.height as i64;
    let needle_width = needle.width as i64;
    let needle_height = needle.height as i64;
    let (x, y, width, height) = (roi.x, roi.y, roi.width, roi.height);
    let Some(right) = x.checked_add(width) else {
        return Err(SearchError::OutOfRange);
    };
    let Some(bottom) = y.checked_add(height) else {
        return Err(SearchError::OutOfRange);
    };
    if x < 0
        || y < 0
        || width <= 0
        || height <= 0
        || right > scene_width
        || bottom > scene_height
        || right > needle_width
        || bottom > needle_height
    {
        return Err(SearchError::OutOfRange);
    }

    let scaled_x = x * scene_width / needle_width;
    let scaled_y = y * scene_height / needle_height;
    let area_x = scaled_x.saturating_sub(margin).max(0);
    let area_y = scaled_y.saturating_sub(margin).max(0);
    let area_width = scaled_x
        .saturating_add(width)
        .saturating_add(margin)
        .min(scene_width)
        - area_x;
    let area_height = scaled_y
        .saturating_add(height)
        .saturating_add(margin)
        .min(scene_height)
        - area_y;

    scene.prep(Rect::new(area_x, area_y, area_width, area_height));
    needle.prep(Rect::new(x, y, width, height));

    let result_width = area_width - width + 1;
    let result_height = area_height - height + 1;
    #[allow(clippy::needless_bitwise_bool)]
    let fits = (result_width > 0) & (result_height > 0);
    if !fits {
        return Err(SearchError::OutOfRange);
    }

    let prepared = scene
        .preped
        .as_ref()
        .expect("prep always installs the greyscale cache");
    let needle_prepared = needle
        .preped
        .as_ref()
        .expect("prep always installs the greyscale cache");
    let to_float = |value: u64| value as f32;

    let centre_x = scaled_x - area_x;
    let centre_y = scaled_y - area_y;
    let centre = to_float(squared_difference(
        prepared,
        scene.width,
        area_x + centre_x,
        area_y + centre_y,
        needle_prepared,
        needle.width,
        x,
        y,
        width,
        height,
    ));
    if centre == 0.0 {
        return Ok(Match {
            x: scaled_x,
            y: scaled_y,
            similarity: 1.0,
        });
    }

    let mut minimum = centre + MIN_WINDOW;
    let matrix = ssd_matrix(
        prepared,
        scene.width,
        area_x as usize,
        area_y as usize,
        needle_prepared,
        needle.width,
        x as usize,
        y as usize,
        width as usize,
        height as usize,
        result_width as usize,
        result_height as usize,
    );
    let mut candidates: Vec<(i64, i64)> = Vec::new();
    for row in 0..result_height {
        for col in 0..result_width {
            let value = to_float(matrix[(row * result_width + col) as usize]);
            if value > minimum {
                continue;
            }
            let value_with_window = value + MIN_WINDOW;
            if value_with_window < minimum {
                minimum = value_with_window;
                candidates.clear();
            }
            candidates.push((col, row));
        }
    }

    let origin = (scaled_x, scaled_y);
    candidates.sort_by(|a, b| distance(origin, *a).total_cmp(&distance(origin, *b)));
    let (best_x, best_y) = candidates[0];
    let found_x = best_x + area_x;
    let found_y = best_y + area_y;

    let mse = mean_squared_error(
        prepared,
        scene.width,
        needle_prepared,
        needle.width,
        found_x,
        found_y,
        x,
        y,
        width,
        height,
    );
    let similarity = (VERY_GOOD + (40.0 - mse) / 380.0).clamp(0.0, 1.0);
    Ok(Match {
        x: found_x,
        y: found_y,
        similarity,
    })
}

fn distance(origin: (i64, i64), point: (i64, i64)) -> f64 {
    let dx = (origin.0 - point.0) as f64;
    let dy = (origin.1 - point.1) as f64;
    (dx * dx + dy * dy).sqrt()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_an_invalid_roi_on_a_real_screenshot_instead_of_panicking() {
        let fixture = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../t/data/059-bootloader-net-source/"
        );
        let mut scene = Image::read(format!("{fixture}o3-6384325-bootloader-9.png")).unwrap();
        let mut needle =
            Image::read(format!("{fixture}inst-instsourcedialog-http-20191213.png")).unwrap();
        for (width, height) in [(-100, -100), (-1, 189), (333, -1), (0, 189), (333, 0)] {
            let result = search(
                &mut scene,
                &mut needle,
                Rect::new(233, 145, width, height),
                20,
            );
            assert_eq!(result, Err(SearchError::OutOfRange), "roi {width}x{height}");
        }
    }

    #[test]
    fn rejects_roi_coordinate_addition_overflow() {
        let mut scene = Image::from_raw(2, 2, vec![0; 12]);
        let mut needle = Image::from_raw(1, 1, vec![0; 3]);
        for (x, y, width, height) in [(i64::MAX, 0, 1, 1), (0, i64::MAX, 1, 1)] {
            let result = search(&mut scene, &mut needle, Rect::new(x, y, width, height), 0);
            assert_eq!(result, Err(SearchError::OutOfRange));
        }
    }

    #[test]
    fn rejects_roi_larger_than_the_needle_dimensions() {
        let mut scene = Image::from_raw(10, 10, vec![0; 300]);
        let mut needle = Image::from_raw(2, 2, vec![0; 12]);
        for (width, height) in [(3, 1), (1, 3)] {
            let result = search(&mut scene, &mut needle, Rect::new(0, 0, width, height), 0);
            assert_eq!(result, Err(SearchError::OutOfRange));
        }
    }

    fn speckle(width: usize, height: usize, salt: usize) -> Vec<u8> {
        (0..width * height * CHANNELS)
            .map(|index| ((index * 37 + salt) % 251) as u8)
            .collect()
    }

    #[test]
    fn direct_and_transform_matrices_agree() {
        let scene = speckle(60, 50, 11);
        let needle = speckle(20, 20, 97);
        let direct = ssd_matrix_direct(&scene, 60, 4, 3, &needle, 20, 2, 5, 9, 7, 48, 40);
        let transform = ssd_matrix_transform(&scene, 60, 4, 3, &needle, 20, 2, 5, 9, 7, 48, 40);
        assert_eq!(direct.len(), 48 * 40);
        assert_eq!(direct, transform);
    }

    #[test]
    fn transform_matrix_is_exact_at_the_direct_limit() {
        let scene = speckle(90, 70, 5);
        let needle = speckle(30, 30, 29);
        let direct = ssd_matrix_direct(&scene, 90, 6, 4, &needle, 30, 3, 2, 21, 19, 60, 48);
        let transform = ssd_matrix_transform(&scene, 90, 6, 4, &needle, 30, 3, 2, 21, 19, 60, 48);
        assert_eq!(direct, transform);
    }

    #[test]
    fn a_whole_scene_search_finishes_without_squaring_every_position() {
        let (width, height) = (600, 400);
        let pixels = speckle(width, height, 3);
        let mut scene = Image::from_raw(width, height, pixels.clone());
        let mut needle = Image::from_raw(width, height, pixels);
        let hint = (40, 130, 40, 40);
        let start = std::time::Instant::now();
        let found = scene
            .search(&mut needle, Rect::new(hint.0, hint.1, hint.2, hint.3), 0)
            .unwrap();
        let elapsed = start.elapsed();
        assert_eq!((found.x, found.y), (hint.0, hint.1));
        assert!(
            elapsed < std::time::Duration::from_secs(4),
            "whole-scene search took {elapsed:?}, the per-position loop is back"
        );
    }
}
