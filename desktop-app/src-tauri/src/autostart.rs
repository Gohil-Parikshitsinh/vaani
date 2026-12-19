//! Thin command wrappers around `tauri-plugin-autostart`'s Rust API, exposed under our own
//! command names rather than the plugin's own `plugin:autostart|enable` etc. -- this keeps
//! `src/screens/Settings.tsx`'s seam a single `invoke()` pair with no new npm dependency
//! (the plugin's own JS bindings live in a separate `@tauri-apps/plugin-autostart` package we
//! were told not to add).

use tauri::AppHandle;
use tauri_plugin_autostart::ManagerExt;

#[tauri::command]
pub fn get_autostart_enabled(app: AppHandle) -> Result<bool, String> {
    app.autolaunch().is_enabled().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn set_autostart_enabled(app: AppHandle, enabled: bool) -> Result<(), String> {
    let manager = app.autolaunch();
    let result = if enabled {
        manager.enable()
    } else {
        manager.disable()
    };
    result.map_err(|e| e.to_string())
}
