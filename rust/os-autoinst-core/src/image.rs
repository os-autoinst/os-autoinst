// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! Image storage, geometry types and the typed operations. Codecs live in
//! `codec`, scaling in `scale` and needle search in `search`; all of them are
//! pure Rust and no longer call into OpenCV.

pub const CHANNELS: usize = 3;

/// A rectangle in image coordinates. Dimensions are kept signed because the
/// C++ search code compares hint rectangles against image dimensions before it
/// knows whether they are valid.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: i64,
    pub y: i64,
    pub width: i64,
    pub height: i64,
}

impl Rect {
    pub const fn new(x: i64, y: i64, width: i64, height: i64) -> Rect {
        Rect {
            x,
            y,
            width,
            height,
        }
    }

    pub const fn full(width: usize, height: usize) -> Rect {
        Rect::new(0, 0, width as i64, height as i64)
    }

    pub fn area(self) -> i64 {
        self.width * self.height
    }

    /// The smallest rectangle covering both, matching `cv::Rect::operator|=`.
    pub fn union(self, other: Rect) -> Rect {
        let x1 = self.x.min(other.x);
        let y1 = self.y.min(other.y);
        let x2 = (self.x + self.width).max(other.x + other.width);
        let y2 = (self.y + self.height).max(other.y + other.height);
        Rect::new(x1, y1, x2 - x1, y2 - y1)
    }

    /// True when `other` lies completely inside `self`.
    pub fn contains(self, other: Rect) -> bool {
        other.x >= self.x
            && other.y >= self.y
            && other.x + other.width <= self.x + self.width
            && other.y + other.height <= self.y + self.height
    }
}

/// Result of a successful needle search.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Match {
    pub x: i64,
    pub y: i64,
    pub similarity: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SearchError {
    /// One of the images has no pixels; the C++ code threw and the shim swallowed it.
    EmptyImages,
    /// The hint rectangle does not fit the scene or leaves no template position.
    OutOfRange,
}

#[repr(C)]
pub struct Image {
    pub width: usize,
    pub height: usize,
    /// BGR, tightly packed, row major: the layout callers and `tinycv.xs` see.
    pub bgr: Vec<u8>,
    /// Grayscale copy produced by the last search, as `Image::prep` caches it.
    pub preped: Option<Vec<u8>>,
    /// Union of the ROIs blurred so far, as `Image::prep` caches it.
    pub prep_roi: Option<Rect>,
}

impl Image {
    pub fn new(width: usize, height: usize) -> Image {
        Image {
            width,
            height,
            bgr: vec![0; width * height * CHANNELS],
            preped: None,
            prep_roi: None,
        }
    }

    pub fn from_raw(width: usize, height: usize, bgr: Vec<u8>) -> Image {
        assert_eq!(
            bgr.len(),
            width * height * CHANNELS,
            "raw buffer does not match the image size"
        );
        Image {
            width,
            height,
            bgr,
            preped: None,
            prep_roi: None,
        }
    }

    pub fn pixels(&self) -> usize {
        self.width * self.height
    }

    pub fn row(&self, y: usize) -> &[u8] {
        let start = y * self.width * CHANNELS;
        &self.bgr[start..start + self.width * CHANNELS]
    }

    pub fn row_mut(&mut self, y: usize) -> &mut [u8] {
        let start = y * self.width * CHANNELS;
        &mut self.bgr[start..start + self.width * CHANNELS]
    }

    pub fn get(&self, x: usize, y: usize) -> [u8; 3] {
        let i = (y * self.width + x) * CHANNELS;
        [self.bgr[i], self.bgr[i + 1], self.bgr[i + 2]]
    }

    pub fn set(&mut self, x: usize, y: usize, pixel: [u8; 3]) {
        let i = (y * self.width + x) * CHANNELS;
        self.bgr[i] = pixel[0];
        self.bgr[i + 1] = pixel[1];
        self.bgr[i + 2] = pixel[2];
    }

    /// Fill a rectangle with one colour, clipped to the image bounds.
    pub fn fill_rect(&mut self, x: usize, y: usize, width: usize, height: usize, pixel: [u8; 3]) {
        for row in y..y + height {
            let row = self.row_mut(row);
            for col in (x * CHANNELS)..((x + width) * CHANNELS) {
                row[col] = pixel[col % CHANNELS];
            }
        }
    }

    pub fn copy_rect(&self, x: usize, y: usize, width: usize, height: usize) -> Image {
        let mut out = Image::new(width, height);
        for row in 0..height {
            let src = &self.row(y + row)[x * CHANNELS..(x + width) * CHANNELS];
            out.row_mut(row)[..src.len()].copy_from_slice(src);
        }
        out
    }

