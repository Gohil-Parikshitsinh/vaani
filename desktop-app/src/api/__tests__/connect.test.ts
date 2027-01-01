import { afterEach, describe, expect, it, vi } from "vitest";
import { connectToBackend } from "../connect";
import * as sessionModule from "../session";
import type { SessionInfo } from "../types";

const OLD: SessionInfo = { token: "old", host: "127.0.0.1", port: 8765 };
const NEW: SessionInfo = { token: "new", host: "127.0.0.1", port: 8766 };

function statusOk(): Response {
  return new Response(JSON.stringify({ state: "idle" }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function unauthorized(): Response {
  return new Response(JSON.stringify({ error: "unauthorized", detail: "missing or invalid bearer token" }), {
    status: 401,
    headers: { "Content-Type": "application/json" },
  });
}

/** A fake clock: sleep() advances it, so the loop's deadline works without real waiting. */
function fakeClock() {
  let t = 0;
  return { now: () => t, sleep: vi.fn((ms: number) => { t += ms; return Promise.resolve(); }) };
}

describe("connectToBackend (Tauri app)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("waits for the backend it just launched to write session.json", async () => {
    vi.spyOn(sessionModule, "discoverSession")
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(null)
      .mockResolvedValue(NEW);
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(statusOk())));
    const clock = fakeClock();

    const result = await connectToBackend({ tauri: true, ...clock });

    expect(result).toEqual({ session: NEW, stale: null, timedOut: false });
    expect(clock.sleep).toHaveBeenCalledTimes(2);
  });

  it("skips a leftover session.json (dead port, then old token) until the new one works", async () => {
    vi.spyOn(sessionModule, "discoverSession")
      .mockResolvedValueOnce(OLD)
      .mockResolvedValueOnce(OLD)
      .mockResolvedValue(NEW);
    vi.stubGlobal(
      "fetch",
      vi.fn()
        .mockRejectedValueOnce(new TypeError("Failed to fetch"))
        .mockResolvedValueOnce(unauthorized())
        .mockResolvedValue(statusOk()),
    );
    const clear = vi.spyOn(sessionModule, "clearPastedSession").mockImplementation(() => {});

    const result = await connectToBackend({ tauri: true, ...fakeClock() });

    expect(result.session).toEqual(NEW);
    expect(clear).not.toHaveBeenCalled();
  });

  it("retries when the backend accepts the connection but never answers", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(NEW);
    vi.stubGlobal(
      "fetch",
      vi.fn()
        .mockImplementationOnce(() => new Promise<Response>(() => {}))
        .mockResolvedValue(statusOk()),
    );

    const result = await connectToBackend({ tauri: true, attemptTimeoutMs: 20, ...fakeClock() });

    expect(result).toEqual({ session: NEW, stale: null, timedOut: false });
  });

  it("gives up after waitMs and reports a timeout", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(null);
    const clock = fakeClock();

    const result = await connectToBackend({ tauri: true, waitMs: 2000, intervalMs: 500, ...clock });

    expect(result).toEqual({ session: null, stale: null, timedOut: true });
    expect(clock.sleep).toHaveBeenCalledTimes(4);
  });
});

describe("connectToBackend (browser mode)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("does not wait when nothing was pasted", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(null);
    const clock = fakeClock();

    const result = await connectToBackend({ tauri: false, ...clock });

    expect(result).toEqual({ session: null, stale: null, timedOut: false });
    expect(clock.sleep).not.toHaveBeenCalled();
  });
});
