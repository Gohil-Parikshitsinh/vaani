//! The "Listening..." overlay window.
//!
//! Judgment call (documented per the task): this overlay is a second window loading the SAME
//! frontend bundle (`WebviewUrl::App("index.html")`, like the main window) rather than a
//! native-Rust-drawn window or a parallel Rust WebSocket client. The frontend's existing
//! `VaaniEventsClient` (`src/api/events.ts`) already parses `/events` frames and reconnects
//! with backoff; re-implementing that in Rust would mean two copies of the same parsing logic
//! to keep in sync. Both windows load `index.html`, and the page tells which one it is by its
//! Tauri *window label* (`getCurrentWindow().label`, read in `src/overlay/Overlay.tsx` /
//! `src/main.tsx`) rather than a URL hash or query string -- a label survives both dev-server
//! and bundled-asset serving identically, whereas a fragment/query appended to a `PathBuf`
//! risks being mangled differently by the two (untested in this sandbox either way, but the
//! label is the one piece of the URL Tauri itself guarantees is stable).
//!
//! Click-through + hidden-when-idle, both set here rather than left to the page:
//!   - `set_ignore_cursor_events(true)` right after creation makes the window permanently
//!     click-through at the OS level (Windows: `WS_EX_TRANSPARENT`) -- the overlay must never
//!     steal focus or intercept a click meant for the app underneath it, so this is not
//!     something the page should be able to turn off.
//!   - `visible(false)` at creation, then the page itself calls `show()`/`hide()` as it sees
//!     `/events` state changes -- "hidden when idle" means the window is actually hidden, not
//!     just rendering nothing (an invisible-but-present always-on-top transparent window can
//!     still intercept input on some platforms if click-through is misconfigured; `hide()`
//!     removes that risk entirely rather than relying on click-through alone).

use tauri::{Runtime, WebviewUrl, WebviewWindowBuilder};

pub const OVERLAY_LABEL: &str = "overlay";

const OVERLAY_WIDTH: f64 = 320.0;
const OVERLAY_HEIGHT: f64 = 72.0;
/// Gap between the overlay's bottom edge and the screen's bottom edge, so it doesn't sit flush
/// against the taskbar.
const BOTTOM_MARGIN: f64 = 56.0;

/// Pure placement arithmetic -- testable without a real display (none exists in this sandbox).
/// Clamped to never go negative, in case a monitor is reported smaller than the overlay itself.
pub fn bottom_center_position(screen: (f64, f64), window: (f64, f64)) -> (f64, f64) {
    let (screen_w, screen_h) = screen;
    let (win_w, win_h) = window;
    let x = ((screen_w - win_w) / 2.0).max(0.0);
    let y = (screen_h - win_h - BOTTOM_MARGIN).max(0.0);
    (x, y)
}

pub fn create_overlay_window<R: Runtime>(app: &tauri::App<R>) -> tauri::Result<()> {
    let (x, y) = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|monitor| {
            let size = monitor.size();
            bottom_center_position(
                (size.width as f64, size.height as f64),
                (OVERLAY_WIDTH, OVERLAY_HEIGHT),
            )
        })
        // No monitor info available (e.g. this sandbox's headless Linux target) -- an
        // arbitrary but harmless fallback position; the window starts hidden regardless.
        .unwrap_or((100.0, 100.0));

    let window =
        WebviewWindowBuilder::new(app, OVERLAY_LABEL, WebviewUrl::App("index.html".into()))
            .title("Vaani")
            .inner_size(OVERLAY_WIDTH, OVERLAY_HEIGHT)
            .position(x, y)
            .decorations(false)
            .transparent(true)
            .always_on_top(true)
            .shadow(false)
            .skip_taskbar(true)
            .resizable(false)
            .focused(false)
            .visible(false)
            .build()?;

    window.set_ignore_cursor_events(true)?;

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn centers_horizontally_and_sits_above_the_bottom_margin() {
        let (x, y) = bottom_center_position((1920.0, 1080.0), (320.0, 72.0));
        assert_eq!(x, (1920.0 - 320.0) / 2.0);
        assert_eq!(y, 1080.0 - 72.0 - BOTTOM_MARGIN);
    }

    #[test]
    fn never_goes_negative_on_a_tiny_screen() {
        let (x, y) = bottom_center_position((100.0, 50.0), (320.0, 72.0));
        assert_eq!(x, 0.0);
        assert_eq!(y, 0.0);
    }
}
