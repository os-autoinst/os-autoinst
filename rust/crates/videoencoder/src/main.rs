use std::env;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitCode, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use image::DynamicImage;

#[derive(Debug, Clone, PartialEq)]
pub struct Config {
    pub output_path: String,
    pub output_video: bool,
    pub xres: u32,
    pub yres: u32,
    pub live_log_path: PathBuf,
    pub screenshot_dir: PathBuf,
}

impl Config {
    pub fn parse(args: &[String]) -> Result<Self, i32> {
        let prog = args
            .first()
            .cloned()
            .unwrap_or_else(|| "videoencoder".to_string());
        let mut output_video = true;
        let mut xres = 1024;
        let mut yres = 768;
        let mut pos_args = Vec::new();
        let mut i = 1;
        while i < args.len() {
            let arg = &args[i];
            if arg == "-n" {
                output_video = false;
                i += 1;
            } else if arg == "-x" {
                i += 1;
                if i >= args.len() {
                    eprintln!(
                        "{}: [-n] CMDS OUTPUT - reads commands from CMDS until TERMed",
                        prog
                    );
                    return Err(1);
                }
                xres = args[i].parse().unwrap_or(0);
                i += 1;
            } else if arg == "-y" {
                i += 1;
                if i >= args.len() {
                    eprintln!(
                        "{}: [-n] CMDS OUTPUT - reads commands from CMDS until TERMed",
                        prog
                    );
                    return Err(1);
                }
                yres = args[i].parse().unwrap_or(0);
                i += 1;
            } else if arg.starts_with('-') {
                eprintln!(
                    "{}: [-n] CMDS OUTPUT - reads commands from CMDS until TERMed",
                    prog
                );
                return Err(1);
            } else {
                pos_args.push(arg.clone());
                i += 1;
            }
        }
        if pos_args.len() != 1 {
            eprintln!("Expected CMDS and OUTPUT");
            return Err(1);
        }
        Ok(Config {
            output_path: pos_args.remove(0),
            output_video,
            xres,
            yres,
            live_log_path: PathBuf::from("live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        })
    }
}

pub trait VideoSink {
    fn write_frame(&mut self, frame: &[u8]) -> io::Result<()>;
    fn finish(&mut self) -> io::Result<()>;
}

pub struct FfmpegSink {
    child: Child,
    stdin: Option<ChildStdin>,
}

impl FfmpegSink {
    pub fn new(output_path: &str) -> io::Result<Self> {
        Self::with_cmd("ffmpeg", output_path)
    }

    pub fn with_cmd(cmd: &str, output_path: &str) -> io::Result<Self> {
        let mut child = Command::new(cmd)
            .args([
                "-f",
                "image2pipe",
                "-vcodec",
                "ppm",
                "-r",
                "24",
                "-i",
                "-",
                "-vcodec",
                "libtheora",
                "-q:v",
                "6",
                "-g",
                "1",
                "-keyint_min",
                "1",
                "-y",
                output_path,
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()?;
        let stdin = child.stdin.take().unwrap();
        Ok(Self {
            child,
            stdin: Some(stdin),
        })
    }
}

impl VideoSink for FfmpegSink {
    fn write_frame(&mut self, frame: &[u8]) -> io::Result<()> {
        let stdin = self.stdin.as_mut().unwrap();
        stdin.write_all(frame)?;
        stdin.flush()
    }

    fn finish(&mut self) -> io::Result<()> {
        self.stdin = None;
        let status = self.child.wait()?;
        if !status.success() {
            return Err(io::Error::other(format!(
                "ffmpeg exited with status {}",
                status
            )));
        }
        Ok(())
    }
}

fn save_screenshot(image: &DynamicImage, dir: &Path, symlink_name: &str) {
    let _ = fs::create_dir_all(dir);
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let filename = format!("{}.{}.png", now.as_secs(), now.subsec_micros());
    let path = dir.join(&filename);
    let _ = image.save_with_format(&path, image::ImageFormat::Png);
    let symlink_path = dir.join(symlink_name);
    let _ = fs::remove_file(&symlink_path);
    let _ = std::os::unix::fs::symlink(&filename, &symlink_path);
}

pub fn process_protocol(
    reader: &mut dyn BufRead,
    config: &Config,
    mut sink: Option<&mut dyn VideoSink>,
) -> Result<(), i32> {
    let mut pending_frame: Option<Vec<u8>> = None;
    let mut repeat: i32 = -1;
    let mut line_buf = String::new();

    loop {
        line_buf.clear();
        match reader.read_line(&mut line_buf) {
            Ok(0) => break,
            Ok(_) => {}
            Err(_) => return Err(1),
        }
        let line = line_buf.trim_end_matches(&['\r', '\n'][..]);
        if line.is_empty() {
            continue;
        }

        if let Some(rest) = line.strip_prefix('E') {
            let len_str = rest.trim();
            let len: usize = match len_str.parse() {
                Ok(l) => l,
                Err(_) => {
                    eprintln!("Can't parse {}", line);
                    return Err(1);
                }
            };

            let mut frame_data = vec![0u8; len];
            if reader.read_exact(&mut frame_data).is_err() {
                eprintln!("Unexpected end of data 0");
                return Err(1);
            }

            let need_png = config.live_log_path.exists();
            let decoded = if config.output_video || need_png {
                match image::load_from_memory(&frame_data) {
                    Ok(img) => Some(img),
                    Err(_) => {
                        println!("Could not open or find the image");
                        return Err(255);
                    }
                }
            } else {
                None
            };

            if let Some(ref mut s) = sink {
                if repeat >= 0 {
                    let prev = pending_frame.as_ref().unwrap();
                    for _ in 0..=repeat {
                        if s.write_frame(prev).is_err() {
                            return Err(1);
                        }
                    }
                }
            }
            repeat = 0;
            pending_frame = Some(frame_data);

            if need_png {
                save_screenshot(
                    decoded.as_ref().unwrap(),
                    &config.screenshot_dir,
                    "last.png",
                );
            }
        } else if line == "R" {
            repeat += 1;
        } else if line == "Q" {
            break;
        } else {
            eprintln!("unknown command line: {}", line);
        }
    }

    if let Some(ref mut s) = sink {
        if let Some(prev) = pending_frame.as_ref() {
            let duplicates = if repeat > 0 { repeat as usize } else { 0 };
            for _ in 0..=duplicates {
                if s.write_frame(prev).is_err() {
                    return Err(1);
                }
            }
            if s.write_frame(prev).is_err() {
                return Err(1);
            }
        }
        if s.finish().is_err() {
            return Err(1);
        }
    }

    Ok(())
}

pub fn run_with_args(args: &[String], mut reader: &mut dyn BufRead) -> i32 {
    let config = match Config::parse(args) {
        Ok(cfg) => cfg,
        Err(code) => return code,
    };

    if config.output_video {
        match FfmpegSink::new(&config.output_path) {
            Ok(mut sink) => match process_protocol(&mut reader, &config, Some(&mut sink)) {
                Ok(()) => 0,
                Err(code) => code,
            },
            Err(_) => 1,
        }
    } else {
        match process_protocol(&mut reader, &config, None) {
            Ok(()) => 0,
            Err(code) => code,
        }
    }
}

fn run_main(args: &[String], mut reader: &mut dyn BufRead) -> ExitCode {
    let code = run_with_args(args, &mut reader);
    ExitCode::from(code as u8)
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    let stdin = io::stdin();
    let mut reader = stdin.lock();
    run_main(&args, &mut reader)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Cursor, Read};

    #[derive(Default)]
    struct MockSink {
        frames: Vec<Vec<u8>>,
        fail_write: bool,
        fail_after: Option<usize>,
        fail_finish: bool,
        finished: bool,
    }

    impl VideoSink for MockSink {
        fn write_frame(&mut self, frame: &[u8]) -> io::Result<()> {
            if self.fail_write {
                return Err(io::Error::other("write error"));
            }
            if let Some(remaining) = self.fail_after {
                if remaining == 0 {
                    return Err(io::Error::other("write error"));
                }
                self.fail_after = Some(remaining - 1);
            }
            self.frames.push(frame.to_vec());
            Ok(())
        }

        fn finish(&mut self) -> io::Result<()> {
            if self.fail_finish {
                return Err(io::Error::other("finish error"));
            }
            self.finished = true;
            Ok(())
        }
    }

    struct FailingReader;
    impl Read for FailingReader {
        fn read(&mut self, _buf: &mut [u8]) -> io::Result<usize> {
            Err(io::Error::other("read error"))
        }
    }
    impl BufRead for FailingReader {
        fn fill_buf(&mut self) -> io::Result<&[u8]> {
            Err(io::Error::other("read error"))
        }
        fn consume(&mut self, _amt: usize) {}
    }

    fn sample_ppm(w: u32, h: u32, r: u8, g: u8, b: u8) -> Vec<u8> {
        let mut data = format!("P6\n{} {}\n255\n", w, h).into_bytes();
        for _ in 0..(w * h) {
            data.extend_from_slice(&[r, g, b]);
        }
        data
    }

    #[test]
    fn test_config_parsing() {
        assert_eq!(Config::parse(&[]), Err(1));
        assert_eq!(
            Config::parse(&["prog".into(), "-n".into(), "out.ogv".into()]),
            Ok(Config {
                output_path: "out.ogv".into(),
                output_video: false,
                xres: 1024,
                yres: 768,
                live_log_path: PathBuf::from("live_log"),
                screenshot_dir: PathBuf::from("qemuscreenshot"),
            })
        );
        assert_eq!(
            Config::parse(&[
                "prog".into(),
                "-x".into(),
                "800".into(),
                "-y".into(),
                "600".into(),
                "out.ogv".into()
            ]),
            Ok(Config {
                output_path: "out.ogv".into(),
                output_video: true,
                xres: 800,
                yres: 600,
                live_log_path: PathBuf::from("live_log"),
                screenshot_dir: PathBuf::from("qemuscreenshot"),
            })
        );
        assert_eq!(Config::parse(&["prog".into(), "-x".into()]), Err(1));
        assert_eq!(Config::parse(&["prog".into(), "-y".into()]), Err(1));
        assert_eq!(
            Config::parse(&["prog".into(), "-unknown".into(), "out.ogv".into()]),
            Err(1)
        );
        assert_eq!(
            Config::parse(&["prog".into(), "out1".into(), "out2".into()]),
            Err(1)
        );
    }

    #[test]
    fn test_protocol_frame_repeat_quit() {
        let ppm1 = sample_ppm(2, 2, 255, 0, 0);
        let ppm2 = sample_ppm(2, 2, 0, 255, 0);

        let mut input = Vec::new();
        input.extend_from_slice(b"\n");
        input.extend_from_slice(format!("E {}\n", ppm1.len()).as_bytes());
        input.extend_from_slice(&ppm1);
        input.extend_from_slice(b"R\n");
        input.extend_from_slice(format!("E {}\n", ppm2.len()).as_bytes());
        input.extend_from_slice(&ppm2);
        input.extend_from_slice(b"Q\n");

        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(input);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Ok(()));
        assert!(sink.finished);
        assert_eq!(sink.frames.len(), 4);
        assert_eq!(sink.frames[0], ppm1);
        assert_eq!(sink.frames[1], ppm1);
        assert_eq!(sink.frames[2], ppm2);
        assert_eq!(sink.frames[3], ppm2);
    }

    #[test]
    fn test_protocol_eof_without_q() {
        let ppm = sample_ppm(2, 2, 10, 20, 30);
        let mut input = format!("E {}\n", ppm.len()).into_bytes();
        input.extend_from_slice(&ppm);

        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(input);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Ok(()));
        assert_eq!(sink.frames.len(), 2);
    }

    #[test]
    fn test_protocol_truncated_frame() {
        let input = b"E 100\nshort";
        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(&input[..]);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Err(1));
    }

    #[test]
    fn test_protocol_unparseable_e_line() {
        let input = b"E notanumber\n";
        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(&input[..]);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Err(1));
    }

