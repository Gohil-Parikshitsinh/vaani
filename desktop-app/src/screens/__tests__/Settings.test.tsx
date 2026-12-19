import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Settings } from "../Settings";
import { ApiError } from "../../api/errors";
import type { VaaniApiClient } from "../../api/client";
import type { Settings as SettingsType } from "../../api/types";

const SETTINGS: SettingsType = {
  hotkey: "ctrl+win",
  hotkey_mode: "hold",
  command_hotkey: "right_alt",
  mic_device: null,
  beeps: true,
  language: null,
  llm_enabled: true,
  llm_model: "llama3.2:3b",
  llm_timeout_s: 1.5,
  whisper_model: "small",
  commands_enabled: true,
  tone_profile_overrides: { "slack.exe": "casual" },
  history_enabled: true,
};

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    getSettings: vi.fn().mockResolvedValue(SETTINGS),
    devices: vi.fn().mockResolvedValue({
      devices: [{ index: 0, name: "Microphone Array", default: true }],
    }),
    patchSettings: vi.fn().mockResolvedValue({ settings: SETTINGS, needs_restart: false }),
    restartEngine: vi.fn().mockResolvedValue({}),
    transcribeFile: vi.fn().mockResolvedValue({
      raw_text: "",
      final_text: "",
      language: "en",
      path: "none",
      timings_ms: { stt_ms: 42 },
      segments: 0,
      fallback_reason: null,
    }),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("Settings", () => {
  beforeEach(() => {
    vi.stubGlobal("performance", { now: vi.fn().mockReturnValueOnce(0).mockReturnValueOnce(120) });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("loads and displays current settings", async () => {
    render(<Settings apiClient={makeClient()} />);
    expect(await screen.findByDisplayValue("ctrl+win")).toBeInTheDocument();
    expect(screen.getByDisplayValue("right_alt")).toBeInTheDocument();
    expect(screen.getByText("Microphone Array (default)")).toBeInTheDocument();
  });

  it("patches the hotkey on blur and shows a validation error from the backend", async () => {
    const client = makeClient({
      patchSettings: vi.fn().mockRejectedValue(new ApiError("bad_request", "hotkey must not be empty")),
    });
    render(<Settings apiClient={client} />);

    const input = await screen.findByLabelText("Dictate hotkey");
    await userEvent.clear(input);
    await userEvent.tab();

    expect(await screen.findByRole("alert")).toHaveTextContent("hotkey must not be empty");
  });

  it("shows a restart banner when a patch response says needs_restart", async () => {
    const client = makeClient({
      patchSettings: vi.fn().mockResolvedValue({ settings: SETTINGS, needs_restart: true }),
    });
    render(<Settings apiClient={client} />);

    const select = await screen.findByLabelText("Whisper model");
    await userEvent.selectOptions(select, "base");

    expect(await screen.findByText("Restart needed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(client.restartEngine).toHaveBeenCalled();
  });

  it("adds and removes a per-app tone override", async () => {
    const client = makeClient();
    render(<Settings apiClient={client} />);

    expect(await screen.findByText(/slack.exe/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Executable name"), "Code.exe");
    await userEvent.selectOptions(screen.getByLabelText("Profile"), "formal");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(client.patchSettings).toHaveBeenCalledWith({
      tone_profile_overrides: { "slack.exe": "casual", "Code.exe": "formal" },
    });

    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(client.patchSettings).toHaveBeenCalledWith({ tone_profile_overrides: {} });
  });

  it("runs the test-speed button against transcribeFile with a generated WAV blob", async () => {
    const client = makeClient();
    render(<Settings apiClient={client} />);

    await userEvent.click(await screen.findByRole("button", { name: "Test speed" }));

    await waitFor(() => expect(client.transcribeFile).toHaveBeenCalledOnce());
    const [blob] = (client.transcribeFile as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(blob).toBeInstanceOf(Blob);
    expect(await screen.findByText(/Elapsed: 120ms/)).toBeInTheDocument();
  });

  it("renders the 'start with Windows' toggle as disabled outside a Tauri runtime", async () => {
    render(<Settings apiClient={makeClient()} />);
    await screen.findByDisplayValue("ctrl+win");
    // jsdom (this test environment) has no `__TAURI_INTERNALS__` marker, so `isTauriRuntime()`
    // is false and the toggle stays disabled -- the real desktop app enables it once
    // `get_autostart_enabled` resolves (src-tauri/src/autostart.rs).
    const toggle = screen.getByRole("checkbox", { name: /Start with Windows/ });
    expect(toggle).toBeDisabled();
    expect(screen.getByText("Only available in the desktop app")).toBeInTheDocument();
  });
});
