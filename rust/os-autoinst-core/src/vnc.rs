// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! VNC/IPMI pixel mapping: colour maps, RAW, RGB555, UYVY and ZRLE.

use crate::image::{Image, CHANNELS};

pub struct VncInfo {
    do_endian_conversion: bool,
    true_colour: bool,
    bytes_per_pixel: u32,
    red_mask: u32,
    red_shift: u32,
    green_mask: u32,
    green_shift: u32,
    blue_mask: u32,
    blue_shift: u32,
    blue_scale: u8,
    green_scale: u8,
    red_scale: u8,
    colour_map: [[u8; 3]; 256],
}

fn scale(mask: u32) -> u8 {
    (256 / (mask + 1)) as u8
}

impl VncInfo {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        do_endian_conversion: bool,
        true_colour: bool,
        bytes_per_pixel: u32,
        red_mask: u32,
        red_shift: u32,
        green_mask: u32,
        green_shift: u32,
        blue_mask: u32,
        blue_shift: u32,
    ) -> VncInfo {
        VncInfo {
            do_endian_conversion,
            true_colour,
            bytes_per_pixel,
            red_mask,
            red_shift,
            green_mask,
            green_shift,
            blue_mask,
            blue_shift,
            blue_scale: scale(blue_mask),
            green_scale: scale(green_mask),
            red_scale: scale(red_mask),
            colour_map: [[0; 3]; 256],
        }
    }

    pub fn colour(&self, index: u32) -> [u8; 3] {
        self.colour_map[index as usize % 256]
    }

    pub fn bytes_per_pixel(&self) -> u32 {
        self.bytes_per_pixel
    }

    pub fn set_colour(&mut self, index: u32, red: u32, green: u32, blue: u32) {
        self.colour_map[index as usize % 256] = [blue as u8, green as u8, red as u8];
    }

    fn read_u16(data: &[u8], offset: &mut usize, do_endian_conversion: bool) -> u16 {
        let pixel = u16::from_le_bytes([data[*offset], data[*offset + 1]]);
        *offset += 2;
        if do_endian_conversion {
            pixel.swap_bytes()
        } else {
            pixel
        }
    }

    /// A true-colour pixel from the raw stream, advancing `offset`.
    pub fn read_pixel(&self, data: &[u8], offset: &mut usize) -> [u8; 3] {
        let pixel: u32 = match self.bytes_per_pixel {
            2 => u32::from(Self::read_u16(data, offset, self.do_endian_conversion)),
            4 => {
                let raw = u32::from_le_bytes([
                    data[*offset],
                    data[*offset + 1],
                    data[*offset + 2],
                    data[*offset + 3],
                ]);
                *offset += 4;
                if self.do_endian_conversion {
                    raw.swap_bytes()
                } else {
                    raw
                }
            }
            1 => {
                let index = data[*offset];
                *offset += 1;
                if !self.true_colour {
                    return self.colour_map[index as usize];
                }
                u32::from(index)
            }
            _ => {
                let raw = u32::from(data[*offset])
                    | u32::from(data[*offset + 1]) << 8
                    | u32::from(data[*offset + 2]) << 16;
                *offset += 3;
                raw
            }
        };
        let blue = ((pixel >> self.blue_shift) & self.blue_mask) as u8;
        let green = ((pixel >> self.green_shift) & self.green_mask) as u8;
        let red = ((pixel >> self.red_shift) & self.red_mask) as u8;
        [
            blue.wrapping_mul(self.blue_scale),
            green.wrapping_mul(self.green_scale),
            red.wrapping_mul(self.red_scale),
        ]
    }

    /// A pixel for ZRLE composite encodings, which ignores `true_colour` for 1 bpp.
    /// Bounds-checked `read_cpixel`: `None` when the stream ends mid-pixel.
    pub fn read_cpixel_checked(&self, data: &[u8], offset: &mut usize) -> Option<[u8; 3]> {
        let length = match self.bytes_per_pixel {
            1 => 1,
            2 => 2,
            _ => 3,
        };
        let end = offset.checked_add(length)?;
        data.get(*offset..end)?;
        Some(self.read_cpixel(data, offset))
    }

    pub fn read_cpixel(&self, data: &[u8], offset: &mut usize) -> [u8; 3] {
        match self.bytes_per_pixel {
            1 => {
                let index = data[*offset];
                *offset += 1;
                self.colour_map[index as usize]
            }
            2 => {
                let pixel = u32::from(Self::read_u16(data, offset, self.do_endian_conversion));
                let blue = ((pixel >> self.blue_shift) & self.blue_mask) as u8;
                let green = ((pixel >> self.green_shift) & self.green_mask) as u8;
                let red = ((pixel >> self.red_shift) & self.red_mask) as u8;
                [
                    blue.wrapping_mul(self.blue_scale),
                    green.wrapping_mul(self.green_scale),
                    red.wrapping_mul(self.red_scale),
                ]
            }
            _ => {
                let first = data[*offset];
                let second = data[*offset + 1];
                let third = data[*offset + 2];
                *offset += 3;
                if self.do_endian_conversion {
                    [third, second, first]
                } else {
                    [first, second, third]
                }
            }
        }
    }
}

