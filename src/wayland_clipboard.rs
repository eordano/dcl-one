// Copyright 2017 Avraham Weinstock
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
// http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

use std::ffi::c_void;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::Mutex;

use async_trait::async_trait;

use smithay_clipboard::Clipboard as WaylandClipboard;

use crate::common::{ClipboardProvider, Result};

type Context = Arc<Mutex<Option<WaylandClipboard>>>;

#[derive(Clone)]
pub struct Clipboard {
    context: Context,
}

pub struct Primary {
    context: Context,
}

impl Clipboard {
    /// Stops the worker thread that serves this clipboard, its clones and its primary selection,
    /// and waits for it. Returns whether it stopped. When `true`, none of them uses the display,
    /// and each answers with an error. When `false`, a read or a write was still in progress
    /// after `wait` (a selection owner that does not answer holds a read without limit), and the
    /// worker still uses the display.
    pub fn close(&self, wait: Duration) -> bool {
        let deadline = Instant::now() + wait;
        loop {
            if let Ok(mut context) = self.context.try_lock() {
                drop(context.take());
                return true;
            }
            if Instant::now() >= deadline {
                return false;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
    }
}

fn closed() -> Box<dyn std::error::Error + Send + Sync + 'static> {
    "the Wayland display of this clipboard is closed".into()
}

/// Create new clipboard from a raw display pointer.
///
/// # Safety
///
/// Since the type of the display is a raw pointer, it's the responsibility of the callee to make
/// sure that the passed pointer is a valid Wayland display.
pub unsafe fn create_clipboards_from_external(display: *mut c_void) -> (Primary, Clipboard) {
    let context = Arc::new(Mutex::new(Some(WaylandClipboard::new(display))));

    (Primary { context: context.clone() }, Clipboard { context })
}

#[async_trait]
impl ClipboardProvider for Clipboard {
    async fn get_contents(&mut self) -> Result<String> {
        Ok(self.context.lock().await.as_ref().ok_or_else(closed)?.load()?)
    }

    async fn set_contents(&mut self, data: String) -> Result<()> {
        self.context.lock().await.as_ref().ok_or_else(closed)?.store(data);

        Ok(())
    }
}

#[async_trait]
impl ClipboardProvider for Primary {
    async fn get_contents(&mut self) -> Result<String> {
        Ok(self.context.lock().await.as_ref().ok_or_else(closed)?.load_primary()?)
    }

    async fn set_contents(&mut self, data: String) -> Result<()> {
        self.context.lock().await.as_ref().ok_or_else(closed)?.store_primary(data);

        Ok(())
    }
}
