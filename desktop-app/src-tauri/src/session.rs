//! `%APPDATA%\Vaani\session.json` discovery (docs/API.md section 1) and the one "app data
//! folder" path the rest of this crate (sidecar logging, "open log folder") agrees on.
//!
//! Mirrors `vaani/server/store.py`'s `app_data_dir()` exactly: `VAANI_HOME` overrides
//! everything, then `%APPDATA%\Vaani` on Windows (falling back to
//! `<home>/AppData/Roaming/Vaani` if `APPDATA` isn't set), else `~/.config/vaani`. Keeping the
//! resolution logic here -- rather than duplicating it in both `read_session_file` and
//! `open_log_folder` -- is the "one source of truth" the task asked for.

use std::path::{Path, PathBuf};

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
    let primary = session_path();
    // Microsoft Store Python silently redirects the backend's write of
    // %APPDATA%\Vaani\session.json into its private package folder (found on the owner's PC,
    // 2026-12-20), so look there too and use the most recently written candidate.
    let mut candidates = vec![primary.clone()];
    if cfg!(windows) && std::env::var_os("VAANI_HOME").is_none() {
        if let Some(local) = std::env::var_os("LOCALAPPDATA") {
            let local = PathBuf::from(local);
            candidates.extend(store_python_redirects(
                &local,
                &list_dir_names(&local.join("Packages")),
                "Roaming",
                &["Vaani", SESSION_FILENAME],
            ));
        }
    }
    let path = newest_existing(&candidates).ok_or_else(|| {
        format!(
            "session file not available at {} (backend not started yet?)",
            primary.display()
        )
    })?;
    let contents = std::fs::read_to_string(&path)
        .map_err(|e| format!("session file not readable at {}: {e}", path.display()))?;
    parse_session_file(&contents).map_err(|e| format!("session file is not valid JSON yet: {e}"))
}

/// Mirrors `vaani/logging_setup.py`'s `log_dir()`: `VAANI_HOME/logs`, else
/// `%LOCALAPPDATA%\Vaani\logs` on Windows (note: Local, not Roaming like the app-data folder),
/// else `~/.config/vaani/logs`.
fn resolve_log_dir(
    is_windows: bool,
    env: &dyn Fn(&str) -> Option<String>,
    home: Option<PathBuf>,
) -> PathBuf {
    if let Some(override_dir) = env("VAANI_HOME") {
        return PathBuf::from(override_dir).join("logs");
    }
    if is_windows {
        if let Some(local) = env("LOCALAPPDATA") {
            return PathBuf::from(local).join("Vaani").join("logs");
        }
        return home
            .unwrap_or_else(|| PathBuf::from("."))
            .join("AppData")
            .join("Local")
            .join("Vaani")
            .join("logs");
    }
    home.unwrap_or_else(|| PathBuf::from("."))
        .join(".config")
        .join("vaani")
        .join("logs")
}

/// Microsoft Store Python's private copies of a path under %APPDATA% ("Roaming") or
/// %LOCALAPPDATA% ("Local"): `<LOCALAPPDATA>\Packages\PythonSoftwareFoundation.Python.*\
/// LocalCache\<kind>\<tail...>`, one per installed Store Python package. Pure: the package
/// folder names are passed in.
fn store_python_redirects(
    local_appdata: &Path,
    package_dirs: &[String],
    kind: &str,
    tail: &[&str],
) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for name in package_dirs {
        if !name.starts_with("PythonSoftwareFoundation.Python.") {
            continue;
        }
        let mut path = local_appdata
            .join("Packages")
            .join(name)
            .join("LocalCache")
            .join(kind);
        for part in tail {
            path = path.join(part);
        }
        out.push(path);
    }
    out
}

fn list_dir_names(dir: &Path) -> Vec<String> {
    std::fs::read_dir(dir)
        .map(|entries| {
            entries
                .filter_map(|e| e.ok())
                .filter_map(|e| e.file_name().into_string().ok())
                .collect()
        })
        .unwrap_or_default()
}

