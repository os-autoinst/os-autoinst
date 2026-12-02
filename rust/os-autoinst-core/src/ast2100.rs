// Copyright SUSE LLC
// SPDX-License-Identifier: GPL-2.0-or-later

//! Supermicro X10 "ast2100" raw frame decoder: a baseline-JPEG-like bitstream
//! without markers, ported from `tinycv_ast2100.cc`. The IDCT uses `f32` like
//! the original `PREC`, in the same operation order, so the results match bit
//! for bit.

// The constants below mirror the C source digit for digit so both compilers round
// them to the same float; clippy's precision and approx lints do not apply.
#![allow(clippy::excessive_precision, clippy::approx_constant)]

use crate::image::Image;

const DECBITS: usize = 10;
const ONE: f32 = 1.0;
const S2: f32 = 0.382683432;
const C2: f32 = 0.923879532;
const C4: f32 = 0.707106781;
const S22: f32 = 2.0 * S2;
const C22: f32 = 2.0 * C2;
const IC4: f32 = ONE / C4;

const ZIG2: [u8; 64] = [
    0, 2, 3, 9, 10, 20, 21, 35, 14, 16, 25, 31, 39, 46, 50, 57, 5, 7, 12, 18, 23, 33, 37, 48, 27,
    29, 41, 44, 52, 55, 59, 62, 15, 26, 30, 40, 45, 51, 56, 58, 1, 4, 8, 11, 19, 22, 34, 36, 28,
    42, 43, 53, 54, 60, 61, 63, 6, 13, 17, 24, 32, 38, 47, 49,
];

const ZIG: [u8; 64] = [
    0, 1, 5, 6, 14, 15, 27, 28, 2, 4, 7, 13, 16, 26, 29, 42, 3, 8, 12, 17, 25, 30, 41, 43, 9, 11,
    18, 24, 31, 40, 44, 53, 10, 19, 23, 32, 39, 45, 52, 54, 20, 22, 33, 38, 46, 51, 55, 60, 21, 34,
    37, 47, 50, 56, 59, 61, 35, 36, 48, 49, 57, 58, 62, 63,
];

const AAIDCT: [f32; 8] = [
    0.3535533906,
    0.4903926402,
    0.4619397663,
    0.4157348062,
    0.3535533906,
    0.2777851165,
    0.1913417162,
    0.0975451610,
];

const HUFFTBL_DC_Y: [u8; 28] = [
    0x00, 0x01, 0x05, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b,
];

const HUFFTBL_DC_UV: [u8; 28] = [
    0x00, 0x03, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b,
];

const HUFFTBL_AC_Y: [u8; 178] = [
    0x00, 0x02, 0x01, 0x03, 0x03, 0x02, 0x04, 0x03, 0x05, 0x05, 0x04, 0x04, 0x00, 0x00, 0x01, 0x7d,
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
    0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xa1, 0x08, 0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52, 0xd1, 0xf0,
    0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2a, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49,
    0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69,
    0x6a, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7,
    0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5,
    0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda, 0xe1, 0xe2,
    0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf1, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8,
    0xf9, 0xfa,
];

const HUFFTBL_AC_UV: [u8; 178] = [
    0x00, 0x02, 0x01, 0x02, 0x04, 0x04, 0x03, 0x04, 0x07, 0x05, 0x04, 0x04, 0x00, 0x01, 0x02, 0x77,
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61, 0x71,
    0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91, 0xa1, 0xb1, 0xc1, 0x09, 0x23, 0x33, 0x52, 0xf0,
    0x15, 0x62, 0x72, 0xd1, 0x0a, 0x16, 0x24, 0x34, 0xe1, 0x25, 0xf1, 0x17, 0x18, 0x19, 0x1a, 0x26,
    0x27, 0x28, 0x29, 0x2a, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48,
    0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68,
    0x69, 0x6a, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87,
    0x88, 0x89, 0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3, 0xa4, 0xa5,
    0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3,
    0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda,
    0xe2, 0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8,
    0xf9, 0xfa,
];

