//! Tray icon + menu: "Open Vaani", "Pause/Resume dictation", a "Language" submenu (en/hi/gu),
//! and "Quit".
//!
//! Menu-click routing (`route_menu_action`) is kept separate from the actual tray/menu
//! construction so the "which action does this menu item id mean" logic is unit-testable
//! without creating a real OS tray icon (impossible headless in this sandbox -- see the final
//! report for what that leaves untested).

use tauri::menu::{Menu, MenuItemBuilder, SubmenuBuilder};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, Runtime};

use crate::http_client;
use crate::session::SessionInfo;

const ID_OPEN: &str = "open";
const ID_TOGGLE_ENGINE: &str = "toggle_engine";
const ID_QUIT: &str = "quit";
const LANG_PREFIX: &str = "lang_";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TrayAction {
    OpenWindow,
    ToggleEngine,
    SetLanguage(String),
    Quit,
    Unknown,
}

/// Maps a clicked menu item's id to the action it represents.
pub fn route_menu_action(id: &str) -> TrayAction {
    match id {
        ID_OPEN => TrayAction::OpenWindow,
        ID_TOGGLE_ENGINE => TrayAction::ToggleEngine,
        ID_QUIT => TrayAction::Quit,
        other => match other.strip_prefix(LANG_PREFIX) {
            Some(lang) => TrayAction::SetLanguage(lang.to_string()),
            None => TrayAction::Unknown,
        },
    }
}

pub fn build_tray<R: Runtime>(app: &tauri::App<R>) -> tauri::Result<()> {
    let open_item = MenuItemBuilder::with_id(ID_OPEN, "Open Vaani").build(app)?;
    let toggle_item =
        MenuItemBuilder::with_id(ID_TOGGLE_ENGINE, "Pause/Resume dictation").build(app)?;

    let lang_en = MenuItemBuilder::with_id(format!("{LANG_PREFIX}en"), "English").build(app)?;
    let lang_hi = MenuItemBuilder::with_id(format!("{LANG_PREFIX}hi"), "Hindi").build(app)?;
    let lang_gu = MenuItemBuilder::with_id(format!("{LANG_PREFIX}gu"), "Gujarati").build(app)?;
    let language_menu = SubmenuBuilder::new(app, "Language")
        .items(&[&lang_en, &lang_hi, &lang_gu])
        .build()?;

    let quit_item = MenuItemBuilder::with_id(ID_QUIT, "Quit").build(app)?;

    let menu = Menu::with_items(app, &[&open_item, &toggle_item, &language_menu, &quit_item])?;

    let mut builder = TrayIconBuilder::new()
        .menu(&menu)
        .show_menu_on_left_click(true)
        .tooltip("Vaani")
        .on_menu_event(|app, event| handle_menu_event(app, event.id().as_ref()));

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }

    builder.build(app)?;
    Ok(())
}

fn handle_menu_event<R: Runtime>(app: &AppHandle<R>, id: &str) {
    match route_menu_action(id) {
        TrayAction::OpenWindow => {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }
        TrayAction::ToggleEngine => {
            let app = app.clone();
            // Never block the tray's own event-handling thread on a network call.
            std::thread::spawn(move || toggle_engine(&app));
        }
        TrayAction::SetLanguage(lang) => {
            let app = app.clone();
            std::thread::spawn(move || {
                if let Some(session) = read_session(&app) {
                    let _ = http_client::set_language(&session, &lang);
                }
            });
        }
        TrayAction::Quit => {
            let app = app.clone();
            // `shutdown_and_exit` blocks for up to `GRACEFUL_SHUTDOWN_TIMEOUT` waiting on the
            // sidecar -- off the tray's own event-handling thread so the tray/menu never looks
            // frozen while quitting.
            std::thread::spawn(move || crate::shutdown_and_exit(&app));
        }
        TrayAction::Unknown => {}
    }
}

fn toggle_engine<R: Runtime>(app: &AppHandle<R>) {
    let Some(session) = read_session(app) else {
        return;
    };
    // `/status`'s `state` vocabulary includes `paused`; everything else is treated as "not
    // paused" for the purpose of this single toggle button.
    match http_client::current_state(&session) {
        Ok(state) if state == "paused" => {
            let _ = http_client::resume(&session);
        }
        Ok(_) => {
            let _ = http_client::pause(&session);
        }
        Err(_) => {}
    }
}

/// Reads `session.json` the same way the frontend does (`session::read_session_file`), so the
/// tray talks to whatever backend instance the desktop app itself is showing -- one source of
/// truth for "how do I reach the backend", not two.
fn read_session<R: Runtime>(_app: &AppHandle<R>) -> Option<SessionInfo> {
    crate::session::read_session_file().ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn routes_fixed_ids() {
        assert_eq!(route_menu_action(ID_OPEN), TrayAction::OpenWindow);
        assert_eq!(
            route_menu_action(ID_TOGGLE_ENGINE),
            TrayAction::ToggleEngine
        );
        assert_eq!(route_menu_action(ID_QUIT), TrayAction::Quit);
    }

    #[test]
    fn routes_language_items() {
        assert_eq!(
            route_menu_action("lang_en"),
            TrayAction::SetLanguage("en".into())
        );
        assert_eq!(
            route_menu_action("lang_hi"),
            TrayAction::SetLanguage("hi".into())
        );
        assert_eq!(
            route_menu_action("lang_gu"),
            TrayAction::SetLanguage("gu".into())
        );
    }

    #[test]
    fn unknown_ids_are_harmless() {
        assert_eq!(route_menu_action("something_else"), TrayAction::Unknown);
        assert_eq!(route_menu_action(""), TrayAction::Unknown);
    }
}