    /// Copy `src` into the rectangle at `(x, y)`, matching `Mat::copyTo` on a ROI.
    pub fn blend(&mut self, src: &Image, x: usize, y: usize) {
        for row in 0..src.height {
            let src_row = src.row(row);
            let dst_start = ((y + row) * self.width + x) * CHANNELS;
            self.bgr[dst_start..dst_start + src_row.len()].copy_from_slice(src_row);
        }
    }

    /// In-place binarisation on the integer mean of the three channels; the
    /// division is folded into `sum > 3 * level + 2` so the loop stays branch-light.
    pub fn threshold(&mut self, level: i32) {
        let limit = 3 * i64::from(level) + 2;
        for pixel in self.bgr.as_chunks_mut::<CHANNELS>().0 {
            let sum = i64::from(pixel[0]) + i64::from(pixel[1]) + i64::from(pixel[2]);
            let value = if sum > limit { 255 } else { 0 };
            pixel.fill(value);
        }
    }

    /// Channel means divided by 255 in OpenCV's order: red, green, blue.
    pub fn avg_color(&self) -> [f32; 3] {
        let mut sums = [0.0f64; 3];
        for pixel in self.bgr.as_chunks::<CHANNELS>().0 {
            sums.iter_mut()
                .zip(pixel.iter())
                .for_each(|(sum, channel)| *sum += f64::from(*channel));
        }
        let total = self.pixels() as f64;
        let blue = (sums[0] / total / 255.0) as f32;
        let green = (sums[1] / total / 255.0) as f32;
        let red = (sums[2] / total / 255.0) as f32;
        [red, green, blue]
    }

    pub fn abs_diff(&self, other: &Image) -> Image {
        let mut out = Image::new(self.width, self.height);
        out.bgr = self
            .bgr
            .iter()
            .zip(other.bgr.iter())
            .map(|(a, b)| a.abs_diff(*b))
            .collect();
        out
    }

    /// True when the sizes differ or any channel differs by more than `maxdiff`.
    pub fn differs(&self, other: &Image, maxdiff: u8) -> bool {
        if self.width != other.width || self.height != other.height {
            return true;
        }
        self.bgr
            .iter()
            .zip(other.bgr.iter())
            .any(|(a, b)| a.abs_diff(*b) > maxdiff)
    }

    /// P6 PPM encoding; OpenCV's encoder writes the raster as RGB, so the
    /// channels are swapped on the way out and back in.
    pub fn to_ppm(&self) -> Vec<u8> {
        let header = format!("P6\n{} {}\n255\n", self.width, self.height);
        let mut out = Vec::with_capacity(header.len() + self.bgr.len());
        out.extend_from_slice(header.as_bytes());
        out.extend(
            self.bgr
                .as_chunks::<CHANNELS>()
                .0
                .iter()
                .flat_map(|pixel| [pixel[2], pixel[1], pixel[0]]),
        );
        out
    }

    /// Decode a binary (P6) or ASCII (P3) PNM image; `None` for anything else.
    pub fn from_ppm(data: &[u8]) -> Option<Image> {
        let mut tokens = PnmTokens::new(data);
        let magic = tokens.next()?;
        let width = tokens.parse_usize()?;
        let height = tokens.parse_usize()?;
        let maxval = tokens.parse_usize()?;
        if maxval != 255 {
            return None;
        }
        let image = match magic {
            b"P6" => {
                let start = tokens.position()?;
                let len = width.checked_mul(height)?.checked_mul(CHANNELS)?;
                let rgb = data.get(start..start.checked_add(len)?)?;
                let bgr = rgb
                    .as_chunks::<CHANNELS>()
                    .0
                    .iter()
                    .flat_map(|pixel| [pixel[2], pixel[1], pixel[0]])
                    .collect();
                Image::from_raw(width, height, bgr)
            }
            b"P3" => {
                let total = width.checked_mul(height)?;
                let mut bgr = Vec::with_capacity(total * CHANNELS);
                let mut rgb = [0u8; 3];
                for slot in rgb.iter_mut() {
                    *slot = tokens.parse_usize()? as u8;
                }
                bgr.extend_from_slice(&[rgb[2], rgb[1], rgb[0]]);
                for _ in 1..total {
                    for slot in rgb.iter_mut() {
                        *slot = tokens.parse_usize()? as u8;
                    }
                    bgr.extend_from_slice(&[rgb[2], rgb[1], rgb[0]]);
                }
                Image::from_raw(width, height, bgr)
            }
            _ => return None,
        };
        Some(image)
    }
}

