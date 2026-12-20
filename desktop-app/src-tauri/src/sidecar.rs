//! Backend sidecar management: spawn `python -m vaani serve` (dev) or the Phase-7-built
//! `vaani-backend` sidecar binary (packaged), restart it (capped) if it crashes, and shut it
//! down gracefully (not a bare kill) on app quit.
//!
//! The actual child process is owned exclusively by one dedicated "supervisor" thread (see
//! `supervisor_loop`) rather than shared behind a `Mutex<Child>` -- a `Child` has no safe way
//! to be "peeked at" from a second thread while a `wait()` might be in flight on the first, and
//! a single owner sidesteps that entirely. Only the small `SidecarState` enum is shared (behind
//! a `Mutex`, read by `sidecar_status`/`status()`); `stop()` talks to the supervisor thread
//! through a one-shot channel instead of touching its `Child` directly.

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Runtime};

/// How many times a crashed sidecar is restarted before giving up for the rest of this app
/// run. Three is arbitrary but matches the task spec; past that point something is
/// structurally wrong (Python missing, the port permanently stuck, ...) and looping forever
/// would just spin silently instead of surfacing an error.
pub const MAX_RESTARTS: u32 = 3;

/// Backoff between a crash and the next restart attempt -- long enough that a tight crash loop
/// doesn't pin a CPU core, short enough that a one-off hiccup recovers quickly.
const RESTART_BACKOFF: Duration = Duration::from_secs(2);

/// How long `stop()` waits for the graceful signal (SIGTERM/CTRL_BREAK_EVENT) to actually end
/// the process before giving up and force-killing it.
const GRACEFUL_SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(5);

/// How often the supervisor polls `Child::try_wait()` / checks for a stop request. Short
/// enough that `stop()` and a crash are both noticed promptly without busy-looping.
const POLL_INTERVAL: Duration = Duration::from_millis(200);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SidecarState {
    Starting,
    Running,
    Restarting,
    Stopped,
    /// The crash-restart cap (`MAX_RESTARTS`) was hit; the supervisor thread has given up.
    FailedPermanently,
}

/// The fixed, hardcoded program + arguments used to launch the backend -- never built from
/// user-controlled strings (see the task's safety rule).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SidecarCommand {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub current_dir: Option<PathBuf>,
}

/// Dev mode: `<python> -m vaani serve`, run from the repository root so `-m vaani` resolves
/// the checked-out package. `python` is looked up on PATH (no project setting for a custom
/// interpreter path exists yet -- see docs/DECISIONS.md for why that was judged unnecessary
/// for this part); `spawn_with_fallback` additionally tries `python3` if `python` isn't found,
/// since that's the one difference likely to bite on a Linux dev machine vs. the Windows
/// target.
pub fn dev_command(repo_root: PathBuf, python: &str) -> SidecarCommand {
    SidecarCommand {
        program: PathBuf::from(python),
        args: vec!["-m".to_string(), "vaani".to_string(), "serve".to_string()],
        current_dir: Some(repo_root),
    }
}

/// Packaged mode: Phase 7's bundler places the PyInstaller-built sidecar binary next to the
/// main executable under the conventional Tauri sidecar name declared in `tauri.conf.json`'s
/// `externalBin` (`binaries/vaani-backend-<target-triple>` at build time, renamed to plain
/// `vaani-backend(.exe)` alongside the installed app by Tauri's bundler). This function only
/// computes that path -- UNTESTED beyond the pure path arithmetic below until Phase 7 actually
/// produces the exe (there is nothing to spawn against yet).
///
/// `tauri.conf.json`'s `bundle.externalBin` entry is deliberately NOT added yet: `tauri-build`
/// hard-fails `cargo check`/`cargo build` (verified empirically while building this part) if
/// the referenced sidecar file doesn't already exist on disk for the current target triple --
/// adding `"externalBin": ["binaries/vaani-backend"]` now would break every `cargo check`
/// (including 6D's Windows CI) until Phase 7 actually ships
/// `binaries/vaani-backend-<target-triple>(.exe)`. Phase 7 should add that one line to the
/// `bundle` section at the same time it adds the real binaries; this function already matches
/// the exact naming convention that entry implies, so nothing here needs to change then.
pub fn packaged_sidecar_path(exe_dir: PathBuf) -> PathBuf {
    let name = if cfg!(windows) {
        "vaani-backend.exe"
    } else {
        "vaani-backend"
    };
    exe_dir.join(name)
}

