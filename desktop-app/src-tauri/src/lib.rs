//! Bare Tauri v2 scaffold for 6A. No sidecar/tray/overlay logic lives here yet -- that is 6C's
//! job (see docs/prompts/P6-desktop-app.md). This file only needs to compile and launch the
//! webview against the Vite dev server / built `dist/` the rest of 6A produces.
//!
//! TODO(6C): register a `read_session_file` command here (reading `%APPDATA%\Vaani\session.json`,
//! per docs/API.md section 1) and wire it up in `tauri::generate_handler![]` below -- this is the
//! other half of the seam `src/api/session.ts`'s `readSessionFileViaTauri()` already calls into.

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
