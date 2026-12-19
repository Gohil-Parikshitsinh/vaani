//! `%APPDATA%\Vaani\session.json` discovery (docs/API.md section 1) and the one "app data
//! folder" path the rest of this crate (sidecar logging, "open log folder") agrees on.
//!
//! Mirrors `vaani/server/store.py`'s `app_data_dir()` exactly: `VAANI_HOME` overrides
//! everything, then `%APPDATA%\Vaani` on Windows (falling back to
//! `<home>/AppData/Roaming/Vaani` if `APPDATA` isn't set), else `~/.config/vaani`. Keeping the
//! resolution logic here -- rather than duplicating it in both `read_session_file` and
//! `open_log_folder` -- is the "one source of truth" the task asked for.

use std::path::PathBuf;

use serde::{Deserialize, Serialize};

pub const SESSION_FILENAME: &str = "session.json";

/// The contents of `session.json`: token + host + the auto-picked port (docs/API.md section 1).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SessionInfo {
    pub token: String,
    pub host: String,
    pub port: u16,
}

/// Real `app_data_dir()` for this process: reads `VAANI_HOME`/`APPDATA`/home-dir from the
/// actual environment. Kept as a thin wrapper around `resolve_app_data_dir` so the real
/// decision logic is testable without touching process-global environment variables (mutating
/// `std::env` from `cargo test`'s multi-threaded runner is itself a source of flaky tests).
pub fn app_data_dir() -> PathBuf {
    resolve_app_data_dir(cfg!(windows), &|name| std::env::var(name).ok(), home_dir())
}

fn home_dir() -> Option<PathBuf> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
}

/// Pure resolution logic, parameterized so tests can exercise both the Windows and the
/// POSIX branch on any host: `is_windows` stands in for `cfg!(windows)`, `env` stands in for
/// `std::env::var`, and `home` stands in for `Path::home()`/`$HOME`/`%USERPROFILE%`.
fn resolve_app_data_dir(
    is_windows: bool,
    env: &dyn Fn(&str) -> Option<String>,
    home: Option<PathBuf>,
) -> PathBuf {
    if let Some(override_dir) = env("VAANI_HOME") {
        return PathBuf::from(override_dir);
    }
    if is_windows {
        if let Some(appdata) = env("APPDATA") {
            return PathBuf::from(appdata).join("Vaani");
        }
        return home
            .unwrap_or_else(|| PathBuf::from("."))
            .join("AppData")
            .join("Roaming")
            .join("Vaani");
    }
    home.unwrap_or_else(|| PathBuf::from("."))
        .join(".config")
        .join("vaani")
}

pub fn session_path() -> PathBuf {
    app_data_dir().join(SESSION_FILENAME)
}

/// Parses `session.json`'s contents. Split out from `read_session_file` so the "does this
/// look like a valid session file" question is testable without real file I/O.
fn parse_session_file(contents: &str) -> Result<SessionInfo, serde_json::Error> {
    serde_json::from_str(contents)
}

/// Tauri command backing `src/api/session.ts`'s `readSessionFileViaTauri()`.
///
/// Two expected failure modes, both of which must reject gracefully rather than panic:
///   - the file doesn't exist yet (the backend hasn't been started) -- a plain `fs::read`
///     error;
///   - the file exists but is briefly invalid JSON mid-restart (see
///     `vaani/server/__main__.py`'s `_write_session_file` doc comment on the temp-file +
///     `os.replace()` dance it uses for exactly this race) -- a `serde_json` parse error.
/// The frontend already treats any rejected promise as "no Tauri session available yet" and
/// falls back to its other discovery modes, so a `String` error (rather than a richer error
/// enum) is all that's needed here.
#[tauri::command]
pub fn read_session_file() -> Result<SessionInfo, String> {
    let path = session_path();
    let contents = std::fs::read_to_string(&path)
        .map_err(|e| format!("session file not available at {}: {e}", path.display()))?;
    parse_session_file(&contents).map_err(|e| format!("session file is not valid JSON yet: {e}"))
}

/// Tauri command backing the About screen's "Open log folder" button (`TODO(6C)`). Always
/// opens the one fixed, computed app-data path -- never a path built from user input.
#[tauri::command]
pub fn open_log_folder() -> Result<(), String> {
    let dir = app_data_dir();
    std::fs::create_dir_all(&dir)
        .map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    reveal_in_file_explorer(&dir)
}

#[cfg(target_os = "windows")]
fn reveal_in_file_explorer(dir: &std::path::Path) -> Result<(), String> {
    std::process::Command::new("explorer.exe")
        .arg(dir)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("failed to open explorer.exe: {e}"))
}

#[cfg(target_os = "macos")]
fn reveal_in_file_explorer(dir: &std::path::Path) -> Result<(), String> {
    std::process::Command::new("open")
        .arg(dir)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("failed to open Finder: {e}"))
}

/// Linux has no single standard file manager launcher; `xdg-open` is the closest thing and is
/// only ever exercised on CI/dev machines here since the shipping target is Windows.
#[cfg(all(unix, not(target_os = "macos")))]
fn reveal_in_file_explorer(dir: &std::path::Path) -> Result<(), String> {
    std::process::Command::new("xdg-open")
        .arg(dir)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("failed to open a file manager: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vaani_home_override_wins_on_every_platform() {
        let env = |name: &str| (name == "VAANI_HOME").then(|| "/tmp/vaani-test".to_string());
        for is_windows in [true, false] {
            assert_eq!(
                resolve_app_data_dir(is_windows, &env, None),
                PathBuf::from("/tmp/vaani-test")
            );
        }
    }

    #[test]
    fn windows_uses_appdata_when_set() {
        let env = |name: &str| {
            (name == "APPDATA").then(|| "C:\\Users\\bob\\AppData\\Roaming".to_string())
        };
        assert_eq!(
            resolve_app_data_dir(true, &env, None),
            PathBuf::from("C:\\Users\\bob\\AppData\\Roaming").join("Vaani")
        );
    }

    #[test]
    fn windows_falls_back_to_home_when_appdata_unset() {
        let env = |_: &str| None;
        let home = Some(PathBuf::from("C:\\Users\\bob"));
        assert_eq!(
            resolve_app_data_dir(true, &env, home),
            PathBuf::from("C:\\Users\\bob")
                .join("AppData")
                .join("Roaming")
                .join("Vaani")
        );
    }

    #[test]
    fn posix_uses_dot_config() {
        let env = |_: &str| None;
        let home = Some(PathBuf::from("/home/bob"));
        assert_eq!(
            resolve_app_data_dir(false, &env, home),
            PathBuf::from("/home/bob").join(".config").join("vaani")
        );
    }

    #[test]
    fn parses_a_valid_session_file() {
        let info = parse_session_file(r#"{"token": "abc123", "host": "127.0.0.1", "port": 8765}"#)
            .expect("valid JSON should parse");
        assert_eq!(
            info,
            SessionInfo {
                token: "abc123".into(),
                host: "127.0.0.1".into(),
                port: 8765
            }
        );
    }

    #[test]
    fn rejects_torn_or_invalid_json_without_panicking() {
        // Simulates catching `session.json` mid-rewrite (see `_write_session_file`'s own doc
        // comment in `vaani/server/__main__.py`): a truncated/empty file must be a clean `Err`,
        // never a panic.
        assert!(parse_session_file("").is_err());
        assert!(parse_session_file("{\"token\": \"abc\"").is_err());
        assert!(parse_session_file("not json at all").is_err());
    }

    #[test]
    fn rejects_json_missing_required_fields() {
        assert!(parse_session_file(r#"{"token": "abc123"}"#).is_err());
    }
}
