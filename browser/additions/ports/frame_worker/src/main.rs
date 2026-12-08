/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

mod protocol;
mod session;

use std::error::Error;
use std::fs;
use std::path::PathBuf;

use dpi::PhysicalSize;
use url::Url;

use crate::session::CaptureSession;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

const USAGE: &str =
    "Usage: servo-frame-worker <entry-url> <width> <height> <new-output-directory> <seconds>...";

fn main() -> Result<()> {
    rustls::crypto::aws_lc_rs::default_provider()
        .install_default()
        .map_err(|_| "A TLS provider was already installed")?;
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--session")) {
        if std::env::args_os().nth(2).is_some() {
            return Err("--session does not accept arguments".into());
        }
        return protocol::serve();
    }
    let mut args = std::env::args_os().skip(1);
    let entry = Url::parse(&args.next().ok_or(USAGE)?.to_string_lossy())?;
    let width: u32 = args.next().ok_or(USAGE)?.to_string_lossy().parse()?;
    let height: u32 = args.next().ok_or(USAGE)?.to_string_lossy().parse()?;
    let destination = PathBuf::from(args.next().ok_or(USAGE)?);
    let timestamps = args
        .map(|value| value.to_string_lossy().parse::<f64>())
        .collect::<std::result::Result<Vec<_>, _>>()?;

    if width == 0 || height == 0 || timestamps.is_empty() {
        return Err(USAGE.into());
    }
    if timestamps
        .iter()
        .any(|time| !time.is_finite() || *time < 0.0)
    {
        return Err("Frame timestamps must be finite and nonnegative".into());
    }

    let session = CaptureSession::load(entry, PhysicalSize::new(width, height), None)?;
    fs::create_dir(&destination)?;
    for (index, seconds) in timestamps.into_iter().enumerate() {
        let rgba = session
            .capture(seconds)
            .map_err(|error| format!("Frame {index} at {seconds}s: {error}"))?;
        fs::write(
            destination.join(format!("frame-{index:06}.rgba")),
            rgba.as_raw(),
        )?;
    }
    Ok(())
}