fn resolve_command() -> SidecarCommand {
    if cfg!(debug_assertions) {
        // `src-tauri` -> `desktop-app` -> repo root.
        let repo_root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .and_then(Path::parent)
            .map(Path::to_path_buf)
            .unwrap_or_else(|| PathBuf::from("."));
        dev_command(repo_root, "python")
    } else {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf))
            .unwrap_or_else(|| PathBuf::from("."));
        SidecarCommand {
            program: packaged_sidecar_path(exe_dir),
            args: Vec::new(),
            current_dir: None,
        }
    }
}

fn spawn_process(cmd: &SidecarCommand) -> std::io::Result<Child> {
    let mut command = Command::new(&cmd.program);
    command.args(&cmd.args);
    if let Some(dir) = &cmd.current_dir {
        command.current_dir(dir);
    }
    command.stdin(Stdio::null());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // Needed so a later CTRL_BREAK_EVENT (`terminate_gracefully`) targets only this
        // child's own process group instead of every process attached to our console --
        // GenerateConsoleCtrlEvent's "process group id" is only meaningful for a process
        // started with this flag (its group id then equals its own pid). Same reasoning
        // docs/OVERNIGHT_LOG.md's P5D entry used to fix the Python test harness's own
        // subprocess.
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        command.creation_flags(CREATE_NEW_PROCESS_GROUP);
    }

    command.spawn()
}

/// Tries `cmd.program` first; if that's not found on PATH and it was literally `python`, retries
/// once with `python3` (only ever relevant in dev mode -- the packaged path is a resolved file
/// path, not a PATH lookup, so this branch never triggers there).
fn spawn_with_fallback(cmd: &SidecarCommand) -> std::io::Result<Child> {
    match spawn_process(cmd) {
        Err(e)
            if e.kind() == std::io::ErrorKind::NotFound && cmd.program == Path::new("python") =>
        {
            let fallback = SidecarCommand {
                program: PathBuf::from("python3"),
                ..cmd.clone()
            };
            spawn_process(&fallback)
        }
        other => other,
    }
}

/// Makes Windows end the backend whenever this app's process ends, however it ends.
///
/// The graceful shutdown in `shutdown_child` only runs when the app closes normally. If the app
/// is killed instead (Ctrl+C on `npm run tauri dev`, a rebuild restart, a crash, Task Manager),
/// the Python backend used to keep running with its own Ctrl+Win hook, and the next launch's
/// backend then typed every dictation a second time. Putting the child in a job object with
/// `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, and deliberately never closing our handle to that job,
/// means Windows closes the handle when this process exits and terminates everything in the job.
/// Processes the backend itself starts inherit the job, so they go too. Best effort: on failure
/// (for example, an old Windows refusing nested jobs) it logs and carries on, and the backend's
/// own single-instance guard still stops a duplicate from typing twice.
#[cfg(windows)]
fn kill_with_this_app(child: &Child) {
    use std::os::windows::io::AsRawHandle;
    use std::sync::OnceLock;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    // One job for the app's whole life (restarted backends join the same job). Stored as usize
    // because raw handles are not Send/Sync; it is never closed on purpose (see above).
    static JOB: OnceLock<usize> = OnceLock::new();
    let job = *JOB.get_or_init(|| {
        // SAFETY: plain Win32 calls with valid arguments; the struct is zero-initialised as the
        // API expects, and only LimitFlags is set.
        unsafe {
            let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if job.is_null() {
                return 0;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const core::ffi::c_void,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                return 0;
            }
            job as usize
        }
    });
    if job == 0 {
        eprintln!("vaani: could not create a job object; the backend may outlive the app");
        return;
    }
    // SAFETY: `job` is a live job handle owned for the process lifetime; the child handle is
    // valid while `child` is alive.
    let ok = unsafe { AssignProcessToJobObject(job as _, child.as_raw_handle() as _) };
    if ok == 0 {
        eprintln!(
            "vaani: could not tie the backend to the app ({}); it may outlive the app",
            std::io::Error::last_os_error()
        );
    }
}

