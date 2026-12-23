/**
 * Finds a working backend session on app start.
 *
 * In the real (Tauri) app, the app itself launches `python -m vaani serve` as a sidecar, and that
 * backend needs a few seconds to start and write `session.json`. A `session.json` left over from an
 * earlier run may also still be on disk, pointing at a dead port or carrying an old token. So in
 * Tauri mode we keep retrying until the backend answers `/status`, for up to `waitMs`.
 *
 * In browser mode nothing starts the backend for us, so there is one attempt: a token rejected
 * with 401 is cleared (the backend makes a new token on every launch) and reported as `stale`;
 * any other failure keeps the session so the screens can show their own "not running" state.
 */
import { VaaniApiClient } from "./client";
import { ApiError } from "./errors";
import { clearPastedSession, discoverSession, isTauriRuntime } from "./session";
import type { SessionInfo } from "./types";

export interface ConnectResult {
  session: SessionInfo | null;
  /** A session that was found but rejected (old token), so the form can prefill host/port. */
  stale: SessionInfo | null;
  /** True when, in the Tauri app, the backend never answered within `waitMs`. */
  timedOut: boolean;
}

export interface ConnectOptions {
  tauri?: boolean;
  waitMs?: number;
  intervalMs?: number;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
  isCancelled?: () => boolean;
  /** Per-attempt limit for the /status check, so a backend that accepts the connection but
   * never answers can't leave the window on "Starting Vaani..." forever. */
  attemptTimeoutMs?: number;
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

class AttemptTimeout extends Error {}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new AttemptTimeout(`no answer within ${ms} ms`)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err: unknown) => {
        clearTimeout(timer);
        reject(err instanceof Error ? err : new Error(String(err)));
      },
    );
  });
}

export async function connectToBackend(options: ConnectOptions = {}): Promise<ConnectResult> {
  const tauri = options.tauri ?? isTauriRuntime();
  const waitMs = options.waitMs ?? 60_000;
  const intervalMs = options.intervalMs ?? 500;
  const sleep = options.sleep ?? defaultSleep;
  const now = options.now ?? (() => Date.now());
  const isCancelled = options.isCancelled ?? (() => false);
  const attemptTimeoutMs = options.attemptTimeoutMs ?? 3000;
  const deadline = now() + waitMs;
  let stale: SessionInfo | null = null;

  for (;;) {
    const found = await discoverSession();
    if (found) {
      try {
        await withTimeout(new VaaniApiClient(found).status(), attemptTimeoutMs);
        return { session: found, stale: null, timedOut: false };
      } catch (err) {
        const unauthorized = err instanceof ApiError && err.status === 401;
        if (!tauri) {
          if (unauthorized) {
            clearPastedSession();
            return { session: null, stale: found, timedOut: false };
          }
          return { session: found, stale: null, timedOut: false };
        }
        if (unauthorized) stale = found;
      }
    } else if (!tauri) {
      return { session: null, stale: null, timedOut: false };
    }
    if (isCancelled() || now() >= deadline) {
      return { session: null, stale, timedOut: true };
    }
    await sleep(intervalMs);
  }
}
