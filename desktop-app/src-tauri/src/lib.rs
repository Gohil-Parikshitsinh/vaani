//! Tauri v2 shell for Vaani (Phase 6C): session discovery, backend sidecar management, a tray
//! icon + menu, and a click-through "Listening..." overlay window. See this part's final
//! report (relayed into `docs/DECISIONS.md`) for the judgment calls made here -- HTTP client
//! choice, overlay-as-second-web-window, sidecar restart design, single-instance/autostart
//! plugin choices.

mod autostart;
mod http_client;
mod overlay;
mod session;
mod sidecar;
mod tray;

use tauri::{Manager, RunEvent, WindowEvent};

use sidecar::SidecarManager;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            // A second launch should just surface the already-running window and its one
            // already-running engine/hotkey listener, not start a second copy that would
            // fight the first for the microphone and the hotkey.
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .manage(SidecarManager::new())
        .invoke_handler(tauri::generate_handler![
            session::read_session_file,
            session::open_log_folder,
            sidecar::sidecar_status,
            autostart::get_autostart_enabled,
            autostart::set_autostart_enabled,
        ])
        .setup(|app| {
            app.state::<SidecarManager>().start(app.handle().clone());

            tray::build_tray(app)?;
            overlay::create_overlay_window(app)?;

            if let Some(main_window) = app.get_webview_window("main") {
                let window_to_hide = main_window.clone();
                main_window.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        // Dictation (the sidecar + hotkey) keeps running in the background --
                        // closing the main window hides it to the tray instead of quitting,
                        // the same convention Wispr Flow and similar dictation trays use.
                        api.prevent_close();
                        let _ = window_to_hide.hide();
                    }
                });
            }

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            // Safety net alongside the tray's own "Quit" handler (`shutdown_and_exit`, which
            // calls this too): makes sure the sidecar is always asked to shut down gracefully
            // before the process actually ends, however that end was triggered.
            app_handle.state::<SidecarManager>().stop();
        }
    });
}

/// Stops the sidecar gracefully, then exits the app. Shared by the tray's "Quit" menu item;
/// kept here (rather than in `tray.rs`) since it reaches across both the sidecar and the app
/// handle, neither of which `tray.rs` otherwise needs to own.
pub(crate) fn shutdown_and_exit<R: tauri::Runtime>(app: &tauri::AppHandle<R>) {
    app.state::<SidecarManager>().stop();
    app.exit(0);
}
