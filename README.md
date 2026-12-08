# SFrames Render

SFrames Render builds a headless Servo worker for rendering HTML, CSS and JavaScript compositions to RGBA frames. The worker loads a composition once and captures it at the requested timestamps. It keeps Canvas and WebGL 2 available for scenes built with Three.js.

## Build

Install Git, Python 3.11 or newer, Rust via rustup, and the native build dependencies for your operating system. The frame worker is currently verified on macOS Apple Silicon. On macOS the build uses Apple's Clang and Clang++ to match the system SDK and C++ runtime. [Servo build prerequisites](https://book.servo.org/building-servo.html)

```sh
rustup toolchain install 1.100.0 --profile minimal
make prepare
make build
```

`make build` also prepares the source on a fresh checkout. Set `JOBS=8` to change the number of Cargo build jobs. Use `make build PROFILE=production-stripped` for an optimized, stripped build. The default executable is `.build/target/debug/servo-frame-worker`.

For compositions with HTML video or audio elements, install Servo's native GStreamer dependencies and build with `python3 scripts/build.py build --media-gstreamer`. The worker outputs frames. The application consuming those frames handles audio mixing and video encoding.

## Capture

```sh
.build/target/debug/servo-frame-worker \
  http://127.0.0.1:8000/index.html 1920 1080 frames 0 0.5 1.5
```

Supply a new output directory. The worker writes `frame-000000.rgba` and subsequent files in timestamp order. Each file contains `width × height × 4` bytes, in RGBA channel order. Timestamps are seconds. A composition can expose `window.__hf.seek(seconds)` or respond to `hf-seek` and register asynchronous drawing with `event.detail.waitUntil(promise)`.

## Source and patches

| Path | Purpose |
| --- | --- |
| `upstream.toml` | Canonical Servo repository, exact commit and Rust toolchain. |
| `checkout.ignore` | Sparse checkout rules covering large test suites and unused media examples. |
| `additions/` | Files copied to their corresponding paths in the prepared Servo source. |
| `patches/` | Numbered changes to upstream files, applied in filename order. |
| `browser/` | Generated Servo checkouts. Run `make prepare` to fetch the source here. |
| `.build/` | Local Cargo build output. |

The build script fetches Servo into `browser/servo-<checkout-key>/`, stages the additions and validates each patch before applying it. Updating the pin, sparse rules, additions or patches generates a fresh checkout. Git ignores the generated source and build output. The repository can be built from its own clone. The build stops on patch conflicts or edits to a prepared checkout. Only the frame worker target is compiled, with ServoShell and the WebDriver server outside its dependency tree.

Keep new worker code in `additions/` and upstream modifications in numbered patches. When updating Servo, verify every patch against the new pin, then build and run a seekable Three.js scene before publishing the change. This workflow follows the source, additions and patches layout used by Camoufox. [Servo upstream](https://github.com/servo/servo) · [Camoufox build workflow](https://github.com/daijro/camoufox#building-the-browser)

## License

[Mozilla Public License 2.0](LICENSE). Upstream files retain their original license notices.