    #[test]
    fn test_protocol_corrupted_image() {
        let input = b"E 5\n12345";
        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(&input[..]);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Err(255));
    }

    #[test]
    fn test_protocol_unknown_command() {
        let input = b"UNKNOWN_CMD\nQ\n";
        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = Cursor::new(&input[..]);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Ok(()));
    }

    #[test]
    fn test_protocol_failing_reader() {
        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };
        let mut sink = MockSink::default();
        let mut reader = FailingReader;
        assert!(reader.read(&mut [0]).is_err());
        reader.consume(0);
        let res = process_protocol(&mut reader, &cfg, Some(&mut sink));
        assert_eq!(res, Err(1));
    }

    #[test]
    fn test_protocol_sink_errors() {
        let ppm = sample_ppm(2, 2, 10, 20, 30);
        let mut input = format!("E {}\n", ppm.len()).into_bytes();
        input.extend_from_slice(&ppm);
        input.extend_from_slice(b"Q\n");

        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };

        let mut sink_fail_write = MockSink {
            fail_write: true,
            ..Default::default()
        };
        let mut reader = Cursor::new(&input);
        assert_eq!(
            process_protocol(&mut reader, &cfg, Some(&mut sink_fail_write)),
            Err(1)
        );

        let mut input_two = format!("E {}\n", ppm.len()).into_bytes();
        input_two.extend_from_slice(&ppm);
        input_two.extend_from_slice(format!("E {}\n", ppm.len()).as_bytes());
        input_two.extend_from_slice(&ppm);
        input_two.extend_from_slice(b"Q\n");
        let mut sink_fail_write2 = MockSink {
            fail_write: true,
            ..Default::default()
        };
        let mut reader_two = Cursor::new(&input_two);
        assert_eq!(
            process_protocol(&mut reader_two, &cfg, Some(&mut sink_fail_write2)),
            Err(1)
        );

        let mut sink_fail_finish = MockSink {
            fail_finish: true,
            ..Default::default()
        };
        let mut reader_fin = Cursor::new(&input);
        assert_eq!(
            process_protocol(&mut reader_fin, &cfg, Some(&mut sink_fail_finish)),
            Err(1)
        );
    }

    #[test]
    fn test_trailing_repeats_and_tail_write_error() {
        let ppm = sample_ppm(2, 2, 1, 2, 3);
        let mut input = format!("E {}\n", ppm.len()).into_bytes();
        input.extend_from_slice(&ppm);
        input.extend_from_slice(b"R\nR\nR\n");

        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: true,
            xres: 2,
            yres: 2,
            live_log_path: PathBuf::from("nonexistent_live_log"),
            screenshot_dir: PathBuf::from("qemuscreenshot"),
        };

        let mut sink = MockSink::default();
        let mut reader = Cursor::new(&input);
        assert_eq!(process_protocol(&mut reader, &cfg, Some(&mut sink)), Ok(()));
        assert_eq!(sink.frames.len(), 5);

        let mut reader_again = Cursor::new(&input);
        let mut failing = MockSink {
            fail_after: Some(4),
            ..Default::default()
        };
        assert_eq!(
            process_protocol(&mut reader_again, &cfg, Some(&mut failing)),
            Err(1)
        );
    }

    #[test]
    fn test_live_log_screenshot_behavior() {
        let temp_dir = std::env::temp_dir().join(format!("test_live_log_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let live_log = temp_dir.join("live_log");
        let screenshot_dir = temp_dir.join("qemuscreenshot");
        fs::write(&live_log, b"1").unwrap();

        let ppm = sample_ppm(4, 4, 100, 150, 200);
        let mut input = format!("E {}\n", ppm.len()).into_bytes();
        input.extend_from_slice(&ppm);
        input.extend_from_slice(b"Q\n");

        let cfg = Config {
            output_path: "out.ogv".into(),
            output_video: false,
            xres: 4,
            yres: 4,
            live_log_path: live_log.clone(),
            screenshot_dir: screenshot_dir.clone(),
        };

        let mut reader = Cursor::new(&input);
        let p_res = process_protocol(&mut reader, &cfg, None);
        assert_eq!(p_res, Ok(()));
        assert!(screenshot_dir.join("last.png").exists());
        assert!(fs::read_link(screenshot_dir.join("last.png")).is_ok());

        // Test without live_log and without output_video
        let cfg_no_png = Config {
            output_path: "out.ogv".into(),
            output_video: false,
            xres: 4,
            yres: 4,
            live_log_path: temp_dir.join("no_such_file"),
            screenshot_dir: screenshot_dir.clone(),
        };
        let mut reader_no_png = Cursor::new(&input);
        let p_res2 = process_protocol(&mut reader_no_png, &cfg_no_png, None);
        assert_eq!(p_res2, Ok(()));

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_ffmpeg_sink_status_error() {
        let mut sink = FfmpegSink::with_cmd("false", "out.ogv").unwrap();
        assert!(sink.finish().is_err());
    }

    #[test]
    fn test_run_with_args_error() {
        let mut reader1 = Cursor::new(b"");
        assert_eq!(run_with_args(&["prog".into()], &mut reader1), 1);

        let mut reader2 = Cursor::new(b"Q\n");
        assert_eq!(
            run_with_args(
                &["prog".into(), "-n".into(), "dummy.ogv".into()],
                &mut reader2
            ),
            0
        );

        let mut reader3 = Cursor::new(b"E invalid\n");
        assert_eq!(
            run_with_args(
                &["prog".into(), "-n".into(), "dummy.ogv".into()],
                &mut reader3
            ),
            1
        );

        assert!(FfmpegSink::with_cmd("/nonexistent_bin", "out.ogv").is_err());

        let old_path = env::var("PATH").unwrap_or_default();
        env::set_var("PATH", "");
        let mut reader4 = Cursor::new(b"Q\n");
        let code = run_with_args(&["prog".into(), "out.ogv".into()], &mut reader4);
        env::set_var("PATH", old_path);
        assert_eq!(code, 1);
    }

    #[test]
    fn test_real_ffmpeg_30_frames() {
        let temp_dir = std::env::temp_dir().join(format!("test_ffmpeg_30_{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);
        let out_ogv = temp_dir.join("test_out.ogv");

        let mut input = Vec::new();
        for i in 0..30 {
            let ppm = sample_ppm(64, 64, (i * 8) as u8, (i * 13) as u8, (i * 21) as u8);
            input.extend_from_slice(format!("E {}\n", ppm.len()).as_bytes());
            input.extend_from_slice(&ppm);
        }
        input.extend_from_slice(b"Q\n");

        let mut reader = Cursor::new(&input);
        let code = run_with_args(
            &["videoencoder".into(), out_ogv.to_str().unwrap().into()],
            &mut reader,
        );
        assert_eq!(code, 0);
        assert!(out_ogv.exists());

        let probe = Command::new("ffprobe")
            .args([
                "-v",
                "error",
                "-count_frames",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=nb_read_frames",
                "-of",
                "default=nokey=1:noprint_wrappers=1",
                out_ogv.to_str().unwrap(),
            ])
            .output()
            .expect("failed to run ffprobe");
        assert!(probe.status.success());
        let frames_str = String::from_utf8_lossy(&probe.stdout);
        assert_eq!(frames_str.trim(), "31");

        let mut reader_err = Cursor::new(b"E notanumber\n");
        let code_err = run_with_args(
            &["videoencoder".into(), out_ogv.to_str().unwrap().into()],
            &mut reader_err,
        );
        assert_eq!(code_err, 1);

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_main_runs() {
        let mut r1 = Cursor::new(b"Q\n");
        assert_eq!(
            run_main(
                &["videoencoder".into(), "-n".into(), "out.ogv".into()],
                &mut r1
            ),
            ExitCode::from(0)
        );
        let mut r2 = Cursor::new(b"");
        assert_eq!(
            run_main(&["videoencoder".into()], &mut r2),
            ExitCode::from(1)
        );
        let code = main();
        assert_eq!(code, ExitCode::from(1));
    }
}
