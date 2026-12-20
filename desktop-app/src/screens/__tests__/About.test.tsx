import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { About } from "../About";
import type { VaaniApiClient } from "../../api/client";
import type { EngineStatus, TranscriptResult } from "../../api/types";

const SESSION = { token: "tok", host: "127.0.0.1", port: 8765 };

const STATUS: EngineStatus = {
  state: "idle",
  model: "small",
  llm_available: true,
  commands_available: false,
  last_error: null,
  mic: "default",
};

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    health: vi.fn().mockResolvedValue({ ok: true, version: "0.1.0" }),
    status: vi.fn().mockResolvedValue(STATUS),
    debugDescribe: vi.fn().mockReturnValue("VaaniApiClient(http://127.0.0.1:8765)"),
    transcribeFile: vi.fn(),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("About", () => {
  it("shows the backend version, status and session info", async () => {
    render(<About apiClient={makeClient()} session={SESSION} />);
    expect(await screen.findByText("0.1.0")).toBeInTheDocument();
    expect(screen.getByText("idle")).toBeInTheDocument();
    expect(screen.getByText("127.0.0.1:8765")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument(); // llm_available
    expect(screen.getByText("No")).toBeInTheDocument(); // commands_available
  });

  it("falls back to the hardcoded version if /health fails", async () => {
    const client = makeClient({ health: vi.fn().mockRejectedValue(new Error("down")) });
    render(<About apiClient={client} session={SESSION} />);
    await screen.findByText("idle");
    expect(screen.getByText("0.1.0")).toBeInTheDocument();
  });

  it("renders the log-folder button as disabled outside a Tauri runtime", () => {
    render(<About apiClient={makeClient()} session={SESSION} />);
    // jsdom (this test environment) has no `__TAURI_INTERNALS__` marker, so `isTauriRuntime()`
    // is false and the button stays disabled -- the real desktop app enables it and wires it to
    // the `open_log_folder` Tauri command (src-tauri/src/session.rs).
    expect(screen.getByRole("button", { name: /open log folder/i })).toBeDisabled();
    expect(screen.getByText("Only available in the desktop app")).toBeInTheDocument();
  });

  it("uploads a WAV file and shows the transcription result", async () => {
    const result: TranscriptResult = {
      raw_text: "um hello",
      final_text: "Hello.",
      language: "en",
      path: "llm",
      timings_ms: {},
      segments: 1,
      fallback_reason: null,
    };
    const client = makeClient({ transcribeFile: vi.fn().mockResolvedValue(result) });
    render(<About apiClient={client} session={SESSION} />);
    await screen.findByText("idle");

    const file = new File([new Uint8Array([0, 1, 2])], "clip.wav", { type: "audio/wav" });
    const input = screen.getByLabelText("WAV file");
    await userEvent.upload(input, file);

    expect(await screen.findByText(/Hello\./)).toBeInTheDocument();
    expect(client.transcribeFile).toHaveBeenCalledWith(file);
  });

  it("shows an error if transcription fails", async () => {
    const client = makeClient({ transcribeFile: vi.fn().mockRejectedValue(new Error("bad wav")) });
    render(<About apiClient={client} session={SESSION} />);
    await screen.findByText("idle");

    const file = new File([new Uint8Array([0, 1, 2])], "clip.wav", { type: "audio/wav" });
    await userEvent.upload(screen.getByLabelText("WAV file"), file);

    expect(await screen.findByRole("alert")).toHaveTextContent("bad wav");
  });
});
