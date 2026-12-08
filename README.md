# SFrames Render

SFrames Render builds a headless Servo worker for rendering HTML, CSS and JavaScript compositions to RGBA frames. The worker loads a composition once and captures it at the requested timestamps. It keeps Canvas and WebGL 2 available for scenes built with Three.js.

## Build

Install Git, uv, Rust via rustup, and the native build dependencies for your operating system. uv uses Python 3.12 or newer for the build script. The frame worker is currently verified on macOS Apple Silicon. On macOS the build uses Apple's Clang and Clang++ to match the system SDK and C++ runtime. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) · [Servo build prerequisites](https://book.servo.org/building-servo.html)

```sh
rustup toolchain install 1.100.0 --profile minimal
uv run --locked browser/scripts/build.py prepare
uv run --locked browser/scripts/build.py build
```

The `build` command also prepares the source on a fresh checkout. Pass `--jobs 8` to change the number of Cargo build jobs and `--profile production-stripped` for an optimized, stripped build. The default executable is `.build/target/debug/servo-frame-worker`.

For compositions with HTML video or audio elements, install Servo's native GStreamer dependencies and run `uv run --locked browser/scripts/build.py build --media-gstreamer`. The worker outputs frames. The application consuming those frames handles audio mixing and video encoding.

## Test

```sh
uv run --locked browser/tests/smoke.py
```

The smoke test downloads pinned Three.js and GSAP assets into `.build/tests/` and serves the fixture on loopback. It verifies motion, a seek back to the first frame, and byte-for-byte RGBA equality between one worker and two independent workers. Pass `--worker` to test a different build profile. Pass `--reference` to compare with a directory containing `wry-000000.rgba`, `wry-000015.rgba`, and `wry-000045.rgba` at 320 × 180.

On Servo v0.8.0, the WebGL script thread can report a buffer reference-count panic when the worker shuts down. The tested workers wrote all requested frames, and the smoke test verified their contents. [Servo issue #49771](https://github.com/servo/servo/issues/49771)

## Capture

```sh
.build/target/debug/servo-frame-worker \
  http://127.0.0.1:8000/index.html 1920 1080 frames 0 0.5 1.5
```

Supply a new output directory. The worker writes `frame-000000.rgba` and subsequent files in timestamp order. Each file contains `width × height × 4` bytes, in RGBA channel order. Timestamps are seconds. A composition can expose `window.__hf.seek(seconds)` or respond to `hf-seek` and register asynchronous drawing with `event.detail.waitUntil(promise)`.

## Source and patches

| Path | Purpose |
| --- | --- |
| `browser/upstream.toml` | Pinned Servo release, source archive URL, SHA-256 and Rust toolchain. |
| `browser/source-excludes.txt` | Test suites and media examples skipped when extracting the source archive. |
| `browser/additions/` | Worker files copied into the prepared Servo source. |
| `browser/patches/` | Numbered changes to upstream files, applied in filename order. |
| `browser/scripts/` | Commands to prepare and build the frame worker. |
| `browser/tests/` | Worker smoke test and seekable Three.js fixture. |
| `browser/servo-*-src-vendored.tar.gz` | Downloaded Servo release archive. |
| `browser/servo-*/` | Extracted and patched Servo source. |
| `.build/` | Local Cargo build output. |

The build script downloads the official `servo-v0.8.0-src-vendored.tar.gz`, verifies its SHA-256, and extracts it into `browser/servo-v0.8.0/`. The release includes Cargo dependencies in `vendor/`. The script adds the worker files and validates each patch before applying it. The source directory is named for the pinned release. Changes to extraction rules, additions or patches regenerate the source at the same path. Git ignores the downloaded archive, generated source and build output. The build stops on checksum failures, patch conflicts or edits to the prepared Servo source. [Servo v0.8.0 release](https://github.com/servo/servo/releases/tag/v0.8.0)

Keep new worker code in `browser/additions/` and upstream modifications in `browser/patches/`. For a Servo update, pin the new release and its source archive checksum, rebase the patches, then build and run a seekable Three.js scene. The grouping of build scripts, additions and patches under `browser/` follows Camoufox. [Servo releases](https://github.com/servo/servo/releases) · [Camoufox browser directory](https://github.com/daijro/camoufox/tree/main/browser)

## License

[Mozilla Public License 2.0](LICENSE). Upstream files retain their original license notices.