const QUANT_Y: [u8; 64] = [
    0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01,
    0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x02, 0x01, 0x01, 0x01, 0x01, 0x01, 0x01, 0x02, 0x02, 0x01,
    0x01, 0x01, 0x01, 0x01, 0x02, 0x03, 0x03, 0x02, 0x01, 0x01, 0x01, 0x02, 0x02, 0x03, 0x03, 0x02,
    0x01, 0x02, 0x02, 0x02, 0x03, 0x03, 0x03, 0x03, 0x02, 0x02, 0x02, 0x03, 0x03, 0x03, 0x03, 0x03,
];

const QUANT_UV: [u8; 64] = [
    0x01, 0x01, 0x01, 0x02, 0x06, 0x06, 0x06, 0x06, 0x01, 0x01, 0x01, 0x04, 0x06, 0x06, 0x06, 0x06,
    0x01, 0x01, 0x03, 0x06, 0x06, 0x06, 0x06, 0x06, 0x02, 0x04, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06,
    0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06,
    0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06,
];

/// Huffman decode table, built exactly like the C++ `dec_makehuff`.
struct HuffTable {
    maxcode: [i32; 17],
    valptr: [i32; 16],
    vals: [u8; 256],
    llvals: [i32; 1 << DECBITS],
}

impl HuffTable {
    fn new(hufflen: &[u8]) -> HuffTable {
        let huffvals = &hufflen[16..];
        let mut table = HuffTable {
            maxcode: [0; 17],
            valptr: [0; 16],
            vals: [0; 256],
            llvals: [0; 1 << DECBITS],
        };
        let mut code: i32 = 0;
        let mut k: usize = 0;
        for (i, count) in hufflen.iter().take(16).enumerate() {
            table.valptr[i] = k as i32;
            for _ in 0..*count {
                table.vals[k] = huffvals[k];
                if i < DECBITS {
                    let c = code << (DECBITS - 1 - i);
                    let v = i32::from(table.vals[k] & 0x0f);
                    let mut d = 1i32 << (DECBITS - 1 - i);
                    while d > 0 {
                        d -= 1;
                        let x = if (v + i as i32) < DECBITS as i32 {
                            let mut x = d >> (DECBITS - 1 - v as usize - i);
                            if v != 0 && x < (1 << (v - 1)) {
                                x += (-1i32 << v) + 1;
                            }
                            x << 16
                                | i32::from(table.vals[k] & 0xf0) << 4
                                | (DECBITS as i32 - (i as i32 + 1 + v))
                                | 128
                        } else {
                            v << 16
                                | i32::from(table.vals[k] & 0xf0) << 4
                                | (DECBITS as i32 - (i as i32 + 1))
                        };
                        table.llvals[(c | d) as usize] = x;
                    }
                }
                code += 1;
                k += 1;
            }
            table.maxcode[i] = code;
            code <<= 1;
        }
        table.maxcode[16] = 0x20000;
        table
    }
}

/// Bit reader over the 32 bit words of the stream, which are stored with their
/// bytes reversed (`p[po ^ 3]` in the original).
struct BitReader<'a> {
    data: &'a [u8],
    bits: u32,
    left: i32,
    position: usize,
    /// set once the stream is read past its end: the C++ variant would read
    /// out of bounds there, a library stops instead of looping forever
    exhausted: bool,
}