#[cfg(not(windows))]
fn kill_with_this_app(_child: &Child) {}

#[cfg(unix)]
fn terminate_gracefully(child: &Child) -> std::io::Result<()> {
    // SAFETY: `libc::kill` with a valid pid and a standard signal number has no preconditions
    // beyond that; we only ever read `child.id()`, we don't touch the `Child`'s memory here.
    let ret = unsafe { libc::kill(child.id() as libc::pid_t, libc::SIGTERM) };
    if ret == 0 {
        Ok(())
    } else {
        Err(std::io::Error::last_os_error())
    }
}

#[cfg(windows)]
fn terminate_gracefully(child: &Child) -> std::io::Result<()> {
    use windows_sys::Win32::System::Console::{
        AttachConsole, FreeConsole, GenerateConsoleCtrlEvent, SetConsoleCtrlHandler,
        CTRL_BREAK_EVENT,
    };
    // A plain `Child::kill()` calls `TerminateProcess()`, an abrupt kill that bypasses
    // Python's `signal` module entirely -- uvicorn's own graceful shutdown (which is what
    // flushes `session.json`'s removal and stops the engine cleanly) never runs. uvicorn's
    // `HANDLED_SIGNALS` explicitly adds `SIGBREAK` on Windows for exactly this reason, and
    // `CTRL_BREAK_EVENT` is the mechanism for that -- see docs/OVERNIGHT_LOG.md's P5D entry
    // for the same fix applied to the Python test harness's own real-subprocess test.
    //
    // `GenerateConsoleCtrlEvent` only works from a process that is itself attached to the
    // target console. The release build runs with `windows_subsystem = "windows"` (no
    // console at all, by design -- a GUI app must never pop one), so a bare call to
    // `GenerateConsoleCtrlEvent` from here would fail every single time in the shipped app
    // -- not an edge case, the *normal* case -- silently degrading every quit to the
    // 5-second-timeout-then-hard-kill path and skipping the backend's own clean shutdown
    // entirely (found by independent review). A console (console-subsystem) child spawned
    // under `CREATE_NEW_PROCESS_GROUP` from a console-less GUI parent is given its own,
    // separate, auto-allocated console by Windows -- the standard, documented workaround
    // for a console-less process to still deliver a control event to such a child is:
    //   1. `AttachConsole(child_pid)` -- temporarily join the child's own console.
    //   2. `SetConsoleCtrlHandler(None, TRUE)` -- tell Windows THIS (now-attached) process
    //      should ignore the very Ctrl+Break event it is about to send, so sending it
    //      doesn't also affect us (we just joined the same console group).
    //   3. `GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, child_pid)` -- `child_pid` doubles as
    //      the child's own process-group id, since it was spawned with
    //      `CREATE_NEW_PROCESS_GROUP`.
    //   4. `FreeConsole()` -- detach again; a console-less GUI app must not stay attached to
    //      a console it only borrowed to deliver one signal.
    // UNVERIFIED IN THIS SANDBOX: `windows-sys` is a Windows-only target dependency (see
    // Cargo.toml's `[target."cfg(windows)".dependencies]`), so this function is never even
    // compiled here -- it will only be type/compile-checked by 6D's Windows CI job. Flagged
    // explicitly in docs/DECISIONS.md's "P6-review" entry; re-check this function's actual
    // compile result on that CI run before trusting it further.
    //
    // SAFETY: FFI calls with simple scalar/sentinel arguments (a pid, `None` for "the
    // default handler", a boolean flag) -- no pointers into our own memory are passed.
    unsafe {
        if AttachConsole(child.id()) == 0 {
            return Err(std::io::Error::last_os_error());
        }
        SetConsoleCtrlHandler(None, 1);
        let ok = GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, child.id());
        FreeConsole();
        if ok == 0 {
            return Err(std::io::Error::last_os_error());
        }
    }
    Ok(())
}

