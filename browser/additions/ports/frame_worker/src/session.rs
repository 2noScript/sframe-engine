/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

use std::cell::RefCell;
use std::rc::Rc;
use std::thread::{self, Thread};
use std::time::{Duration, Instant};

use dpi::PhysicalSize;
use image::RgbaImage;
use serde_json::Value;
use servo::{
    EventLoopWaker, JSValue, LoadStatus, Preferences, RenderingContext, Servo, ServoBuilder,
    SoftwareRenderingContext, UserContentManager, UserScript, WebView, WebViewBuilder,
    WebViewDelegate,
};
use url::Url;

use crate::Result;

const TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Clone)]
struct WorkerWaker(Thread);

impl EventLoopWaker for WorkerWaker {
    fn clone_box(&self) -> Box<dyn EventLoopWaker> {
        Box::new(self.clone())
    }

    fn wake(&self) {
        self.0.unpark();
    }
}

#[derive(Default)]
struct CaptureDelegate {
    crash: RefCell<Option<String>>,
}

impl WebViewDelegate for CaptureDelegate {
    fn notify_new_frame_ready(&self, webview: WebView) {
        webview.paint();
    }

    fn notify_crashed(&self, _: WebView, reason: String, _: Option<String>) {
        *self.crash.borrow_mut() = Some(reason);
    }

    fn show_console_message(&self, _: WebView, level: servo::ConsoleLogLevel, message: String) {
        eprintln!("{level:?}: {message}");
    }
}

pub(crate) struct CaptureSession {
    servo: Servo,
    webview: WebView,
    delegate: Rc<CaptureDelegate>,
    size: PhysicalSize<u32>,
}

impl CaptureSession {
    pub(crate) fn load(
        entry: Url,
        size: PhysicalSize<u32>,
        bootstrap: Option<String>,
    ) -> Result<Self> {
        let context = Rc::new(
            SoftwareRenderingContext::new(size)
                .map_err(|error| format!("Could not create an offscreen surface: {error:?}"))?,
        );
        context
            .make_current()
            .map_err(|error| format!("Could not activate the offscreen surface: {error:?}"))?;
        let preferences = Preferences {
            dom_webgl2_enabled: true,
            media_glvideo_enabled: false,
            screenshot_render_on_demand: true,
            ..Preferences::default()
        };
        let servo = ServoBuilder::default()
            .preferences(preferences)
            .event_loop_waker(Box::new(WorkerWaker(thread::current())))
            .build();
        servo.setup_logging();
        let delegate = Rc::new(CaptureDelegate::default());
        let mut view = WebViewBuilder::new(&servo, context)
            .url(entry)
            .delegate(delegate.clone());
        if let Some(bootstrap) = bootstrap {
            let contents = Rc::new(UserContentManager::new(&servo));
            contents.add_script(Rc::new(UserScript::new(bootstrap, None)));
            view = view.user_content_manager(contents);
        }
        let webview = view.build();
        let session = Self {
            servo,
            webview,
            delegate,
            size,
        };
        let status =
            session.wait_for(
                Instant::now() + TIMEOUT,
                "load composition",
                || match session.webview.load_status() {
                    status @ (LoadStatus::Complete | LoadStatus::Stopped) => Some(status),
                    _ => None,
                },
            )?;
        if status != LoadStatus::Complete {
            return Err("Servo stopped loading the composition".into());
        }
        Ok(session)
    }

    pub(crate) fn capture(&self, seconds: f64) -> Result<RgbaImage> {
        let deadline = Instant::now() + TIMEOUT;
        self.seek(seconds, deadline)?;
        self.screenshot(deadline)
    }

    pub(crate) fn capture_plan(&self, plan: Value) -> Result<RgbaImage> {
        if !cfg!(feature = "media-gstreamer")
            && plan
                .get("media")
                .and_then(Value::as_array)
                .is_some_and(|media| !media.is_empty())
        {
            return Err(
                "Build servo-frame-worker with media-gstreamer to capture HTML video".into(),
            );
        }
        let deadline = Instant::now() + TIMEOUT;
        self.evaluate_promise(&format!("window.__sframe.seek({plan}, 'exact')"), deadline)?;
        self.screenshot(deadline)
    }

