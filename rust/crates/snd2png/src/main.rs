use std::fs;
use std::path::Path;
use std::process::ExitCode;

use hound::{SampleFormat, WavReader};
use image::ExtendedColorType;
use rustfft::num_complex::Complex;
use rustfft::FftPlanner;

pub fn value_for_freq(points: &[f64], bin: usize, ratio: f64) -> f64 {
    if bin == 0 {
        return points[0];
    }
    let next_value = points[bin];
    let prev_value = points[bin - 1];
    ratio * prev_value + (1.0 - ratio) * next_value
}

fn max_row_value(points: &[f64]) -> f64 {
    let mut max_val = 0.0;
    for &val in points {
        if val > max_val {
            max_val = val;
        }
    }
    max_val
}

pub fn convert_snd(input_file: &str, output_file: &str) -> Result<(), i32> {
    let mut reader = match WavReader::open(input_file) {
        Ok(r) => r,
        Err(_) => {
            eprintln!("Unable to open input file \"{}\".", input_file);
            return Err(1);
        }
    };

    let spec = reader.spec();
    let channels = spec.channels as usize;
    let samplerate = spec.sample_rate;
    let total_samples = reader.len() as usize;
    let frames = total_samples / channels;
    let duration = (frames as f64) / (samplerate as f64);

    eprintln!(
        "snd2png: {} channels, samplerate {} Hz, {} frames ({:.2} seconds)",
        channels, samplerate, frames, duration
    );

    let raw_samples: Vec<f64> = match spec.sample_format {
        SampleFormat::Float => reader
            .samples::<f32>()
            .map(|s| s.unwrap_or(0.0) as f64)
            .collect(),
        SampleFormat::Int => {
            let divisor = match spec.bits_per_sample {
                8 => 128.0,
                16 => 32768.0,
                24 => 8388608.0,
                _ => 2147483648.0,
            };
            if spec.bits_per_sample == 8 {
                reader
                    .samples::<i32>()
                    .map(|s| (s.unwrap_or(128) as f64 - 128.0) / divisor)
                    .collect()
            } else {
                reader
                    .samples::<i32>()
                    .map(|s| s.unwrap_or(0) as f64 / divisor)
                    .collect()
            }
        }
    };

    let mono_data: Vec<f64> = if channels == 1 {
        raw_samples
    } else {
        let mut mono = vec![0.0; frames];
        for (n, item) in mono.iter_mut().enumerate().take(frames) {
            let mut sum = 0.0;
            for ch in 0..channels {
                sum += raw_samples[n * channels + ch];
            }
            *item = sum / (channels as f64);
        }
        mono
    };

    let window_size = (samplerate / 100) as usize;
    let overlap = window_size / 2;
    let n_dft_samples = window_size + overlap * 2;

    eprintln!("snd2png: {} frequency bins", n_dft_samples);

    let mut times = if frames >= window_size {
        frames / window_size - 1
    } else {
        0
    };
    if times * window_size + overlap > frames {
        times = times.saturating_sub(1);
    }

    eprintln!("spectogram samples: {}", times);

    let max_freq = 3200.0;
    let fft_max_freq = (samplerate as f64) / 2.0;
    let last_bin = std::cmp::min(
        (1.0 + (max_freq / fft_max_freq * (n_dft_samples as f64 / 2.0)).ceil()) as usize,
        (1.0 + n_dft_samples as f64 / 2.0) as usize,
    );
    let fft_bw = fft_max_freq / (n_dft_samples as f64 / 2.0);

    let mut planner = FftPlanner::<f64>::new();
    let fft = planner.plan_fft_forward(n_dft_samples);

    let mut points: Vec<Vec<f64>> = Vec::with_capacity(times);
    let mut max_value = 0.0;

    let mut fft_buffer = vec![Complex { re: 0.0, im: 0.0 }; n_dft_samples];

    for time_pos in 0..times {
        for (i, item) in fft_buffer.iter_mut().enumerate().take(n_dft_samples) {
            *item = Complex {
                re: mono_data[time_pos * window_size + i],
                im: 0.0,
            };
        }

        fft.process(&mut fft_buffer);

        let mut row = vec![0.0; last_bin];
        for i in 0..last_bin {
            let val =
                (fft_buffer[i].re * fft_buffer[i].re + fft_buffer[i].im * fft_buffer[i].im).sqrt();
            row[i] = val;
            if val > max_value {
                max_value = val;
            }
        }
        points.push(row);
    }

    eprintln!("max amplitude: {:.6}", max_value / 2.0);

    let mut first_non_silence = 0;
    while first_non_silence < times {
        if max_row_value(&points[first_non_silence]) > max_value * 0.1 {
            break;
        }
        first_non_silence += 1;
    }

    let mut last_non_silence = if times > 0 { times - 1 } else { 0 };
    while last_non_silence > 0 {
        if max_row_value(&points[last_non_silence]) > max_value * 0.1 {
            break;
        }
        last_non_silence -= 1;
    }

    let scale_factor = 3;
    let height = 768;
    let width = 1024;
    let freqs = height / scale_factor;

    if last_non_silence > first_non_silence && last_non_silence - first_non_silence > width {
        last_non_silence = width + first_non_silence;
    }

    eprintln!("silences: {} {}", first_non_silence, last_non_silence);

    let mut image_data = vec![255u8; width * height];

    for i in 1..freqs {
        let freq = (i as f64) * max_freq / (freqs as f64);
        let bin = (freq / fft_bw).ceil() as usize;
        let ratio = (bin as f64) - (freq / fft_bw);

        if last_non_silence > first_non_silence {
            for (col, pt) in points[first_non_silence..last_non_silence]
                .iter()
                .enumerate()
            {
                let value = value_for_freq(pt, bin, ratio);
                let scaled = 255 - ((255.0 * value / max_value) as u8);
                for j in 0..scale_factor {
                    let row = height - 1 - i * scale_factor + j;
                    image_data[row * width + col] = scaled;
                }
            }
        }
    }

    let out_path = Path::new(output_file);
    let is_pnm = out_path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("pnm"))
        .unwrap_or(false);

    if is_pnm {
        let mut data = format!("P5\n{} {}\n255\n", width, height).into_bytes();
        data.extend_from_slice(&image_data);
        if fs::write(out_path, data).is_err() {
            return Err(1);
        }
    } else if image::save_buffer(
        out_path,
        &image_data,
        width as u32,
        height as u32,
        ExtendedColorType::L8,
    )
    .is_err()
    {
        return Err(1);
    }

    Ok(())
}

