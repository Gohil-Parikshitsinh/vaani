//! A tiny, synchronous HTTP client for the tray menu's "Pause/Resume dictation" and "Language"
//! items -- these call the backend's own REST API (docs/API.md sections 3 and 4) directly from
//! Rust rather than round-tripping through the webview, since the tray has no webview of its
//! own to delegate to.
//!
//! `ureq` (not `reqwest`) by choice: these are a handful of fire-and-forget blocking calls from
//! a background thread, never on the UI/event-loop thread, so there's no need for an async
//! runtime -- `reqwest` would pull in `tokio` purely to make one POST at a time. `ureq` is
//! already a dependency-light, synchronous client with a JSON helper, which is all this needs.

use crate::session::SessionInfo;

fn build_url(session: &SessionInfo, path: &str) -> String {
    format!("http://{}:{}{}", session.host, session.port, path)
}

fn auth_header(session: &SessionInfo) -> String {
    format!("Bearer {}", session.token)
}

/// `POST /engine/pause` (docs/API.md section 3).
pub fn pause(session: &SessionInfo) -> Result<(), String> {
    post(session, "/engine/pause")
}

/// `POST /engine/resume` (docs/API.md section 3).
pub fn resume(session: &SessionInfo) -> Result<(), String> {
    post(session, "/engine/resume")
}

fn post(session: &SessionInfo, path: &str) -> Result<(), String> {
    ureq::post(build_url(session, path))
        .header("Authorization", &auth_header(session))
        .send_empty()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// `PATCH /settings` with just the `language` field (docs/API.md section 4).
pub fn set_language(session: &SessionInfo, language: &str) -> Result<(), String> {
    let body = serde_json::json!({ "language": language });
    ureq::patch(build_url(session, "/settings"))
        .header("Authorization", &auth_header(session))
        .send_json(body)
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// `GET /status` (docs/API.md section 3) -- used to decide whether the tray's "Pause/Resume"
/// item should call `/engine/pause` or `/engine/resume` (see `tray::toggle_engine`).
pub fn current_state(session: &SessionInfo) -> Result<String, String> {
    #[derive(serde::Deserialize)]
    struct StatusBody {
        state: String,
    }
    ureq::get(build_url(session, "/status"))
        .header("Authorization", &auth_header(session))
        .call()
        .map_err(|e| e.to_string())?
        .into_body()
        .read_json::<StatusBody>()
        .map(|b| b.state)
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn session() -> SessionInfo {
        SessionInfo {
            token: "tok".into(),
            host: "127.0.0.1".into(),
            port: 8765,
        }
    }

    #[test]
    fn builds_the_expected_urls() {
        assert_eq!(
            build_url(&session(), "/engine/pause"),
            "http://127.0.0.1:8765/engine/pause"
        );
        assert_eq!(
            build_url(&session(), "/settings"),
            "http://127.0.0.1:8765/settings"
        );
    }

    #[test]
    fn builds_the_expected_auth_header() {
        assert_eq!(auth_header(&session()), "Bearer tok");
    }
}