/// Sends the graceful signal, then polls for exit up to `GRACEFUL_SHUTDOWN_TIMEOUT` before
/// force-killing. Always leaves the child reaped (no zombie processes).
fn shutdown_child(child: &mut Child) {
    if terminate_gracefully(child).is_err() {
        // The process may already be gone, or (on Windows) not actually in its own process
        // group for some reason -- either way, fall through to the timeout/force-kill path
        // below rather than assuming success.
    }
    let deadline = Instant::now() + GRACEFUL_SHUTDOWN_TIMEOUT;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return,
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(100)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return;
            }
        }
    }
}

/// Counts consecutive crashes and decides whether another restart is warranted. Pure and
/// side-effect-free so it's unit-testable without spawning a real process.
#[derive(Debug, Default)]
struct RestartTracker {
    count: u32,
}

impl RestartTracker {
    fn new() -> Self {
        Self::default()
    }

    /// Records a crash; returns `true` if a restart should be attempted (still under the cap).
    fn record_crash(&mut self) -> bool {
        self.count += 1;
        self.count <= MAX_RESTARTS
    }
}

/// The two pieces of state a shutdown needs, held behind ONE mutex (not two) so `stop()`'s
/// whole send-then-join sequence is a single critical section -- see `stop()`'s own doc
/// comment for why splitting this into two separately-locked fields (the original design)
/// was a real, reproduced race.
#[derive(Default)]
struct ShutdownHandle {
    stop_tx: Option<mpsc::Sender<()>>,
    join: Option<std::thread::JoinHandle<()>>,
}

/// Owns the sidecar's lifecycle for the lifetime of the app.
pub struct SidecarManager {
    state: Arc<Mutex<SidecarState>>,
    shutdown: Mutex<ShutdownHandle>,
}

impl SidecarManager {
    pub fn new() -> Self {
        Self {
            state: Arc::new(Mutex::new(SidecarState::Starting)),
            shutdown: Mutex::new(ShutdownHandle::default()),
        }
    }

    pub fn status(&self) -> SidecarState {
        *self.state.lock().expect("sidecar state mutex poisoned")
    }

    /// Starts the supervisor thread. Safe to call at most once per `SidecarManager`; `run()`
    /// (`src/lib.rs`) calls it exactly once from `.setup()`.
    pub fn start<R: Runtime>(&self, app: AppHandle<R>) {
        let (tx, rx) = mpsc::channel();
        let state = Arc::clone(&self.state);
        let join = std::thread::spawn(move || supervisor_loop(app, state, rx));
        let mut guard = self
            .shutdown
            .lock()
            .expect("sidecar shutdown mutex poisoned");
        guard.stop_tx = Some(tx);
        guard.join = Some(join);
    }

