# SFrames Engine

SFrames Engine is a headless Servo frame worker. It loads an HTML, CSS and JavaScript composition once and captures RGBA frames at requested timestamps. It supports Canvas and WebGL 2 for Three.js scenes.

## Architecture

### Prepare and build

```mermaid
flowchart LR
    Release["Pinned Servo release<br/>browser/upstream.toml"] --> Archive["Download, verify SHA-256<br/>and extract"]
    Archive --> Prepare["Copy additions<br/>and apply patches"]
    Prepare --> Source["Prepared source<br/>browser/servo-v0.8.0/"]
    Source -->|Cargo build| Worker["servo-frame-worker"]
```

The download and prepared source stay local. Preparation skips ServoShell and its application icons, the standalone C API, upstream test suites and CI files. [Servo v0.8.0](https://github.com/servo/servo/releases/tag/v0.8.0) · [Patch development](AGENTS.md#develop-an-upstream-patch)

### Capture frames

```mermaid
flowchart LR
    Input["Composition URL,<br/>canvas size and timestamps"] --> Load["Load once in headless Servo"]
    Load -->|For each timestamp| Seek["Seek and wait<br/>for the composition"]
    Seek --> Capture["Capture the rendered frame"]
    Capture --> Output["Write frame-*.rgba"]
```

The worker submits pending layout and canvas updates on demand and paints a ready capture without waiting for the animation refresh timer. Servo still waits for the requested frame, fonts and images before reading pixels. The caller handles audio mixing and video encoding.

The SFrame adapter starts the worker with `--session` and keeps its stdin pipe open. The protocol uses one JSON line per command or response. A `frame` response includes its byte count and is followed by that many raw RGBA bytes. The session accepts `load`, `evaluate`, `capture`, and `close`. The worker exits when the controller disconnects, including during a capture or evaluation. The existing timestamp command continues to write frames to a directory for standalone testing.

## Build and test

Install Git, uv, rustup and the native build prerequisites. uv runs the build scripts with Python 3.12 or newer. [Servo build prerequisites](https://book.servo.org/building-servo.html)

```sh
rustup toolchain install 1.100.0 --profile minimal
uv run --locked browser/scripts/build.py build
uv run --locked browser/tests/smoke.py
```

The binary is at `.build/target/debug/servo-frame-worker`. Use `prepare` in place of `build` to fetch and patch Servo only. HTML media requires GStreamer and the `--media-gstreamer` build option.

Use `uv run --locked browser/scripts/build.py build --profile production-compact` for a stripped worker optimized for frame capture. Use `--profile production-smallest` to prioritize executable size. It applies size optimization to the rendering crates and trims unused extensions from the bundled SQLite library. On macOS Apple Silicon, the smallest build measured about 60 MiB. Pass the executable at `.build/target/<profile>/servo-frame-worker` to the smoke test with `--worker`.

Verified on macOS Apple Silicon. The Three.js smoke test checks seeking, frame equality across workers and worker shutdown. The Servo v0.8.0 build includes the upstream WebGL cleanup fix. [Servo WebGL fix](https://github.com/servo/servo/pull/50048)

## License

[Mozilla Public License 2.0](LICENSE).
