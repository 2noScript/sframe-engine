#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import argparse
import errno
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib


ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "browser"
BUILD = ROOT / ".build"
UPSTREAM = ROOT / "upstream.toml"
SPARSE_PATTERNS = ROOT / "checkout.ignore"
ADDITIONS = ROOT / "additions"
PATCHES = ROOT / "patches"
WORKER = "servo-frame-worker"


def git(source, *args, capture=False, **kwargs):
    return subprocess.run(
        ["git", "-C", str(source), *args],
        check=True,
        stdout=subprocess.PIPE if capture else None,
        text=True,
        **kwargs,
    ).stdout


def checkout_key(files):
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:20]


def verify_source(source, upstream):
    recorded_tree = (source / ".git/sframes-render-tree").read_text().strip()
    commands = [
        (("rev-parse", "HEAD"), upstream["revision"]),
        (("remote", "get-url", "origin"), upstream["url"]),
        (("write-tree",), recorded_tree),
        (("ls-files", "--others", "--exclude-standard"), ""),
    ]
    if any(git(source, *args, capture=True).strip() != value for args, value in commands):
        raise RuntimeError(f"Generated Servo checkout has changed: {source}")
    if git(source, "diff", "--name-only", capture=True).strip():
        raise RuntimeError(f"Generated Servo checkout has unstaged edits: {source}")


def prepare(upstream):
    patches = sorted(PATCHES.glob("*.patch"))
    additions = sorted(path for path in ADDITIONS.rglob("*") if path.is_file())
    if not patches or not additions:
        raise RuntimeError("Expected both patches/ and additions/ to contain source files")

    inputs = [UPSTREAM, SPARSE_PATTERNS, Path(__file__).resolve(), *patches, *additions]
    source = BROWSER / f"servo-{checkout_key(inputs)}"
    if source.exists():
        verify_source(source, upstream)
        return source

    BROWSER.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="prepare-", dir=BROWSER) as directory:
        staging = Path(directory) / "servo"
        staging.mkdir()
        git(staging, "init", "--quiet")
        git(staging, "remote", "add", "origin", upstream["url"])
        git(staging, "config", "remote.origin.promisor", "true")
        git(staging, "config", "remote.origin.partialclonefilter", "blob:none")
        git(staging, "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", upstream["revision"])
        git(staging, "sparse-checkout", "set", "--no-cone", "--stdin", input=SPARSE_PATTERNS.read_text())
        git(staging, "checkout", "--quiet", "--detach", upstream["revision"])

        for path in additions:
            destination = staging / path.relative_to(ADDITIONS)
            if destination.exists():
                raise RuntimeError(f"Addition conflicts with upstream: {destination.relative_to(staging)}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            git(staging, "add", "--", str(destination.relative_to(staging)))

        for patch in patches:
            print(f"Applying {patch.name}", flush=True)
            git(staging, "apply", "--check", "--index", str(patch))
            git(staging, "apply", "--index", str(patch))

        tree = git(staging, "write-tree", capture=True)
        (staging / ".git/sframes-render-tree").write_text(tree)
        try:
            staging.rename(source)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise

    verify_source(source, upstream)
    return source


def build(source, upstream, args):
    target = BUILD / "target"
    environment = os.environ.copy()
    environment["CARGO_TARGET_DIR"] = str(target)
    if sys.platform == "darwin":
        # Use the compiler that matches the macOS SDK's libc++.
        environment["CC"] = "/usr/bin/clang"
        environment["CXX"] = "/usr/bin/clang++"
    if args.profile == "dev":
        environment.setdefault("CARGO_PROFILE_DEV_DEBUG", "0")
        environment.setdefault("CARGO_INCREMENTAL", "0")

    command = [
        "cargo", f"+{upstream['rust_toolchain']}", "build", "--locked",
        "--jobs", str(args.jobs), "--profile", args.profile, "-p", WORKER,
    ]
    if args.cargo_offline:
        command.append("--offline")
    if args.media_gstreamer:
        command.extend(["--features", "media-gstreamer"])
    subprocess.run(command, cwd=source, env=environment, check=True)

    profile = "debug" if args.profile == "dev" else args.profile
    executable = WORKER + (".exe" if sys.platform == "win32" else "")
    binary = target / profile / executable
    print(f"{binary} ({binary.stat().st_size / 1024**2:.1f} MiB)")


def main():
    parser = argparse.ArgumentParser(description="Prepare and build the pinned Servo frame worker.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="Fetch the upstream revision and apply the patches.")
    build_command = commands.add_parser("build", help="Prepare Servo and compile the frame worker.")
    build_command.add_argument("--jobs", type=int, default=4)
    build_command.add_argument("--profile", choices=("dev", "release", "production-stripped"), default="dev")
    build_command.add_argument("--cargo-offline", action="store_true")
    build_command.add_argument("--media-gstreamer", action="store_true")
    args = parser.parse_args()
    if args.command == "build" and args.jobs < 1:
        parser.error("--jobs must be at least 1")

    try:
        upstream = tomllib.loads(UPSTREAM.read_text())
        source = prepare(upstream)
        print(f"Servo checkout: {source}", flush=True)
        if args.command == "build":
            build(source, upstream, args)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"sframes-render: {error}\n")


if __name__ == "__main__":
    main()
