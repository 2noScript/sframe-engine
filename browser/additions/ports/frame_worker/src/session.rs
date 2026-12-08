/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

use std::cell::RefCell;
use std::rc::Rc;
use std::thread::{self, Thread};
use std::time::{Duration, Instant};

use dpi::PhysicalSize;
use image::RgbaImage;
use servo::{
    EventLoopWaker, JSValue, LoadStatus, Preferences, RenderingContext, Servo, ServoBuilder,
    SoftwareRenderingContext, WebView, WebViewBuilder, WebViewDelegate,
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
    pub(crate) fn load(entry: Url, size: PhysicalSize<u32>) -> Result<Self> {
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
        let webview = WebViewBuilder::new(&servo, context)
            .url(entry)
            .delegate(delegate.clone())
            .build();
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
