//! The clipboard of a Linux desktop: the Wayland display the embedder set, or X11 when it set
//! none.

use std::ffi::c_void;
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

use async_trait::async_trait;

use crate::common::{ClipboardProvider, Result};
use crate::wayland_clipboard::{create_clipboards_from_external, Clipboard as WaylandClipboard};
use crate::x11_clipboard::X11ClipboardContext;

static WAYLAND: Mutex<Option<WaylandClipboard>> = Mutex::new(None);

/// Routes [`LinuxClipboardContext`] through the Wayland display `display` until
/// [`clear_wayland_display`], for a window that is on Wayland: its session may have no X server.
/// Does nothing while a display is set; returns whether this call set one.
///
/// # Safety
///
/// `display` must be a valid `*mut wl_display`, and must stay valid until
/// [`clear_wayland_display`] has returned `true`.
pub unsafe fn set_wayland_display(display: *mut c_void) -> bool {
    let mut wayland = WAYLAND.lock().unwrap_or_else(PoisonError::into_inner);
    if wayland.is_some() {
        return false;
    }
    *wayland = Some(unsafe { create_clipboards_from_external(display) }.1);
    true
}

/// Returns [`LinuxClipboardContext`] to X11 and stops the Wayland clipboard. Returns whether it
/// stopped. When `true`, nothing uses the display, and a context made from it earlier answers
/// with an error. When `false`, a read or a write was still in progress after `wait`, and its
/// worker still uses the display: the display must stay valid for the life of the process.
pub fn clear_wayland_display(wait: Duration) -> bool {
    let clipboard = WAYLAND.lock().unwrap_or_else(PoisonError::into_inner).take();
    clipboard.map_or(true, |clipboard| clipboard.close(wait))
}

pub enum LinuxClipboardContext {
    Wayland(WaylandClipboard),
    X11(X11ClipboardContext),
}

impl LinuxClipboardContext {
    pub fn new() -> Result<LinuxClipboardContext> {
        let wayland = WAYLAND.lock().unwrap_or_else(PoisonError::into_inner).clone();
        Ok(match wayland {
            Some(clipboard) => LinuxClipboardContext::Wayland(clipboard),
            None => LinuxClipboardContext::X11(X11ClipboardContext::new()?),
        })
    }
}

#[async_trait]
impl ClipboardProvider for LinuxClipboardContext {
    async fn get_contents(&mut self) -> Result<String> {
        match self {
            LinuxClipboardContext::Wayland(clipboard) => clipboard.get_contents().await,
            LinuxClipboardContext::X11(clipboard) => clipboard.get_contents().await,
        }
    }

    async fn set_contents(&mut self, data: String) -> Result<()> {
        match self {
            LinuxClipboardContext::Wayland(clipboard) => clipboard.set_contents(data).await,
            LinuxClipboardContext::X11(clipboard) => clipboard.set_contents(data).await,
        }
    }
}