impl<'a> BitReader<'a> {
    fn new(data: &'a [u8]) -> BitReader<'a> {
        BitReader {
            data,
            bits: 0,
            left: 0,
            position: 0,
            exhausted: false,
        }
    }

    fn fill(&mut self) {
        while self.left <= 24 {
            match self.data.get(self.position ^ 3) {
                Some(byte) => self.bits = (self.bits << 8) | u32::from(*byte),
                None => {
                    self.exhausted = true;
                    self.bits <<= 8;
                }
            }
            self.position += 1;
            self.left += 8;
        }
    }

    fn get_bits(&mut self, count: i32) -> i32 {
        if self.left < count {
            self.fill();
        }
        self.left -= count;
        ((self.bits >> self.left) & ((1u32 << count) - 1)) as i32
    }

    fn unget_bits(&mut self, count: i32) {
        self.left += count;
    }

    /// `dec_rec2` of the original: the slow path for long codes.
    fn dec_rec2(&mut self, table: &HuffTable, mut c: i32, i: i32) -> (i32, i32) {
        let (run, size) = if i != 0 {
            self.unget_bits(i & 127);
            ((i >> 8) & 15, i >> 16)
        } else {
            let mut index = DECBITS as i32;
            loop {
                c = (c << 1) | self.get_bits(1);
                if c < table.maxcode[index as usize] {
                    break;
                }
                index += 1;
                if index >= 16 {
                    return (0, 0);
                }
            }
            let symbol = i32::from(
                table.vals[(table.valptr[index as usize] + c
                    - table.maxcode[index as usize - 1] * 2) as usize],
            );
            (symbol >> 4, symbol & 15)
        };
        if size == 0 {
            return (run, 0);
        }
        let mut value = self.get_bits(size);
        if value < (1 << (size - 1)) {
            value += (-1i32 << size) + 1;
        }
        (run, value)
    }

    /// `DEC_REC`: one run/size symbol plus its amplitude bits.
    fn dec_rec(&mut self, table: &HuffTable) -> (i32, i32) {
        let r = self.get_bits(DECBITS as i32);
        let i = table.llvals[r as usize];
        if i & 128 != 0 {
            self.unget_bits(i & 127);
            ((i >> 8) & 15, i >> 16)
        } else {
            self.dec_rec2(table, r, i)
        }
    }
}

macro_rules! xpp {
    ($a:ident, $b:ident) => {{
        let t = $a + $b;
        $b = $a - $b;
        $a = t;
    }};
}

macro_rules! xmp {
    ($a:ident, $b:ident) => {{
        let t = $a - $b;
        $b += $a;
        $a = t;
    }};
}

macro_rules! rot {
    ($a:ident, $b:ident, $s:expr, $c:expr) => {{
        let t = ($a + $b) * $s;
        $a = ($c - $s) * $a + t;
        $b = ($c + $s) * $b - t;
    }};
}

macro_rules! idct_pass {
    ($t0:ident, $t1:ident, $t2:ident, $t3:ident, $t4:ident, $t5:ident, $t6:ident, $t7:ident) => {{
        xpp!($t0, $t1);
        xmp!($t2, $t3);
        $t2 = $t2 * IC4 - $t3;
        xpp!($t0, $t3);
        xpp!($t1, $t2);
        xmp!($t4, $t7);
        xpp!($t5, $t6);
        xmp!($t5, $t7);
        $t5 *= IC4;
        rot!($t4, $t6, S22, C22);
        $t6 -= $t7;
        $t5 -= $t6;
        $t4 -= $t5;
        xpp!($t0, $t7);
        xpp!($t1, $t6);
        xpp!($t2, $t5);
        xpp!($t3, $t4);
    }};
}

fn idct(input: &[i32; 64], out: &mut [i32], quant: &[f32; 64], max: i32) {
    if max == 1 {
        let t0 = input[0] as f32 * quant[0];
        out[..64].fill(t0 as i32);
        return;
    }
    let mut tmp = [0f32; 64];
    for i in 0..8 {
        let base = i * 8;
        let mut t0 = input[ZIG2[base] as usize] as f32 * quant[ZIG2[base] as usize];
        let mut t5 = input[ZIG2[base + 1] as usize] as f32 * quant[ZIG2[base + 1] as usize];
        let mut t2 = input[ZIG2[base + 2] as usize] as f32 * quant[ZIG2[base + 2] as usize];
        let mut t7 = input[ZIG2[base + 3] as usize] as f32 * quant[ZIG2[base + 3] as usize];
        let mut t1 = input[ZIG2[base + 4] as usize] as f32 * quant[ZIG2[base + 4] as usize];
        let mut t4 = input[ZIG2[base + 5] as usize] as f32 * quant[ZIG2[base + 5] as usize];
        let mut t3 = input[ZIG2[base + 6] as usize] as f32 * quant[ZIG2[base + 6] as usize];
        let mut t6 = input[ZIG2[base + 7] as usize] as f32 * quant[ZIG2[base + 7] as usize];
        idct_pass!(t0, t1, t2, t3, t4, t5, t6, t7);
        tmp[i] = t0;
        tmp[8 + i] = t1;
        tmp[16 + i] = t2;
        tmp[24 + i] = t3;
        tmp[32 + i] = t4;
        tmp[40 + i] = t5;
        tmp[48 + i] = t6;
        tmp[56 + i] = t7;
    }
    for i in 0..8 {
        let base = 8 * i;
        let mut t0 = tmp[base];
        let mut t1 = tmp[base + 1];
        let mut t2 = tmp[base + 2];
        let mut t3 = tmp[base + 3];
        let mut t4 = tmp[base + 4];
        let mut t5 = tmp[base + 5];
        let mut t6 = tmp[base + 6];
        let mut t7 = tmp[base + 7];
        idct_pass!(t0, t1, t2, t3, t4, t5, t6, t7);
        out[base] = t0 as i32;
        out[base + 1] = t1 as i32;
        out[base + 2] = t2 as i32;
        out[base + 3] = t3 as i32;
        out[base + 4] = t4 as i32;
        out[base + 5] = t5 as i32;
        out[base + 6] = t6 as i32;
        out[base + 7] = t7 as i32;
    }
}

fn idct_quantise(source: &[u8; 64], target: &mut [f32; 64], scale: f32) {
    for i in 0..8 {
        for j in 0..8 {
            target[ZIG[i * 8 + j] as usize] =
                f32::from(source[i * 8 + j]) * AAIDCT[i] * AAIDCT[j] * scale;
        }
    }
}

fn set_palette(palette: &mut [i32], offset: usize, cy: i32, cb: i32, cr: i32) {
    palette[offset] = cy - 128;
    palette[offset + 1] = cb - 128;
    palette[offset + 2] = cr - 128;
}

fn clamp(value: i32) -> u8 {
    value.clamp(0, 255) as u8
}

/// Decode one ast2100 frame into `image`. Returns `false` for streams the
/// original rejects (bad length, unsupported quality or control codes); the
/// C++ variant exits the process there, which a library must not do.
pub fn decode(image: &mut Image, data: &[u8]) -> bool {
    let width = image.width as i64;
    let height = image.height as i64;
    let byte = |index: usize| i32::from(data.get(index).copied().unwrap_or(0));

    if !data.len().is_multiple_of(4) {
        eprintln!("bad data len (not divisible by 4): {}", data.len());
        return false;
    }
    let subsamp = byte(2) << 8 | byte(3);
    if subsamp != 444 || byte(0) != 11 || byte(1) != 11 {
        eprintln!(
            "unsupported quality settings: subsamp {} quant:{}+{}",
            subsamp,
            byte(0),
            byte(1)
        );
        return false;
    }

    let dc_y = HuffTable::new(&HUFFTBL_DC_Y);
    let ac_y = HuffTable::new(&HUFFTBL_AC_Y);
    let dc_uv = HuffTable::new(&HUFFTBL_DC_UV);
    let ac_uv = HuffTable::new(&HUFFTBL_AC_UV);

    let mut quant = [[0f32; 64]; 3];
    idct_quantise(&QUANT_Y, &mut quant[0], 1.0);
    idct_quantise(&QUANT_UV, &mut quant[1], 1.0);
    idct_quantise(&QUANT_UV, &mut quant[2], 1.0);

    let mut lookup = [0u8, 1, 2, 3];
    let mut palette = [0i32; 12];
    set_palette(&mut palette, 0, 0x00, 0x80, 0x80);
    set_palette(&mut palette, 3, 0xff, 0x80, 0x80);
    set_palette(&mut palette, 6, 0x80, 0x80, 0x80);
    set_palette(&mut palette, 9, 0xc0, 0x80, 0x80);

    // the original starts its bit reader after the four header bytes
    let mut reader = BitReader::new(&data[4..]);
    reader.fill();
    let mut macroblock_x: i64 = 0;
    let mut macroblock_y: i64 = 0;
    let mut odc = [0i32; 3];
    let mut out = [0i32; 64 * 3];

    loop {
        if reader.exhausted {
            return false;
        }
        let mut ctrl = reader.get_bits(4);
        if ctrl == 9 {
            break;
        }
        if ctrl == 1 || ctrl == 2 || ctrl == 3 || ctrl == 10 || ctrl == 11 {
            eprintln!("unknown ctrl {}", ctrl);
            return false;
        }
        if ctrl >= 8 {
            macroblock_x = i64::from(reader.get_bits(8));
            macroblock_y = i64::from(reader.get_bits(8));
        }
        ctrl &= 7;
        if ctrl == 0 || ctrl == 4 {
            if ctrl == 4 {
                eprintln!("advanced quant table not supported");
                return false;
            }
            for m in 0..3 {
                let mut dct = [0i32; 64];
                let (table_dc, table_ac) = if m == 0 {
                    (&dc_y, &ac_y)
                } else {
                    (&dc_uv, &ac_uv)
                };
                let (_, value) = reader.dec_rec(table_dc);
                odc[m] += value;
                dct[0] = odc[m];

                let mut index = 1usize;
                let mut remaining = 63;
                while remaining > 0 {
                    let (run, value) = reader.dec_rec(table_ac);
                    if value == 0 && run == 0 {
                        break;
                    }
                    index += run as usize;
                    dct[index] = value;
                    index += 1;
                    remaining -= run + 1;
                }
                idct(
                    &dct,
                    &mut out[64 * m..64 * (m + 1)],
                    &quant[m],
                    64 - remaining,
                );
            }
        } else {
            ctrl -= 5;
            for i in 0..(1 << ctrl) {
                let set = reader.get_bits(1);
                let index = reader.get_bits(2);
                if set != 0 {
                    let cy = reader.get_bits(8);
                    let cb = reader.get_bits(8);
                    let cr = reader.get_bits(8);
                    set_palette(&mut palette, 3 * index as usize, cy, cb, cr);
                }
                lookup[i as usize] = index as u8;
            }
            if ctrl == 0 {
                let index = lookup[0] as usize;
                for i in 0..64 {
                    out[64 + i] = palette[3 * index + 1];
                    out[i] = palette[3 * index];
                    out[128 + i] = palette[3 * index + 2];
                }
            } else {
                for i in 0..64 {
                    let index = lookup[reader.get_bits(ctrl) as usize] as usize;
                    out[i] = palette[3 * index];
                    out[64 + i] = palette[3 * index + 1];
                    out[128 + i] = palette[3 * index + 2];
                }
            }
        }

        for y in 0..8 {
            for x in 0..8 {
                let mut cy = out[y * 8 + x];
                let cb = out[64 + y * 8 + x];
                let cr = out[128 + y * 8 + x];
                cy += 128;
                // the original stores the scaled luma back into an int before use
                let cy = (255.0 / 219.0 * (f64::from(cy) - 16.0)) as i32;
                let luma = f64::from(cy);
                let cg = luma
                    - (255.0 / 112.0 * 0.886 * 0.114 / 0.587) * f64::from(cb)
                    - (255.0 / 112.0 * 0.701 * 0.299 / 0.587) * f64::from(cr);
                let cr = luma + (255.0 / 112.0 * 0.701) * f64::from(cr);
                let cb = luma + (255.0 / 112.0 * 0.886) * f64::from(cb);
                let tx = macroblock_x * 8 + x as i64;
                let ty = macroblock_y * 8 + y as i64;
                if tx < width && ty < height {
                    image.set(
                        tx as usize,
                        ty as usize,
                        [clamp(cb as i32), clamp(cg as i32), clamp(cr as i32)],
                    );
                }
            }
        }
        macroblock_x += 1;
        if macroblock_x * 8 >= width {
            macroblock_x = 0;
            macroblock_y += 1;
        }
        if macroblock_y * 8 >= height {
            macroblock_y = 0;
        }
    }
    true
}

/// Stream synthesis for the differential corpus: the decoder is only proven
/// against the C++ implementation when both see valid frames.
#[cfg(test)]
pub(crate) mod synthesise {
    use super::{HUFFTBL_AC_UV, HUFFTBL_AC_Y, HUFFTBL_DC_UV, HUFFTBL_DC_Y};

