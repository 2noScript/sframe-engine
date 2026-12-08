# AGENTS.md

Instructions for coding agents working in SFrames Engine, either as a standalone repository or as a ScriptFrame submodule.

## Before changing code

- Read [README.md](README.md) and inspect existing code in `browser/scripts/`, `browser/additions/`, and `browser/patches/`. Extend an existing implementation when it fits.
- This repository is public. Keep credentials, private project assets, logs, generated source and local test output out of commits.
- Keep changes small and update any affected build commands, documentation and tests in the same change.

## Repository layout

| Path | Purpose |
| --- | --- |
| `browser/upstream.toml` | Official Servo release, source archive URL, SHA-256 and Rust toolchain. |
| `browser/additions/` | Worker code and files copied into the Servo source tree. |
| `browser/patches/` | Numbered patches for upstream files, applied in filename order. |
| `browser/scripts/` | Source preparation and build commands run through uv. |
| `browser/tests/` | Self-contained worker tests and fixtures. |
| `browser/servo-*/` | Generated source. Persist changes in additions or patches. |
| `.build/` | Local binaries, test assets and test output. |

## Changing Servo

- Use the exact release in `browser/upstream.toml`. Update the tag, archive URL and checksum together when upgrading. Use the checksum published for the official asset.
- Keep worker code in `browser/additions/ports/frame_worker/`. Generate diffs against the pinned source for upstream changes. Keep patches focused and regenerate them when their context changes.
- Treat checksum, patch and render failures as errors with enough context to diagnose them. Fix the cause before changing test thresholds.
- Keep the worker focused on rendering HTML, CSS and JavaScript to RGBA at a requested time. Keep composition timing deterministic across seeks and worker counts.

### Develop an upstream patch

Run `prepare`, then edit the affected Servo files in `browser/servo-v0.8.0/`. Export the working-tree diff against the prepared index and give the new patch the next number.

```sh
source_dir=browser/servo-v0.8.0
patch_file="$PWD/browser/patches/0005-example.patch"
git -C "$source_dir" diff --binary > "$patch_file"
test -s "$patch_file"
git -C "$source_dir" apply --reverse --check "$patch_file"
git -C "$source_dir" apply --reverse "$patch_file"
uv run --locked browser/scripts/build.py prepare
```

Reversing the saved diff restores the prepared tree so the next run can regenerate it and apply the new patch in order.

## Build and test

From the SFrames Engine root, prepare, build, and test with uv.

```sh
uv run --locked browser/scripts/build.py prepare
uv run --locked browser/scripts/build.py build
uv run --locked browser/tests/smoke.py
```

For build changes, verify a clean source preparation from the release archive. For rendering changes, run the smoke test and add a regression case when existing coverage would miss the failure. Keep fixtures and test commands usable from a standalone clone.

When updating ScriptFrame's submodule pointer, use a commit that collaborators can fetch from the SFrames Engine remote.