/// Fill the rectangle with one pixel read from `data`.
pub fn fill_pixel(
    image: &mut Image,
    data: &[u8],
    info: &VncInfo,
    x: usize,
    y: usize,
    width: usize,
    height: usize,
) {
    let mut offset = 0;
    let pixel = info.read_pixel(data, &mut offset);
    image.fill_rect(x, y, width, height, pixel);
}

/// Map a RAW encoding rectangle, growing nothing: the rectangle must fit.
pub fn map_raw_data(
    image: &mut Image,
    data: &[u8],
    origin_x: usize,
    origin_y: usize,
    width: usize,
    height: usize,
    info: &VncInfo,
) {
    let mut offset = 0;
    for y in 0..height {
        for x in 0..width {
            let pixel = info.read_pixel(data, &mut offset);
            image.set(origin_x + x, origin_y + y, pixel);
        }
    }
}

/// IPMI Supermicro X9: 16 bit RGB555, one buffer per image.
pub fn map_raw_data_rgb555(image: &mut Image, data: &[u8]) {
    let mut offset = 0;
    for y in 0..image.height {
        for x in 0..image.width {
            let mut pixel = i64::from(data[offset]) + i64::from(data[offset + 1]) * 256;
            offset += 2;
            let blue = (pixel % 32 * 8) as u8;
            pixel >>= 5;
            let green = (pixel % 32 * 8) as u8;
            pixel >>= 5;
            let red = (pixel % 32 * 8) as u8;
            image.set(x, y, [blue, green, red]);
        }
    }
}

fn clamp(value: i32) -> u8 {
    value.clamp(0, 255) as u8
}

/// Raw data from v4l2: UYVY, two horizontally subsampled 4:2:2 pixels per 4 bytes.
pub fn map_raw_data_uyvy(image: &mut Image, data: &[u8]) {
    for y in 0..image.height {
        for x in (0..image.width).step_by(2) {
            let offset = (y * image.width + x) * 2;
            let u = i32::from(data[offset]);
            let y1 = i32::from(data[offset + 1]) - 16;
            let v = i32::from(data[offset + 2]);
            let y2 = i32::from(data[offset + 3]) - 16;
            let cb = u - 128;
            let cr = v - 128;

            let r1 = (298 * y1 + 409 * cr + 128) >> 8;
            let g1 = (298 * y1 - 100 * cb - 208 * cr + 128) >> 8;
            let b1 = (298 * y1 + 516 * cb + 128) >> 8;
            let r2 = (298 * y2 + 409 * cr + 128) >> 8;
            let g2 = (298 * y2 - 100 * cb - 208 * cr + 128) >> 8;
            let b2 = (298 * y2 + 516 * cb + 128) >> 8;

            image.set(x, y, [clamp(b1), clamp(g1), clamp(r1)]);
            image.set(x + 1, y, [clamp(b2), clamp(g2), clamp(r2)]);
        }
    }
}