    /// Canonical codes as `dec_makehuff` assigns them: `(symbol, code, length)`.
    pub fn canonical_codes(table: &[u8]) -> Vec<(u8, u32, u8)> {
        let (counts, values) = table.split_at(16);
        let mut codes = Vec::new();
        let mut code = 0u32;
        let mut value = 0;
        for (size, count) in counts.iter().enumerate() {
            for _ in 0..*count {
                codes.push((values[value], code, size as u8 + 1));
                value += 1;
                code += 1;
            }
            code <<= 1;
        }
        codes
    }

    pub fn code_for(table: &[u8], symbol: u8) -> (u32, u8) {
        let (code, size) = canonical_codes(table)
            .into_iter()
            .find(|(candidate, _, _)| *candidate == symbol)
            .map(|(_, code, size)| (code, size))
            .expect("symbol not in table");
        (code, size)
    }

    /// Bits are written most significant first and stored in 32 bit words whose
    /// bytes are reversed, which is how the decoder reads them.
    #[derive(Default)]
    pub struct BitWriter {
        bits: Vec<u8>,
    }

    impl BitWriter {
        pub fn new() -> BitWriter {
            BitWriter { bits: Vec::new() }
        }

        pub fn write(&mut self, value: u32, count: u8) -> &mut BitWriter {
            for shift in (0..count).rev() {
                self.bits.push(((value >> shift) & 1) as u8);
            }
            self
        }

