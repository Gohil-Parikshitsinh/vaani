fn main() {
    // Autogenerates `allow-<command>`/`deny-<command>` permissions for this app's own
    // (non-plugin) commands, so `capabilities/*.json` can grant them by name -- see
    // `capabilities/default.json` and `capabilities/overlay.json`.
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "read_session_file",
            "open_log_folder",
            "sidecar_status",
            "get_autostart_enabled",
            "set_autostart_enabled",
        ]),
    ))
    .expect("failed to run tauri-build");
}