/// Bounds-checked reader over a ZRLE stream.
struct Cursor<'a> {
    data: &'a [u8],
    offset: usize,
}

impl Cursor<'_> {
    fn byte(&mut self) -> Option<u8> {
        let value = *self.data.get(self.offset)?;
        self.offset += 1;
        Some(value)
    }

    fn peek(&self) -> Option<u8> {
        self.data.get(self.offset).copied()
    }

    fn cpixel(&mut self, info: &VncInfo) -> Option<[u8; 3]> {
        info.read_cpixel_checked(self.data, &mut self.offset)
    }
}

/// Why a ZRLE update was rejected: the wire rectangle is unusable, or the
/// stream ended before the rectangle was full.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ZrleError {
    Geometry,
    Truncated,
}

/// Largest framebuffer a ZRLE update may grow to; no VNC server needs more and
/// this keeps a hostile rectangle from requesting gigabytes.
const ZRLE_MAX_PIXELS: usize = 16 * 1024 * 1024;

/// How far a single rect may exceed the framebuffer while the client learns the
/// new size. The legacy growth cases (2x2 -> 8x8 and 2x2 -> 70x2) stay below it.
const ZRLE_MAX_GROWTH: usize = 4096;

fn zrle_canvas_size(image: &Image, right: usize, bottom: usize) -> Option<(usize, usize)> {
    if right > image.width + ZRLE_MAX_GROWTH || bottom > image.height + ZRLE_MAX_GROWTH {
        return None;
    }
    let width = right.max(image.width);
    let height = bottom.max(image.height);
    width
        .checked_mul(height)
        .filter(|pixels| *pixels <= ZRLE_MAX_PIXELS)
        .map(|_| (width, height))
}

fn geometry_to_usize(value: i64) -> Result<usize, ZrleError> {
    usize::try_from(value).map_err(|_| ZrleError::Geometry)
}

/// ZRLE tiles as described in RFB 3.8; returns the bytes consumed. The
/// destination image is only replaced after a complete decode.
pub fn map_raw_data_zrle(
    image: &mut Image,
    x: i64,
    y: i64,
    w: i64,
    h: i64,
    info: &VncInfo,
    data: &[u8],
) -> Result<i64, ZrleError> {
    if x < 0 || y < 0 || w < 0 || h < 0 {
        return Err(ZrleError::Geometry);
    }
    let right = geometry_to_usize(x.checked_add(w).ok_or(ZrleError::Geometry)?)?;
    let bottom = geometry_to_usize(y.checked_add(h).ok_or(ZrleError::Geometry)?)?;
    let (canvas_width, canvas_height) =
        zrle_canvas_size(image, right, bottom).ok_or(ZrleError::Geometry)?;
    if canvas_width > image.width || canvas_height > image.height {
        let mut canvas = Image::new(canvas_width, canvas_height);
        let used = decode_zrle(&mut canvas, x, y, w, h, info, data)?;
        *image = canvas;
        return Ok(used);
    }
    let backup = image.copy_rect(x as usize, y as usize, w as usize, h as usize);
    match decode_zrle(image, x, y, w, h, info, data) {
        Ok(used) => {
            image.preped = None;
            image.prep_roi = None;
            Ok(used)
        }
        Err(err) => {
            image.blend(&backup, x as usize, y as usize);
            Err(err)
        }
    }
}