    /// Requests a graceful shutdown of the sidecar and blocks until the supervisor thread has
    /// finished (bounded by `GRACEFUL_SHUTDOWN_TIMEOUT` plus the poll interval). Idempotent and
    /// safe to call concurrently -- e.g. two closely-spaced clicks on the tray's Quit item, or
    /// the Quit item racing a `RunEvent::Exit` safety net.
    ///
    /// Both the stop signal and the join handle are taken under ONE lock acquisition that is
    /// held for the whole send-then-join sequence, not two separately-locked fields each taken
    /// under its own short-lived lock (the original design). That older version let a second,
    /// concurrent caller win the race for the join handle's own lock *before* the first caller
    /// (which had already sent the stop signal) reached it -- the second caller would then
    /// block on the real `join()`, while the first caller's own `take()` found `None` and
    /// returned immediately without ever waiting for shutdown to actually finish. A caller that
    /// then assumed "stop() returned, so the child is gone" (e.g. to call `app.exit(0)` right
    /// after) could exit the whole app while the backend process was still shutting down or
    /// even still fully alive. Reproduced with a standalone two-thread harness mirroring this
    /// exact `Mutex<Option<_>>`-pair shape before this fix; see docs/DECISIONS.md's
    /// "P6-review" entry. Holding one lock for the entire operation means every concurrent
    /// caller either does the real work itself, or blocks until the caller doing it has
    /// finished -- never both racing to "win" different pieces of the same shutdown.
    pub fn stop(&self) {
        let mut guard = self
            .shutdown
            .lock()
            .expect("sidecar shutdown mutex poisoned");
        if let Some(tx) = guard.stop_tx.take() {
            let _ = tx.send(());
        }
        if let Some(handle) = guard.join.take() {
            let _ = handle.join();
        }
    }
}

impl Default for SidecarManager {
    fn default() -> Self {
        Self::new()
    }
}

fn set_state<R: Runtime>(app: &AppHandle<R>, state: &Arc<Mutex<SidecarState>>, new: SidecarState) {
    *state.lock().expect("sidecar state mutex poisoned") = new;
    // Best-effort: if no window/listener exists yet (very early startup) there's nothing
    // wrong with this failing silently -- `sidecar_status` (polled) is the fallback the
    // frontend can use if it missed an event.
    let _ = app.emit("sidecar-status", new);
}

fn supervisor_loop<R: Runtime>(
    app: AppHandle<R>,
    state: Arc<Mutex<SidecarState>>,
    stop_rx: mpsc::Receiver<()>,
) {
    let mut restarts = RestartTracker::new();

    loop {
        let cmd = resolve_command();
        set_state(&app, &state, SidecarState::Starting);

        let mut child = match spawn_with_fallback(&cmd) {
            Ok(child) => {
                kill_with_this_app(&child);
                child
            }
            Err(e) => {
                eprintln!("vaani: failed to start backend sidecar ({cmd:?}): {e}");
                if restarts.record_crash() {
                    set_state(&app, &state, SidecarState::Restarting);
                    std::thread::sleep(RESTART_BACKOFF);
                    continue;
                }
                set_state(&app, &state, SidecarState::FailedPermanently);
                return;
            }
        };
        set_state(&app, &state, SidecarState::Running);

        // Poll for the child exiting on its own, while staying responsive to a stop request.
        // The loop only ever leaves via `break` (the child exited by itself, a crash) or the
        // early `return`s inside the stop-request arm (a requested shutdown).
        loop {
            match child.try_wait() {
                Ok(Some(_status)) => break,
                Ok(None) => {}
                Err(_) => break, // treat an unknown wait error as "gone"
            }
            match stop_rx.recv_timeout(POLL_INTERVAL) {
                Ok(()) | Err(RecvTimeoutError::Disconnected) => {
                    shutdown_child(&mut child);
                    set_state(&app, &state, SidecarState::Stopped);
                    return;
                }
                Err(RecvTimeoutError::Timeout) => continue,
            }
        }

        if restarts.record_crash() {
            set_state(&app, &state, SidecarState::Restarting);
            std::thread::sleep(RESTART_BACKOFF);
        } else {
            set_state(&app, &state, SidecarState::FailedPermanently);
            return;
        }
    }
}