    pub(crate) fn evaluate_json(&self, expression: &str) -> Result<Value> {
        self.evaluate_promise(expression, Instant::now() + TIMEOUT)
    }

    fn screenshot(&self, deadline: Instant) -> Result<RgbaImage> {
        let result = Rc::new(RefCell::new(None));
        let reply = result.clone();
        self.webview.take_screenshot(None, move |frame| {
            *reply.borrow_mut() = Some(frame);
        });
        let frame = self
            .wait_for(deadline, "capture RGBA", || result.borrow_mut().take())?
            .map_err(|error| format!("Servo screenshot failed: {error:?}"))?;
        if frame.dimensions() != (self.size.width, self.size.height) {
            return Err(format!("Unexpected frame size {:?}", frame.dimensions()).into());
        }
        Ok(frame)
    }

    fn evaluate_promise(&self, expression: &str, deadline: Instant) -> Result<Value> {
        self.evaluate(
            format!(
                "window.__sframeWorkerReply = null; Promise.resolve().then(() => ({expression})).then(\
                    value => {{ window.__sframeWorkerReply = JSON.stringify({{ value: value ?? null }}); }},\
                    error => {{ window.__sframeWorkerReply = JSON.stringify({{ error: String(error) }}); }}\
                 ); undefined"
            ),
            deadline,
        )?;
        loop {
            match self.evaluate("window.__sframeWorkerReply", deadline)? {
                JSValue::Null => thread::park_timeout(Duration::from_millis(1)),
                JSValue::String(reply) => {
                    let reply: Value = serde_json::from_str(&reply)?;
                    if let Some(error) = reply.get("error").and_then(Value::as_str) {
                        return Err(error.to_owned().into());
                    }
                    return reply
                        .get("value")
                        .cloned()
                        .ok_or_else(|| "Servo returned no evaluation result".into());
                }
                result => return Err(format!("Unexpected evaluation reply: {result:?}").into()),
            }
        }
    }

    fn seek(&self, seconds: f64, deadline: Instant) -> Result<()> {
        self.evaluate(
            format!(
                "({})({seconds}, {})",
                include_str!("seek.js"),
                cfg!(feature = "media-gstreamer")
            ),
            deadline,
        )?;
        loop {
            match self.evaluate("window.__servoFrameSeekResult", deadline)? {
                JSValue::Null => thread::park_timeout(Duration::from_millis(1)),
                JSValue::Boolean(true) => return Ok(()),
                JSValue::String(error) => return Err(error.into()),
                result => return Err(format!("Unexpected seek result: {result:?}").into()),
            }
        }
    }

    fn evaluate(&self, expression: impl ToString, deadline: Instant) -> Result<JSValue> {
        let result = Rc::new(RefCell::new(None));
        let reply = result.clone();
        self.webview.evaluate_javascript(expression, move |value| {
            *reply.borrow_mut() = Some(value);
        });
        self.wait_for(deadline, "evaluate the composition", || {
            result.borrow_mut().take()
        })?
        .map_err(|error| format!("Servo could not evaluate JavaScript: {error:?}").into())
    }

    fn wait_for<T>(
        &self,
        deadline: Instant,
        operation: &str,
        mut result: impl FnMut() -> Option<T>,
    ) -> Result<T> {
        while Instant::now() < deadline {
            self.servo.spin_event_loop();
            if let Some(reason) = self.delegate.crash.borrow_mut().take() {
                return Err(format!("Servo web content crashed: {reason}").into());
            }
            if let Some(value) = result() {
                return Ok(value);
            }
            thread::park_timeout(Duration::from_millis(1));
        }
        Err(format!("Timed out waiting to {operation}").into())
    }
}
