import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../App";
import * as sessionModule from "../api/session";
import type { SessionInfo } from "../api/types";

const SESSION: SessionInfo = { token: "tok_abc", host: "127.0.0.1", port: 8765 };

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

/** One fetch stub that answers every endpoint every screen might call, keyed by path. */
function installFetchStub() {
  // VaaniApiClient (src/api/client.ts) always calls `fetch` with a plain string URL, never a
  // `Request`/`URL` object, so a `string` param here is enough to match every real call site.
  const fetchMock = vi.fn((url: string) => {
    if (url.includes("/health")) return Promise.resolve(jsonResponse({ ok: true, version: "0.1.0" }));
    if (url.includes("/status")) {
      return Promise.resolve(
        jsonResponse({
          state: "idle",
          model: "small",
          llm_available: true,
          commands_available: true,
          last_error: null,
          mic: "default",
        }),
      );
    }
    if (url.includes("/settings")) {
      return Promise.resolve(
        jsonResponse({
          hotkey: "ctrl+win",
          hotkey_mode: "hold",
          command_hotkey: "right_alt",
          mic_device: null,
          beeps: true,
          language: null,
          llm_enabled: true,
          llm_model: "llama3.2:3b",
          llm_timeout_s: 1.5,
          llm_fewshot: 2,
          llm_min_words: 8,
          whisper_model: "small",
          commands_enabled: true,
          tone_profile_overrides: {},
          history_enabled: true,
        }),
      );
    }
    if (url.includes("/devices")) return Promise.resolve(jsonResponse({ devices: [] }));
    if (url.includes("/dictionary")) return Promise.resolve(jsonResponse({ terms: [] }));
    if (url.includes("/history")) return Promise.resolve(jsonResponse({ entries: [] }));
    return Promise.resolve(jsonResponse({}));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

// VaaniEventsClient opens a real WebSocket; stub it out for App-level smoke tests (Home's own
// WS behavior has dedicated coverage in screens/__tests__/Home.test.tsx).
vi.mock("../api/events", () => {
  class FakeEventsClient {
    connect = vi.fn();
    close = vi.fn();
  }
  return { VaaniEventsClient: FakeEventsClient };
});

describe("App", () => {
  beforeEach(() => {
    installFetchStub();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows a connecting state, then the Home screen once a session is discovered", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(SESSION);
    render(<App />);

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Idle"));
    expect(screen.getByRole("heading", { name: "Ready when you are" })).toBeInTheDocument();
  });

  it("renders a connect form when no session can be discovered", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(null);
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Connect to the backend" })).toBeInTheDocument();
  });

  it("asks for the new token when the saved one is rejected (backend restarted)", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(SESSION);
    const clear = vi.spyOn(sessionModule, "clearPastedSession").mockImplementation(() => {});
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(
          new Response(JSON.stringify({ error: "unauthorized", detail: "missing or invalid bearer token" }), {
            status: 401,
            headers: { "Content-Type": "application/json" },
          }),
        ),
      ),
    );
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Connect to the backend" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The saved token no longer works");
    expect(screen.getByLabelText("Port")).toHaveValue("8765");
    expect(screen.getByLabelText("Token")).toHaveValue("");
    expect(clear).toHaveBeenCalled();
  });

  it("keeps the session when the backend is merely unreachable", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(SESSION);
    const clear = vi.spyOn(sessionModule, "clearPastedSession").mockImplementation(() => {});
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    render(<App />);

    expect(await screen.findByRole("button", { name: "Home" })).toBeInTheDocument();
    expect(clear).not.toHaveBeenCalled();
  });

  it("navigates between screens via the sidebar", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(SESSION);
    render(<App />);
    await screen.findByRole("status");

    await userEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(await screen.findByRole("heading", { name: "Shortcuts" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Dictionary" }));
    expect(await screen.findByRole("heading", { name: "Dictionary" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "History" }));
    expect(await screen.findByRole("heading", { name: "History" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "About" }));
    expect(await screen.findByRole("heading", { name: "About Vaani" })).toBeInTheDocument();
  });

  it("marks the active nav button with aria-current", async () => {
    vi.spyOn(sessionModule, "discoverSession").mockResolvedValue(SESSION);
    render(<App />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Home" })).toHaveAttribute("aria-current", "page"));

    await userEvent.click(screen.getByRole("button", { name: "About" }));
    expect(screen.getByRole("button", { name: "About" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Home" })).not.toHaveAttribute("aria-current");
  });
});