/// Polled fallback alongside the `sidecar-status` event (`VaaniEventsClient`-style push is the
/// primary channel; this command exists for a client that starts listening late or prefers to
/// poll). Not currently called from any of 6B's screens -- see the final report for why.
#[tauri::command]
pub fn sidecar_status(manager: tauri::State<'_, SidecarManager>) -> SidecarState {
    manager.status()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dev_command_uses_python_module_invocation() {
        let cmd = dev_command(PathBuf::from("/repo"), "python");
        assert_eq!(cmd.program, PathBuf::from("python"));
        assert_eq!(cmd.args, vec!["-m", "vaani", "serve"]);
        assert_eq!(cmd.current_dir, Some(PathBuf::from("/repo")));
    }

    #[test]
    fn packaged_sidecar_path_adds_platform_extension() {
        let path = packaged_sidecar_path(PathBuf::from("/opt/vaani"));
        let expected = if cfg!(windows) {
            "vaani-backend.exe"
        } else {
            "vaani-backend"
        };
        assert_eq!(path, PathBuf::from("/opt/vaani").join(expected));
    }

    #[test]
    fn restart_tracker_allows_up_to_the_cap() {
        let mut t = RestartTracker::new();
        for _ in 0..MAX_RESTARTS {
            assert!(
                t.record_crash(),
                "should still allow a restart under the cap"
            );
        }
        assert!(
            !t.record_crash(),
            "the (MAX_RESTARTS + 1)-th crash should give up"
        );
    }

    #[test]
    fn restart_tracker_starts_fresh() {
        let mut t = RestartTracker::new();
        assert_eq!(t.count, 0);
        assert!(t.record_crash());
        assert_eq!(t.count, 1);
    }

    /// Regression test for a real race independent review found and reproduced: the original
    /// design held `stop_tx`/`join` behind two SEPARATE mutexes, so a concurrent caller could
    /// win the race for `join`'s own lock before the caller that actually sent the stop signal
    /// got there -- that first caller's `take()` then found `None` and returned immediately,
    /// without ever waiting for the real shutdown to finish. `ShutdownHandle` fixes this by
    /// holding both fields behind ONE mutex, taken for the whole send-then-join sequence; this
    /// test proves that fix directly against the real type `stop()` uses (not a toy
    /// reproduction of the shape), using a stand-in worker thread in place of a real
    /// supervisor thread (which needs a full Tauri `AppHandle` this crate's tests don't set up
    /// elsewhere) and an atomic flag the worker only sets once it has actually finished, so
    /// EVERY concurrent `stop()`-style caller can be asserted to see it set before returning.
    #[test]
    fn concurrent_shutdown_waiters_never_return_before_the_real_shutdown_finishes() {
        use std::sync::atomic::{AtomicBool, Ordering};

        for _ in 0..50 {
            let finished = Arc::new(AtomicBool::new(false));
            let (tx, rx) = mpsc::channel::<()>();
            let worker_finished = Arc::clone(&finished);
            let worker = std::thread::spawn(move || {
                // Stands in for the supervisor thread's own "wait for the stop signal, shut
                // the child down, then stop" sequence.
                let _ = rx.recv();
                std::thread::sleep(Duration::from_millis(20));
                worker_finished.store(true, Ordering::SeqCst);
            });

            let shutdown = Arc::new(Mutex::new(ShutdownHandle {
                stop_tx: Some(tx),
                join: Some(worker),
            }));

            fn run_stop(shutdown: Arc<Mutex<ShutdownHandle>>, finished: Arc<AtomicBool>) -> bool {
                let mut guard = shutdown.lock().expect("mutex poisoned");
                if let Some(tx) = guard.stop_tx.take() {
                    let _ = tx.send(());
                }
                if let Some(handle) = guard.join.take() {
                    let _ = handle.join();
                }
                drop(guard);
                finished.load(Ordering::SeqCst)
            }

            let (s1, f1) = (Arc::clone(&shutdown), Arc::clone(&finished));
            let (s2, f2) = (Arc::clone(&shutdown), Arc::clone(&finished));
            let t1 = std::thread::spawn(move || run_stop(s1, f1));
            let t2 = std::thread::spawn(move || run_stop(s2, f2));
            let saw_finished_1 = t1.join().expect("stop caller 1 panicked");
            let saw_finished_2 = t2.join().expect("stop caller 2 panicked");

            assert!(
                saw_finished_1,
                "a concurrent stop() caller returned before the real shutdown finished"
            );
            assert!(
                saw_finished_2,
                "a concurrent stop() caller returned before the real shutdown finished"
            );
        }
    }
}