pub fn run(args: &[String]) -> i32 {
    if args.len() < 3 {
        eprintln!("Usage: snd2png soundfile imagefile");
        return 1;
    }
    match convert_snd(&args[1], &args[2]) {
        Ok(()) => 0,
        Err(e) => e,
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    ExitCode::from(run(&args) as u8)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hound::{WavSpec, WavWriter};
    use std::fs;

    fn write_test_wav(
        path: &Path,
        channels: u16,
        sample_rate: u32,
        bits_per_sample: u16,
        sample_format: SampleFormat,
        samples: &[f64],
    ) {
        let spec = WavSpec {
            channels,
            sample_rate,
            bits_per_sample,
            sample_format,
        };
        let mut writer = WavWriter::create(path, spec).unwrap();
        for &s in samples {
            match sample_format {
                SampleFormat::Float => writer.write_sample(s as f32).unwrap(),
                SampleFormat::Int => {
                    let divisor = match bits_per_sample {
                        8 => 128.0,
                        16 => 32768.0,
                        24 => 8388608.0,
                        _ => 2147483648.0,
                    };
                    let (min_val, max_val) = match bits_per_sample {
                        8 => (-128.0, 127.0),
                        16 => (-32768.0, 32767.0),
                        24 => (-8388608.0, 8388607.0),
                        _ => (-2147483648.0, 2147483647.0),
                    };
                    let val = (s * divisor).clamp(min_val, max_val);
                    if bits_per_sample == 8 {
                        writer.write_sample(val as i8).unwrap();
                    } else if bits_per_sample == 16 {
                        writer.write_sample(val as i16).unwrap();
                    } else {
                        writer.write_sample(val as i32).unwrap();
                    }
                }
            }
        }
        writer.finalize().unwrap();
    }

    #[test]
    fn test_golden_file_wav_to_pnm_and_png() {
        let temp_dir =
            std::env::temp_dir().join(format!("test_snd2png_golden_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let out_pnm = temp_dir.join("test.pnm");
        let out_png = temp_dir.join("test.png");

        let repo_root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let wav = repo_root.join("snd2png/aplay-captured.wav");
        let res_pnm = convert_snd(wav.to_str().unwrap(), out_pnm.to_str().unwrap());
        assert_eq!(res_pnm, Ok(()));
        assert!(out_pnm.exists());

        let output = std::process::Command::new("md5sum")
            .arg(&out_pnm)
            .output()
            .unwrap();
        assert!(output.status.success());
        let digest = String::from_utf8_lossy(&output.stdout);
        let md5_file = repo_root.join("snd2png/test.png.md5.original");
        let expected_digest = fs::read_to_string(&md5_file)
            .unwrap()
            .split_whitespace()
            .next()
            .unwrap()
            .to_string();
        assert!(digest.starts_with(&expected_digest));

        let res_png = convert_snd(wav.to_str().unwrap(), out_png.to_str().unwrap());
        assert_eq!(res_png, Ok(()));
        assert!(out_png.exists());

        let img = image::open(&out_png).unwrap();
        assert_eq!(img.width(), 1024);
        assert_eq!(img.height(), 768);

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_windowing_and_odd_tail() {
        let temp_dir =
            std::env::temp_dir().join(format!("test_snd2png_tail_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let wav = temp_dir.join("odd.wav");
        let out = temp_dir.join("odd.pnm");

        // 44100 Hz: window_size = 441. 1000 frames is not a multiple of 441 (odd tail)
        let samples: Vec<f64> = (0..1000).map(|i| (i as f64 * 0.1).sin()).collect();
        write_test_wav(&wav, 1, 44100, 16, SampleFormat::Int, &samples);

        assert_eq!(
            convert_snd(wav.to_str().unwrap(), out.to_str().unwrap()),
            Ok(())
        );

        // Short audio where frames < window_size
        let short_wav = temp_dir.join("short.wav");
        let short_out = temp_dir.join("short.pnm");
        let short_samples: Vec<f64> = (0..100).map(|_| 0.5).collect();
        write_test_wav(&short_wav, 1, 44100, 16, SampleFormat::Int, &short_samples);
        assert_eq!(
            convert_snd(short_wav.to_str().unwrap(), short_out.to_str().unwrap()),
            Ok(())
        );

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_silence_detection() {
        let temp_dir =
            std::env::temp_dir().join(format!("test_snd2png_silence_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let wav = temp_dir.join("silence.wav");
        let out = temp_dir.join("silence.pnm");

        // 2000 frames: 500 silence, 1000 tone, 500 silence
        let mut samples = vec![0.0; 500];
        samples.extend((0..1000).map(|i| (i as f64 * 0.2).sin()));
        samples.extend(vec![0.0; 500]);

        write_test_wav(&wav, 1, 44100, 16, SampleFormat::Int, &samples);
        assert_eq!(
            convert_snd(wav.to_str().unwrap(), out.to_str().unwrap()),
            Ok(())
        );

        // All silence audio (max_value == 0.0)
        let all_silence_wav = temp_dir.join("all_silence.wav");
        let all_silence_out = temp_dir.join("all_silence.pnm");
        let all_silence_samples = vec![0.0; 2000];
        write_test_wav(
            &all_silence_wav,
            1,
            44100,
            16,
            SampleFormat::Int,
            &all_silence_samples,
        );
        assert_eq!(
            convert_snd(
                all_silence_wav.to_str().unwrap(),
                all_silence_out.to_str().unwrap()
            ),
            Ok(())
        );

        // Audio longer than 1024 non-silence samples (>1024 bins after windowing)
        let long_wav = temp_dir.join("long.wav");
        let long_out = temp_dir.join("long.pnm");
        // 441 samples per 10ms, 1200 windows => 1200 * 441 + 441 = 529641 samples
        let long_samples: Vec<f64> = (0..530000).map(|i| (i as f64 * 0.05).sin()).collect();
        write_test_wav(&long_wav, 1, 44100, 16, SampleFormat::Int, &long_samples);
        assert_eq!(
            convert_snd(long_wav.to_str().unwrap(), long_out.to_str().unwrap()),
            Ok(())
        );

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_clipped_and_stereo_formats() {
        let temp_dir =
            std::env::temp_dir().join(format!("test_snd2png_formats_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);

        // Clipped audio (> 1.0, < -1.0)
        let clip_wav = temp_dir.join("clip.wav");
        let clip_out = temp_dir.join("clip.pnm");
        let clip_samples: Vec<f64> = (0..2000)
            .map(|i| if i % 2 == 0 { 2.5 } else { -3.0 })
            .collect();
        write_test_wav(&clip_wav, 1, 44100, 16, SampleFormat::Int, &clip_samples);
        assert_eq!(
            convert_snd(clip_wav.to_str().unwrap(), clip_out.to_str().unwrap()),
            Ok(())
        );

        // Stereo audio (channels = 2)
        let stereo_wav = temp_dir.join("stereo.wav");
        let stereo_out = temp_dir.join("stereo.pnm");
        let stereo_samples: Vec<f64> = (0..4000).map(|i| (i as f64 * 0.05).sin()).collect();
        write_test_wav(
            &stereo_wav,
            2,
            44100,
            16,
            SampleFormat::Int,
            &stereo_samples,
        );
        assert_eq!(
            convert_snd(stereo_wav.to_str().unwrap(), stereo_out.to_str().unwrap()),
            Ok(())
        );

        // Float sample format
        let float_wav = temp_dir.join("float.wav");
        let float_out = temp_dir.join("float.pnm");
        write_test_wav(&float_wav, 1, 44100, 32, SampleFormat::Float, &clip_samples);
        assert_eq!(
            convert_snd(float_wav.to_str().unwrap(), float_out.to_str().unwrap()),
            Ok(())
        );

        // 8-bit format
        let int8_wav = temp_dir.join("int8.wav");
        let int8_out = temp_dir.join("int8.pnm");
        write_test_wav(&int8_wav, 1, 44100, 8, SampleFormat::Int, &clip_samples);
        assert_eq!(
            convert_snd(int8_wav.to_str().unwrap(), int8_out.to_str().unwrap()),
            Ok(())
        );

        // 24-bit format
        let int24_wav = temp_dir.join("int24.wav");
        let int24_out = temp_dir.join("int24.pnm");
        write_test_wav(&int24_wav, 1, 44100, 24, SampleFormat::Int, &clip_samples);
        assert_eq!(
            convert_snd(int24_wav.to_str().unwrap(), int24_out.to_str().unwrap()),
            Ok(())
        );

        // 32-bit int format
        let int32_wav = temp_dir.join("int32.wav");
        let int32_out = temp_dir.join("int32.pnm");
        write_test_wav(&int32_wav, 1, 44100, 32, SampleFormat::Int, &clip_samples);
        assert_eq!(
            convert_snd(int32_wav.to_str().unwrap(), int32_out.to_str().unwrap()),
            Ok(())
        );

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_value_for_freq_bin_zero() {
        assert_eq!(value_for_freq(&[42.0, 10.0], 0, 0.5), 42.0);
    }

    #[test]
    fn test_error_handling_and_cli() {
        assert_eq!(run(&[]), 1);
        assert_eq!(run(&["snd2png".into(), "nonexistent.wav".into()]), 1);
        assert_eq!(
            run(&["snd2png".into(), "nonexistent.wav".into(), "out.pnm".into()]),
            1
        );

        let repo_root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let wav = repo_root.join("snd2png/aplay-captured.wav");

        let temp_dir =
            std::env::temp_dir().join(format!("test_snd2png_cli_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let out_pnm = temp_dir.join("cli_test.pnm");

        // Valid run via run()
        assert_eq!(
            run(&[
                "snd2png".into(),
                wav.to_str().unwrap().into(),
                out_pnm.to_str().unwrap().into()
            ]),
            0
        );

        // Invalid output path (unwriteable)
        assert_eq!(
            convert_snd(wav.to_str().unwrap(), "/nonexistent_dir/out.pnm"),
            Err(1)
        );
        assert_eq!(
            convert_snd(wav.to_str().unwrap(), "/nonexistent_dir/out.png"),
            Err(1)
        );

        let _ = fs::remove_dir_all(&temp_dir);

        // Main run check
        let code = main();
        assert_eq!(code, ExitCode::from(1));
    }
}