        pub fn symbol(&mut self, table: &[u8], symbol: u8) -> &mut BitWriter {
            let (code, size) = code_for(table, symbol);
            self.write(code, size)
        }

        /// Header plus the padded bit stream, as one ast2100 frame.
        pub fn frame(&self, header: [u8; 4]) -> Vec<u8> {
            let mut bytes = header.to_vec();
            let mut packed = self.bits.clone();
            while !packed.len().is_multiple_of(32) {
                packed.push(0);
            }
            for word in packed.chunks(32) {
                let value = word
                    .iter()
                    .fold(0u32, |value, bit| (value << 1) | u32::from(*bit));
                bytes.extend_from_slice(&value.to_le_bytes());
            }
            // the reader refills a whole word ahead of the bits it consumes
            bytes.extend_from_slice(&[0, 0, 0, 0]);
            bytes
        }
    }

    const HEADER_444: [u8; 4] = [11, 11, 0x01, 0xbc];

    fn luma_block(writer: &mut BitWriter, ac: Option<(u8, u32, u8)>) {
        writer.symbol(&HUFFTBL_DC_Y, 0x00);
        match ac {
            Some((symbol, amplitude, bits)) => {
                writer.symbol(&HUFFTBL_AC_Y, symbol);
                writer.write(amplitude, bits);
                writer.symbol(&HUFFTBL_AC_Y, 0x00);
            }
            None => {
                writer.symbol(&HUFFTBL_AC_Y, 0x00);
            }
        }
    }

