/**
 * Token + port discovery (docs/API.md section 1).
 *
 * Two runtime modes:
 *  - Tauri mode: the real app, once 6C adds a `read_session_file` Rust command that reads
 *    `%APPDATA%\Vaani\session.json`. `readSessionFileViaTauri` is the seam -- it already calls
 *    `invoke("read_session_file")` with the right shape, but there is no such command registered yet
 *    (that is 6C's job in `src-tauri/src/main.rs` + `tauri.conf.json`'s capabilities). Until then it
 *    rejects and callers fall back to browser mode.
 *  - Browser mode (`npm run dev` against a separately-running `python -m vaani serve`, no Tauri
 *    runtime present): read `token`/`host`/`port` from the page's URL query string, or from a value
 *    the user pasted into the app (persisted in `localStorage` for the rest of the session).
 */
import type { SessionInfo } from "./types";

const STORAGE_KEY = "vaani.pastedSession";
const DEFAULT_HOST = "127.0.0.1";

/** True when running inside a Tauri webview (works for both Tauri v2's internals marker and v1's). */
export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const w = window as unknown as Record<string, unknown>;
  return "__TAURI_INTERNALS__" in w || "__TAURI__" in w;
}

/**
 * TODO(6C): once `src-tauri` registers a `read_session_file` command (reading
 * `%APPDATA%\Vaani\session.json`, per docs/API.md section 1), this will resolve with the real
 * session info. Today, with no such command registered, `invoke` rejects and we treat that as "no
 * Tauri session available" rather than crashing the app.
 */
async function readSessionFileViaTauri(): Promise<SessionInfo | null> {
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const info = await invoke<SessionInfo>("read_session_file");
    return isSessionInfo(info) ? info : null;
  } catch {
    return null;
  }
}

function isSessionInfo(value: unknown): value is SessionInfo {
  if (value === null || typeof value !== "object") {
    return false;
  }
  const v = value as Record<string, unknown>;
  return typeof v.token === "string" && typeof v.host === "string" && typeof v.port === "number";
}

/** Reads `?token=...&host=...&port=...` from the current page URL (browser mode). */
export function sessionFromQueryParams(search: string): SessionInfo | null {
  const params = new URLSearchParams(search);
  const token = params.get("token");
  const portRaw = params.get("port");
  if (!token || !portRaw) {
    return null;
  }
  const port = Number(portRaw);
  if (!Number.isInteger(port) || port <= 0) {
    return null;
  }
  return { token, host: params.get("host") ?? DEFAULT_HOST, port };
}

/** Reads a previously-pasted session (see `savePastedSession`) back out of `localStorage`. */
export function readPastedSession(storage: Storage = window.localStorage): SessionInfo | null {
  const raw = storage.getItem(STORAGE_KEY);
  if (!raw) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    return isSessionInfo(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** Persists a session the user typed/pasted into the app's own "connect" UI (browser mode). */
export function savePastedSession(
  info: SessionInfo,
  storage: Storage = window.localStorage,
): void {
  storage.setItem(STORAGE_KEY, JSON.stringify(info));
}

export function clearPastedSession(storage: Storage = window.localStorage): void {
  storage.removeItem(STORAGE_KEY);
}

/**
 * Resolves the session info to connect with, trying Tauri mode first, then the URL query string,
 * then whatever the user previously pasted. Returns `null` if none of those have anything -- the
 * caller should then show a "paste your token" prompt.
 */
export async function discoverSession(
  location: Pick<Location, "search"> = window.location,
): Promise<SessionInfo | null> {
  if (isTauriRuntime()) {
    const fromTauri = await readSessionFileViaTauri();
    if (fromTauri) {
      return fromTauri;
    }
  }
  return sessionFromQueryParams(location.search) ?? readPastedSession();
}
