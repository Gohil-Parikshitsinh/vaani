use std::path::PathBuf;

/// `tauri-build` refuses to run unless the file `tauri.conf.json`'s `bundle.externalBin` names
/// (`binaries/vaani-backend-<target-triple>[.exe]`) exists, even for a debug build. A debug
/// build never uses it: `sidecar.rs`'s `resolve_command()` spawns `python -m vaani serve` in dev
/// mode. So for a debug build only, write a small placeholder if the real file is missing, so
/// `npm run tauri dev` works on a fresh Windows checkout without running the PyInstaller
/// packaging first. A release build still fails loudly if the real sidecar is missing, so an
/// installer can never ship with the placeholder. The placeholder is gitignored
/// (`desktop-app/.gitignore`) and is never executed.
fn ensure_dev_sidecar_placeholder() {
    if std::env::var("PROFILE").as_deref() != Ok("debug") {
        return;
    }
    let (Ok(manifest_dir), Ok(target)) =
        (std::env::var("CARGO_MANIFEST_DIR"), std::env::var("TARGET"))
    else {
        return;
    };
    let ext = if target.contains("windows") {
        ".exe"
    } else {
        ""
    };
    let binaries = PathBuf::from(manifest_dir).join("binaries");
    let sidecar = binaries.join(format!("vaani-backend-{target}{ext}"));
    let internal = binaries.join("vaani-backend").join("_internal");
    if !internal.exists() {
        let _ = std::fs::create_dir_all(&internal);
    }
    if !sidecar.exists() {
        let _ = std::fs::write(
            &sidecar,
            "vaani-backend placeholder for debug builds only (written by build.rs); \
             not a real program. Run packaging\\build_all.ps1 for a real build.\n",
        );
    }
}

fn main() {
    ensure_dev_sidecar_placeholder();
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