    fn chroma_blocks(writer: &mut BitWriter) {
        for _ in 0..2 {
            writer.symbol(&HUFFTBL_DC_UV, 0x00);
            writer.symbol(&HUFFTBL_AC_UV, 0x00);
        }
    }

    /// One block of DC and end-of-block only.
    pub fn dc_only() -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(0, 4);
        luma_block(&mut writer, None);
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// One block with a single AC coefficient of `size` bits, which needs the
    /// full IDCT. `bits` is the raw amplitude word: `15` encodes +15 at size 4,
    /// `0` encodes -15.
    pub fn dc_with_ac(size: u8, bits: u32) -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(0, 4);
        luma_block(&mut writer, Some((size, bits, size)));
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// One block placed at an explicit macroblock position.
    pub fn positioned_block(macroblock_x: u32, macroblock_y: u32) -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(8, 4);
        writer.write(macroblock_x, 8);
        writer.write(macroblock_y, 8);
        luma_block(&mut writer, None);
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// A block whose single AC symbol needs more than ten bits, which sends the
    /// decoder through its slow Huffman path; `amplitude` is written in the
    /// symbol's own size bits.
    pub fn dc_with_long_ac(symbol: u8, amplitude: u32) -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(0, 4);
        luma_block(&mut writer, Some((symbol, amplitude, symbol & 0x0f)));
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// A block with 63 AC coefficients, so the coefficient loop runs out of
    /// positions instead of meeting an end-of-block symbol.
    pub fn full_ac_block() -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(0, 4);
        writer.symbol(&HUFFTBL_DC_Y, 0x00);
        for _ in 0..63 {
            writer.symbol(&HUFFTBL_AC_Y, 0x01);
            writer.write(1, 1);
        }
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// A zero run length code before the end of the block.
    pub fn zero_run_block() -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(0, 4);
        writer.symbol(&HUFFTBL_DC_Y, 0x00);
        writer.symbol(&HUFFTBL_AC_Y, 0xf0);
        writer.symbol(&HUFFTBL_AC_Y, 0x00);
        chroma_blocks(&mut writer);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// A frame with a control code the decoder has to reject.
    pub fn control_code(ctrl: u32) -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(ctrl, 4);
        writer.frame(HEADER_444)
    }

