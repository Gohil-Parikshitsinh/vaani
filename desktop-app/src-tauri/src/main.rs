//! Bare entry point: all of this crate's actual logic (session discovery, sidecar management,
//! tray, overlay window) lives in `src/lib.rs` and the modules it declares -- see there.

// Prevents an additional console window on Windows in release builds, DO NOT REMOVE!!
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    vaani_lib::run();
}
