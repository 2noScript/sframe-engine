#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import argparse
import errno
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from urllib.request import urlopen


BROWSER = Path(__file__).resolve().parents[1]
ROOT = BROWSER.parent
BUILD = ROOT / ".build"
UPSTREAM = BROWSER / "upstream.toml"
SOURCE_EXCLUDES = BROWSER / "source-excludes.txt"
ADDITIONS = BROWSER / "additions"
PATCHES = BROWSER / "patches"
WORKER = "servo-frame-worker"

# Servo's storage and HTTP cache use ordinary SQLite tables and indexes.
SMALLEST_SQLITE_FLAGS = " ".join((
    "-USQLITE_ENABLE_FTS3",
    "-USQLITE_ENABLE_FTS3_PARENTHESIS",
    "-USQLITE_ENABLE_FTS5",
    "-USQLITE_ENABLE_RTREE",
    "-USQLITE_ENABLE_DBSTAT_VTAB",
    "-USQLITE_ENABLE_JSON1",
    "-DSQLITE_OMIT_JSON",
    "-DSQLITE_OMIT_LOAD_EXTENSION",
))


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


def prepared(source, key):
    if not source.exists():
        return False
    recorded_tree = (source / ".git/sframes-render-tree").read_text().strip()
    commands = [
        (("write-tree",), recorded_tree),
        (("ls-files", "--others", "--exclude-standard"), ""),
    ]
    if any(git(source, *args, capture=True).strip() != value for args, value in commands):
        raise RuntimeError(f"Generated Servo checkout has changed: {source}")
    if git(source, "diff", "--name-only", capture=True).strip():
        raise RuntimeError(f"Generated Servo checkout has unstaged edits: {source}")
    return (source / ".git/sframes-render-inputs").read_text().strip() == key


def verify_archive(archive, expected_sha256):
    with archive.open("rb") as source:
        sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    if sha256 != expected_sha256:
        raise RuntimeError(f"Servo release archive checksum mismatch: {archive}")


def download_archive(upstream):
    archive = BROWSER / f"servo-{upstream['release']}-src-vendored.tar.gz"
    if archive.is_file():
        verify_archive(archive, upstream["archive_sha256"])
        return archive

    print(f"Downloading Servo {upstream['release']}", flush=True)
    with tempfile.TemporaryDirectory(prefix="download-", dir=BROWSER) as directory:
        partial = Path(directory) / archive.name
        with urlopen(upstream["archive_url"], timeout=60) as response, partial.open("wb") as output:
            shutil.copyfileobj(response, output, length=1024 * 1024)
        verify_archive(partial, upstream["archive_sha256"])
        partial.replace(archive)
    return archive


def extract_archive(archive, staging):
    excluded = tuple(
        PurePosixPath(line) for line in SOURCE_EXCLUDES.read_text().splitlines() if line
    )
    with tarfile.open(archive, "r:gz") as source:
        def include(member):
            path = PurePosixPath(member.name)
            return all(not path.is_relative_to(directory) for directory in excluded)

        source.extractall(staging, members=filter(include, source), filter="data")


def prepare(upstream):
    patches = sorted(PATCHES.glob("*.patch"))
    additions = sorted(path for path in ADDITIONS.rglob("*") if path.is_file())
    if not patches or not additions:
        raise RuntimeError("Expected both patches/ and additions/ to contain source files")

    inputs = [UPSTREAM, SOURCE_EXCLUDES, Path(__file__).resolve(), *patches, *additions]
    key = checkout_key(inputs)
    source = BROWSER / f"servo-{upstream['release']}"
    if prepared(source, key):
        return source

    archive = download_archive(upstream)
    with tempfile.TemporaryDirectory(prefix="prepare-", dir=BROWSER) as directory:
        staging = Path(directory) / "servo"
        staging.mkdir()
        print(f"Extracting {archive.name}", flush=True)
        extract_archive(archive, staging)
        if not (staging / "Cargo.toml").is_file() or not (staging / "vendor").is_dir():
            raise RuntimeError(f"Unexpected Servo release archive layout: {archive}")

        git(staging, "init", "--quiet")
        with (staging / ".git/info/exclude").open("a") as exclusions:
            exclusions.write("\n/vendor/\n")
        git(staging, "add", "--all")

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
        (staging / ".git/sframes-render-inputs").write_text(key + "\n")
        previous = Path(directory) / "previous"
        if prepared(source, key):
            return source
        if source.exists():
            source.rename(previous)
        try:
            staging.rename(source)
        except OSError as error:
            if previous.exists() and not source.exists():
                previous.rename(source)
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise

    if not prepared(source, key):
        raise RuntimeError(f"Build inputs changed while preparing {source}")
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
    if args.profile == "production-smallest":
        environment["LIBSQLITE3_FLAGS"] = SMALLEST_SQLITE_FLAGS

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
    commands.add_parser("prepare", help="Download and extract the Servo release, then apply the patches.")
    build_command = commands.add_parser("build", help="Prepare Servo and compile the frame worker.")
    build_command.add_argument("--jobs", type=int, default=4)
    build_command.add_argument(
        "--profile",
        choices=("dev", "release", "production-stripped", "production-compact", "production-smallest"),
        default="dev",
    )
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
    except (OSError, RuntimeError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f"sframes-engine: {error}\n")


if __name__ == "__main__":
    main()
