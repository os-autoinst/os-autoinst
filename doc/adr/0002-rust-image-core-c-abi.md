# ADR 0002: Rust image core behind a C ABI

- **Status**: Accepted
- **Date**: 2026-12-03

## Context

Screenshot comparison, needle search, scaling, PPM conversion and VNC framebuffer conversion are the
hot paths and the part most exposed to malformed image data. The legacy implementation was C++ with
OpenCV, FFTW and libpng. Perl test code still needs the stable `cv::` and `tinycv::Image` API.

## Decision

Implement the image core in the `rust/os-autoinst-core` crate and export it through an
`extern "C"` ABI. Keep `ppmclibs/tinycv.xs` as a thin C XS shim and keep `ppmclibs/tinycv.pm` as the
Perl-facing binding, so `cv::` and `tinycv::Image` callers do not change. Build the Rust core through
CMake; do not add C++ sources to the image path.

## Consequences

- The ABI is the compatibility boundary: it must keep C types and explicit error returns, including
  the rectangle and pre-initialization error paths.
- The build needs a Rust toolchain, while OpenCV, FFTW and libpng are no longer build dependencies.
- The C shim and the Perl binding remain, but they contain no image algorithms.
- Rust ownership and bounds checks cover malformed buffers that used to be C++ undefined behaviour.