fn decode_zrle(
    canvas: &mut Image,
    x: i64,
    y: i64,
    w: i64,
    h: i64,
    info: &VncInfo,
    data: &[u8],
) -> Result<i64, ZrleError> {
    let mut cursor = Cursor { data, offset: 0 };
    let mut cursor_y = y;
    let mut remaining_h = h;
    while remaining_h > 0 {
        let mut cursor_x = x;
        let mut remaining_w = w;
        while remaining_w > 0 {
            let sub_encoding = cursor.byte().ok_or(ZrleError::Truncated)?;
            let tile_width = remaining_w.min(64);
            let tile_height = remaining_h.min(64);
            let (tx, ty) = (cursor_x as usize, cursor_y as usize);
            let (tw, th) = (tile_width as usize, tile_height as usize);

            if sub_encoding == 1 {
                let colour = cursor.cpixel(info).ok_or(ZrleError::Truncated)?;
                for j in 0..th {
                    for i in 0..tw {
                        canvas.set(tx + i, ty + j, colour);
                    }
                }
            } else if sub_encoding == 0 {
                for j in 0..th {
                    for i in 0..tw {
                        let colour = cursor.cpixel(info).ok_or(ZrleError::Truncated)?;
                        canvas.set(tx + i, ty + j, colour);
                    }
                }
            } else if sub_encoding == 128 {
                let mut j = 0;
                let mut i = 0;
                while j < th {
                    let colour = cursor.cpixel(info).ok_or(ZrleError::Truncated)?;
                    let mut length = 1i64;
                    loop {
                        let run = cursor.byte().ok_or(ZrleError::Truncated)?;
                        length += i64::from(run);
                        if run != 0xff {
                            break;
                        }
                    }
                    advance_run(&mut length, &mut i, &mut j, tw, th, canvas, tx, ty, colour);
                }
            } else {
                let palette_size;
                let mut palette_bpp = 8;
                if sub_encoding >= 130 {
                    palette_size = usize::from(sub_encoding - 128);
                } else {
                    palette_bpp = if sub_encoding > 4 {
                        4
                    } else if sub_encoding > 2 {
                        2
                    } else {
                        1
                    };
                    palette_size = usize::from(sub_encoding);
                }

                let mut palette = [[0u8; 3]; 128];
                for slot in palette.iter_mut().take(palette_size) {
                    *slot = cursor.cpixel(info).ok_or(ZrleError::Truncated)?;
                }
                if palette_bpp == 8 {
                    let mut j = 0;
                    let mut i = 0;
                    while j < th {
                        let index_byte = cursor.byte().ok_or(ZrleError::Truncated)?;
                        let colour = palette[usize::from(index_byte & 0x7f)];
                        let mut length = 1i64;
                        if index_byte & 0x80 != 0 {
                            loop {
                                let run = cursor.byte().ok_or(ZrleError::Truncated)?;
                                length += i64::from(run);
                                if run != 0xff {
                                    break;
                                }
                            }
                        }
                        advance_run(&mut length, &mut i, &mut j, tw, th, canvas, tx, ty, colour);
                    }
                } else {
                    let mask = (1u8 << palette_bpp) - 1;
                    for j in 0..th {
                        let mut shift = 8 - palette_bpp;
                        for i in 0..tw {
                            let current = cursor.peek().ok_or(ZrleError::Truncated)?;
                            let colour = palette[usize::from((current >> shift) & mask)];
                            canvas.set(tx + i, ty + j, colour);
                            if shift < palette_bpp {
                                shift = 8 - palette_bpp;
                                let _ = cursor.byte().ok_or(ZrleError::Truncated)?;
                            } else {
                                shift -= palette_bpp;
                            }
                        }
                        if shift < 8 - palette_bpp {
                            let _ = cursor.byte().ok_or(ZrleError::Truncated)?;
                        }
                    }
                }
            }
            remaining_w -= 64;
            cursor_x += 64;
        }
        remaining_h -= 64;
        cursor_y += 64;
    }
    Ok(cursor.offset as i64)
}

#[allow(clippy::too_many_arguments)]
fn advance_run(
    length: &mut i64,
    i: &mut usize,
    j: &mut usize,
    tw: usize,
    th: usize,
    canvas: &mut Image,
    tx: usize,
    ty: usize,
    colour: [u8; 3],
) {
    while *j < th && *length > 0 {
        canvas.set(tx + *i, ty + *j, colour);
        *length -= 1;
        *i += 1;
        if *i >= tw {
            *i = 0;
            *j += 1;
        }
    }
}

const _: () = assert!(CHANNELS == 3);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn geometry_conversion_rejects_negative_values() {
        assert_eq!(geometry_to_usize(-1), Err(ZrleError::Geometry));
    }
}