/// Minimal PNM header tokenizer: skips comments (# to end of line) and whitespace.
struct PnmTokens<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> PnmTokens<'a> {
    fn new(data: &'a [u8]) -> Self {
        PnmTokens { data, pos: 0 }
    }

    fn skip_blanks(&mut self) {
        while let Some(byte) = self.data.get(self.pos) {
            if byte.is_ascii_whitespace() {
                self.pos += 1;
            } else if *byte == b'#' {
                while self.data.get(self.pos).is_some_and(|byte| *byte != b'\n') {
                    self.pos += 1;
                }
            } else {
                return;
            }
        }
    }

    fn next(&mut self) -> Option<&'a [u8]> {
        self.skip_blanks();
        let start = self.pos;
        while self
            .data
            .get(self.pos)
            .is_some_and(|byte| !byte.is_ascii_whitespace())
        {
            self.pos += 1;
        }
        let token = &self.data[start..self.pos];
        (!token.is_empty()).then_some(token)
    }

    fn parse_usize(&mut self) -> Option<usize> {
        let token = self.next()?;
        let text = std::str::from_utf8(token).ok()?;
        text.parse().ok()
    }

    /// Offset just past the single whitespace byte that terminates the header.
    fn position(&mut self) -> Option<usize> {
        let end = self.pos.saturating_add(1);
        (end <= self.data.len()).then_some(end)
    }
}

/// "very different" answer of the C++ `image_similarity`.
pub const VERY_DIFF: f64 = 0.0;
/// "very similar" answer of the C++ `getPSNR` for identical images.
pub const VERY_SIM: f64 = 1000000.0;

impl Image {
    /// Decode a PNG, PPM or JPEG file into a BGR raster.
    pub fn read(path: impl AsRef<std::path::Path>) -> Option<Image> {
        crate::codec::read(path.as_ref())
    }

    /// Bilinear downscale, grey padding for growth, or a copy when unchanged.
    pub fn scale(&self, width: usize, height: usize) -> Image {
        crate::scale::scale(self, width, height)
    }

    /// Find `needle` in the region described by `roi` plus `margin`.
    pub fn search(
        &mut self,
        needle: &mut Image,
        roi: Rect,
        margin: i64,
    ) -> Result<Match, SearchError> {
        crate::search::search(self, needle, roi, margin)
    }

    /// Refresh the cached greyscale copy and blur the union of all requested ROIs.
    pub fn prep(&mut self, roi: Rect) {
        crate::search::prep(self, roi);
    }
}

impl Image {
    /// Peak signal-to-noise ratio as `getPSNR` computes it: the squared error
    /// sum is exact in `f64` for 8 bit channels, so this reproduces the C++
    /// result bit for bit regardless of the summation order.
    pub fn similarity(&self, other: &Image) -> f64 {
        if self.width != other.width || self.height != other.height {
            return VERY_DIFF;
        }
        let squared_error: u64 = self
            .bgr
            .iter()
            .zip(other.bgr.iter())
            .map(|(a, b)| {
                let difference = u64::from(a.abs_diff(*b));
                difference * difference
            })
            .sum();
        if squared_error == 0 {
            return VERY_SIM;
        }
        let squared_error = squared_error as f64;
        let noise = squared_error.sqrt();
        let signal = 255.0 * 255.0 * 3.0 * self.pixels() as f64;
        10.0 * (signal / (noise * noise)).log10()
    }
}

#[cfg(test)]
mod rect_tests {
    use super::*;

    #[test]
    fn union_full_area_and_containment() {
        let outer = Rect::new(1, 2, 10, 10);
        assert!(outer.contains(Rect::new(2, 3, 5, 5)));
        assert!(!outer.contains(Rect::new(0, 3, 5, 5)));
        assert!(!outer.contains(Rect::new(2, 1, 5, 5)));
        assert!(!outer.contains(Rect::new(2, 3, 20, 5)));
        assert!(!outer.contains(Rect::new(2, 3, 5, 20)));
        assert_eq!(
            Rect::new(0, 0, 0, 0).union(Rect::new(2, 3, 4, 5)),
            Rect::new(0, 0, 6, 8)
        );
        assert_eq!(Rect::full(4, 5), Rect::new(0, 0, 4, 5));
        assert_eq!(Rect::new(1, 2, 3, 4).area(), 12);
    }
}
