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

The download and prepared source stay local. [Servo v0.8.0](https://github.com/servo/servo/releases/tag/v0.8.0)

### Capture frames

```mermaid
flowchart LR
    Input["Composition URL,<br/>canvas size and timestamps"] --> Load["Load once in headless Servo"]
    Load -->|For each timestamp| Seek["Seek and wait<br/>for the composition"]
    Seek --> Capture["Capture the rendered frame"]
    Capture --> Output["Write frame-*.rgba"]
```

The caller handles audio mixing and video encoding.

## Build and test

Install Git, uv, rustup and the native build prerequisites. uv runs the build scripts with Python 3.12 or newer. [Servo build prerequisites](https://book.servo.org/building-servo.html)

```sh
rustup toolchain install 1.100.0 --profile minimal
uv run --locked browser/scripts/build.py build
uv run --locked browser/tests/smoke.py
```

The binary is at `.build/target/debug/servo-frame-worker`. Use `prepare` in place of `build` to fetch and patch Servo only. HTML media requires GStreamer and the `--media-gstreamer` build option.

Verified on macOS Apple Silicon. The Three.js smoke test checks seek and frame equality across workers. Servo v0.8.0 can report a WebGL panic during shutdown. [Servo issue #49771](https://github.com/servo/servo/issues/49771)

## License

[Mozilla Public License 2.0](LICENSE).
