/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

function seekFrame(seconds, hasMedia) {
  window.__servoFrameSeekResult = null;
  async function draw() {
    if (!hasMedia && document.querySelector("video, audio")) {
      throw new Error("This frame worker build requires media-gstreamer for HTML media");
    }
    if (typeof window.__hf?.seek === "function") {
      await window.__hf.seek(seconds);
    } else {
      for (const timeline of Object.values(window.__timelines ?? {})) {
        timeline.pause();
        timeline.seek(seconds, false);
      }
      const draws = [];
      let dispatching = true;
      window.__hfThreeTime = seconds;
      try {
        window.dispatchEvent(new CustomEvent("hf-seek", {
          detail: {
            time: seconds,
            waitUntil(promise) {
              if (!dispatching) throw new Error("hf-seek waitUntil() must be called synchronously");
              draws.push(promise);
            },
          },
        }));
      } finally {
        dispatching = false;
      }
      await Promise.all(draws);
    }
    await document.fonts.ready;
  }
  draw().then(
    () => { window.__servoFrameSeekResult = true; },
    error => { window.__servoFrameSeekResult = String(error); },
  );
}
