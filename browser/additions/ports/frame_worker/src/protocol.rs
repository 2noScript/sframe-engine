/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

use std::io::{self, BufRead, BufWriter, Read, Write};
use std::num::NonZeroU32;
use std::sync::mpsc;
use std::thread;

use dpi::PhysicalSize;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use url::Url;

use crate::Result;
use crate::session::CaptureSession;

const MAX_REQUEST: u64 = 16 * 1024 * 1024;

#[derive(Deserialize)]
#[serde(tag = "command", rename_all = "snake_case")]
enum Request {
    Load {
        entry: String,
        width: u32,
        height: u32,
        bootstrap: String,
    },
    Evaluate {
        expression: String,
    },
    Capture {
        frame: u64,
        numerator: NonZeroU32,
        denominator: NonZeroU32,
        plan: Option<Value>,
    },
    Close,
}

#[derive(Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
enum Reply {
    Loaded { width: u32, height: u32 },
    Evaluated { value: Value },
    Frame { bytes: usize },
    Error { message: String },
}

pub(crate) fn serve() -> Result<()> {
    let (sender, requests) = mpsc::sync_channel(1);
    thread::Builder::new()
        .name("sframe-control".into())
        .spawn(move || {
            let mut input = io::stdin().lock();
            loop {
                let mut line = Vec::new();
                let request = match (&mut input)
                    .take(MAX_REQUEST + 1)
                    .read_until(b'\n', &mut line)
                {
                    // EOF also stops an in-flight capture if the parent is killed.
                    Ok(0) => std::process::exit(0),
                    Ok(_) if line.len() as u64 > MAX_REQUEST => {
                        Err("Servo request exceeds its size limit".into())
                    }
                    Ok(_) => {
                        serde_json::from_slice::<Request>(&line).map_err(|error| error.to_string())
                    }
                    Err(error) => Err(error.to_string()),
                };
                let done = request.is_err() || matches!(request, Ok(Request::Close));
                if sender.send(request).is_err() || done {
                    return;
                }
            }
        })?;
    let mut stdout = BufWriter::new(io::stdout().lock());
    let mut session = None;
    for request in requests {
        if matches!(request, Ok(Request::Close)) {
            return Ok(());
        }
        let response = request
            .map_err(Into::into)
            .and_then(|request| execute(request, &mut session));
        match response {
            Ok((reply, pixels)) => {
                serde_json::to_writer(&mut stdout, &reply)?;
                stdout.write_all(b"\n")?;
                stdout.write_all(&pixels)?;
                stdout.flush()?;
            }
            Err(error) => {
                serde_json::to_writer(
                    &mut stdout,
                    &Reply::Error {
                        message: error.to_string(),
                    },
                )?;
                stdout.write_all(b"\n")?;
                stdout.flush()?;
                return Ok(());
            }
        }
    }
    Ok(())
}

fn execute(request: Request, session: &mut Option<CaptureSession>) -> Result<(Reply, Vec<u8>)> {
    match request {
        Request::Load {
            entry,
            width,
            height,
            bootstrap,
        } => {
            if session.is_some() {
                return Err("Servo worker already has a loaded session".into());
            }
            if !(1..=8192).contains(&width) || !(1..=8192).contains(&height) {
                return Err("Servo viewport dimensions must be between 1 and 8192".into());
            }
            let entry = Url::parse(&entry)?;
            *session = Some(CaptureSession::load(
                entry,
                PhysicalSize::new(width, height),
                Some(bootstrap),
            )?);
            Ok((Reply::Loaded { width, height }, Vec::new()))
        }
        Request::Evaluate { expression } => {
            let session = session.as_ref().ok_or("Servo has no loaded session")?;
            let value = session.evaluate_json(&expression)?;
            Ok((Reply::Evaluated { value }, Vec::new()))
        }
        Request::Capture {
            frame,
            numerator,
            denominator,
            plan,
        } => {
            let session = session.as_ref().ok_or("Servo has no loaded session")?;
            let pixels = if let Some(plan) = plan {
                session.capture_plan(plan)?
            } else {
                let position = u128::from(frame) * u128::from(denominator.get());
                session.capture(position as f64 / f64::from(numerator.get()))?
            }
            .into_raw();
            Ok((
                Reply::Frame {
                    bytes: pixels.len(),
                },
                pixels,
            ))
        }
        Request::Close => unreachable!("close is consumed by the control loop"),
    }
}
