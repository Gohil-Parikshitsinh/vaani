import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VaaniApiClient } from "../client";
import { ApiError } from "../errors";
import type { SessionInfo } from "../types";

const SESSION: SessionInfo = { token: "tok_123", host: "127.0.0.1", port: 8765 };

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("VaaniApiClient", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("builds the base URL from the session and sends the bearer token on authenticated calls", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ state: "idle", model: "small", llm_available: true, commands_available: true, last_error: null, mic: "default" }));

    const client = new VaaniApiClient(SESSION);
    const status = await client.status();

    expect(status.state).toBe("idle");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/status",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer tok_123" }),
      }),
    );
  });

  it("does not send a token for /health", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true, version: "0.1.0" }));

    const client = new VaaniApiClient(SESSION);
    await client.health();

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("never prints the token in debugDescribe()", () => {
    const client = new VaaniApiClient(SESSION);
    expect(client.debugDescribe()).not.toContain("tok_123");
  });

  it("sends PATCH /settings with a JSON body", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ settings: { hotkey: "ctrl+win" }, needs_restart: true }),
    );

    const client = new VaaniApiClient(SESSION);
    const result = await client.patchSettings({ whisper_model: "base" });

    expect(result.needs_restart).toBe(true);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("PATCH");
    expect(init.body).toBe(JSON.stringify({ whisper_model: "base" }));
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });

  it("encodes dictionary query params", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ terms: ["Vaani"] }));
    const client = new VaaniApiClient(SESSION);
    await client.getDictionary("hi");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/dictionary?language=hi",
      expect.anything(),
    );
  });

  it("parses the backend's fixed error shape into an ApiError", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ error: "not_found", detail: "no such term" }, 404),
    );

    const client = new VaaniApiClient(SESSION);
    await expect(client.removeDictionaryTerm("Nope")).rejects.toMatchObject({
      code: "not_found",
      status: 404,
      message: "no such term",
    });
  });

  it("wraps a network failure (fetch rejecting) as an ApiError with code 'network'", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const client = new VaaniApiClient(SESSION);

    await expect(client.status()).rejects.toBeInstanceOf(ApiError);
    await expect(client.status()).rejects.toMatchObject({ code: "network" });
  });

  it("sends transcribe-file as multipart form data with query params", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        raw_text: "hi",
        final_text: "Hi.",
        language: "en",
        path: "llm",
        timings_ms: {},
        segments: 1,
        fallback_reason: null,
      }),
    );

    const client = new VaaniApiClient(SESSION);
    const blob = new Blob([new Uint8Array([0, 1, 2])], { type: "audio/wav" });
    await client.transcribeFile(blob, { lang: "gu" });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:8765/transcribe-file?lang=gu");
    expect(init.body).toBeInstanceOf(FormData);
  });

  it("derives the WebSocket base URL from the same session", () => {
    const client = new VaaniApiClient(SESSION);
    expect(client.wsBaseUrl).toBe("ws://127.0.0.1:8765");
  });
});
