import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearPastedSession,
  discoverSession,
  isTauriRuntime,
  readPastedSession,
  savePastedSession,
  sessionFromQueryParams,
} from "../session";

describe("sessionFromQueryParams", () => {
  it("parses token/host/port from the query string", () => {
    expect(sessionFromQueryParams("?token=abc&host=127.0.0.1&port=8765")).toEqual({
      token: "abc",
      host: "127.0.0.1",
      port: 8765,
    });
  });

  it("defaults host to 127.0.0.1 when omitted", () => {
    expect(sessionFromQueryParams("?token=abc&port=8765")).toEqual({
      token: "abc",
      host: "127.0.0.1",
      port: 8765,
    });
  });

  it("returns null when token or port is missing or port is not a valid integer", () => {
    expect(sessionFromQueryParams("?host=127.0.0.1&port=8765")).toBeNull();
    expect(sessionFromQueryParams("?token=abc")).toBeNull();
    expect(sessionFromQueryParams("?token=abc&port=notanumber")).toBeNull();
    expect(sessionFromQueryParams("")).toBeNull();
  });
});

describe("pasted session storage", () => {
  function fakeStorage(): Storage {
    const map = new Map<string, string>();
    return {
      getItem: (k) => map.get(k) ?? null,
      setItem: (k, v) => void map.set(k, v),
      removeItem: (k) => void map.delete(k),
      clear: () => map.clear(),
      key: () => null,
      get length() {
        return map.size;
      },
    };
  }

  it("round-trips a saved session", () => {
    const storage = fakeStorage();
    savePastedSession({ token: "t", host: "127.0.0.1", port: 9000 }, storage);
    expect(readPastedSession(storage)).toEqual({ token: "t", host: "127.0.0.1", port: 9000 });
  });

  it("returns null when nothing was saved or the value is corrupt", () => {
    const storage = fakeStorage();
    expect(readPastedSession(storage)).toBeNull();
    storage.setItem("vaani.pastedSession", "{not json");
    expect(readPastedSession(storage)).toBeNull();
    storage.setItem("vaani.pastedSession", JSON.stringify({ token: "t" })); // missing fields
    expect(readPastedSession(storage)).toBeNull();
  });

  it("clearPastedSession removes it", () => {
    const storage = fakeStorage();
    savePastedSession({ token: "t", host: "127.0.0.1", port: 9000 }, storage);
    clearPastedSession(storage);
    expect(readPastedSession(storage)).toBeNull();
  });
});

describe("isTauriRuntime", () => {
  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    delete (window as unknown as Record<string, unknown>).__TAURI__;
  });

  it("is false in a plain browser window", () => {
    expect(isTauriRuntime()).toBe(false);
  });

  it("is true once Tauri's internals marker is present", () => {
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    expect(isTauriRuntime()).toBe(true);
  });
});

describe("discoverSession", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
  });

  it("prefers the URL query string over a pasted session in browser mode", async () => {
    savePastedSession({ token: "stale", host: "127.0.0.1", port: 1 });
    const result = await discoverSession({ search: "?token=fresh&port=8765" });
    expect(result).toEqual({ token: "fresh", host: "127.0.0.1", port: 8765 });
  });

  it("falls back to a pasted session when the URL has nothing", async () => {
    savePastedSession({ token: "pasted", host: "127.0.0.1", port: 8765 });
    const result = await discoverSession({ search: "" });
    expect(result).toEqual({ token: "pasted", host: "127.0.0.1", port: 8765 });
  });

  it("returns null when neither source has anything", async () => {
    const result = await discoverSession({ search: "" });
    expect(result).toBeNull();
  });

  it("in Tauri mode, falls back to browser-mode sources when the Tauri command isn't registered yet", async () => {
    // TODO(6C): once `read_session_file` is a real registered Tauri command, this invoke call
    // should resolve instead of rejecting -- this test documents today's fallback behavior.
    vi.doMock("@tauri-apps/api/core", () => ({
      invoke: vi.fn().mockRejectedValue(new Error("command read_session_file not found")),
    }));
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};

    const result = await discoverSession({ search: "?token=fresh&port=8765" });
    expect(result).toEqual({ token: "fresh", host: "127.0.0.1", port: 8765 });

    vi.doUnmock("@tauri-apps/api/core");
  });
});