    /// A frame with a quality header the decoder has to reject.
    pub fn wrong_quality(header: [u8; 4]) -> Vec<u8> {
        BitWriter::new().frame(header)
    }

    /// A solid palette block with one explicit palette entry.
    pub fn palette_solid() -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(5, 4);
        writer.write(1, 1);
        writer.write(0, 2);
        writer.write(0xff, 8);
        writer.write(0x40, 8);
        writer.write(0x80, 8);
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }

    /// A palette block with one defined and one inherited entry, one index bit
    /// per pixel.
    pub fn palette_indices() -> Vec<u8> {
        let mut writer = BitWriter::new();
        writer.write(6, 4);
        writer.write(1, 1);
        writer.write(0, 2);
        writer.write(0xff, 8);
        writer.write(0x40, 8);
        writer.write(0x80, 8);
        writer.write(0, 1);
        writer.write(1, 2);
        for pixel in 0..64 {
            writer.write(pixel % 2, 1);
        }
        writer.write(9, 4);
        writer.frame(HEADER_444)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_frames_the_cpp_rejects() {
        let mut image = Image::new(16, 16);
        assert!(!decode(&mut image, &[0, 0, 0]));
        assert!(!decode(&mut image, &[0, 0, 0, 0]));
        assert!(!decode(&mut image, &[11, 11, 0x01, 0xbc]));
        let mut writer = synthesise::BitWriter::new();
        writer.write(1, 4);
        assert!(!decode(&mut image, &writer.frame([11, 11, 0x01, 0xbc])));
        let mut writer = synthesise::BitWriter::new();
        writer.write(4, 4);
        assert!(!decode(&mut image, &writer.frame([11, 11, 0x01, 0xbc])));
    }

    #[test]
    fn decodes_a_dc_only_block() {
        let mut image = Image::new(16, 16);
        assert!(decode(&mut image, &synthesise::dc_only()));
        let pixel = image.get(0, 0);
        assert_eq!(pixel, image.get(7, 7));
        assert_ne!(pixel, [0, 0, 0]);
        assert_eq!(image.get(8, 8), [0, 0, 0]);
    }

    #[test]
    fn decodes_an_ac_coefficient() {
        let mut positive = Image::new(16, 16);
        assert!(decode(&mut positive, &synthesise::dc_with_ac(4, 15)));
        let mut negative = Image::new(16, 16);
        assert!(decode(&mut negative, &synthesise::dc_with_ac(4, 0)));
        let mut flat = Image::new(16, 16);
        assert!(decode(&mut flat, &synthesise::dc_only()));
        assert_ne!(positive.bgr, negative.bgr);
        assert_ne!(positive.bgr, flat.bgr);
    }

    #[test]
    fn decodes_palette_blocks() {
        let mut solid = Image::new(16, 16);
        assert!(decode(&mut solid, &synthesise::palette_solid()));
        assert_eq!(solid.get(0, 0), solid.get(7, 7));
        let mut indexed = Image::new(16, 16);
        assert!(decode(&mut indexed, &synthesise::palette_indices()));
        assert_ne!(indexed.get(0, 0), indexed.get(1, 0));
    }

    #[test]
    fn decodes_a_positioned_block() {
        let mut image = Image::new(32, 16);
        assert!(decode(&mut image, &synthesise::positioned_block(1, 0)));
        assert_ne!(image.get(8, 0), [0, 0, 0]);
        assert_eq!(image.get(0, 0), [0, 0, 0]);
    }

    #[test]
    fn decodes_long_codes_and_full_blocks() {
        // 0x08 has a ten bit code, 0x24 a twelve bit one
        let mut long_code = Image::new(16, 16);
        assert!(decode(
            &mut long_code,
            &synthesise::dc_with_long_ac(0x08, 0xff)
        ));
        let mut longer_code = Image::new(16, 16);
        assert!(decode(
            &mut longer_code,
            &synthesise::dc_with_long_ac(0x24, 0x0f)
        ));
        // a long code with a negative amplitude takes the sign extension path
        let mut negative_long = Image::new(16, 16);
        assert!(decode(
            &mut negative_long,
            &synthesise::dc_with_long_ac(0x24, 0x00)
        ));
        assert_ne!(long_code.bgr, longer_code.bgr);
        assert_ne!(longer_code.bgr, negative_long.bgr);
        let mut full = Image::new(16, 16);
        assert!(decode(&mut full, &synthesise::full_ac_block()));
        let mut zero_run = Image::new(16, 16);
        assert!(decode(&mut zero_run, &synthesise::zero_run_block()));
    }

    #[test]
    fn rejects_unknown_control_codes() {
        for ctrl in [1, 2, 3, 10, 11] {
            let mut image = Image::new(16, 16);
            assert!(!decode(&mut image, &synthesise::control_code(ctrl)));
            assert_eq!(image.get(0, 0), [0, 0, 0]);
        }
    }

    #[test]
    fn rejects_other_quality_headers() {
        assert!(!decode(
            &mut Image::new(16, 16),
            &synthesise::wrong_quality([12, 11, 0x01, 0xbc])
        ));
        assert!(!decode(
            &mut Image::new(16, 16),
            &synthesise::wrong_quality([11, 10, 0x01, 0xbc])
        ));
        assert!(!decode(
            &mut Image::new(16, 16),
            &synthesise::wrong_quality([11, 11, 0x03, 0x20])
        ));
    }

    #[test]
    fn blocks_outside_the_image_are_clipped_and_wrapped() {
        let mut small = Image::new(10, 10);
        assert!(decode(&mut small, &synthesise::positioned_block(1, 1)));
        assert_eq!(small.get(0, 0), [0, 0, 0]);
        let mut wrapped = Image::new(32, 8);
        assert!(decode(&mut wrapped, &synthesise::positioned_block(4, 1)));
        assert_eq!(wrapped.get(0, 0), [0, 0, 0]);
    }

    #[test]
    fn an_incomplete_table_falls_back_to_the_end_of_the_block() {
        // one code of length one leaves almost every prefix without a symbol
        let mut hufflen = [0u8; 28];
        hufflen[0] = 1;
        let table = HuffTable::new(&hufflen);
        let mut writer = synthesise::BitWriter::new();
        writer.write(0b111111111111111111, 18);
        let frame = writer.frame([11, 11, 0x01, 0xbc]);
        let mut reader = BitReader::new(&frame[4..]);
        reader.fill();
        assert_eq!(reader.dec_rec(&table), (0, 0));
    }

    #[test]
    fn canonical_codes_start_with_the_first_symbol() {
        let codes = synthesise::canonical_codes(&HUFFTBL_DC_Y);
        assert_eq!(codes[0], (0x00, 0, 2));
        assert_eq!(synthesise::code_for(&HUFFTBL_AC_Y, 0x00).1, 4);
    }
}