/// The existing candidate with the newest modification time (ties: the earlier candidate).
fn newest_existing(candidates: &[PathBuf]) -> Option<PathBuf> {
    let mut best: Option<(std::time::SystemTime, &PathBuf)> = None;
    for path in candidates {
        let Ok(meta) = std::fs::metadata(path) else {
            continue;
        };
        let modified = meta.modified().unwrap_or(std::time::UNIX_EPOCH);
        if best.map_or(true, |(t, _)| modified > t) {
            best = Some((modified, path));
        }
    }
    best.map(|(_, p)| p.clone())
}

/// Tauri command backing the About screen's "Open log folder" button (`TODO(6C)`). Always
/// opens the one fixed, computed app-data path -- never a path built from user input.
#[tauri::command]
pub fn open_log_folder() -> Result<(), String> {
    // The logs live in %LOCALAPPDATA%\Vaani\logs (vaani/logging_setup.py), not in the
    // %APPDATA% app-data folder this used to open. Under Microsoft Store Python they are in the
    // package's LocalCache\Local copy instead; prefer whichever folder actually exists.
    let primary = resolve_log_dir(cfg!(windows), &|name| std::env::var(name).ok(), home_dir());
    let mut candidates = vec![primary.clone()];
    if cfg!(windows) && std::env::var_os("VAANI_HOME").is_none() {
        if let Some(local) = std::env::var_os("LOCALAPPDATA") {
            let local = PathBuf::from(local);
            candidates.extend(store_python_redirects(
                &local,
                &list_dir_names(&local.join("Packages")),
                "Local",
                &["Vaani", "logs"],
            ));
        }
    }
    let dir = match newest_existing(&candidates) {
        Some(existing) => existing,
        None => {
            std::fs::create_dir_all(&primary)
                .map_err(|e| format!("could not create {}: {e}", primary.display()))?;
            primary
        }
    };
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

    #[test]
    fn log_dir_mirrors_python_log_dir() {
        let env = |name: &str| {
            (name == "LOCALAPPDATA").then(|| "C:\\Users\\bob\\AppData\\Local".to_string())
        };
        assert_eq!(
            resolve_log_dir(true, &env, None),
            PathBuf::from("C:\\Users\\bob\\AppData\\Local")
                .join("Vaani")
                .join("logs")
        );
        let home_env = |name: &str| (name == "VAANI_HOME").then(|| "/tmp/vh".to_string());
        assert_eq!(
            resolve_log_dir(true, &home_env, None),
            PathBuf::from("/tmp/vh").join("logs")
        );
        let none = |_: &str| None;
        assert_eq!(
            resolve_log_dir(false, &none, Some(PathBuf::from("/home/bob"))),
            PathBuf::from("/home/bob/.config/vaani/logs")
        );
    }

    #[test]
    fn store_python_redirects_only_python_packages() {
        let local = PathBuf::from("L");
        let dirs = vec![
            "PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0".to_string(),
            "Microsoft.WindowsTerminal_8wekyb3d8bbwe".to_string(),
        ];
        let got = store_python_redirects(&local, &dirs, "Roaming", &["Vaani", SESSION_FILENAME]);
        assert_eq!(
            got,
            vec![local
                .join("Packages")
                .join("PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0")
                .join("LocalCache")
                .join("Roaming")
                .join("Vaani")
                .join(SESSION_FILENAME)]
        );
    }

    #[test]
    fn newest_existing_picks_the_most_recent_file_and_skips_missing() {
        let dir = std::env::temp_dir().join(format!("vaani-session-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let older = dir.join("older.json");
        let newer = dir.join("newer.json");
        let missing = dir.join("missing.json");
        std::fs::write(&older, "{}").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(1100));
        std::fs::write(&newer, "{}").unwrap();
        let picked = newest_existing(&[missing.clone(), older.clone(), newer.clone()]);
        assert_eq!(picked, Some(newer.clone()));
        assert_eq!(newest_existing(&[missing]), None);
        std::fs::remove_dir_all(&dir).ok();
    }
}
