#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Check Three.js frame capture and deterministic seeking with multiple workers."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
from urllib.request import urlopen


TESTS = Path(__file__).resolve().parent
BUILD = TESTS.parents[1] / ".build"
OUTPUT = BUILD / "tests"
FIXTURE = TESTS / "fixtures" / "three"
WIDTH = 320
HEIGHT = 180
TIMES = (0, 0.5, 1.5)
CDN = "https://cdn.jsdelivr.net/npm"
ASSETS = {
    "three.core.min.js": (
        f"{CDN}/three@0.185.0/build/three.core.min.js",
        "0e9dd2793e01d0d9eb4f2ab00b4ffcdd4488275ebebee5c31fa8d347bc29f0bf",
    ),
    "three.module.min.js": (
        f"{CDN}/three@0.185.0/build/three.module.min.js",
        "86bcee248b64f44bcfc23c331ae74619061957d59cab040171dcb6fb5900beb6",
    ),
    "gsap-3.14.2.min.js": (
        f"{CDN}/gsap@3.14.2/dist/gsap.min.js",
        "c174bfce53a729418d57a8ad8625e7247c793a22fef8e2851e3cfa3de9cd8280",
    ),
}


class FixtureHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def prepare_fixture():
    fixture = OUTPUT / "three"
    assets = fixture / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=fixture) as directory:
        entry = Path(directory) / "index.html"
        shutil.copyfile(FIXTURE / "index.html", entry)
        entry.replace(fixture / "index.html")
    for name, (url, sha256) in ASSETS.items():
        asset = assets / name
        if asset.is_file():
            if hashlib.sha256(asset.read_bytes()).hexdigest() != sha256:
                raise ValueError(f"Test asset checksum mismatch: {asset}")
            continue
        with urlopen(url, timeout=60) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != sha256:
            raise ValueError(f"Test asset checksum mismatch: {url}")
        with tempfile.TemporaryDirectory(dir=assets) as directory:
            downloaded = Path(directory) / name
            downloaded.write_bytes(content)
            downloaded.replace(asset)
    return fixture


def capture(worker, url, output, times):
    process = subprocess.run(
        [worker, url, str(WIDTH), str(HEIGHT), output, *(str(time) for time in times)],
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=120,
    )
    if process.returncode != 0:
        sys.stderr.write(process.stderr)
        process.check_returncode()
    if re.search(r"(?m)^thread '.+' (?:\([0-9]+\) )?panicked at ", process.stderr):
        raise ValueError(f"Worker panicked during capture or shutdown:\n{process.stderr}")

    frames = [(output / f"frame-{index:06d}.rgba").read_bytes() for index in range(len(times))]
    if any(len(frame) != WIDTH * HEIGHT * 4 for frame in frames):
        raise ValueError("Worker produced a frame with the wrong RGBA byte count")
    return frames


def cube_geometry(frame):
    count = column_sum = 0
    for index, (red, green, blue) in enumerate(zip(frame[::4], frame[1::4], frame[2::4])):
        if red > 180 and 100 < green < 196 and blue < 100:
            column_sum += index % WIDTH
            count += 1
    if count == 0:
        raise ValueError("Orange WebGL cube is missing from the frame")
    return count, column_sum / count


def compare_reference(frames, reference):
    for seconds, actual in zip(TIMES, frames):
        expected = (reference / f"wry-{round(seconds * 30):06d}.rgba").read_bytes()
        if len(expected) != len(actual):
            raise ValueError(f"Reference has the wrong RGBA byte count at {seconds:g}s")

        error_sum = large_errors = 0
        pixels = WIDTH * HEIGHT
        for offset in range(0, len(actual), 4):
            errors = [
                abs(actual[offset + channel] - expected[offset + channel])
                for channel in range(3)
            ]
            error_sum += sum(errors)
            large_errors += max(errors) > 16

        actual_area, actual_center = cube_geometry(actual)
        expected_area, expected_center = cube_geometry(expected)
        if (
            error_sum / (pixels * 3) >= 1
            or large_errors / pixels >= 0.01
            or abs(actual_center - expected_center) > 1
            or abs(actual_area - expected_area) / expected_area > 0.02
        ):
            raise ValueError(f"Worker frame differs from the Wry reference at {seconds:g}s")
    print("Three.js frames match the Wry references within tolerance.")


def check(worker, fixture, reference):
    handler = partial(FixtureHandler, directory=fixture)
    with (
        tempfile.TemporaryDirectory(prefix="run-", dir=OUTPUT) as directory,
        ThreadingHTTPServer(("127.0.0.1", 0), handler) as server,
    ):
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/index.html"
            output = Path(directory)
            times = (*TIMES, TIMES[0])
            sequential = capture(worker, url, output / "sequential", times)
            animation_frames = capture(worker, f"{url}?raf", output / "animation-frame", times)
            with ThreadPoolExecutor(max_workers=2) as pool:
                outside = pool.submit(capture, worker, url, output / "outside", (TIMES[0], TIMES[2]))
                middle = pool.submit(capture, worker, url, output / "middle", (TIMES[1],))
                first, last = outside.result()
                second, = middle.result()
        finally:
            server.shutdown()
            thread.join()

    if sequential[0] != sequential[3]:
        raise ValueError("Seeking back produced different RGBA bytes")
    if animation_frames != sequential:
        raise ValueError("Waiting for requestAnimationFrame produced different RGBA bytes")
    if sequential[:3] != [first, second, last]:
        raise ValueError("Independent workers produced different RGBA bytes")
    left, middle, right = (cube_geometry(frame)[1] for frame in sequential[:3])
    if not (left < middle < right and right - left > 100):
        raise ValueError("Cube did not move as expected across the timeline")
    print(f"Three.js smoke test passed. Cube centers: {left:.2f}, {middle:.2f}, {right:.2f} px.")
    if reference is not None:
        compare_reference(sequential[:3], reference)


def main():
    executable = "servo-frame-worker.exe" if sys.platform == "win32" else "servo-frame-worker"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, default=BUILD / "target" / "debug" / executable)
    parser.add_argument("--reference", type=Path, help="Optional Wry RGBA reference directory")
    args = parser.parse_args()
    if not args.worker.is_file():
        parser.error(f"Build the frame worker first: {args.worker}")
    try:
        check(args.worker.resolve(), prepare_fixture(), args.reference)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"sframes-engine smoke test: {error}\n")


if __name__ == "__main__":
    main()
